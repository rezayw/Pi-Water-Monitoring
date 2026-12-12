#!/usr/bin/env python3
"""Dashboard monitoring Raspberry Pi (capacity planning).

- Streams metrics from the Pi over one persistent SSH connection.
- Serves the web UI and an SSE stream on http://127.0.0.1:8787
- Stores 15s samples in data/monitor.db for history + capacity forecasts.

Stdlib only. Credentials are read from ssh/.env at runtime and never logged.
"""
import json
import os
import queue
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import logstore
import userstore

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
STATIC_DIR = os.path.join(ROOT, "static")
DB_PATH = os.path.join(DATA_DIR, "monitor.db")
COLLECTOR = os.path.join(ROOT, "collector_pi.py")
PORT = int(os.environ.get("PORT", "8787"))
BIND = os.environ.get("BIND", "127.0.0.1")
SAMPLE_EVERY = 15  # seconds
RETENTION_DAYS = 90


def load_env():
    path = os.path.join(ROOT, "ssh", ".env")
    conf = {}
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                if "=" not in line or line.strip().startswith("#"):
                    continue
                key, _, val = line.partition("=")
                conf[key.strip()] = val.strip()
    except OSError:
        pass
    if not conf.get("host"):
        conf["host"] = os.environ.get("RASPI_HOST", "")
    if not conf.get("pass_sshkey"):
        conf["pass_sshkey"] = os.environ.get("RASPI_PASS", "")
    return conf


CONF = load_env()
HOST = CONF.get("host", "")
PASSWORD = CONF.get("pass_sshkey", "")
KEY_PATH = os.path.join(ROOT, "ssh", "id_raspi")

AUTH_PATH = os.path.join(ROOT, "auth.json")
COOKIE_NAME = "pi_session"
AUTH_LOCK = threading.Lock()
AUTH_READ_LOCK = threading.Lock()
SESSIONS = {}


def normalize_uid(value):
    if not isinstance(value, str):
        return ""
    raw = "".join(ch for ch in value.upper() if ch in "0123456789ABCDEF")
    if not raw or len(raw) % 2 or not 8 <= len(raw) <= 40:
        return ""
    return ":".join(raw[i:i + 2] for i in range(0, len(raw), 2))


def load_auth():
    conf = {"enabled": False, "uids": set(), "hours": 12.0, "error": ""}
    try:
        with open(AUTH_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return conf
    except (OSError, ValueError) as exc:
        conf["error"] = f"auth.json tidak bisa dibaca: {exc}"
        return conf
    if not isinstance(data, dict):
        conf["error"] = "auth.json harus berisi objek JSON"
        return conf
    uids = set()
    for item in data.get("allowed_uids") or []:
        uid = normalize_uid(item)
        if uid:
            uids.add(uid)
    if not uids:
        conf["error"] = "auth.json tidak punya allowed_uids valid; login RFID nonaktif"
        return conf
    try:
        hours = float(data.get("session_hours", 12))
    except (TypeError, ValueError):
        hours = 12.0
    conf.update(enabled=True, uids=uids, hours=max(0.1, min(hours, 24 * 30)))
    return conf


AUTH = load_auth()

LOG_DB_PATH = os.path.join(DATA_DIR, "logs.db")
LOG_RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "180"))
LOG = logstore.LogStore(LOG_DB_PATH, LOG_RETENTION_DAYS)


