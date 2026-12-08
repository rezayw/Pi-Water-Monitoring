# Pi Water Monitoring

Dashboard realtime Raspberry Pi 4 untuk monitoring kapasitas, pemetaan GPIO, dan
pengujian hardware — dilengkapi login RFID, role **Observer/Tester/Admin**,
audit log, dan penyimpanan SQLite lokal.

![Dashboard overview](docs/screenshots/dashboard-overview.png)

> Screenshot memakai instance demo dengan akun dan UID contoh. IP di dokumentasi
> adalah placeholder; sesuaikan dengan jaringan Anda.

## Tampilan

| Login RFID | GPIO |
|---|---|
| ![Login RFID](docs/screenshots/login-rfid.png) | ![GPIO](docs/screenshots/dashboard-gpio.png) |

| Testing | Log | Akun |
|---|---|---|
| ![Testing](docs/screenshots/dashboard-testing.png) | ![Log](docs/screenshots/dashboard-log.png) | ![Akun](docs/screenshots/dashboard-akun.png) |

<p align="center">
  <img src="docs/screenshots/dashboard-mobile.png" alt="Tampilan mobile" width="320">
</p>

## Fitur

- Metrik CPU, RAM, disk, suhu, jaringan, dan disk I/O — push SSE 1 detik.
- Riwayat 1 jam–30 hari dan capacity planning (tren disk, ETA penuh, puncak
  RAM, CPU p95, OOM, throttling).
- Peta GPIO 40-pin: pin dipakai/terpasang/bebas, level, pull, consumer, bus.
- Menu Testing: LED, relay, buzzer, tombol, RFID RC522, loadcell HX711, dan
  DS18B20 lewat agent GPIO di Pi.
- Login RFID + role-based access (server-side dan UI).
- Registrasi akun oleh admin: scan kartu user + nama, email, role.
- Audit log aktivitas + filter, pencarian, dan ekspor CSV.
- Semua data lokal: `data/monitor.db`, `data/logs.db`, `data/users.db`.

## Role dan akses

| Role | Ringkasan | GPIO | Testing | Log | Akun |
|---|:---:|:---:|:---:|:---:|:---:|
| **Observer** | ya | ya | — | — | — |
| **Tester** | ya | ya | ya | — | — |
| **Admin** | ya | ya | ya | ya | ya |

Izin dicek di server, bukan hanya menyembunyikan menu. Perubahan role atau
status nonaktif langsung berlaku pada sesi berikutnya.

## Arsitektur dan alur

### Runtime

```mermaid
flowchart LR
  B[Browser] -->|HTTP + SSE 1 Hz| S[server.py<br/>Windows]
  S -->|SSH stream JSON| C[collector_pi.py<br/>Raspberry Pi]
  S -->|SSH JSON lines| G[gpio_agent.py<br/>Raspberry Pi]
  C --> M[/proc, vcgencmd/]
  G --> H[LED, relay, buzzer,<br/>RC522, HX711, DS18B20]
  S --> DB[(SQLite<br/>monitor.db · logs.db · users.db)]
```

Satu koneksi SSH persisten dipakai collector; agent GPIO memakai channel SSH
terpisah dan berkomunikasi JSON per baris lewat stdin/stdout (bukan socket TCP).

### Login RFID

```mermaid
sequenceDiagram
  participant B as Browser
  participant S as server.py
  participant G as gpio_agent.py
  participant U as users.db
  B->>S: POST /api/auth/rfid
  S->>G: {"cmd":"read_rfid"}
  G-->>S: UID kartu
  S->>U: cari UID + status
  alt terdaftar dan aktif
    S-->>B: Set-Cookie pi_session + user + permissions
    B->>S: API/SSE dengan cookie
  else tidak terdaftar / nonaktif
    S-->>B: authenticated=false + reason
  end
```

### Registrasi akun (Admin)

```mermaid
sequenceDiagram
  participant A as Admin
  participant S as server.py
  participant R as Reader RFID
  A->>S: POST /api/users/scan
  S->>R: baca kartu user baru
  R-->>S: UID
  S-->>A: scan_token (5 menit, sekali pakai)
  A->>S: POST /api/users {scan_token, name, email, role}
  S->>S: validasi + simpan users.db
  S-->>A: akun dibuat
```

