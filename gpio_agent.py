#!/usr/bin/env python3
"""GPIO testing agent for the OT Lab hardware.

Run persistently over SSH by server.py. Reads one JSON command per line from
stdin and writes one JSON response per line to stdout. Holds output states so
LEDs, buzzer and relays can stay on for a test, with auto-off timers for
buzzer/relay pulses.

Configuration is injected by the server (placeholders below).
"""
import glob
import json
import os
import queue
import statistics
import sys
import threading
import time
from contextlib import redirect_stdout

DEVICES = json.loads(__DEVICES_JSON__)
RELAY_ACTIVE_LOW = __RELAY_ACTIVE_LOW__
# Modul relay punya pull-up di input. Dengan relay_release_to_input=false, pin
# ditahan di level OFF sebagai output agar kondisi idle tidak bergantung pada
# level mengambang (bisa ON atau OFF tergantung modul).
RELAY_RELEASE_TO_INPUT = bool(DEVICES.get("relay_release_to_input", True))

try:
    import RPi.GPIO as GPIO
except Exception as exc:  # noqa: BLE001
    sys.stdout.write(json.dumps({
        "event": "fatal",
        "error": f"RPi.GPIO tidak tersedia: {type(exc).__name__}: {exc}",
    }) + "\n")
    sys.stdout.flush()
    raise SystemExit(1)

GPIO.setwarnings(False)
GPIO.setmode(GPIO.BCM)

BUTTONS = {item["name"]: int(item["pin"]) for item in DEVICES["buttons"]}
BUTTON_ACTIVE_LOW = {item["name"]: bool(item.get("active_low", True)) for item in DEVICES["buttons"]}
LEDS = {item["name"]: int(item["pin"]) for item in DEVICES["leds"]}
RELAYS = {item["name"]: int(item["pin"]) for item in DEVICES["relays"]}
RELAY_LABELS = {item["name"]: item.get("label", item["name"]) for item in DEVICES["relays"]}
BUZZER_PIN = int(DEVICES["buzzer"]["pin"])
BUZZER_ACTIVE_HIGH = bool(DEVICES["buzzer"].get("active_high", True))
HX711_DT = int(DEVICES["hx711"]["dt_pin"])
HX711_SCK = int(DEVICES["hx711"]["sck_pin"])
RFID = DEVICES["rfid"]
W1_FAMILY = str(DEVICES.get("thermometer", {}).get("w1_family", "28"))
CALIBRATION_PATH = "/home/lab/ot-lab/hx711_calibration.json"

lock = threading.RLock()
stop_event = threading.Event()
relay_active_low = bool(RELAY_ACTIVE_LOW)
relay_ready = set()
led_state = {name: False for name in LEDS}
relay_state = {name: False for name in RELAYS}
buzzer_on = False
timers = {}
button_state = {
    name: {"pressed": False, "level": 1, "events": 0, "last_change": 0.0}
    for name in BUTTONS
}
hx = None

TRACE_PATH = "/tmp/otlab_relay_trace.log"


def trace(msg):
    """Jejak relay untuk diagnosis; gagal tulis tidak boleh mengganggu agent."""
    try:
        stamp = time.strftime("%H:%M:%S") + (".%03d" % (int(time.time() * 1000) % 1000))
        with open(TRACE_PATH, "a") as fh:
            fh.write("%s %s\n" % (stamp, msg))
    except OSError:
        pass

# --- command dispatch -------------------------------------------------------
# The stdin reader must never block: a sensor read (HX711 ~450 ms, DS18B20
# ~790 ms, RFID up to 5 s) would otherwise hold back output commands queued
# behind it. Output commands run in their own thread; sensor commands go to a
# single serial worker so the sensors are never accessed concurrently.
SENSOR_COMMANDS = {"read_thermometer", "read_loadcell", "read_rfid"}
STDOUT_LOCK = threading.Lock()
STDOUT = sys.stdout  # responses always go here, even inside redirect_stdout()
sensor_queue = queue.Queue()


def emit(payload):
    with STDOUT_LOCK:
        print(json.dumps(payload, separators=(",", ":")), file=STDOUT, flush=True)


def run_command(req, req_id):
    try:
        response = handle(req)
    except Exception as exc:  # noqa: BLE001
        response = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    response["id"] = req_id
    emit(response)


def sensor_worker():
    while True:
        item = sensor_queue.get()
        if item is None:
            break
        req, req_id = item
        run_command(req, req_id)


