# API Reference

Semua endpoint JSON memakai `Content-Type: application/json; charset=utf-8`
dan `Cache-Control: no-store`. Server default hanya listen di
`127.0.0.1:8787`.

Tidak ada autentikasi HTTP. Endpoint testing adalah kontrol hardware lokal;
jangan mengekspos server ke jaringan tanpa menambah autentikasi.

## Ringkasan endpoint

| Method | Path | Fungsi |
|---|---|---|
| GET | `/` | UI |
| GET | `/api/status` | status collector + agent |
| GET | `/api/stream` | SSE metrik realtime |
| GET | `/api/summary` | ringkasan kapasitas/forecast |
| GET | `/api/history?hours=` | history metrik |
| GET | `/api/gpio` | snapshot GPIO + assignments |
| GET | `/api/test/config` | mapping perangkat testing |
| GET | `/api/test/status` | status output/tombol agent |
| POST | `/api/test/action` | kontrol LED/relay/buzzer/dll |
| POST | `/api/test/read` | baca sensor |
| GET | `/api/auth/status` | status login RFID (publik) |
| POST | `/api/auth/rfid` | baca kartu RFID, buat sesi (publik) |
| POST | `/api/auth/logout` | hapus sesi |
| GET | `/api/logs` | daftar log aktivitas |
| GET | `/api/logs/export.csv` | ekspor log CSV |
| GET | `/api/users` | daftar akun (admin) |
| POST | `/api/users/scan` | scan kartu user baru (admin) |
| POST | `/api/users` | buat akun (admin) |
| POST | `/api/users/update` | ubah akun/role (admin) |

---

## GET `/api/status`

Contoh:

```json
{
  "status": "online",
  "error": "",
  "last_tick": 1796622794.54,
  "ticks": 412,
  "host": "lab@10.147.20.50",
  "collector_alive": true,
  "test_agent": {
    "online": true,
    "error": "",
    "last_seen": 1796622751.72,
    "pid": 11240
  }
}
```

`collector_alive` berarti ada tick dalam 6 detik terakhir. `status` bisa
`menghubungkan`, `online`, `reconnecting`, atau `offline`.

## GET `/api/stream`

Server-Sent Events, HTTP/1.0 close-delimited.

Event awal:

```text
data: {"type":"hello","status":"online","error":"","latest":{...}}
```

Event tick (sekitar 1 Hz):

```text
data: {"type":"tick","status":"online","data":{...payload collector...}}
```

Event status:

```text
data: {"type":"status","status":"reconnecting","error":"Koneksi SSH terputus, menyambung ulang..."}
```