## Prasyarat

**Windows (server dashboard)**

- Windows 10/11, Python 3.10+ (hanya stdlib — tanpa pip).
- OpenSSH client (`ssh`) di PATH, atau Git for Windows.
- Git (opsional, untuk clone).

**Raspberry Pi**

- Raspberry Pi OS, SSH aktif, SPI aktif (`sudo raspi-config` → Interface → SPI).
- Wiring RC522/GPIO mengikuti [`docs/HARDWARE.md`](docs/HARDWARE.md).
- Python 3 dan venv agent dengan `RPi.GPIO`, `mfrc522`, `hx711`
  (default `/home/lab/ot-lab/.venv`; bisa dioverride `GPIO_PYTHON`).
- Collector memakai `python3` sistem + `/proc`, `vcgencmd`, `pinctrl`.

## Instalasi cepat

```sh
git clone https://github.com/rezayw/Pi-Water-Monitoring-.git
cd Pi-Water-Monitoring-
```

### 1. Siapkan koneksi SSH

```sh
mkdir ssh
cp .env.example ssh/.env
```

Edit `ssh/.env`:

```ini
host = lab@192.168.1.50
pass_sshkey = passphrase-key-atau-password-ssh
```

Buat/pasang key (file wajib ada; server memeriksanya saat start):

```sh
ssh-keygen -t ed25519 -f ssh/id_raspi -N ""
type ssh\id_raspi.pub | ssh lab@192.168.1.50 "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```

Jika key memakai passphrase, isi `pass_sshkey` dengan passphrase tersebut.
Jika memakai password SSH, isi password-nya; server mencoba key lalu password.

### 2. Bootstrap admin RFID

```sh
copy auth.example.json auth.json
```

Isi `allowed_uids` dengan UID kartu admin pertama:

```json
{
  "allowed_uids": ["AA:BB:CC:DD"],
  "session_hours": 12
}
```

Saat server pertama kali dijalankan dan `data/users.db` masih kosong, UID ini
dibuat sebagai akun **Admin**.

### 3. Jalankan

```bat
start.bat
```

atau:

```sh
py -3 server.py
```

Buka **http://127.0.0.1:8787**, tap kartu admin, lalu:

1. Menu **Akun** → **Edit** akun Admin → isi nama + email Anda.
2. **Scan kartu** user baru → isi nama, email, role → **Daftarkan akun**.
3. Hard refresh `Ctrl+F5` setelah mengubah file `static/`.

## Konfigurasi

| Sumber | Fungsi |
|---|---|
| `ssh/.env` | `host` dan `pass_sshkey` (jangan di-commit) |
| `ssh/id_raspi` | private key SSH (wajib ada; jangan di-commit) |
| `auth.json` | bootstrap UID admin pertama + `session_hours` |
| `devices.json` | mapping pin tombol/LED/relay/buzzer/HX711/RFID/DS18B20 |
| `data/users.db` | akun, role, status, last login (dibuat otomatis) |
| `data/logs.db` | audit log, retensi 180 hari |
| `data/monitor.db` | sampel metrik, retensi 90 hari |
| env `PORT` | default `8787` |
| env `BIND` | default `127.0.0.1`; pakai `0.0.0.0` untuk akses LAN |
| env `LOG_RETENTION_DAYS` | retensi log, default `180` |
| env `GPIO_PYTHON` | Python venv agent di Pi |
| env `SSH_BIN` | path `ssh` jika tidak ada di PATH |

Akses dari perangkat lain:

```bat
set BIND=0.0.0.0
py -3 server.py
```

Lalu buka `http://<ip-windows>:8787`. Login RFID tetap wajib.

## Pemakaian

- **Ringkasan** — gauge CPU/RAM/disk/suhu, grafik realtime, riwayat, forecast.
- **GPIO** — peta header, status pin, perangkat terdeteksi, bus/overlay.
- **Testing** — LED, relay pulse, buzzer, tombol, baca RFID, loadcell, suhu.
  Semua output dimatikan saat meninggalkan menu atau menutup tab.
- **Log** (Admin) — filter kategori/level/rentang, pencarian, muat lebih banyak,
  ekspor CSV. Kategori: Auth, Koneksi, Hardware, Akun, Server.