def relay_off_level():
    return GPIO.HIGH if relay_active_low else GPIO.LOW


def relay_on_level():
    return GPIO.LOW if relay_active_low else GPIO.HIGH


def buzzer_level(on):
    if BUZZER_ACTIVE_HIGH:
        return GPIO.HIGH if on else GPIO.LOW
    return GPIO.LOW if on else GPIO.HIGH


def setup_buttons():
    for name, pin in BUTTONS.items():
        try:
            GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        except Exception:
            pass


def setup_leds():
    for pin in LEDS.values():
        GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
    GPIO.setup(BUZZER_PIN, GPIO.OUT, initial=buzzer_level(False))


def ensure_relay(name):
    GPIO.setup(RELAYS[name], GPIO.OUT, initial=relay_off_level())
    relay_ready.add(name)


def release_relay(name):
    trace(f"release_relay name={name} to_input={RELAY_RELEASE_TO_INPUT}")
    with lock:
        try:
            if RELAY_RELEASE_TO_INPUT:
                GPIO.setup(RELAYS[name], GPIO.IN)
            else:
                GPIO.setup(RELAYS[name], GPIO.OUT, initial=relay_off_level())
        except Exception:
            pass
        relay_state[name] = False


def init_relay_outputs_off():
    """Tahan semua relay di level OFF sebagai output.

    Board dengan relay_release_to_input=false: pin input mengambang HIGH
    (pull-up modul) dan relay aktif HIGH, jadi pin yang tidak di-drive berarti
    relay ON. Fungsi ini dipakai saat start dan sesudah GPIO.cleanup().
    """
    for name, pin in RELAYS.items():
        try:
            GPIO.setup(pin, GPIO.OUT, initial=relay_off_level())
        except Exception:
            pass
        with lock:
            relay_state[name] = False


def cancel_timer(key):
    timer = timers.pop(key, None)
    if timer is not None:
        timer.cancel()


def schedule_off(key, seconds, fn):
    cancel_timer(key)
    timer = threading.Timer(max(0.05, seconds), fn)
    timer.daemon = True
    timers[key] = timer
    timer.start()


def set_led(name, on):
    if name not in LEDS:
        raise ValueError(f"LED tidak dikenal: {name}")
    pin = LEDS[name]
    GPIO.setup(pin, GPIO.OUT)
    GPIO.output(pin, GPIO.HIGH if on else GPIO.LOW)
    with lock:
        led_state[name] = bool(on)
    return {"name": name, "on": bool(on), "pin": pin}


def set_buzzer(on, duration_ms=0):
    global buzzer_on
    GPIO.setup(BUZZER_PIN, GPIO.OUT)
    GPIO.output(BUZZER_PIN, buzzer_level(on))
    with lock:
        buzzer_on = bool(on)
    cancel_timer("buzzer")
    if on and duration_ms:
        seconds = min(5.0, max(0.05, float(duration_ms) / 1000.0))

        def off():
            try:
                GPIO.output(BUZZER_PIN, buzzer_level(False))
            except Exception:
                pass
            with lock:
                globals()["buzzer_on"] = False

        schedule_off("buzzer", seconds, off)
    return {"on": bool(on), "pin": BUZZER_PIN, "duration_ms": duration_ms}


def set_relay(name, on, duration_ms=0):
    if name not in RELAYS:
        raise ValueError(f"Relay tidak dikenal: {name}")
    trace(f"set_relay name={name} on={on} duration_ms={duration_ms} active_low={relay_active_low}")
    with lock:
        ensure_relay(name)
        pin = RELAYS[name]
        GPIO.output(pin, relay_on_level() if on else relay_off_level())
        relay_state[name] = bool(on)
        cancel_timer("relay:" + name)
        if on and duration_ms:
            seconds = min(20.0, max(0.05, float(duration_ms) / 1000.0))

            def off():
                trace(f"auto_off name={name} pin={pin}")
                try:
                    GPIO.output(pin, relay_off_level())
                except Exception:
                    pass
                with lock:
                    relay_state[name] = False
                time.sleep(0.15)
                release_relay(name)

            schedule_off("relay:" + name, seconds, off)
        elif not on:
            time.sleep(0.05)
            release_relay(name)
    return {"name": name, "on": bool(on), "pin": RELAYS[name], "duration_ms": duration_ms}


