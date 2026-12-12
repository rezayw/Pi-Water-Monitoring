# Arsitektur

Dokumen ini menjelaskan komponen, alur data, protokol, dan keputusan desain.
Untuk kontrak HTTP lihat [API.md](API.md); untuk pin/polaritas lihat
[HARDWARE.md](HARDWARE.md).

## 1. Gambaran besar

```
┌──────────────────────────── Windows host ────────────────────────────┐
│                                                                      │
│  Browser (vanilla JS)                                                │
│    │  GET /, /api/*, EventSource /api/stream                         │
│    ▼                                                                 │
│  server.py  ── ThreadingHTTPServer (127.0.0.1:8787)                  │
│    │  ├─ Hub: snapshot terakhir + subscriber SSE                     │
│    │  ├─ Sampler: SQLite data/monitor.db                             │
│    │  ├─ Collector thread: SSH channel metrik                        │
│    │  └─ GpioAgent thread: SSH channel testing                       │
│    │                                                                 │
│    └── SSH (OpenSSH, key/password via askpass)                       │
│          │                                                           │
└──────────┼───────────────────────────────────────────────────────────┘
           ▼
┌──────────────────────── Raspberry Pi 4 (lab) ────────────────────────┐
│  collector_pi.py  (stdin, stdlib, 1 JSON line/detik)                 │
│    /proc, /sys, vcgencmd, pinctrl, gpioinfo                          │
│                                                                      │
│  gpio_agent.py    (stdin/stdout, JSON line command/response)         │
│    RPi.GPIO, hx711, mfrc522, DS18B20 sysfs                           │
└──────────────────────────────────────────────────────────────────────┘
```

Tidak ada port TCP tambahan untuk agent testing. Agent dijalankan sebagai
proses SSH interaktif; server menulis command JSON ke stdin dan membaca
response JSON dari stdout.

## 2. Komponen

### `server.py`

- Python 3 stdlib, tanpa framework.
- `ThreadingHTTPServer` di `BIND:PORT` (default `127.0.0.1:8787`).
- `Hub` menyimpan snapshot terakhir, status koneksi, dan subscriber SSE.
- `Sampler` menyimpan sampel 15 detik ke SQLite.
- `Collector` adalah thread yang menjaga satu koneksi SSH metrik.
- `GpioAgent` adalah thread yang meng-upload dan menjalankan `gpio_agent.py`.
- `logstore.py` menyimpan log aktivitas ke `data/logs.db` (SQLite WAL, retensi
  180 hari): auth RFID, koneksi, aksi hardware, perubahan akun, dan lifecycle
  server.
- `userstore.py` menyimpan akun di `data/users.db` (UID unik, nama, email,
  role, active, last_login).
- `Handler` melayani static file, SSE, API JSON (termasuk `/api/logs`,
  `/api/users`, dan ekspor CSV).
- Autentikasi RFID: akun dikelola `UserStore`; `auth.json` hanya bootstrap.
  Sesi disimpan di memori (cookie `pi_session`) sebagai `user_id`; setiap
  request memuat ulang user dari DB sehingga perubahan role/nonaktif langsung
  berlaku. `Handler` menolak `/api/*` tanpa sesi dan memeriksa izin per prefix.
- `main()` memvalidasi host, binary SSH, dan file key; lalu memulai collector,
  agent, dan HTTP server. Server memakai `allow_reuse_address = False` supaya
  instance kedua tidak bisa bind port yang sama.

### `collector_pi.py`

- Dikirim ke Pi lewat `ssh host python3 -u -`; script ditulis ke stdin lalu
  stdin ditutup.
- Satu baris JSON per detik, `flush` setiap baris.
- Tidak menulis apa pun ke disk dan tidak memakai sudo.
- GPIO dikumpulkan setiap 5 detik dan disertakan sebagai field `gpio` pada
  payload detik itu; payload tanpa `gpio` memakai cache terakhir di server.

### `gpio_agent.py`

- Script yang dirender server: placeholder `__DEVICES_JSON__` dan
  `__RELAY_ACTIVE_LOW__` diganti dari `devices.json`.
- Di-upload ke `/tmp/otlab_gpio_agent.py` lewat
  `ssh 'cat > /tmp/otlab_gpio_agent.py'`.
- Dijalankan dengan Python venv Pi:
  `/home/lab/ot-lab/.venv/bin/python3 -u /tmp/otlab_gpio_agent.py`
  (bisa dioverride dengan env `GPIO_PYTHON`).