Heartbeat berupa komentar `: ping` setiap 15 detik. Payload `data` sama dengan
payload collector yang dijelaskan di [ARCHITECTURE.md](ARCHITECTURE.md#7-kontrak-data-collector).

## GET `/api/summary`

Ringkasan kapasitas; cache 20 detik. Field utama:

```json
{
  "generated": 1796622800.1,
  "samples": 1234,
  "sample_span_h": 5.14,
  "oldest_ts": 1796604000,
  "db_bytes": 123456,
  "disks": [
    {
      "mount": "/",
      "fs": "ext4",
      "size": 30194216960,
      "used": 8649895936,
      "avail": 20239757312,
      "pct": 30.0,
      "growth_day": 0,
      "days_left": null,
      "span_h": 5.1,
      "reliable": false
    }
  ],
  "mem": {
    "total": 3979988992,
    "used": 433528832,
    "pct": 10.9,
    "peak_24h": 695373824,
    "peak_7d": 695373824,
    "swap_total": 2147479552,
    "swap_used": 0
  },
  "cpu": {"p95_24h": 12.3, "p95_7d": 20.1},
  "temp": {"max_24h": 47.2, "max_7d": 52.6},
  "oom": 0,
  "uptime": 36000,
  "host": "lab",
  "model": "Raspberry Pi 4 Model B Rev 1.1",
  "kernel": "6.18.60+rpt-rpi-v8",
  "throttle": {"now": [], "occurred": []}
}
```

`days_left` null bisa berarti tidak ada kenaikan signifikan, data belum cukup,
atau disk tidak penuh. `reliable` true hanya jika span data ≥ 2 jam.
`growth_day` dalam byte/hari.

## GET `/api/history?hours=N`

`hours` di-clamp 0.05–2160 (90 hari). Default 6.

```json
{
  "hours": 6,
  "now": 1796622800.0,
  "bucket_s": 30,
  "mem_total": 3979988992,
  "samples": [
    [1796604000, 12.3, 10.9, 43.2, 48.1, 0.12, 12345, 6789, 0, 0]
  ],
  "disks": [
    {"mount": "/", "size": 30194216960, "points": [[1796604000, 8649895936]]}
  ]
}
```

Urutan `samples`:

```text
[ts, cpu_pct, mem_pct, temp_avg, temp_max, load1, rx_bps, tx_bps, rd_bps, wr_bps]
```

`bucket_s` dihitung agar jumlah titik maksimal ±700. `disk.points` adalah
`[ts, used_bytes]`.

## GET `/api/gpio`

Jika data tersedia:

```json
{
  "available": true,
  "status": "online",
  "error": "",
  "host": "lab",
  "age_s": 2.1,
  "ts": 1796622800000,
  "pins": [
    {
      "phys": 7,
      "bcm": 4,
      "name": "GPIO4",
      "type": "gpio",
      "func": "input",
      "func_label": "input",
      "pull": "pn",
      "level": 1,
      "status": "used",
      "consumer": "onewire@0",
      "device": "28-000000d82683",
      "alt": "1-Wire / GPCLK0",
      "note": "1-Wire"
    }
  ],
  "devices": [],
  "buses": [],
  "overlays": [],
  "dtparams": [],
  "hat": null,
  "counts": {
    "gpio_total": 28,
    "free": 22,
    "used": 6,
    "devices": 1,
    "buses_active": 2
  },
  "source": "pinctrl",
  "assignments": {
    "12": {"label": "LED GREEN", "short": "LED GREEN", "type": "led"},
    "16": {"label": "Relay K1", "short": "Relay K1", "type": "relay"}
  }
}
```

Penting:

- `counts.free`/`counts.used` adalah hitungan **mentah software**. Contoh di
  atas sengaja menunjukkan `free` besar karena pin mapping belum diklaim
  driver; pada kondisi lain angkanya bisa berbeda.
- `assignments` berasal dari `devices.json`.
- UI menghitung `Dipakai = used + assigned` dan `Bebas = free tanpa mapping`.
  Karena itu UI bisa menampilkan 22 dipakai / 6 bebas walau `counts` mentah
  berbeda.
- `age_s` adalah umur cache GPIO; jika SSH putus, cache lama tetap disajikan.
- `available: false` berarti belum ada snapshot; `error` menjelaskan.

## GET `/api/test/config`

```json
{
  "ok": true,
  "devices": {
    "source": "ot-lab/09_integrated_hardware_test.py + test buzzer GPIO18",
    "relay_active_low": true,
    "buttons": [],
    "leds": [],
    "relays": [],
    "buzzer": {"pin": 18, "active_high": false},
    "hx711": {"dt_pin": 5, "sck_pin": 6},
    "rfid": {"bus": 0, "device": 0, "rst_pin": 25, "speed_hz": 100000},
    "thermometer": {"pin": 4, "w1_family": "28"}
  },
  "relay_active_low": true,
  "assignments": {},
  "error": "",
  "agent": {"online": true, "error": "", "last_seen": 1796622751.72, "pid": 11240}
}
```

Jika `devices.json` tidak valid, `error` berisi alasan dan `devices` bisa
kosong/parsial. Agent testing akan gagal start.

## GET `/api/test/status`

Sukses:

```json
{
  "ok": true,
  "agent": {
    "ok": true,
    "outputs": {
      "leds": {"GREEN": false, "YELLOW": false, "RED": false, "WHITE": false},
      "buzzer": false,
      "relays": {"IN1": false, "IN2": false, "IN3": false, "IN4": false},
      "relay_ready": false
    },
    "buttons": {
      "START": {"level": 1, "pressed": false, "events": 0, "last_change": 0.0, "pin": 17}
    },
    "relay_active_low": true,
    "agent_ts": 1796622800.0,
    "id": 2
  },
  "relay_active_low": true,
  "server_relay_active_low": true
}
```

Agent offline:

```json
{"ok": false, "error": "Agent GPIO belum siap", "agent": {"online": false}}
```

`relay_ready` berarti setidaknya satu relay pernah diinisialisasi sejak agent
start. Pin relay ditahan di level OFF sebagai output setelah pulse (board ini
`relay_release_to_input: false`); `relay_ready` tidak berarti relay sedang ON.

## POST `/api/test/action`

Header wajib: `Content-Type: application/json`.
Origin, jika dikirim, harus `127.0.0.1`, `localhost`, atau `::1`.

### Aksi

| `action` | Payload | Validasi |
|---|---|---|
| `all_off` | `{}` | semua output off |
| `led` | `{"name":"GREEN","on":true}` | nama harus ada di `leds` |
| `buzzer` | `{"on":true,"duration_ms":400}` | durasi 0–5000; on tanpa durasi → 500 ms |
| `relay` | `{"name":"IN1","on":true,"confirm":true,"duration_ms":20000}` | `confirm` wajib saat on; durasi 50–20000 |
| `relay_mode` | `{"active_low":true}` | harus boolean |
| `reset_buttons` | `{}` | reset hitungan event |

Contoh:

```sh
curl -s -X POST http://127.0.0.1:8787/api/test/action \
  -H 'Content-Type: application/json' \
  -d '{"action":"relay","name":"IN1","on":true,"confirm":true,"duration_ms":1000}'
```

Response sukses:

```json
{"ok": true, "result": {"name": "IN1", "on": true, "pin": 16, "duration_ms": 1000}}
```

Catatan:

- `buzzer` ON tanpa `duration_ms` tetap diberi 500 ms; tidak ada ON permanen
  dari API. OFF mengirim `on:false`.
- Relay ON tanpa `confirm` ditolak 400.
- Relay yang ON akan auto-off dan pin ditahan di level OFF (HIGH untuk relay
  aktif LOW), bukan dilepas ke input.
- `relay_mode` mengganti polaritas relay yang sedang aktif dan menahannya OFF.
- `all_off` mematikan LED, buzzer, dan relay yang pernah diinisialisasi.

## POST `/api/test/read`

| `sensor` | Hasil |
|---|---|
| `thermometer` | `{"ok":true,"temp_c":25.3,"sensor":"28-..."}` |
| `loadcell` | raw, grams, water_ml, capacity_ml, calibration info |
| `rfid` | version, version_ok, uid, detected, message |

Contoh loadcell:

```json
{
  "ok": true,
  "raw": 450991.0,
  "grams": 242.75,
  "water_ml": 242.7,
  "capacity_ml": 1000.0,
  "calibrated": true,
  "calibration_pins": {"dt_pin": 5, "sck_pin": 6},
  "pins": {"dt_pin": 5, "sck_pin": 6}
}
```

Contoh RFID tanpa kartu:

```json
{
  "ok": true,
  "version": "0x92",
  "version_ok": true,
  "uid": null,
  "detected": false,
  "message": "Tidak ada kartu dalam 5 detik"
}
```

RFID memblokir maksimal 5 detik. Jangan memanggil endpoint ini terlalu sering
saat agent sedang sibuk; UI mengantrekan aksi manual.

## Autentikasi RFID & role

Akun disimpan di `data/users.db`. `auth.json` hanya untuk bootstrap: jika tabel
users kosong, UID di `allowed_uids` dibuat sebagai Admin. Setelah itu kelola
akun dari menu Akun (API `/api/users*`).

Role dan izin:

| Role | Data | Testing | Log | Akun |
|---|---|---|---|---|
| `observer` | ya | tidak | tidak | tidak |
| `tester` | ya | ya | tidak | tidak |
| `admin` | ya | ya | ya | ya |

- "Data" = `/api/status`, `/api/stream`, `/api/summary`, `/api/history`,
  `/api/gpio` (read-only).
- Sesi disimpan di memori sebagai cookie `pi_session`
  (`HttpOnly; SameSite=Strict; Path=/`); restart server menghapus sesi.
- Setiap request memuat ulang user dari database, jadi perubahan role atau
  status nonaktif berlaku langsung.
- UID dinormalisasi ke `XX:XX:...`; pemisah `:`, `-`, spasi diabaikan.

### GET `/api/auth/status`

Publik. Contoh saat login sebagai Tester:

```json
{
  "ok": true,
  "enabled": true,
  "authenticated": true,
  "user": {
    "id": 2, "uid": "AA:BB:CC:DD", "name": "Budi",
    "email": "budi@example.com", "role": "tester",
    "active": true, "last_login": 1796650000.0
  },
  "permissions": {"testing": true, "logs": false, "users": false},
  "expires_in": 43190,
  "error": "",
  "reader_online": true
}
```

Tanpa sesi: `user: null`, `permissions: {}`. Jika login nonaktif (belum ada
akun), `permissions` = testing/logs true, users false.

### POST `/api/auth/rfid`

Publik. Membaca kartu maksimal 5 detik. Body boleh `{}`.

- Akun aktif: `200` + `Set-Cookie: pi_session=...`, body berisi `user` dan
  `permissions` seperti `/api/auth/status`.
- Kartu belum terdaftar: `{"ok": true, "authenticated": false, "detected": true, "uid": "...", "reason": "unregistered"}`
- Akun nonaktif: `reason: "inactive"`.
- Tidak ada kartu: `reason: "no_card"`, `detected: false`.
- Agent sibuk: `429`; reader/agent offline: `503`.

### POST `/api/auth/logout`

Menghapus sesi dan mengirim cookie kedaluwarsa (`Max-Age=0`).

Semua endpoint `/api/*` lain butuh sesi. Izin per prefix:

| Prefix | Permission |
|---|---|
| `/api/test/*` | `testing` |
| `/api/logs*` | `logs` |
| `/api/users*` | `users` |

Tanpa sesi: `401 {"ok": false, "error": "login_required"}`. Sesi valid tetapi
role tidak mengizinkan: `403 {"ok": false, "error": "akses_ditolak", "permission": "..."}`.

## Akun dan role

### GET `/api/users`

Admin. Contoh respons:

```json
{
  "ok": true,
  "items": [
    {"id": 1, "uid": "AA:BB:CC:DD", "name": "Admin", "email": "admin@example.com",
     "role": "admin", "active": true, "last_login": 1796650000.0}
  ],
  "roles": [{"value": "observer", "label": "Observer"}],
  "auth_enabled": true
}
```

### POST `/api/users/scan`

Admin. Membaca kartu user baru dan mengembalikan token scan:

- Sukses: `{"ok": true, "uid": "AA:BB:CC:DD", "scan_token": "...", "expires_in": 300}`
- Kartu sudah terdaftar: `{"ok": false, "registered": true, "uid": "...", "error": "UID sudah terdaftar untuk ..."}`
- Tidak ada kartu / reader offline: `ok: false` / `503`.

Token scan berlaku 5 menit, sekali pakai, dan terikat ke sesi admin.

### POST `/api/users`

Admin. Body:

```json
{"scan_token": "...", "name": "Budi", "email": "budi@example.com", "role": "tester"}
```

Validasi: nama 1–80 karakter, email valid, role `observer|tester|admin`,
UID belum terdaftar. Respons `{"ok": true, "user": {...}}`; error `400/409`.

### POST `/api/users/update`

Admin. Body:

```json
{"id": 2, "name": "Budi", "email": "budi@example.com", "role": "tester", "active": true}
```

- Role/status baru langsung berlaku untuk sesi user tersebut.
- Admin terakhir yang aktif tidak boleh diturunkan/dinonaktifkan (`400`).

## Log aktivitas

Log disimpan di `data/logs.db` (tabel `logs`, retensi 180 hari). Yang dicatat:
login RFID berhasil/ditolak, logout, transisi koneksi collector/agent, aksi
hardware di menu Testing, dan lifecycle server. Polling kartu tanpa kartu dan
polling sensor tidak dicatat agar tidak membanjiri database.

### GET `/api/logs`

Butuh sesi. Parameter query opsional:

| Param | Nilai | Default |
|---|---|---|
| `limit` | 1–500 | 100 |
| `offset` | ≥ 0 | 0 |
| `category` | `auth`, `server`, `connection`, `hardware`, `other` | semua |
| `level` | `info`, `warn`, `error` | semua |
| `q` | cari di message/detail/actor/ip | — |
| `hours` | rentang jam; `0` = semua | 0 |

Contoh respons:

```json
{
  "ok": true,
  "items": [
    {
      "id": 1,
      "ts": 1796650000.0,
      "level": "info",
      "category": "auth",
      "message": "Login RFID berhasil",
      "detail": "{\"uid\": \"AA:BB:CC:DD\"}",
      "actor": "AA:BB:CC:DD",
      "ip": "127.0.0.1"
    }
  ],
  "total": 1,
  "limit": 100,
  "offset": 0,
  "categories": ["auth", "server", "connection", "hardware", "other"],
  "levels": ["info", "warn", "error"]
}
```

### GET `/api/logs/export.csv`

Filter sama dengan `/api/logs` (tanpa `limit`/`offset`), maksimal 10.000 baris.
Respons `text/csv; charset=utf-8` dengan `Content-Disposition: attachment`.
Setiap ekspor dicatat sebagai log kategori `server`.

## Status code

| Code | Arti |
|---|---|
| 200 | sukses |
| 400 | JSON/aksi/parameter tidak valid |
| 401 | belum login / sesi kedaluwarsa |
| 403 | Origin tidak cocok dengan Host, atau role tidak berizin |
| 404 | path tidak ada |
| 409 | UID sudah terdaftar (akun) |
| 415 | Content-Type bukan application/json |
| 429 | reader RFID sedang sibuk |
| 503 | agent GPIO offline/timeout |
| 500 | error tak terduga |

Error selalu `{"ok": false, "error": "..."}`.

## Aturan kontrak

- Jangan mengubah nama field yang dipakai UI tanpa memperbarui `app.js` dan
  dokumen ini.
- Jangan menambahkan endpoint kontrol hardware baru tanpa memikirkan
  konfirmasi, timeout, dan all-off.
- Endpoint GET tidak boleh mengubah state hardware.
- Semua respons kontrol harus JSON dan tidak boleh menggantung tanpa timeout.