def all_off():
    trace("all_off")
    with lock:
        for timer in list(timers.values()):
            timer.cancel()
        timers.clear()
        for name, pin in LEDS.items():
            try:
                GPIO.output(pin, GPIO.LOW)
            except Exception:
                pass
            led_state[name] = False
        GPIO.output(BUZZER_PIN, buzzer_level(False))
        globals()["buzzer_on"] = False
        if relay_ready:
            for name in list(relay_ready):
                pin = RELAYS[name]
                try:
                    GPIO.output(pin, relay_off_level())
                except Exception:
                    pass
                release_relay(name)
        return {"leds": dict(led_state), "buzzer": False, "relays": dict(relay_state), "relay_ready": bool(relay_ready)}


def status():
    buttons = {}
    with lock:
        for name, pin in BUTTONS.items():
            try:
                level = GPIO.input(pin)
            except Exception:
                level = 1
            btn = button_state[name]
            buttons[name] = {
                "level": level,
                "pressed": bool(btn["pressed"]),
                "events": btn["events"],
                "last_change": btn["last_change"],
                "pin": pin,
            }
        return {
            "ok": True,
            "outputs": {
                "leds": dict(led_state),
                "buzzer": bool(buzzer_on),
                "relays": dict(relay_state),
                "relay_ready": bool(relay_ready),
            },
            "buttons": buttons,
            "relay_active_low": relay_active_low,
            "agent_ts": time.time(),
        }


def set_relay_mode(active_low):
    global relay_active_low
    with lock:
        if relay_ready:
            off = GPIO.HIGH if active_low else GPIO.LOW
            for name in list(relay_ready):
                try:
                    GPIO.output(RELAYS[name], off)
                except Exception:
                    pass
                release_relay(name)
        relay_active_low = bool(active_low)
        ready = bool(relay_ready)
    return {"relay_active_low": relay_active_low, "relay_ready": ready}


def read_thermometer():
    pattern = f"/sys/bus/w1/devices/{W1_FAMILY}-*/w1_slave"
    paths = sorted(glob.glob(pattern))
    if not paths:
        return {"ok": False, "error": "Sensor DS18B20 tidak ditemukan"}
    path = paths[0]
    try:
        with open(path, "r") as fh:
            lines = fh.readlines()
        if len(lines) < 2 or not lines[0].strip().endswith("YES"):
            return {"ok": False, "error": "CRC DS18B20 gagal"}
        temp = int(lines[1].split("t=")[1]) / 1000.0
        return {"ok": True, "temp_c": round(temp, 2), "sensor": os.path.basename(os.path.dirname(path))}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def read_loadcell():
    global hx
    try:
        with redirect_stdout(sys.stderr):
            if hx is None:
                from hx711 import HX711
                hx = HX711(dout_pin=HX711_DT, pd_sck_pin=HX711_SCK, channel="A", gain=128)
                hx.reset()
                time.sleep(0.4)
            readings = hx.get_raw_data(5)
        if not readings:
            return {"ok": False, "error": "HX711 tidak mengembalikan data"}
        raw = float(statistics.median(readings))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    calibration = {}
    try:
        with open(CALIBRATION_PATH, "r") as fh:
            calibration = json.load(fh)
    except OSError:
        pass
    offset = calibration.get("offset")
    scale = calibration.get("scale_factor")
    capacity = calibration.get("capacity_ml")
    grams = None
    water_ml = None
    if isinstance(offset, (int, float)) and isinstance(scale, (int, float)) and scale:
        grams = (raw - offset) / scale
        water_ml = max(0.0, grams)
    return {
        "ok": True,
        "raw": round(raw, 2),
        "grams": round(grams, 2) if grams is not None else None,
        "water_ml": round(water_ml, 1) if water_ml is not None else None,
        "capacity_ml": capacity,
        "calibrated": grams is not None,
        "calibration_pins": {"dt_pin": calibration.get("dt_pin"), "sck_pin": calibration.get("sck_pin")},
        "pins": {"dt_pin": HX711_DT, "sck_pin": HX711_SCK},
    }