def log_event(level, category, message, detail=None, actor=None, ip=None):
    try:
        LOG.write(level, category, message, detail=detail, actor=actor, ip=ip)
    except Exception as exc:  # noqa: BLE001
        print(f"LOG ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)


USERS_PATH = os.path.join(DATA_DIR, "users.db")
USERS = userstore.UserStore(USERS_PATH)
_seeded = USERS.seed(sorted(AUTH["uids"]))
if _seeded:
    log_event("info", "server", "Akun admin awal dibuat dari auth.json", {"count": _seeded})
AUTH["enabled"] = USERS.count() > 0
if AUTH["enabled"]:
    AUTH["error"] = ""

SCAN_TOKENS = {}
SCAN_LOCK = threading.Lock()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


def role_permissions(role):
    perms = userstore.ROLE_PERMS.get(role or "", {})
    return {
        "testing": bool(perms.get("testing")),
        "logs": bool(perms.get("logs")),
        "users": bool(perms.get("users")),
    }


def open_permissions():
    return {"testing": True, "logs": True, "users": False}


def public_user(user):
    if not user:
        return None
    return {
        "id": user.get("id"),
        "uid": user.get("uid"),
        "name": user.get("name"),
        "email": user.get("email"),
        "role": user.get("role"),
        "active": bool(user.get("active")),
        "last_login": user.get("last_login") or 0,
    }


def validate_user_fields(data):
    name = str(data.get("name") or "").strip()
    email = str(data.get("email") or "").strip()
    role = str(data.get("role") or "").strip().lower()
    if not 1 <= len(name) <= 80:
        raise ValueError("Nama wajib diisi (1–80 karakter)")
    if len(email) > 120 or not EMAIL_RE.match(email):
        raise ValueError("Email tidak valid")
    if role not in userstore.ROLES:
        raise ValueError("Role tidak valid")
    return name, email, role


def prune_sessions(now=None):
    now = now or time.time()
    for token, info in list(SESSIONS.items()):
        if info["expires"] <= now:
            SESSIONS.pop(token, None)


def create_session(user):
    token = secrets.token_urlsafe(32)
    with AUTH_LOCK:
        prune_sessions()
        SESSIONS[token] = {
            "expires": time.time() + AUTH["hours"] * 3600,
            "user_id": user["id"],
        }
    return token


def session_info(token):
    if not token:
        return None
    with AUTH_LOCK:
        entry = SESSIONS.get(token)
        if not entry:
            return None
        if entry["expires"] <= time.time():
            SESSIONS.pop(token, None)
            return None
        expires = entry["expires"]
        user_id = entry["user_id"]
    user = USERS.get(user_id)
    if not user or not user["active"]:
        with AUTH_LOCK:
            SESSIONS.pop(token, None)
        return None
    info = dict(user)
    info["expires"] = expires
    return info


def session_expiry(token):
    info = session_info(token)
    return info["expires"] if info else 0.0


def destroy_session(token):
    if not token:
        return
    with AUTH_LOCK:
        SESSIONS.pop(token, None)

DEVICES_PATH = os.path.join(ROOT, "devices.json")
GPIO_AGENT_PATH = os.path.join(ROOT, "gpio_agent.py")
GPIO_AGENT_REMOTE = "/tmp/otlab_gpio_agent.py"
GPIO_PYTHON = os.environ.get("GPIO_PYTHON", "/home/lab/ot-lab/.venv/bin/python3")


def validate_devices(data):
    seen = {}

    def add(pin, label):
        if not isinstance(pin, int) or not 0 <= pin <= 27:
            raise ValueError(f"pin tidak valid untuk {label}: {pin!r}")
        if pin in seen:
            raise ValueError(f"GPIO{pin} dipakai dua kali: {seen[pin]} dan {label}")
        seen[pin] = label

    for group in ("buttons", "leds", "relays"):
        for item in data.get(group, []):
            name = item.get("name") or item.get("label") or group
            add(item.get("pin"), f"{group}:{name}")
    buzzer = data.get("buzzer") or {}
    if buzzer:
        add(buzzer.get("pin"), "buzzer")
    hx711 = data.get("hx711") or {}
    if hx711:
        add(hx711.get("dt_pin"), "hx711 DT")
        add(hx711.get("sck_pin"), "hx711 SCK")
    rfid = data.get("rfid") or {}
    if rfid:
        add(rfid.get("rst_pin"), "rfid RST")
    thermometer = data.get("thermometer") or {}
    if thermometer:
        add(thermometer.get("pin"), "thermometer")
    return seen


def load_devices():
    try:
        with open(DEVICES_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return {}, f"devices.json tidak bisa dibaca: {exc}"
    try:
        validate_devices(data)
    except ValueError as exc:
        return data, f"devices.json tidak valid: {exc}"
    return data, ""


DEVICES, DEVICES_ERROR = load_devices()
RELAY_ACTIVE_LOW = bool(DEVICES.get("relay_active_low", True))


def build_assignments(devices):
    mapping = {}

    def put(pin, label, short, kind):
        if isinstance(pin, int):
            mapping[str(pin)] = {"label": label, "short": short, "type": kind}

    for item in devices.get("buttons", []):
        put(item.get("pin"), f"Tombol {item.get('name')}", f"BTN {item.get('name')}", "button")
    for item in devices.get("leds", []):
        put(item.get("pin"), f"LED {item.get('name')}", f"LED {item.get('name')}", "led")
    for item in devices.get("relays", []):
        label = item.get("label") or item.get("name")
        put(item.get("pin"), f"Relay {label}", f"Relay {label}", "relay")
    buzzer = devices.get("buzzer") or {}
    put(buzzer.get("pin"), "Buzzer", "Buzzer", "buzzer")
    hx711 = devices.get("hx711") or {}
    put(hx711.get("dt_pin"), "HX711 DT", "HX711 DT", "hx711")
    put(hx711.get("sck_pin"), "HX711 SCK", "HX711 SCK", "hx711")
    rfid = devices.get("rfid") or {}
    put(rfid.get("rst_pin"), "RFID RST", "RFID RST", "rfid")
    thermometer = devices.get("thermometer") or {}
    put(thermometer.get("pin"), "DS18B20", "DS18B20", "sensor")
    return mapping


ASSIGNMENTS = build_assignments(DEVICES)

def is_windows_openssh(path):
    """True for C:\\Windows\\System32\\OpenSSH\\ssh.exe.

    Build ini tidak bisa menjalankan askpass POSIX (#!/bin/sh): ssh gagal
    mendekripsi kunci ber-passphrase, lalu jatuh ke auth password dan
    memicu PerSourcePenalties di Pi.
    """
    p = (path or "").replace("/", "\\").lower()
    return "\\system32\\openssh\\" in p


def find_ssh():
    """Pilih binary ssh yang kompatibel dengan data/askpass.sh.

    SSH_BIN eksplisit selalu menang. Kalau PATH hanya berisi Windows OpenSSH,
    cari ssh dari Git for Windows (MSYS) yang bisa menjalankan skrip shebang.
    """
    override = os.environ.get("SSH_BIN")
    if override:
        return override
    found = shutil.which("ssh") or ""
    git_ssh = []
    for git in (shutil.which("git"),
                r"C:\Program Files\Git\cmd\git.exe",
                r"C:\Program Files (x86)\Git\cmd\git.exe"):
        if not git:
            continue
        base = os.path.dirname(os.path.dirname(git))
        cand = os.path.join(base, "usr", "bin", "ssh.exe")
        if os.path.exists(cand) and cand not in git_ssh:
            git_ssh.append(cand)
    for cand in (r"C:\Program Files\Git\usr\bin\ssh.exe",
                 r"C:\Program Files (x86)\Git\usr\bin\ssh.exe"):
        if os.path.exists(cand) and cand not in git_ssh:
            git_ssh.append(cand)
    if found and not is_windows_openssh(found):
        return found
    if git_ssh:
        return git_ssh[0]
    return found


SSH_BIN = find_ssh()


# ---------------------------------------------------------------------------
# Hub: latest snapshot + SSE subscribers
# ---------------------------------------------------------------------------
class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.subs = set()
        self.latest = None
        self.status = "menghubungkan"
        self.error = ""
        self.last_tick = 0.0
        self.first_tick = 0.0
        self.ticks = 0
        self.gpio = None
        self.gpio_at = 0.0

    def add_sub(self):
        q = queue.Queue(maxsize=8)
        with self.lock:
            self.subs.add(q)
            latest, status, error = self.latest, self.status, self.error
        return q, latest, status, error

    def remove_sub(self, q):
        with self.lock:
            self.subs.discard(q)

    def set_status(self, status, error=""):
        with self.lock:
            previous = self.status
            self.status = status
            self.error = error
        if status != previous:
            if status == "offline":
                log_event("warn", "connection", "Collector offline", {"error": error[:300]})
            elif status == "reconnecting" and previous in ("online", "offline"):
                log_event("info", "connection", "Collector menyambung ulang", {"error": error[:300]})
        self.broadcast({"type": "status", "status": status, "error": error})

    def publish(self, data):
        now = time.time()
        with self.lock:
            previous = self.status
            self.latest = data
            self.last_tick = now
            if not self.first_tick:
                self.first_tick = now
            self.ticks += 1
            self.status = "online"
            self.error = ""
            if data.get("gpio"):
                self.gpio = data["gpio"]
                self.gpio_at = now
            subs = list(self.subs)
        if previous != "online":
            log_event("info", "connection", "Collector terhubung ke Raspberry Pi",
                      {"host": data.get("host") or HOST})
        msg = {"type": "tick", "status": "online", "data": data}
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except (queue.Empty, queue.Full):
                    pass

    def broadcast(self, msg):
        with self.lock:
            subs = list(self.subs)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass


HUB = Hub()


# ---------------------------------------------------------------------------
# SQLite storage
# ---------------------------------------------------------------------------
def db_connect(readonly=False):
    if readonly and not os.path.exists(DB_PATH):
        return None
    if readonly:
        return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = db_connect()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS samples (
            ts INTEGER PRIMARY KEY,
            cpu REAL, mem_used INTEGER, mem_avail INTEGER, mem_total INTEGER,
            swap_used INTEGER, temp REAL, load1 REAL,
            rx_bps REAL, tx_bps REAL, rd_bps REAL, wr_bps REAL, oom INTEGER
        );
        CREATE TABLE IF NOT EXISTS disk_samples (
            ts INTEGER, mount TEXT, size INTEGER, used INTEGER, avail INTEGER,
            PRIMARY KEY (ts, mount)
        );
        CREATE INDEX IF NOT EXISTS idx_disk_mount_ts ON disk_samples(mount, ts);
        """
    )
    conn.commit()
    conn.close()


class Sampler:
    def __init__(self):
        self.last_store = 0.0
        self.last_prune = 0.0
        self.conn = None

    def store(self, d):
        now = time.time()
        if now - self.last_store < SAMPLE_EVERY:
            return
        self.last_store = now
        try:
            if self.conn is None:
                self.conn = db_connect()
            ts = int(now)
            m = d["mem"]
            m_total = m["total"] or 1
            self.conn.execute(
                "INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ts,
                    d["cpu"]["pct"],
                    m["used"],
                    m["avail"],
                    m_total,
                    m["swap_used"],
                    d["temp"] or 0,
                    d["cpu"]["load"][0],
                    d["net"]["rx_bps"],
                    d["net"]["tx_bps"],
                    d["io"]["read_bps"],
                    d["io"]["write_bps"],
                    d.get("oom", 0),
                ),
            )
            for disk in d["disks"]:
                self.conn.execute(
                    "INSERT OR REPLACE INTO disk_samples VALUES (?,?,?,?,?)",
                    (ts, disk["mount"], disk["size"], disk["used"], disk["avail"]),
                )
            self.conn.commit()
            if now - self.last_prune > 3600:
                cutoff = ts - RETENTION_DAYS * 86400
                self.conn.execute("DELETE FROM samples WHERE ts < ?", (cutoff,))
                self.conn.execute("DELETE FROM disk_samples WHERE ts < ?", (cutoff,))
                self.conn.commit()
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self.last_prune = now
        except sqlite3.Error as exc:
            print(f"[db] {exc}", file=sys.stderr)
            try:
                if self.conn:
                    self.conn.close()
            except sqlite3.Error:
                pass
            self.conn = None


SAMPLER = Sampler()


# ---------------------------------------------------------------------------
# Collector: one persistent SSH stream, auto-reconnect
# ---------------------------------------------------------------------------
def askpass_script():
    path = os.path.join(DATA_DIR, "askpass.sh")
    if not os.path.exists(path):
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(path, "w", newline="\n") as fh:
            fh.write('#!/bin/sh\nprintf "%s\\n" "$RASPI_ASKPASS"\n')
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


class Collector(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="collector")
        self.proc = None
        self.stop_event = threading.Event()

    def build_cmd(self):
        return [
            SSH_BIN,
            "-i", KEY_PATH,
            "-o", "IdentitiesOnly=yes",
            "-o", "PreferredAuthentications=publickey,password,keyboard-interactive",
            "-o", "NumberOfPasswordPrompts=1",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "LogLevel=ERROR",
            "-o", "ConnectTimeout=30",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            HOST,
            "python3", "-u", "-",
        ]

    def run(self):
        with open(COLLECTOR, "r", encoding="utf-8") as fh:
            script = fh.read()
        env = os.environ.copy()
        env.update({
            "RASPI_ASKPASS": PASSWORD,
            "SSH_ASKPASS": askpass_script(),
            "SSH_ASKPASS_REQUIRE": "force",
            "DISPLAY": ":0",
        })
        backoff = 1
        while not self.stop_event.is_set():
            err_tail = deque(maxlen=30)
            proc = None
            try:
                proc = subprocess.Popen(
                    self.build_cmd(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                )
                self.proc = proc
                proc.stdin.write(script)
                proc.stdin.close()

                def drain(pipe):
                    try:
                        for line in pipe:
                            line = line.rstrip()
                            if line:
                                err_tail.append(line)
                    except Exception:
                        pass

                threading.Thread(target=drain, args=(proc.stderr,), daemon=True).start()
                got_data = False
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    got_data = True
                    backoff = 1
                    HUB.publish(data)
                    SAMPLER.store(data)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                if got_data:
                    HUB.set_status("reconnecting", "Koneksi SSH terputus, menyambung ulang...")
                else:
                    detail = " | ".join(list(err_tail)[-2:]) or f"ssh exit {proc.returncode}"
                    HUB.set_status("offline", detail)
            except FileNotFoundError:
                HUB.set_status("offline", "Binary ssh tidak ditemukan")
                return
            except Exception as exc:  # noqa: BLE001
                try:
                    if proc is not None:
                        proc.wait(timeout=2)
                except Exception:  # noqa: BLE001
                    pass
                tail = " | ".join(list(err_tail)[-2:])
                detail = f"{type(exc).__name__}: {exc}"
                if tail:
                    detail = f"{detail} | {tail}"
                HUB.set_status("offline", detail[:400])
            finally:
                self.proc = None
                if proc is not None:
                    try:
                        if proc.poll() is None:
                            proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                    for stream in (proc.stdin, proc.stdout, proc.stderr):
                        try:
                            if stream:
                                stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                    try:
                        proc.wait(timeout=5)
                    except Exception:  # noqa: BLE001
                        pass
            if not HUB.latest:
                HUB.set_status("reconnecting", "Menunggu koneksi ke Raspberry Pi...")
            self.stop_event.wait(backoff)
            backoff = min(backoff * 2, 8)

    def stop(self):
        self.stop_event.set()
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass


class GpioAgent(threading.Thread):
    """Persistent SSH channel running gpio_agent.py for hardware tests."""

    def __init__(self):
        super().__init__(daemon=True, name="gpio-agent")
        self.stop_event = threading.Event()
        self.proc = None
        self.lock = threading.RLock()
        self.write_lock = threading.Lock()
        self.pending = {}
        self.next_id = 1
        self.ready = threading.Event()
        self.online = False
        self.error = DEVICES_ERROR
        self.last_seen = 0.0

    def ssh_base(self):
        return [
            SSH_BIN,
            "-i", KEY_PATH,
            "-o", "IdentitiesOnly=yes",
            "-o", "PreferredAuthentications=publickey,password,keyboard-interactive",
            "-o", "NumberOfPasswordPrompts=1",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "LogLevel=ERROR",
            "-o", "ConnectTimeout=30",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            HOST,
        ]

    def ssh_env(self):
        env = os.environ.copy()
        env.update({
            "RASPI_ASKPASS": PASSWORD,
            "SSH_ASKPASS": askpass_script(),
            "SSH_ASKPASS_REQUIRE": "force",
            "DISPLAY": ":0",
        })
        return env

    def render_script(self):
        if DEVICES_ERROR:
            raise RuntimeError(DEVICES_ERROR)
        with open(GPIO_AGENT_PATH, "r", encoding="utf-8") as fh:
            script = fh.read()
        script = script.replace("__DEVICES_JSON__", json.dumps(json.dumps(DEVICES)))
        script = script.replace("__RELAY_ACTIVE_LOW__", "True" if RELAY_ACTIVE_LOW else "False")
        return script

    def upload_script(self, script, env):
        result = subprocess.run(
            self.ssh_base() + [f"cat > {GPIO_AGENT_REMOTE}"],
            input=script,
            capture_output=True,
            text=True,
            timeout=45,
            env=env,
        )
        if result.returncode != 0:
            detail = (result.stderr or "").strip().splitlines()
            raise RuntimeError(detail[-1] if detail else f"upload gagal (ssh {result.returncode})")

    def run(self):
        if DEVICES_ERROR:
            self.error = DEVICES_ERROR
            return
        self.error = ""
        backoff = 2
        while not self.stop_event.is_set():
            env = self.ssh_env()
            proc = None
            err_tail = deque(maxlen=10)
            try:
                script = self.render_script()
                self.upload_script(script, env)
                proc = subprocess.Popen(
                    self.ssh_base() + [f"{GPIO_PYTHON} -u {GPIO_AGENT_REMOTE}"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                )
                self.proc = proc

                def drain(pipe):
                    try:
                        for line in pipe:
                            line = line.strip()
                            if line:
                                err_tail.append(line)
                                self.error = line[:300]
                    except Exception:
                        pass

                threading.Thread(target=drain, args=(proc.stderr,), daemon=True).start()
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("event") == "ready":
                        was_online = self.online
                        with self.lock:
                            self.online = True
                            self.error = ""
                            self.last_seen = time.time()
                        self.ready.set()
                        if not was_online:
                            log_event("info", "connection", "Agent GPIO terhubung")
                        backoff = 2
                        continue
                    if msg.get("event") == "fatal":
                        self.error = msg.get("error") or "Agent GPIO gagal mulai"
                        continue
                    rid = msg.get("id")
                    with self.lock:
                        waiter = self.pending.pop(rid, None)
                    if waiter is not None:
                        try:
                            waiter.put_nowait(msg)
                        except queue.Full:
                            pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            except Exception as exc:  # noqa: BLE001
                tail = " | ".join(list(err_tail)[-2:])
                detail = f"{type(exc).__name__}: {exc}"
                if tail:
                    detail = f"{detail} | {tail}"
                self.error = detail[:300]
            finally:
                was_online = self.online
                self.online = False
                self.ready.clear()
                if was_online and not self.stop_event.is_set():
                    log_event("warn", "connection", "Agent GPIO terputus",
                              {"error": (self.error or "")[:300]})
                with self.lock:
                    waiters = list(self.pending.values())
                    self.pending.clear()
                for waiter in waiters:
                    try:
                        waiter.put_nowait({"ok": False, "error": self.error or "Agent GPIO terputus"})
                    except queue.Full:
                        pass
                self.proc = None
                if proc is not None:
                    try:
                        if proc.poll() is None:
                            proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                    for stream in (proc.stdin, proc.stdout, proc.stderr):
                        try:
                            if stream:
                                stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                    try:
                        proc.wait(timeout=5)
                    except Exception:  # noqa: BLE001
                        pass
            if not self.stop_event.wait(backoff):
                backoff = min(backoff * 2, 8)

    def call(self, payload, timeout=5):
        if not self.ready.wait(timeout=5):
            raise RuntimeError(self.error or "Agent GPIO belum siap")
        with self.lock:
            req_id = self.next_id
            self.next_id += 1
            waiter = queue.Queue(maxsize=1)
            self.pending[req_id] = waiter
            proc = self.proc
        try:
            with self.write_lock:
                if proc is None or proc.poll() is not None:
                    raise RuntimeError("Agent GPIO tidak berjalan")
                proc.stdin.write(json.dumps(dict(payload, id=req_id), separators=(",", ":")) + "\n")
                proc.stdin.flush()
            try:
                msg = waiter.get(timeout=timeout)
            except queue.Empty:
                raise RuntimeError("Timeout menunggu agent GPIO")
        finally:
            with self.lock:
                self.pending.pop(req_id, None)
        self.last_seen = time.time()
        if not msg.get("ok"):
            raise RuntimeError(msg.get("error") or "Perintah GPIO gagal")
        return msg

    def status_dict(self):
        return {
            "online": self.online,
            "error": self.error,
            "last_seen": self.last_seen,
            "pid": self.proc.pid if self.proc else None,
        }

    def stop(self):
        self.stop_event.set()
        proc = self.proc
        if proc is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


GPIO_AGENT = GpioAgent()


# ---------------------------------------------------------------------------
# Analytics (history + capacity forecast)
# ---------------------------------------------------------------------------
SUMMARY_CACHE = {"ts": 0.0, "data": None}
SUMMARY_LOCK = threading.Lock()


def percentile_query(conn, lo, hi, frac, column):
    n = conn.execute(
        f"SELECT COUNT(*) FROM samples WHERE ts>=? AND ts<?", (lo, hi)
    ).fetchone()[0]
    if not n:
        return None
    offset = max(0, int(n * frac) - 1)
    row = conn.execute(
        f"SELECT {column} FROM samples WHERE ts>=? AND ts<? ORDER BY {column} ASC LIMIT 1 OFFSET ?",
        (lo, hi, offset),
    ).fetchone()
    return row[0] if row else None


def slope_per_second(points):
    n = len(points)
    if n < 3:
        return 0.0, 0.0
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0, 0.0
    sl = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    span = xs[-1] - xs[0]
    return sl, span


def build_summary():
    conn = db_connect(readonly=True)
    now = time.time()
    out = {"generated": now, "disks": [], "sample_span_h": 0, "samples": 0}
    if conn is None:
        return out
    try:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(MIN(ts),0), COALESCE(MAX(ts),0) FROM samples"
        ).fetchone()
        out["samples"] = row[0]
        out["sample_span_h"] = round((row[2] - row[1]) / 3600.0, 2) if row[0] else 0
        out["oldest_ts"] = row[1]
        out["db_bytes"] = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0

        latest = HUB.latest or {}
        mounts = [d["mount"] for d in latest.get("disks", [])]
        lookback = now - 14 * 86400
        for mount in mounts:
            rows = conn.execute(
                "SELECT (ts/300)*300 AS b, AVG(used) FROM disk_samples "
                "WHERE mount=? AND ts>=? GROUP BY b ORDER BY b",
                (mount, lookback),
            ).fetchall()
            points = [(r[0], r[1]) for r in rows]
            sl, span = slope_per_second(points)
            disk_now = next(
                (d for d in latest.get("disks", []) if d["mount"] == mount), None
            )
            if not disk_now:
                continue
            per_day = sl * 86400
            days_left = None
            reliable = span >= 2 * 3600
            if per_day > 1024 * 1024 and disk_now["avail"] > 0:
                days_left = disk_now["avail"] / per_day
            elif per_day <= 0:
                days_left = None
            out["disks"].append({
                "mount": mount,
                "fs": disk_now["fs"],
                "size": disk_now["size"],
                "used": disk_now["used"],
                "avail": disk_now["avail"],
                "pct": disk_now["pct"],
                "growth_day": round(per_day),
                "days_left": round(days_left, 1) if days_left is not None else None,
                "span_h": round(span / 3600.0, 2),
                "reliable": reliable,
            })

        mem_total = (latest.get("mem") or {}).get("total")
        if not mem_total:
            r = conn.execute(
                "SELECT mem_total FROM samples ORDER BY ts DESC LIMIT 1"
            ).fetchone()
            mem_total = r[0] if r else 0
        peak24 = conn.execute(
            "SELECT MAX(mem_used) FROM samples WHERE ts>=?", (now - 86400,)
        ).fetchone()[0]
        peak7 = conn.execute(
            "SELECT MAX(mem_used) FROM samples WHERE ts>=?", (now - 7 * 86400,)
        ).fetchone()[0]
        mem_now = (latest.get("mem") or {}).get("used")
        out["mem"] = {
            "total": mem_total,
            "used": mem_now,
            "pct": round(100.0 * mem_now / mem_total, 1) if mem_now and mem_total else None,
            "peak_24h": peak24,
            "peak_7d": peak7,
            "swap_total": (latest.get("mem") or {}).get("swap_total"),
            "swap_used": (latest.get("mem") or {}).get("swap_used"),
        }
        out["cpu"] = {
            "p95_24h": percentile_query(conn, now - 86400, now, 0.95, "cpu"),
            "p95_7d": percentile_query(conn, now - 7 * 86400, now, 0.95, "cpu"),
        }
        out["temp"] = {
            "max_24h": conn.execute(
                "SELECT MAX(temp) FROM samples WHERE ts>=?", (now - 86400,)
            ).fetchone()[0],
            "max_7d": conn.execute(
                "SELECT MAX(temp) FROM samples WHERE ts>=?", (now - 7 * 86400,)
            ).fetchone()[0],
        }
        r = conn.execute(
            "SELECT oom FROM samples ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        out["oom"] = r[0] if r else 0
        if latest.get("uptime") is not None:
            out["uptime"] = latest["uptime"]
            out["host"] = latest.get("host")
            out["model"] = latest.get("model")
            out["kernel"] = latest.get("kernel")
            out["throttle"] = latest.get("throttle")
    finally:
        conn.close()
    return out


def get_summary():
    with SUMMARY_LOCK:
        if SUMMARY_CACHE["data"] and time.time() - SUMMARY_CACHE["ts"] < 20:
            return SUMMARY_CACHE["data"]
    data = build_summary()
    with SUMMARY_LOCK:
        SUMMARY_CACHE["ts"] = time.time()
        SUMMARY_CACHE["data"] = data
    return data


def build_history(hours):
    conn = db_connect(readonly=True)
    now = time.time()
    since = int(now - hours * 3600)
    out = {"hours": hours, "now": now, "bucket_s": 15, "samples": [], "disks": [], "mem_total": 0}
    if conn is None:
        return out
    try:
        bucket = max(15, int((hours * 3600) / 700 / 15) * 15)
        out["bucket_s"] = bucket
        rows = conn.execute(
            "SELECT (ts/?)*? AS b, AVG(cpu), AVG(mem_used), AVG(mem_total), "
            "AVG(temp), MAX(temp), AVG(load1), AVG(rx_bps), AVG(tx_bps), "
            "AVG(rd_bps), AVG(wr_bps) FROM samples WHERE ts>=? "
            "GROUP BY b ORDER BY b",
            (bucket, bucket, since),
        ).fetchall()
        mem_total = 0
        for r in rows:
            total = r[3] or 1
            mem_total = max(mem_total, total)
            out["samples"].append([
                int(r[0]),
                round(r[1] or 0, 2),
                round(100.0 * (r[2] or 0) / total, 2),
                round(r[4] or 0, 2),
                round(r[5] or 0, 2),
                round(r[6] or 0, 3),
                round(r[7] or 0),
                round(r[8] or 0),
                round(r[9] or 0),
                round(r[10] or 0),
            ])
        out["mem_total"] = mem_total
        mounts = conn.execute(
            "SELECT DISTINCT mount FROM disk_samples WHERE ts>=?", (since,)
        ).fetchall()
        for (mount,) in mounts:
            drows = conn.execute(
                "SELECT (ts/?)*? AS b, AVG(used), AVG(size) FROM disk_samples "
                "WHERE mount=? AND ts>=? GROUP BY b ORDER BY b",
                (bucket, bucket, mount, since),
            ).fetchall()
            if drows:
                out["disks"].append({
                    "mount": mount,
                    "size": drows[-1][2],
                    "points": [[int(a), int(b)] for a, b, _ in drows],
                })
    finally:
        conn.close()
    return out


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------
def _names(group):
    return {item.get("name") for item in DEVICES.get(group, [])}


def perform_test_action(data):
    action = (data.get("action") or "").strip()
    if action == "all_off":
        return GPIO_AGENT.call({"cmd": "all_off"}, timeout=5)
    if action == "led":
        name = data.get("name")
        if name not in _names("leds"):
            raise ValueError(f"LED tidak dikenal: {name!r}")
        return GPIO_AGENT.call({"cmd": "led", "name": name, "on": bool(data.get("on"))}, timeout=5)
    if action == "buzzer":
        on = bool(data.get("on"))
        duration = int(data.get("duration_ms") or (500 if on else 0))
        if duration < 0 or duration > 5000:
            raise ValueError("Durasi buzzer harus 0-5000 ms")
        if on and duration == 0:
            duration = 500
        return GPIO_AGENT.call({"cmd": "buzzer", "on": on, "duration_ms": duration}, timeout=5)
    if action == "relay":
        name = data.get("name")
        if name not in _names("relays"):
            raise ValueError(f"Relay tidak dikenal: {name!r}")
        on = bool(data.get("on"))
        if on and not data.get("confirm"):
            raise ValueError("Konfirmasi relay diperlukan untuk mengaktifkan relay")
        duration = int(data.get("duration_ms") or 1000)
        duration = max(50, min(20000, duration))
        return GPIO_AGENT.call({
            "cmd": "relay", "name": name, "on": on,
            "duration_ms": duration if on else 0,
        }, timeout=6)
    if action == "relay_mode":
        active_low = data.get("active_low")
        if not isinstance(active_low, bool):
            raise ValueError("active_low harus boolean")
        return GPIO_AGENT.call({"cmd": "relay_mode", "active_low": active_low}, timeout=5)
    if action == "reset_buttons":
        return GPIO_AGENT.call({"cmd": "reset_buttons"}, timeout=5)
    raise ValueError(f"Aksi tidak dikenal: {action!r}")


def perform_test_read(data):
    sensor = data.get("sensor")
    mapping = {
        "thermometer": ("read_thermometer", 5),
        "loadcell": ("read_loadcell", 10),
        "rfid": ("read_rfid", 12),
    }
    if sensor not in mapping:
        raise ValueError(f"Sensor tidak dikenal: {sensor!r}")
    command, timeout = mapping[sensor]
    return GPIO_AGENT.call({"cmd": command}, timeout=timeout)


MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PiCapacity/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, code=200, extra_headers=None):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def cookie_value(self, name):
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            if "=" not in part:
                continue
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def is_authenticated(self):
        if not AUTH["enabled"]:
            return True
        return session_expiry(self.cookie_value(COOKIE_NAME)) > 0

    def current_user(self):
        if not AUTH["enabled"]:
            return {"id": 0, "name": "Open", "email": "", "role": "admin",
                    "uid": "", "active": True, "last_login": 0, "expires": 0}
        return session_info(self.cookie_value(COOKIE_NAME))

    def has_permission(self, perm):
        if not AUTH["enabled"]:
            return perm != "users"
        user = session_info(self.cookie_value(COOKIE_NAME))
        if not user:
            return False
        return bool(userstore.ROLE_PERMS.get(user["role"], {}).get(perm))

    def required_permission(self, path):
        if path.startswith("/api/test/"):
            return "testing"
        if path.startswith("/api/logs"):
            return "logs"
        if path.startswith("/api/users"):
            return "users"
        return ""

    def session_cookie(self, token, max_age):
        return f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"

    def origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = urlparse(origin).hostname
        if not host:
            return False
        if host in ("127.0.0.1", "localhost", "::1"):
            return True
        request_host = (self.headers.get("Host") or "").split(":")[0]
        return bool(request_host) and host == request_host

    def read_body(self, limit=65536):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > limit:
            return None
        return self.rfile.read(length)

    def param(self, parsed, name, default=""):
        return (parse_qs(parsed.query).get(name) or [default])[0]

    def read_json(self):
        ctype = self.headers.get("Content-Type", "")
        if "application/json" not in ctype.lower():
            self.send_json({"ok": False, "error": "Content-Type harus application/json"}, 415)
            return None
        raw = self.read_body()
        if raw is None:
            self.send_json({"ok": False, "error": "Body tidak valid"}, 400)
            return None
        try:
            return json.loads(raw)
        except (ValueError, json.JSONDecodeError):
            self.send_json({"ok": False, "error": "JSON tidak valid"}, 400)
            return None

    def send_file(self, path):
        try:
            with open(path, "rb") as fh:
                body = fh.read()
        except OSError:
            self.send_json({"error": "not found"}, 404)
            return
        ext = os.path.splitext(path)[1].lower()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def send_download(self, body, content_type, filename):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/") and path != "/api/auth/status" and not self.is_authenticated():
            self.send_json({"ok": False, "error": "login_required"}, 401)
            return
        required = self.required_permission(path)
        if required and not self.has_permission(required):
            self.send_json({"ok": False, "error": "akses_ditolak", "permission": required}, 403)
            return
        if path == "/":
            self.send_file(os.path.join(STATIC_DIR, "index.html"))
        elif path == "/api/auth/status":
            user = self.current_user() if AUTH["enabled"] else None
            self.send_json({
                "ok": True,
                "enabled": AUTH["enabled"],
                "authenticated": (not AUTH["enabled"]) or bool(user),
                "user": public_user(user) if user else None,
                "permissions": (
                    role_permissions(user["role"]) if user
                    else (open_permissions() if not AUTH["enabled"] else {})
                ),
                "expires_in": int(max(0, user["expires"] - time.time())) if user else 0,
                "error": AUTH["error"],
                "reader_online": bool(GPIO_AGENT.status_dict().get("online")),
            })
        elif path == "/api/stream":
            self.stream()
        elif path == "/api/status":
            self.send_json({
                "status": HUB.status,
                "error": HUB.error,
                "last_tick": HUB.last_tick,
                "ticks": HUB.ticks,
                "host": HOST,
                "collector_alive": bool(HUB.latest and time.time() - HUB.last_tick < 6),
                "test_agent": GPIO_AGENT.status_dict(),
            })
        elif path == "/api/summary":
            self.send_json(get_summary())
        elif path == "/api/gpio":
            with HUB.lock:
                gpio = HUB.gpio
                gpio_at = HUB.gpio_at
                status = HUB.status
                error = HUB.error
                host = (HUB.latest or {}).get("host")
            if not gpio:
                self.send_json({
                    "available": False,
                    "status": status,
                    "error": error or "Menunggu data GPIO dari Raspberry Pi…",
                    "age_s": None,
                    "host": host,
                    "assignments": ASSIGNMENTS,
                })
            else:
                out = dict(gpio)
                out["status"] = status
                out["error"] = error
                out["host"] = host
                out["age_s"] = round(time.time() - gpio_at, 1) if gpio_at else None
                out["assignments"] = ASSIGNMENTS
                self.send_json(out)
        elif path == "/api/test/config":
            self.send_json({
                "ok": True,
                "devices": DEVICES,
                "relay_active_low": RELAY_ACTIVE_LOW,
                "assignments": ASSIGNMENTS,
                "error": DEVICES_ERROR,
                "agent": GPIO_AGENT.status_dict(),
            })
        elif path == "/api/test/status":
            agent_state = GPIO_AGENT.status_dict()
            if not agent_state["online"]:
                self.send_json({
                    "ok": False,
                    "error": agent_state["error"] or "Agent GPIO belum siap",
                    "agent": agent_state,
                    "relay_active_low": RELAY_ACTIVE_LOW,
                })
            else:
                try:
                    status = GPIO_AGENT.call({"cmd": "status"}, timeout=3)
                    self.send_json({
                        "ok": True,
                        "agent": status,
                        "relay_active_low": status.get("relay_active_low", RELAY_ACTIVE_LOW),
                        "server_relay_active_low": RELAY_ACTIVE_LOW,
                    })
                except Exception as exc:  # noqa: BLE001
                    self.send_json({"ok": False, "error": str(exc), "agent": GPIO_AGENT.status_dict()})
        elif path == "/api/users":
            self.send_json({
                "ok": True,
                "items": [public_user(u) for u in USERS.list()],
                "roles": [{"value": r, "label": userstore.ROLE_LABELS[r]} for r in userstore.ROLES],
                "auth_enabled": AUTH["enabled"],
            })
        elif path == "/api/logs":
            try:
                limit = int(self.param(parsed, "limit", "100") or 100)
                offset = int(self.param(parsed, "offset", "0") or 0)
                hours = float(self.param(parsed, "hours", "0") or 0)
            except ValueError:
                limit, offset, hours = 100, 0, 0.0
            result = LOG.query(
                limit=limit,
                offset=offset,
                category=self.param(parsed, "category"),
                level=self.param(parsed, "level"),
                query=self.param(parsed, "q"),
                hours=hours,
            )
            self.send_json({"ok": True, **result})
        elif path == "/api/logs/export.csv":
            try:
                hours = float(self.param(parsed, "hours", "0") or 0)
            except ValueError:
                hours = 0.0
            csv_text, count = LOG.export_csv(
                category=self.param(parsed, "category"),
                level=self.param(parsed, "level"),
                query=self.param(parsed, "q"),
                hours=hours,
            )
            name = time.strftime("logs-%Y%m%d-%H%M.csv")
            log_event("info", "server", "Log diekspor", {"count": count},
                      ip=self.client_address[0])
            self.send_download(csv_text.encode("utf-8-sig"), "text/csv; charset=utf-8", name)
        elif path == "/api/history":
            try:
                hours = float(parse_qs(parsed.query).get("hours", ["6"])[0])
            except ValueError:
                hours = 6
            hours = max(0.05, min(hours, 24 * 90))
            self.send_json(build_history(hours))
        elif path == "/favicon.ico":
            self.send_file(os.path.join(STATIC_DIR, "favicon.svg"))
        else:
            safe = os.path.normpath(path.lstrip("/")).replace("\\", "/")
            if safe.startswith(".."):
                self.send_json({"error": "not found"}, 404)
                return
            full = os.path.join(STATIC_DIR, safe)
            if os.path.isfile(full):
                self.send_file(full)
            else:
                self.send_json({"error": "not found"}, 404)

    def handle_auth_rfid(self):
        if not AUTH["enabled"]:
            self.send_json({"ok": True, "enabled": False, "authenticated": True})
            return
        self.read_body(4096)
        if not AUTH_READ_LOCK.acquire(blocking=False):
            self.send_json({"ok": False, "authenticated": False, "error": "Reader sedang membaca kartu, coba lagi"}, 429)
            return
        try:
            try:
                result = GPIO_AGENT.call({"cmd": "read_rfid"}, timeout=8)
            except Exception as exc:  # noqa: BLE001
                self.send_json({
                    "ok": False, "authenticated": False,
                    "error": f"Reader RFID tidak siap: {exc}",
                }, 503)
                return
        finally:
            AUTH_READ_LOCK.release()
        uid = result.get("uid") if isinstance(result, dict) else None
        normalized = normalize_uid(uid)
        user = USERS.get_by_uid(normalized) if normalized else None
        if not user:
            if normalized:
                log_event("warn", "auth", "Login RFID ditolak",
                          {"uid": normalized, "reason": "Kartu belum terdaftar"},
                          actor=normalized, ip=self.client_address[0])
            self.send_json({
                "ok": True, "enabled": True, "authenticated": False,
                "detected": bool(normalized), "uid": normalized or None,
                "reason": "unregistered" if normalized else "no_card",
            })
            return
        if not user["active"]:
            log_event("warn", "auth", "Login RFID ditolak",
                      {"uid": normalized, "reason": "Akun nonaktif"},
                      actor=user["name"], ip=self.client_address[0])
            self.send_json({
                "ok": True, "enabled": True, "authenticated": False,
                "detected": True, "uid": normalized, "reason": "inactive",
            })
            return
        USERS.touch_login(user["id"])
        user = USERS.get(user["id"])
        token = create_session(user)
        max_age = int(AUTH["hours"] * 3600)
        log_event("info", "auth", "Login RFID berhasil",
                  {"uid": normalized, "role": user["role"]},
                  actor=user["name"], ip=self.client_address[0])
        self.send_json(
            {
                "ok": True, "enabled": True, "authenticated": True,
                "user": public_user(user),
                "permissions": role_permissions(user["role"]),
                "expires_in": max_age,
            },
            extra_headers=[("Set-Cookie", self.session_cookie(token, max_age))],
        )

    def handle_logout(self):
        self.read_body(4096)
        token = self.cookie_value(COOKIE_NAME)
        info = session_info(token)
        destroy_session(token)
        if info:
            log_event("info", "auth", "Logout RFID", actor=info.get("name") or None,
                      ip=self.client_address[0])
        self.send_json(
            {"ok": True, "authenticated": not AUTH["enabled"]},
            extra_headers=[("Set-Cookie", self.session_cookie("", 0))],
        )

    def handle_user_scan(self):
        self.read_body(4096)
        admin = self.current_user()
        if not AUTH_READ_LOCK.acquire(blocking=False):
            self.send_json({"ok": False, "error": "Reader sedang membaca kartu, coba lagi"}, 429)
            return
        try:
            try:
                result = GPIO_AGENT.call({"cmd": "read_rfid"}, timeout=8)
            except Exception as exc:  # noqa: BLE001
                self.send_json({"ok": False, "error": f"Reader RFID tidak siap: {exc}"}, 503)
                return
        finally:
            AUTH_READ_LOCK.release()
        uid = normalize_uid(result.get("uid") if isinstance(result, dict) else "")
        if not uid:
            self.send_json({"ok": False, "detected": False, "error": "Tidak ada kartu terdeteksi"})
            return
        existing = USERS.get_by_uid(uid)
        if existing:
            self.send_json({
                "ok": False, "uid": uid, "registered": True,
                "error": f"UID sudah terdaftar untuk {existing['name']}",
            })
            return
        token = secrets.token_urlsafe(24)
        now = time.time()
        with SCAN_LOCK:
            for key, value in list(SCAN_TOKENS.items()):
                if value["expires"] <= now:
                    SCAN_TOKENS.pop(key, None)
            SCAN_TOKENS[token] = {
                "uid": uid, "expires": now + 300,
                "admin_id": admin["id"] if admin else 0,
            }
        self.send_json({"ok": True, "uid": uid, "scan_token": token, "expires_in": 300})

    def handle_user_create(self):
        data = self.read_json()
        if data is None:
            return
        token = str(data.get("scan_token") or "")
        now = time.time()
        with SCAN_LOCK:
            entry = SCAN_TOKENS.pop(token, None)
            if entry and entry["expires"] <= now:
                entry = None
        if not entry:
            self.send_json({"ok": False, "error": "Scan kartu kedaluwarsa, scan ulang"}, 400)
            return
        admin = self.current_user()
        if not admin or entry["admin_id"] != admin["id"]:
            self.send_json({"ok": False, "error": "Token scan bukan milik sesi ini"}, 403)
            return
        try:
            name, email, role = validate_user_fields(data)
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, 400)
            return
        uid = entry["uid"]
        if USERS.get_by_uid(uid):
            self.send_json({"ok": False, "error": "UID sudah terdaftar"}, 409)
            return
        try:
            user = USERS.create(uid, name, email, role, True)
        except sqlite3.IntegrityError:
            self.send_json({"ok": False, "error": "UID sudah terdaftar"}, 409)
            return
        log_event("info", "user", f"Akun baru: {name}",
                  {"uid": uid, "role": role}, actor=admin["name"],
                  ip=self.client_address[0])
        self.send_json({"ok": True, "user": public_user(user)})

    def handle_user_update(self):
        data = self.read_json()
        if data is None:
            return
        try:
            user_id = int(data.get("id"))
        except (TypeError, ValueError):
            self.send_json({"ok": False, "error": "ID user tidak valid"}, 400)
            return
        existing = USERS.get(user_id)
        if not existing:
            self.send_json({"ok": False, "error": "User tidak ditemukan"}, 404)
            return
        try:
            name, email, role = validate_user_fields(data)
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, 400)
            return
        active = bool(data.get("active"))
        if existing["role"] == "admin" and existing["active"] and (role != "admin" or not active):
            if USERS.count_admins(active_only=True) <= 1:
                self.send_json({"ok": False, "error": "Minimal satu admin aktif harus tersisa"}, 400)
                return
        user = USERS.update(user_id, name, email, role, active)
        admin = self.current_user()
        log_event("info", "user", f"Akun diubah: {name}",
                  {"role_from": existing["role"], "role_to": role,
                   "active_from": existing["active"], "active_to": active},
                  actor=admin["name"] if admin else None, ip=self.client_address[0])
        self.send_json({"ok": True, "user": public_user(user)})

    def do_POST(self):
        t_recv = time.monotonic()
        parsed = urlparse(self.path)
        if not self.origin_ok():
            self.send_json({"ok": False, "error": "Origin ditolak"}, 403)
            return
        if parsed.path == "/api/auth/rfid":
            self.handle_auth_rfid()
            return
        if parsed.path == "/api/auth/logout":
            self.handle_logout()
            return
        if parsed.path not in (
            "/api/test/action", "/api/test/read",
            "/api/users/scan", "/api/users", "/api/users/update",
        ):
            self.send_json({"ok": False, "error": "not found"}, 404)
            return
        if not self.is_authenticated():
            self.send_json({"ok": False, "error": "login_required"}, 401)
            return
        required = self.required_permission(parsed.path)
        if required and not self.has_permission(required):
            self.send_json({"ok": False, "error": "akses_ditolak", "permission": required}, 403)
            return
        if parsed.path == "/api/users/scan":
            self.handle_user_scan()
            return
        if parsed.path == "/api/users":
            self.handle_user_create()
            return
        if parsed.path == "/api/users/update":
            self.handle_user_update()
            return
        ctype = self.headers.get("Content-Type", "")
        if "application/json" not in ctype.lower():
            self.send_json({"ok": False, "error": "Content-Type harus application/json"}, 415)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            self.send_json({"ok": False, "error": "Body tidak valid"}, 400)
            return
        try:
            data = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError):
            self.send_json({"ok": False, "error": "JSON tidak valid"}, 400)
            return
        try:
            user = self.current_user()
            if parsed.path == "/api/test/action":
                t_agent = time.monotonic()
                result = perform_test_action(data)
                t_done = time.monotonic()
                log_event("info", "hardware", f"Aksi testing: {data.get('action')}",
                          {"payload": data,
                           "agent_ms": round((t_done - t_agent) * 1000, 1),
                           "total_ms": round((t_done - t_recv) * 1000, 1)},
                          actor=user["name"] if user else None,
                          ip=self.client_address[0])
                self.send_json({"ok": True, "result": result.get("result", result),
                                "agent_ms": round((t_done - t_agent) * 1000, 1)})
            else:
                result = perform_test_read(data)
                if data.get("sensor") == "rfid":
                    log_event("info", "hardware", "Baca kartu RFID (testing)",
                              {"uid": result.get("uid")}, actor=user["name"] if user else None,
                              ip=self.client_address[0])
                self.send_json({"ok": True, **result})
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, 400)
        except RuntimeError as exc:
            self.send_json({"ok": False, "error": str(exc)}, 503)
        except Exception as exc:  # noqa: BLE001
            self.send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)

    def stream(self):
        self.protocol_version = "HTTP/1.0"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        q, latest, status, error = HUB.add_sub()
        try:
            hello = {"type": "hello", "status": status, "error": error, "latest": latest}
            self.wfile.write(f"data: {json.dumps(hello)}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(f"data: {json.dumps(msg)}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            HUB.remove_sub(q)


class SafeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def main():
    if not HOST:
        print("ERROR: host Raspberry Pi tidak ditemukan di ssh/.env", file=sys.stderr)
        return 1
    if not SSH_BIN:
        print("ERROR: binary ssh tidak ditemukan (set SSH_BIN)", file=sys.stderr)
        return 1
    if not os.path.exists(KEY_PATH):
        print(f"ERROR: SSH key tidak ada: {KEY_PATH}", file=sys.stderr)
        return 1
    init_db()
    try:
        server = SafeHTTPServer((BIND, PORT), Handler)
    except OSError as exc:
        print(f"ERROR: port {PORT} sudah dipakai instance lain ({exc}).", file=sys.stderr)
        log_event("warn", "server", "Server gagal start: port dipakai", {"port": PORT})
        return 1
    collector = Collector()
    collector.start()
    GPIO_AGENT.start()
    print(f"Dashboard: http://{BIND}:{PORT}  ->  {HOST}")
    print(f"SSH: {SSH_BIN}")
    print(f"Login RFID: {'aktif' if AUTH['enabled'] else 'nonaktif'} ({USERS.count()} akun)")
    if AUTH["error"]:
        print(f"PERINGATAN: {AUTH['error']}")
        log_event("warn", "server", "Konfigurasi login RFID", {"error": AUTH["error"]})
    print("Ctrl+C untuk berhenti.")
    log_event("info", "server", "Server dashboard dimulai",
              {"host": HOST, "bind": BIND, "port": PORT, "login_rfid": AUTH["enabled"]})
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        log_event("info", "server", "Server dashboard berhenti")
        collector.stop()
        GPIO_AGENT.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
