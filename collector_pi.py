#!/usr/bin/env python3
"""Realtime metrics collector for Raspberry Pi.

Run on the Pi (script is streamed over ssh by server.py). Emits one JSON
object per line, once per second. Stdlib only, no writes to disk.
"""
import json
import os
import re
import socket
import subprocess
import sys
import time

CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")

DISK_DEV_RE = re.compile(r"^(mmcblk\d+|sd[a-z]+|nvme\d+n\d+|vd[a-z]+)$")
FS_OK = {
    "ext2", "ext3", "ext4", "vfat", "exfat", "ntfs", "fuseblk",
    "btrfs", "xfs", "f2fs", "jfs", "reiserfs",
}

THROTTLE_BITS = [
    (0x1, "Under-voltage terdeteksi"),
    (0x2, "Frekuensi CPU dibatasi"),
    (0x4, "CPU throttled"),
    (0x8, "Soft temperature limit"),
    (0x10000, "Pernah under-voltage"),
    (0x20000, "Pernah kena cap frekuensi"),
    (0x40000, "Pernah throttled"),
    (0x80000, "Pernah soft temp limit"),
]


def rd(path, default=""):
    try:
        with open(path, "r") as fh:
            return fh.read()
    except OSError:
        return default


def cpu_snapshot():
    out = []
    for line in rd("/proc/stat").splitlines():
        if not line.startswith("cpu"):
            break
        parts = line.split()
        vals = [int(x) for x in parts[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        out.append((parts[0], idle, sum(vals)))
    return out


def mem_snapshot():
    mem = {}
    for line in rd("/proc/meminfo").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts:
            try:
                mem[key] = int(parts[0]) * 1024
            except ValueError:
                pass
    return {
        "total": mem.get("MemTotal", 0),
        "free": mem.get("MemFree", 0),
        "avail": mem.get("MemAvailable", mem.get("MemFree", 0)),
        "buffers": mem.get("Buffers", 0),
        "cached": mem.get("Cached", 0),
        "swap_total": mem.get("SwapTotal", 0),
        "swap_free": mem.get("SwapFree", 0),
    }


def vmstat_counters():
    out = {}
    for line in rd("/proc/vmstat").splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[0]] = int(parts[1])
    return out


def net_snapshot():
    ifaces = {}
    lines = rd("/proc/net/dev").splitlines()[2:]
    for line in lines:
        name, _, rest = line.partition(":")
        name = name.strip()
        fields = rest.split()
        if name == "lo" or len(fields) < 9:
            continue
        ifaces[name] = (int(fields[0]), int(fields[8]))
    return ifaces


def disk_io_snapshot():
    read_sectors = 0
    write_sectors = 0
    for line in rd("/proc/diskstats").splitlines():
        parts = line.split()
        if len(parts) < 10:
            continue
        name = parts[2]
        if not DISK_DEV_RE.match(name):
            continue
        read_sectors += int(parts[5])
        write_sectors += int(parts[9])
    return read_sectors, write_sectors


def disk_space():
    seen = set()
    disks = []
    for line in rd("/proc/mounts").splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        mount, fstype = parts[1].replace("\\040", " "), parts[2]
        if fstype not in FS_OK or mount in seen:
            continue
        seen.add(mount)
        try:
            st = os.statvfs(mount)
        except OSError:
            continue
        size = st.f_blocks * st.f_frsize
        free = st.f_bfree * st.f_frsize
        avail = st.f_bavail * st.f_frsize
        if size <= 0:
            continue
        disks.append({
            "mount": mount,
            "fs": fstype,
            "size": size,
            "used": size - free,
            "avail": avail,
            "pct": round(100.0 * (size - free) / size, 1),
        })
    disks.sort(key=lambda d: d["mount"] != "/")
    return disks


def read_temp():
    raw = rd("/sys/class/thermal/thermal_zone0/temp").strip()
    if raw:
        try:
            return round(int(raw) / 1000.0, 1)
        except ValueError:
            pass
    try:
        out = subprocess.run(
            ["vcgencmd", "measure_temp"], capture_output=True, text=True, timeout=2
        ).stdout
        return float(out.split("=")[1].split("'")[0])
    except Exception:
        return None


def read_freq_mhz():
    raw = rd("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq").strip()
    if raw:
        try:
            return int(raw) // 1000
        except ValueError:
            pass
    return None


def read_throttled():
    raw = "0x0"
    try:
        out = subprocess.run(
            ["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=2
        ).stdout.strip()
        if "=" in out:
            raw = out.split("=", 1)[1]
    except Exception:
        return "0x0", {"now": [], "occurred": []}
    try:
        val = int(raw, 16)
    except ValueError:
        return raw, {"now": [], "occurred": []}
    now, occurred = [], []
    for bit, label in THROTTLE_BITS:
        if val & bit:
            (now if bit & 0xFFFF else occurred).append(label)
    return raw, {"now": now, "occurred": occurred}


def scan_procs():
    procs = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            stat = rd("/proc/" + name + "/stat")
            if not stat:
                continue
            rparen = stat.rfind(")")
            comm = stat[stat.find("(") + 1:rparen]
            rest = stat[rparen + 2:].split()
            ticks = int(rest[11]) + int(rest[12])
            start = rest[19]
            rss = int(rest[21]) * PAGE_SIZE
            procs[(name, start)] = (comm, ticks, rss)
        except (OSError, IndexError, ValueError):
            continue
    return procs


def decode_model():
    raw = rd("/proc/device-tree/model")
    return raw.replace("\x00", "").strip()


# ---------------------------------------------------------------------------
# GPIO / 40-pin header
# ---------------------------------------------------------------------------
HEADER_PINS = [
    (1, None, "3V3", "power"), (2, None, "5V", "power"),
    (3, 2, "GPIO2", "gpio"), (4, None, "5V", "power"),
    (5, 3, "GPIO3", "gpio"), (6, None, "GND", "ground"),
    (7, 4, "GPIO4", "gpio"), (8, 14, "GPIO14", "gpio"),
    (9, None, "GND", "ground"), (10, 15, "GPIO15", "gpio"),
    (11, 17, "GPIO17", "gpio"), (12, 18, "GPIO18", "gpio"),
    (13, 27, "GPIO27", "gpio"), (14, None, "GND", "ground"),
    (15, 22, "GPIO22", "gpio"), (16, 23, "GPIO23", "gpio"),
    (17, None, "3V3", "power"), (18, 24, "GPIO24", "gpio"),
    (19, 10, "GPIO10", "gpio"), (20, None, "GND", "ground"),
    (21, 9, "GPIO9", "gpio"), (22, 25, "GPIO25", "gpio"),
    (23, 11, "GPIO11", "gpio"), (24, 8, "GPIO8", "gpio"),
    (25, None, "GND", "ground"), (26, 7, "GPIO7", "gpio"),
    (27, 0, "GPIO0", "gpio"), (28, 1, "GPIO1", "gpio"),
    (29, 5, "GPIO5", "gpio"), (30, None, "GND", "ground"),
    (31, 6, "GPIO6", "gpio"), (32, 12, "GPIO12", "gpio"),
    (33, 13, "GPIO13", "gpio"), (34, None, "GND", "ground"),
    (35, 19, "GPIO19", "gpio"), (36, 16, "GPIO16", "gpio"),
    (37, 26, "GPIO26", "gpio"), (38, 20, "GPIO20", "gpio"),
    (39, None, "GND", "ground"), (40, 21, "GPIO21", "gpio"),
]

BCM_TO_PHYS = {bcm: phys for phys, bcm, _name, kind in HEADER_PINS if kind == "gpio"}
HEADER_BCMS = set(BCM_TO_PHYS)

ALT_FUNCS = {
    0: "ID EEPROM HAT (ID_SD)", 1: "ID EEPROM HAT (ID_SC)",
    2: "I2C1 SDA / GPCLK1", 3: "I2C1 SCL / GPCLK1",
    4: "1-Wire / GPCLK0", 5: "GPCLK1", 6: "GPCLK2",
    7: "SPI0 CE1", 8: "SPI0 CE0", 9: "SPI0 MISO",
    10: "SPI0 MOSI", 11: "SPI0 SCLK", 12: "PWM0 / PCM_CLK",
    13: "PWM1 / PCM_FS", 14: "UART TXD1", 15: "UART RXD1",
    16: "SPI1 CS2 / GPIO", 17: "GPIO", 18: "PCM_CLK / PWM0",
    19: "PCM_FS / SPI1 MISO", 20: "PCM_DIN / SPI1 MOSI",
    21: "PCM_DOUT / SPI1 SCLK", 22: "GPIO", 23: "GPIO", 24: "GPIO",
    25: "GPIO", 26: "GPIO", 27: "GPIO",
}

W1_FAMILY = {"10": "DS18S20", "22": "DS1822", "28": "DS18B20", "3B": "DS1825"}

SPI0_PHYS = [19, 21, 23, 24, 26]  # MOSI, MISO, SCLK, CE0, CE1
I2C1_PHYS = [3, 5]                # SDA, SCL
UART_PHYS = [8, 10]               # TXD, RXD


def run_cmd(args, timeout=3):
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0:
            return ""
        return res.stdout
    except Exception:
        return ""


def read_pinctrl():
    """Parse `pinctrl get` lines -> {bcm: {func, func_label, pull, level}}."""
    out = {}
    raw = run_cmd(["pinctrl", "get"])
    for line in raw.splitlines():
        match = re.match(r"\s*(\d+):\s+(.*?)\s+\|\s+(\S+)\s+//\s+(.*)$", line)
        if not match:
            continue
        bcm = int(match.group(1))
        left = match.group(2).split()
        if not left:
            continue
        tok = left[0]
        pull = left[-1] if len(left) > 1 else "--"
        if tok == "ip":
            func = "input"
        elif tok == "op":
            func = "output"
        elif tok.startswith("a") and tok[1:].isdigit():
            func = "ALT" + tok[1:]
        else:
            func = tok
        desc_name, sep, desc_func = match.group(4).partition(" = ")
        desc_func = desc_func.strip()
        label = desc_func if desc_func and desc_func != "(null)" else func
        level = 1 if match.group(3) == "hi" else 0 if match.group(3) == "lo" else None
        out[bcm] = {
            "func": func,
            "func_label": label,
            "pull": pull,
            "level": level,
            "desc": desc_name.strip(),
        }
    return out


def read_gpioinfo():
    """Parse gpioinfo -> {line: {consumer, direction}} for gpiochip0 only."""
    out = {}
    raw = run_cmd(["gpioinfo"])
    chip = None
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("gpiochip"):
            chip = stripped.split()[0]
            continue
        if chip != "gpiochip0":
            continue
        match = re.match(r'line\s+(\d+):\s+"([^"]+)"\s+(.*)', stripped)
        if not match:
            continue
        rest = match.group(3)
        cons = re.search(r'consumer="([^"]+)"', rest)
        consumer = cons.group(1) if cons else None
        if not consumer:
            quoted = re.match(r'"([^"]+)"\s+(.*)', rest)
            if quoted and quoted.group(1) not in ("unused", ""):
                consumer = quoted.group(1)
        out[int(match.group(1))] = {
            "consumer": consumer,
            "direction": rest.split()[0] if rest else "",
        }
    return out


def read_w1_devices():
    devices = []
    try:
        names = os.listdir("/sys/bus/w1/devices")
    except OSError:
        return devices
    for dev in sorted(names):
        if dev.startswith("w1_bus_master"):
            continue
        raw = rd(f"/sys/bus/w1/devices/{dev}/temperature").strip()
        temp = None
        try:
            temp = round(int(raw) / 1000.0, 1)
        except ValueError:
            pass
        family = dev.split("-")[0]
        devices.append({
            "id": dev,
            "family": family,
            "name": W1_FAMILY.get(family, "1-Wire " + family),
            "temp_c": temp,
        })
    return devices


def read_spi_devices():
    devices = []
    try:
        names = os.listdir("/sys/bus/spi/devices")
    except OSError:
        return devices
    for node in sorted(names):
        base = f"/sys/bus/spi/devices/{node}"
        try:
            driver = os.path.basename(os.readlink(base + "/driver"))
        except OSError:
            driver = ""
        devices.append({
            "node": node,
            "driver": driver,
            "modalias": rd(base + "/modalias").strip(),
        })
    return devices


def read_i2c_devices():
    devices = []
    try:
        names = os.listdir("/sys/bus/i2c/devices")
    except OSError:
        return devices
    for node in names:
        if "-" not in node:
            continue
        bus_part, addr_part = node.split("-", 1)
        try:
            bus = int(bus_part)
            addr = int(addr_part, 16)
        except ValueError:
            continue
        if bus not in (0, 1):
            continue
        devices.append({
            "bus": bus,
            "addr": addr,
            "name": rd(f"/sys/bus/i2c/devices/{node}/name").strip() or "I2C device",
        })
    return devices


def read_hat():
    base = "/proc/device-tree/hat"
    if not os.path.isdir(base):
        return None

    def prop(name):
        try:
            with open(os.path.join(base, name), "rb") as fh:
                return fh.read().replace(b"\x00", b"").decode("utf-8", "replace").strip()
        except OSError:
            return ""

    vendor, product, uuid = prop("vendor"), prop("product"), prop("uuid")
    if not (vendor or product):
        return None
    return {"vendor": vendor, "product": product, "uuid": uuid}


def read_boot_config():
    overlays, params = [], []
    config = rd("/boot/firmware/config.txt") or rd("/boot/config.txt")
    for line in config.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        if key == "dtoverlay":
            name = value.split(",")[0]
            extra = value[len(name):].lstrip(",")
            overlays.append(name + (f" ({extra})" if extra else ""))
        elif key == "dtparam":
            if value.endswith("=off"):
                continue
            params.append(value)
    return sorted(set(overlays)), sorted(set(params))


def func_family(label):
    upper = (label or "").upper()
    for prefix, name in (
        ("SPI0", "SPI0"), ("SPI1", "SPI1"), ("SDA", "I2C"), ("SCL", "I2C"),
        ("TXD", "UART"), ("RXD", "UART"), ("PWM", "PWM"), ("PCM", "PCM/I2S"),
        ("GPCLK", "GPCLK"),
    ):
        if upper.startswith(prefix):
            return name
    return None


def collect_gpio():
    pinctrl = read_pinctrl()
    consumers = read_gpioinfo()
    w1 = read_w1_devices()
    spi = read_spi_devices()
    i2c = read_i2c_devices()
    hat = read_hat()
    overlays, dtparams = read_boot_config()

    devices = []
    for sensor in w1:
        devices.append({
            "type": "sensor",
            "name": sensor["name"],
            "detail": sensor["id"],
            "bus": "1-Wire",
            "pins": [BCM_TO_PHYS.get(4)],
            "value": (f"{sensor['temp_c']:.1f} °C" if sensor["temp_c"] is not None else None),
        })
    if hat:
        devices.append({
            "type": "hat",
            "name": hat["product"] or "HAT",
            "detail": hat["vendor"],
            "bus": "HAT EEPROM",
            "pins": [],
            "value": None,
        })
    for dev in i2c:
        devices.append({
            "type": "i2c",
            "name": dev["name"],
            "detail": f"0x{dev['addr']:02x} · I2C{dev['bus']}",
            "bus": f"I2C{dev['bus']}",
            "pins": I2C1_PHYS if dev["bus"] == 1 else [27, 28],
            "value": None,
        })
    for dev in spi:
        if dev["driver"] and dev["driver"] != "spidev":
            cs = dev["node"].split(".")[-1]
            devices.append({
                "type": "spi",
                "name": dev["driver"],
                "detail": dev["node"],
                "bus": "SPI0",
                "pins": [24 if cs == "0" else 26],
                "value": None,
            })

    spi_active = bool(spi) or any(
        (pinctrl.get(bcm) or {}).get("func", "").startswith("ALT") and
        func_family((pinctrl.get(bcm) or {}).get("func_label", "")) == "SPI0"
        for bcm in (7, 8, 9, 10, 11)
    )
    i2c_active = bool(i2c) or os.path.exists("/dev/i2c-1") or any(
        func_family((pinctrl.get(bcm) or {}).get("func_label", "")) == "I2C"
        for bcm in (2, 3)
    )
    uart_active = os.path.exists("/dev/serial0") or any(
        func_family((pinctrl.get(bcm) or {}).get("func_label", "")) in ("UART",)
        for bcm in (14, 15)
    )
    w1_active = bool(w1) or any(
        "onewire" in str((consumers.get(bcm) or {}).get("consumer", "")).lower()
        for bcm in HEADER_BCMS
    )

    pin_device = {}
    if w1:
        pin_device[7] = w1[0]["name"]
    elif w1_active:
        pin_device[7] = "1-Wire"
    if spi_active:
        for phys in SPI0_PHYS:
            pin_device[phys] = "SPI0"
    if i2c_active:
        for phys in I2C1_PHYS:
            pin_device[phys] = "I2C1"
    if uart_active:
        for phys in UART_PHYS:
            pin_device[phys] = "UART"

    pins = []
    for phys, bcm, name, kind in HEADER_PINS:
        if kind != "gpio":
            note = "Daya 3.3V" if name == "3V3" else "Daya 5V" if name == "5V" else "Ground"
            pins.append({
                "phys": phys, "bcm": None, "name": name, "type": kind,
                "func": name, "func_label": "", "pull": None, "level": None,
                "status": kind, "consumer": None, "device": None,
                "alt": "", "note": note,
            })
            continue

        info = pinctrl.get(bcm)
        consumer_info = consumers.get(bcm) or {}
        consumer = consumer_info.get("consumer")
        if info:
            func = info["func"]
            func_label = info["func_label"]
            pull = info["pull"]
            level = info["level"]
        else:
            direction = consumer_info.get("direction") or ""
            func = direction if direction in ("input", "output") else "unknown"
            func_label = func
            pull = None
            level = None

        used = bool(consumer) or func == "output" or func.startswith("ALT")
        if func == "input" and not consumer:
            used = False
        status = "used" if used else "free" if func == "input" else "unknown"

        device = pin_device.get(phys)
        if not device and consumer:
            device = consumer
        if not device and func_label:
            device = func_family(func_label)

        alt = ALT_FUNCS.get(bcm, "")
        note = ""
        if bcm in (0, 1):
            note = "ID EEPROM HAT"
        elif bcm in (2, 3) and not used:
            note = "Bisa dipakai I2C1"
        elif bcm in (14, 15) and not used:
            note = "Bisa dipakai UART"
        elif bcm == 4:
            note = "1-Wire"

        pins.append({
            "phys": phys, "bcm": bcm, "name": name, "type": "gpio",
            "func": func, "func_label": func_label, "pull": pull,
            "level": level, "status": status, "consumer": consumer,
            "device": device, "alt": alt, "note": note,
        })

    # Extra GPIO consumers not covered by the buses above.
    extras = {}
    for bcm, info in consumers.items():
        if bcm not in HEADER_BCMS:
            continue
        consumer = info.get("consumer")
        if not consumer or consumer == "kernel":
            continue
        low = consumer.lower()
        if "onewire" in low or low.startswith("spi"):
            continue
        extras.setdefault(consumer, []).append(BCM_TO_PHYS[bcm])
    for consumer, phys_list in extras.items():
        devices.append({
            "type": "gpio",
            "name": consumer,
            "detail": "diklaim driver GPIO",
            "bus": "GPIO",
            "pins": sorted(phys_list),
            "value": None,
        })

    buses = [
        {
            "name": "SPI0",
            "status": "aktif" if spi_active else "nonaktif",
            "pins": SPI0_PHYS,
            "detail": ", ".join(d["node"] for d in spi) or "tidak ada node SPI",
        },
        {
            "name": "1-Wire",
            "status": "aktif" if w1_active else "nonaktif",
            "pins": [7],
            "detail": (f"{len(w1)} perangkat" if w1 else "tidak ada perangkat"),
        },
        {
            "name": "I2C1",
            "status": "aktif" if i2c_active else "nonaktif",
            "pins": I2C1_PHYS,
            "detail": (f"{len(i2c)} perangkat" if i2c else "header I2C tidak aktif"),
        },
        {
            "name": "UART",
            "status": "aktif" if uart_active else "nonaktif",
            "pins": UART_PHYS,
            "detail": "serial0 aktif" if uart_active else "header UART tidak aktif",
        },
    ]

    gpio_pins = [p for p in pins if p["type"] == "gpio"]
    free = sum(1 for p in gpio_pins if p["status"] == "free")
    used = sum(1 for p in gpio_pins if p["status"] == "used")

    return {
        "available": bool(pinctrl or consumers),
        "ts": int(time.time() * 1000),
        "pins": pins,
        "devices": devices,
        "buses": buses,
        "overlays": overlays,
        "dtparams": dtparams,
        "hat": hat,
        "counts": {
            "gpio_total": len(gpio_pins),
            "free": free,
            "used": used,
            "devices": len(devices),
            "buses_active": sum(1 for b in buses if b["status"] == "aktif"),
        },
        "source": "pinctrl" if pinctrl else "gpioinfo",
    }



def main():
    host = socket.gethostname()
    kernel = os.uname().release
    model = decode_model()
    nproc = os.cpu_count() or 1

    prev_cpu = None
    prev_net = None
    prev_diskio = None
    prev_vm = None
    prev_procs = {}
    proc_ema = {}
    prev_ts = None
    throttle_raw = "0x0"
    throttle_info = {"now": [], "occurred": []}
    last_throttle_check = 0.0
    last_io_check = 0.0
    read_bps = write_bps = 0.0
    swap_in_bps = swap_out_bps = 0.0
    oom_kills = 0
    tick = 0
    gpio_cache = None
    last_gpio = 0.0

    while True:
        started = time.monotonic()
        now = time.time()
        dt = max(0.05, now - prev_ts) if prev_ts else 1.0

        stat = cpu_snapshot()
        cpu_pct = None
        cores = []
        if prev_cpu:
            for idx, (name, idle, total) in enumerate(stat):
                if name == "cpu":
                    continue
                ptotal = prev_cpu[idx][2] if idx < len(prev_cpu) else total
                pidle = prev_cpu[idx][1] if idx < len(prev_cpu) else idle
                dtotal = total - ptotal
                didle = idle - pidle
                pct = 100.0 * (1.0 - didle / dtotal) if dtotal > 0 else 0.0
                cores.append(round(max(0.0, min(100.0, pct)), 1))
            if stat:
                dtotal = stat[0][2] - prev_cpu[0][2]
                didle = stat[0][1] - prev_cpu[0][1]
                cpu_pct = round(100.0 * (1.0 - didle / dtotal), 1) if dtotal > 0 else 0.0
        if cpu_pct is None:
            cpu_pct = 0.0
            cores = [0.0] * max(0, len(stat) - 1)
        prev_cpu = stat

        load = [0.0, 0.0, 0.0]
        try:
            load = [float(x) for x in rd("/proc/loadavg").split()[:3]]
        except ValueError:
            pass

        mem = mem_snapshot()
        vm = vmstat_counters()
        if prev_vm:
            swap_in_bps = (vm.get("pswpin", 0) - prev_vm.get("pswpin", 0)) * 4096 / dt
            swap_out_bps = (vm.get("pswpout", 0) - prev_vm.get("pswpout", 0)) * 4096 / dt
        oom_kills = vm.get("oom_kill", 0)
        prev_vm = vm

        net = net_snapshot()
        net_ifaces = []
        rx_bps = tx_bps = 0.0
        if prev_net:
            for name, (rx, tx) in net.items():
                prx, ptx = prev_net.get(name, (rx, tx))
                irx = max(0.0, (rx - prx) / dt)
                itx = max(0.0, (tx - ptx) / dt)
                rx_bps += irx
                tx_bps += itx
                net_ifaces.append({"name": name, "rx_bps": round(irx), "tx_bps": round(itx)})
        prev_net = net

        now_mono = time.monotonic()
        if now_mono - last_io_check >= 1.0 or prev_diskio is None:
            sectors = disk_io_snapshot()
            if prev_diskio is not None:
                ddt = max(0.05, now_mono - last_io_check)
                read_bps = max(0.0, (sectors[0] - prev_diskio[0]) * 512 / ddt)
                write_bps = max(0.0, (sectors[1] - prev_diskio[1]) * 512 / ddt)
            prev_diskio = sectors
            last_io_check = now_mono

        if now_mono - last_throttle_check >= 5.0 or tick == 0:
            throttle_raw, throttle_info = read_throttled()
            last_throttle_check = now_mono

        procs = scan_procs()
        top_cpu = []
        top_mem = []
        if prev_procs:
            for key, (comm, ticks_cpu, rss) in procs.items():
                p_ticks = prev_procs.get(key, (None, ticks_cpu, 0))[1]
                inst = 100.0 * max(0, ticks_cpu - p_ticks) / CLK_TCK / dt
                old = proc_ema.get(key, inst)
                proc_ema[key] = 0.5 * old + 0.5 * inst
            for key, (comm, ticks_cpu, rss) in procs.items():
                cpu = proc_ema.get(key, 0.0)
                top_cpu.append({
                    "pid": int(key[0]), "name": comm[:24],
                    "cpu": round(cpu, 1), "rss": rss,
                })
            top_cpu.sort(key=lambda p: p["cpu"], reverse=True)
            top_cpu = top_cpu[:12]
            for key, (comm, ticks_cpu, rss) in procs.items():
                if rss > 0:
                    top_mem.append({
                        "pid": int(key[0]), "name": comm[:24],
                        "rss": rss, "cpu": round(proc_ema.get(key, 0.0), 1),
                    })
            top_mem.sort(key=lambda p: p["rss"], reverse=True)
            top_mem = top_mem[:10]
        proc_ema = {k: v for k, v in proc_ema.items() if k in procs}
        prev_procs = procs

        try:
            uptime = float(rd("/proc/uptime").split()[0])
        except (ValueError, IndexError):
            uptime = 0.0

        gpio_due = gpio_cache is None or (now_mono - last_gpio >= 5.0)
        if gpio_due:
            try:
                gpio_cache = collect_gpio()
            except Exception as exc:  # noqa: BLE001
                gpio_cache = {
                    "available": False,
                    "ts": int(now * 1000),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            last_gpio = now_mono

        payload = {
            "t": int(now * 1000),
            "host": host,
            "model": model,
            "kernel": kernel,
            "uptime": round(uptime),
            "nproc": nproc,
            "cpu": {
                "pct": cpu_pct,
                "cores": cores,
                "load": load,
                "freq": read_freq_mhz(),
            },
            "mem": {
                "total": mem["total"],
                "used": mem["total"] - mem["avail"],
                "free": mem["free"],
                "avail": mem["avail"],
                "buffers": mem["buffers"],
                "cached": mem["cached"],
                "swap_total": mem["swap_total"],
                "swap_used": mem["swap_total"] - mem["swap_free"],
                "swap_in_bps": round(swap_in_bps),
                "swap_out_bps": round(swap_out_bps),
            },
            "net": {
                "rx_bps": round(rx_bps),
                "tx_bps": round(tx_bps),
                "ifaces": sorted(net_ifaces, key=lambda i: i["name"]),
            },
            "io": {"read_bps": round(read_bps), "write_bps": round(write_bps)},
            "disks": disk_space(),
            "temp": read_temp(),
            "throttled": throttle_raw,
            "throttle": throttle_info,
            "procs": {"cpu": top_cpu, "mem": top_mem},
            "oom": oom_kills,
            "swap": {"in_bps": round(swap_in_bps), "out_bps": round(swap_out_bps)},
        }
        if gpio_due:
            payload["gpio"] = gpio_cache
        sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
        sys.stdout.flush()

        prev_ts = now
        tick += 1
        elapsed = time.monotonic() - started
        time.sleep(max(0.05, 1.0 - elapsed))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