def read_rfid():
    try:
        with redirect_stdout(sys.stderr):
            from mfrc522 import MFRC522
            reader = MFRC522(
                bus=int(RFID.get("bus", 0)),
                device=int(RFID.get("device", 0)),
                spd=int(RFID.get("speed_hz", 100000)),
                pin_mode=GPIO.BCM,
                pin_rst=int(RFID.get("rst_pin", 25)),
            )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    version = None
    uid = None
    try:
        with redirect_stdout(sys.stderr):
            version = reader.Read_MFRC522(0x37)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                req_status, _ = reader.MFRC522_Request(reader.PICC_REQIDL)
                if req_status == reader.MI_OK:
                    anti_status, raw_uid = reader.MFRC522_Anticoll()
                    if anti_status == reader.MI_OK:
                        uid = ":".join(f"{b:02X}" for b in raw_uid)
                        break
                time.sleep(0.1)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            reader.spi.close()
        except Exception:
            pass

    version_hex = f"0x{version:02X}" if isinstance(version, int) else None
    return {
        "ok": True,
        "version": version_hex,
        "version_ok": version in (0x91, 0x92),
        "uid": uid,
        "detected": uid is not None,
        "message": "Kartu terdeteksi" if uid else "Tidak ada kartu dalam 5 detik",
    }


def reset_button_events():
    with lock:
        for name in BUTTONS:
            button_state[name]["events"] = 0
            button_state[name]["last_change"] = 0.0
    return {"ok": True}


def button_monitor():
    last = {name: button_state[name]["pressed"] for name in BUTTONS}
    while not stop_event.is_set():
        for name, pin in BUTTONS.items():
            try:
                level = GPIO.input(pin)
            except Exception:
                continue
            pressed = (level == 0) if BUTTON_ACTIVE_LOW.get(name, True) else (level == 1)
            with lock:
                current = button_state[name]["pressed"]
                if pressed != current:
                    button_state[name]["pressed"] = pressed
                    button_state[name]["level"] = level
                    button_state[name]["last_change"] = time.time()
                    if pressed:
                        button_state[name]["events"] += 1
            last[name] = pressed
        time.sleep(0.02)


def handle(cmd):
    command = cmd.get("cmd")
    if command == "status":
        return status()
    if command == "led":
        return {"ok": True, "result": set_led(cmd.get("name"), bool(cmd.get("on")))}
    if command == "buzzer":
        return {"ok": True, "result": set_buzzer(bool(cmd.get("on")), int(cmd.get("duration_ms") or 0))}
    if command == "relay":
        return {"ok": True, "result": set_relay(cmd.get("name"), bool(cmd.get("on")), int(cmd.get("duration_ms") or 0))}
    if command == "all_off":
        return {"ok": True, "result": all_off()}
    if command == "relay_mode":
        return {"ok": True, "result": set_relay_mode(bool(cmd.get("active_low")))}
    if command == "read_thermometer":
        return read_thermometer()
    if command == "read_loadcell":
        return read_loadcell()
    if command == "read_rfid":
        return read_rfid()
    if command == "reset_buttons":
        return reset_button_events()
    raise ValueError(f"Command tidak dikenal: {command}")


def cleanup():
    stop_event.set()
    sensor_queue.put(None)
    for timer in list(timers.values()):
        try:
            timer.cancel()
        except Exception:
            pass
    try:
        all_off()
    except Exception:
        pass
    try:
        GPIO.cleanup()
    except Exception:
        pass
    if not RELAY_RELEASE_TO_INPUT:
        # cleanup() melepas semua pin ke input; pada board ini input = relay ON.
        try:
            GPIO.setmode(GPIO.BCM)
        except Exception:
            pass
        init_relay_outputs_off()


def main():
    setup_buttons()
    setup_leds()
    if not RELAY_RELEASE_TO_INPUT:
        init_relay_outputs_off()
    threading.Thread(target=button_monitor, daemon=True).start()
    threading.Thread(target=sensor_worker, daemon=True).start()
    emit({"event": "ready", "pins": {
        "buttons": BUTTONS, "leds": LEDS, "relays": RELAYS,
        "buzzer": BUZZER_PIN, "hx711": [HX711_DT, HX711_SCK],
        "rfid_rst": RFID.get("rst_pin"),
    }})

    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue
            req_id = req.get("id")
            if req.get("cmd") in SENSOR_COMMANDS:
                # Serial worker: sensors must not be read concurrently.
                sensor_queue.put((req, req_id))
            else:
                # Output commands answer immediately, even mid sensor read.
                threading.Thread(target=run_command, args=(req, req_id), daemon=True).start()
    except KeyboardInterrupt:
        pass
    finally:
        cleanup()


if __name__ == "__main__":
    main()