- Saat start: `setup_buttons()`, `setup_leds()` (LED LOW, buzzer OFF sesuai
  polaritas), dan thread `button_monitor()` 20 ms.
- Membaca command JSON per baris; membalas JSON dengan `id` yang sama.
- Saat EOF/exit: `cleanup()` → `all_off()` → `GPIO.cleanup()`.

### `static/`

- `index.html`: topbar, nav, tiga view, semua card, dan overlay login RFID.
- `app.js`: state, SSE, canvas chart, render GPIO, rendering testing, dan
  alur gate RFID (`/api/auth/*`).
- `style.css`: dark theme, layout, responsive.
- Tidak ada CDN, framework, atau build step.

## 3. Alur metrik

1. `Collector` membuka SSH dan mengirim isi `collector_pi.py` ke stdin.
2. Collector Pi mengirim JSON 1 detik.
3. Server `HUB.publish(data)`:
   - update `latest`, `last_tick`, `ticks`;
   - set status `online`;
   - simpan `gpio` + timestamp bila ada;
   - broadcast ke subscriber SSE.
4. `Sampler.store(data)` menyimpan sampel maksimal tiap 15 detik.
5. Browser menerima `tick` lewat SSE, menyimpan history 120 detik di memori,
   dan menggambar chart.

Jika SSH putus:

- Collector menutup proses, status menjadi `reconnecting` (jika sudah pernah
  ada data) atau `offline` (belum pernah), lalu reconnect dengan backoff
  1→8 detik.
- Snapshot terakhir tetap disajikan; GPIO cache tetap disajikan dengan `age_s`.
- Browser menampilkan banner status.

## 4. Protokol agent testing

### 4.1 Upload dan start

1. `GPIOAgent.render_script()` membaca `gpio_agent.py`.
2. `__DEVICES_JSON__` diganti `json.dumps(json.dumps(DEVICES))`.
3. `__RELAY_ACTIVE_LOW__` diganti `True`/`False`.
4. Script di-upload via SSH (`cat > ...`).
5. `subprocess.Popen` menjalankan SSH + Python agent dengan stdin/stdout pipe.
6. Agent mengirim event `{"event":"ready","pins":{...}}`; server set
   `online=True`.
7. Jika proses mati, server menandai offline, membalas pending request dengan
   error, lalu reconnect dengan backoff 2→8 detik.

### 4.2 Bentuk command/response

Command dari server (contoh):

```json
{"id": 42, "cmd": "led", "name": "GREEN", "on": true}
{"id": 43, "cmd": "relay", "name": "IN1", "on": true, "duration_ms": 1000}
{"id": 44, "cmd": "read_loadcell"}
```

Response agent:

```json
{"id": 42, "ok": true, "result": {"name": "GREEN", "on": true, "pin": 12}}
{"id": 44, "ok": true, "raw": 450991.0, "grams": 242.75, "water_ml": 242.7,
 "capacity_ml": 1000.0, "calibrated": true, "pins": {"dt_pin": 5, "sck_pin": 6}}
{"id": 45, "ok": false, "error": "ValueError: ..."}
```

Command yang didukung:

| `cmd` | Field | Efek |
|---|---|---|
| `status` | — | outputs, buttons, relay mode |
| `led` | `name`, `on` | LED ON/OFF |
| `buzzer` | `on`, `duration_ms` | beep; auto-off |
| `relay` | `name`, `on`, `duration_ms` | pulse/off; release pin |
| `all_off` | — | semua output off |
| `relay_mode` | `active_low` | ganti polaritas relay |
| `read_thermometer` | — | DS18B20 |
| `read_loadcell` | — | HX711 |
| `read_rfid` | — | RC522, timeout 5 detik |
| `reset_buttons` | — | reset hitungan event |

### 4.3 Concurrency dan timeout

- `GPIOAgent.call()` memakai `write_lock` agar command tidak saling
  menyisipkan baris JSON.
- Setiap request mendapat `id`; response dicocokkan lewat `pending` queue.
- Agent memakai dua jalur: perintah output (`led`, `buzzer`, `relay`,
  `all_off`, `relay_mode`, `status`, `reset_buttons`) dijalankan di thread
  sendiri sehingga langsung dijawab; perintah sensor (`read_thermometer`,
  `read_loadcell`, `read_rfid`) masuk antrean satu worker serial agar sensor
  tidak diakses bersamaan. Pembaca stdin tidak pernah memblokir, jadi relay
  tidak mengantre di belakang sensor (terukur: HX711 ~450 ms, DS18B20
  ~790 ms, RFID sampai 5 s).