- **Akun** (Admin) — daftar akun, registrasi via scan, edit, aktif/nonaktif.
  Admin terakhir yang aktif tidak bisa diturunkan/dinonaktifkan.

Restart setelah mengubah `server.py`, `devices.json`, atau `gpio_agent.py`:

```bat
restart.bat
```

`restart.bat` mematikan listener 8787, membersihkan proses `ssh` sisa, lalu
menyalakan server lagi. Perubahan file statis cukup hard refresh.

## API ringkas

| Method | Endpoint | Akses |
|---|---|---|
| GET | `/api/auth/status` | publik |
| POST | `/api/auth/rfid`, `/api/auth/logout` | publik |
| GET | `/api/status`, `/api/stream`, `/api/summary`, `/api/history`, `/api/gpio` | semua role |
| GET | `/api/test/config`, `/api/test/status` | Tester/Admin |
| POST | `/api/test/action`, `/api/test/read` | Tester/Admin |
| GET | `/api/logs`, `/api/logs/export.csv` | Admin |
| GET | `/api/users` | Admin |
| POST | `/api/users/scan`, `/api/users`, `/api/users/update` | Admin |

Tanpa sesi: `401 login_required`. Role tidak berizin: `403 akses_ditolak`.
Kontrak lengkap: [`docs/API.md`](docs/API.md).

## Troubleshooting

| Gejala | Perbaikan |
|---|---|
| `ssh: connect ... timed out` | Cek `host` di `ssh/.env`, Pi menyala, dan port 22 terbuka |
| `Permission denied` | Cek passphrase/password atau `authorized_keys` |
| Dashboard offline | Cek banner error; coba `ssh` manual ke Pi |
| Port 8787 dipakai | Hentikan instance lain; server menolak instance kedua |
| `Reader RFID tidak siap` | Cek wiring SPI/RST dan paket `mfrc522` di venv |
| `Kartu belum terdaftar` | Admin → Akun → scan kartu user → daftarkan |
| `Akun nonaktif` | Admin → Akun → Aktifkan |
| Tidak ada admin bisa login | Stop server, hapus `data/users.db` (biarkan `auth.json`), start ulang |
| Grafik kosong | Tunggu 1–2 detik tick pertama; cek collector online |

## Keamanan

- UID RFID bisa dikloning. Ini kontrol akses praktis, bukan pengamanan kuat.
- Default bind `127.0.0.1`. Jika diekspos ke LAN, pastikan login RFID aktif.
- Jangan commit `ssh/`, `auth.json`, `data/`, atau file `.env`.
- Sesi disimpan di memori; restart server menghapus semua sesi.
- Password/passphrase SSH tidak pernah dikirim ke browser atau ditulis ke log.

## Struktur repo

```text
server.py          HTTP + SSE + SQLite + supervisor SSH + API auth/log/users
collector_pi.py    pengirim metrik (dijalankan di Pi)
gpio_agent.py      agent GPIO/testing (dijalankan di Pi)
logstore.py        penyimpanan audit log
userstore.py       akun dan role
devices.json       mapping pin perangkat
static/            UI HTML/CSS/JS (tanpa CDN)
docs/              arsitektur, hardware, API, UI, operasi, changelog
docs/screenshots/  screenshot dashboard
data/              SQLite lokal (gitignored)
ssh/               kredensial SSH (gitignored)
auth.json          bootstrap admin (gitignored)
.env.example       contoh konfigurasi ssh/.env
start.bat          launcher
restart.bat        restart bersih
```

## Dokumentasi

- [`docs/README.md`](docs/README.md) — indeks + snapshot terverifikasi
- [`docs/AGENT-GUIDE.md`](docs/AGENT-GUIDE.md) — aturan dan invariant vibe coding
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — komponen, protokol, database
- [`docs/HARDWARE.md`](docs/HARDWARE.md) — pin, polaritas, relay, loadcell, RFID
- [`docs/API.md`](docs/API.md) — kontrak endpoint
- [`docs/UI.md`](docs/UI.md) — view, state, polling, responsive
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — start/restart, verifikasi, troubleshooting
- [`docs/CHANGELOG.md`](docs/CHANGELOG.md) — riwayat perubahan