- Respons ditulis ke `STDOUT` yang ditangkap saat start, bukan `sys.stdout`,
  karena `redirect_stdout` bersifat global dan bisa membelokkan respons ke
  stderr saat library sensor mencetak sesuatu.
- Semua tulis ke stdout agent diserialkan (`STDOUT_LOCK`); mutasi output
  memakai `lock` (RLock) yang sama dengan state.
- Timeout command: status 3 s; LED/buzzer/all_off/relay_mode 5 s; relay 6 s;
  thermometer 5 s; loadcell 10 s; RFID 12 s.
- Di UI, aksi manual (relay/LED/buzzer/all-off) memakai `fast: true` sehingga
  tidak menunggu lock sensor sampai 3 detik; hitung mundur relay dimulai
  langsung dari respons POST.
- `GPIO_AGENT.status_dict()` melaporkan `online`, `error`, `last_seen`, `pid`.
- Jika agent belum siap, API mengembalikan 503, bukan menggantung.

## 5. SSE

Endpoint `/api/stream`:

- HTTP/1.0 close-delimited + `Connection: close`.
- Event awal `hello`: `{type, status, error, latest}`.
- Event berikutnya `tick`: `{type, status, data}`.
- Event status: `{type:"status", status, error}`.
- Heartbeat komentar `: ping` setiap 15 detik.
- Queue per subscriber maksimal 8; jika penuh, item terlama dibuang.
- Browser memakai `EventSource`; jika gagal, status reconnecting dan
  EventSource mencoba lagi.

## 6. SQLite

Lokasi: `data/monitor.db`, WAL, `synchronous=NORMAL`.

```sql
CREATE TABLE samples (
  ts INTEGER PRIMARY KEY,
  cpu REAL, mem_used INTEGER, mem_avail INTEGER, mem_total INTEGER,
  swap_used INTEGER, temp REAL, load1 REAL,
  rx_bps REAL, tx_bps REAL, rd_bps REAL, wr_bps REAL, oom INTEGER
);

CREATE TABLE disk_samples (
  ts INTEGER, mount TEXT, size INTEGER, used INTEGER, avail INTEGER,
  PRIMARY KEY (ts, mount)
);

CREATE INDEX idx_disk_mount_ts ON disk_samples(mount, ts);
```

- Sampel ditulis maksimal setiap `SAMPLE_EVERY = 15` detik.
- Retensi `RETENTION_DAYS = 90`; prune dijalankan maksimal sekali per jam.
- API history membulatkan bucket agar maksimal ±700 titik.
- Summary memakai cache 20 detik.
- Forecast disk: regresi linear 14 hari, bucket 5 menit; ETA hanya dianggap
  `reliable` jika span data ≥ 2 jam.

### Database log: `data/logs.db`

Terpisah dari metrik, SQLite WAL.

```sql
CREATE TABLE logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  level TEXT NOT NULL,      -- info | warn | error
  category TEXT NOT NULL,   -- auth | server | connection | hardware | other
  message TEXT NOT NULL,
  detail TEXT,              -- JSON/teks opsional
  actor TEXT,               -- UID RFID atau sistem
  ip TEXT
);
CREATE INDEX idx_logs_ts ON logs(ts DESC);
CREATE INDEX idx_logs_cat ON logs(category, ts DESC);
```

- Retensi `LOG_RETENTION_DAYS` (default 180); prune saat start dan setiap 500
  penulisan.
- Ekspor CSV maksimal 10.000 baris.
- Log tidak berisi password, passphrase, atau token sesi.
- `logstore.LogStore` memakai satu koneksi dengan lock; penulisan gagal tidak
  boleh menjatuhkan collector/HTTP server.

### Database akun: `data/users.db`

Terpisah dari metrik dan log, SQLite WAL.

```sql
CREATE TABLE users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  email TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL,              -- observer | tester | admin
  active INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  last_login REAL NOT NULL DEFAULT 0
);
```

- Role → izin: observer (data), tester (+testing), admin (+logs, +users).
- Jika tabel kosong saat start, UID di `auth.json` di-seed menjadi Admin.
- Sesi menyimpan `user_id`; `session_info()` mengambil ulang user, sehingga
  demosi/nonaktif langsung memutus akses.
- Registrasi memakai scan token: `POST /api/users/scan` menyimpan
  `{uid, expires, admin_id}` di memori (5 menit, sekali pakai), lalu
  `POST /api/users` memakainya untuk membuat akun.

## 7. Kontrak data collector

Payload utama (satu baris per detik):

| Field | Isi |
|---|---|
| `t` | epoch milliseconds |
| `host`, `model`, `kernel` | identitas Pi |
| `uptime` | detik |
| `nproc` | jumlah core |
| `cpu` | `pct`, `cores[]`, `load[3]`, `freq` MHz |
| `mem` | total/used/free/avail/buffers/cached, swap total/used, swap in/out B/s |
| `net` | `rx_bps`, `tx_bps`, `ifaces[]` |
| `io` | `read_bps`, `write_bps` |
| `disks` | mount, fs, size, used, avail, pct |
| `temp` | suhu CPU °C |
| `throttled`, `throttle` | bitmask dan daftar label now/occurred |
| `procs` | `cpu[]`, `mem[]` top process |
| `oom` | jumlah OOM kill |
| `swap` | in/out B/s |
| `gpio` | snapshot GPIO 5 detik (kadang tidak ada) |

Catatan:

- CPU per-core dibaca dengan melewati baris agregat `cpu` di `/proc/stat`.
- Disk I/O hanya menghitung device utuh (`mmcblk*`, `sd*`, `nvme*`, `vd*`),
  bukan partisi.
- `throttle.now` = bit rendah; `throttle.occurred` = bit tinggi.
- `gpio` hanya muncul pada tick ketika collector mengambil snapshot 5 detik.

## 8. GPIO: data mentah vs tampilan

API `/api/gpio` mengembalikan `pins` dengan status mentah:

- `used` — ada consumer, output, atau ALT function;
- `free` — input tanpa consumer;
- `unknown` — tidak cukup data.

Server juga menambahkan `assignments` dari `devices.json`. Frontend
menghitung ulang tampilan:

- **Dipakai** = `used` + `assigned` (pin mapping yang belum diklaim driver).
- **Terpasang** = pin mapping yang belum `used`.
- **Bebas** = `free` dan tidak ada di `assignments`.

Jadi angka `counts.free`/`counts.used` dari API adalah hitungan mentah; angka
kartu "Pin dipakai"/"Pin bebas" di UI adalah hitungan gabungan. Jangan
menyamakan keduanya. Lihat [UI.md](UI.md).

## 9. Keputusan desain dan invariant

- Satu koneksi SSH persisten untuk metrik, bukan koneksi per tick.
- SSE lebih sederhana daripada WebSocket untuk data satu arah.
- Collector dan agent testing adalah dua channel SSH terpisah agar tes
  hardware tidak mengganggu metrik.
- Semua output testing harus bisa dimatikan tanpa bergantung pada browser:
  agent `cleanup()` dan `all_off()`.
- Pin relay ditahan di level OFF setelah pulse (bukan dilepas ke input) agar
  polaritas yang salah tidak menahan beban dalam waktu lama, dan agar pin
  mengambang tidak menyalakan relay.
- Buzzer OFF harus mengikuti polaritas (`active_high: false` untuk hardware
  saat ini).
- Semua response JSON memakai `Cache-Control: no-store`.
- Tidak ada secret di log; error SSH hanya menampilkan tail stderr yang sudah
  dibatasi, bukan environment.

## 10. Mode kegagalan yang perlu diketahui

| Gejala | Penyebab umum | Arah perbaikan |
|---|---|---|
| Metrik berhenti, status reconnecting | SSH putus/timeout | cek jaringan/Pi; collector reconnect otomatis |
| Agent offline | upload gagal, venv/Python/RPi.GPIO error | cek `/api/test/status`, stderr agent, path venv |
| GPIO kosong | `pinctrl`/`gpioinfo` tidak tersedia | cek package libgpiod; cache tetap disajikan |
| Buzzer terus bunyi | `active_high` salah | set `false` untuk hardware aktif LOW; OFF = HIGH |
| Relay tidak klik | polaritas terbalik | tombol logika relay; pulse pendek; jangan paksa |
| Loadcell salah | offset/scale/capacity salah | kalibrasi di `/home/lab/ot-lab/hx711_calibration.json` |
| UI terlihat lama | cache browser | hard refresh; static `no-cache` |

Untuk langkah operasional lihat [OPERATIONS.md](OPERATIONS.md).
