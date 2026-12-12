# Operasi, Verifikasi, dan Troubleshooting

## 1. Menjalankan

Dari folder project:

```sh
py -3 server.py
# atau double-click start.bat
```

Buka:

```text
http://127.0.0.1:8787
```

Server harus tetap berjalan. Collector dan agent testing dimulai otomatis.
Tidak perlu menjalankan script di Pi secara manual.

Hentikan dengan `Ctrl+C`. Saat shutdown, agent mengirim `all_off` dan
`GPIO.cleanup()`.

Restart setelah mengubah `server.py`, `devices.json`, atau `gpio_agent.py`:

- `Ctrl+C` di jendela server, lalu jalankan `start.bat`; atau
- double-click `restart.bat` — script menghentikan listener port 8787,
  membersihkan proses ssh sisa, lalu menyalakan server lagi.

## 2. Konfigurasi

| Sumber | Isi |
|---|---|
| `ssh/.env` | `host` dan `pass_sshkey` (jangan dibuka/dicetak) |
| `ssh/id_raspi` | private key; server mencoba key lalu password |
| `devices.json` | mapping pin dan polaritas |
| `auth.json` | UID bootstrap admin + durasi sesi (opsional setelah ada akun) |
| `data/users.db` | akun, role, status, last login (SQLite WAL) |
| `data/logs.db` | log aktivitas (SQLite WAL, retensi 180 hari) |
| env `LOG_RETENTION_DAYS` | retensi log dalam hari, default 180 |
| env `PORT` | default 8787 |
| env `BIND` | default 127.0.0.1 |
| env `SSH_BIN` | override path ssh; tanpa ini server memilih ssh dari Git (bukan Windows OpenSSH) karena askpass POSIX |
| env `GPIO_PYTHON` | Python venv agent, default `/home/lab/ot-lab/.venv/bin/python3` |

Catatan keamanan:

- Jangan menyalin isi `ssh/.env` ke chat, dokumen, atau log.
- Password/passphrase hanya diberikan ke proses SSH lewat environment dan
  askpass helper; jangan pernah menaruhnya di argumen command.
- `.gitignore` sudah mengecualikan `ssh/`, `data/`, `auth.json`, dan
  `__pycache__/`.

## 3. Restart matrix

| Yang diubah | Perlu restart server? | Perlu hard refresh? |
|---|---|---|
| `static/index.html`, `app.js`, `style.css` | Tidak | Ya (Ctrl+F5) |
| `devices.json` | Ya | Ya |
| `server.py` | Ya | Ya |
| `logstore.py` | Ya | Ya |
| `userstore.py` | Ya | Ya |
| `auth.json` | Ya | Ya (sesi lama hilang) |
| `gpio_agent.py` | Ya | Ya |
| `collector_pi.py` | Ya | Ya |
| File kalibrasi HX711 di Pi | Tidak | Cukup tunggu poll 5 detik |
| `README.md` / `docs/` | Tidak | Tidak |

Restart server akan meng-upload ulang agent dan memulai collector baru.
Saat restart, output testing dimatikan oleh cleanup agent lama dan/atau
`all_off` dari UI.

## 3b. Akun dan role

- Akun disimpan di `data/users.db`. `auth.json` hanya bootstrap: jika tabel
  users kosong, UID di `allowed_uids` dibuat sebagai Admin.
- Role: **Observer** (Ringkasan+GPIO), **Tester** (+Testing), **Admin**
  (+Log+Akun).
- Registrasi: login Admin → menu **Akun** → **Scan kartu** user → isi nama,
  email, role → **Daftarkan akun**. Token scan berlaku 5 menit.
- Edit nama/email/role dan aktif/nonaktif lewat menu Akun. Admin terakhir yang
  aktif tidak bisa diturunkan atau dinonaktifkan.
- Lupa admin / tidak ada yang bisa login: hentikan server, hapus
  `data/users.db` (biarkan `auth.json` berisi UID admin yang dikenal), lalu
  start lagi. Tabel kosong akan di-seed ulang dari `auth.json`.
- Jangan mengedit `data/users.db` saat server berjalan.

## 4. Verifikasi cepat

```sh
# server + collector + agent
curl -s http://127.0.0.1:8787/api/status
curl -s http://127.0.0.1:8787/api/test/status

# loadcell
curl -s -X POST http://127.0.0.1:8787/api/test/read \
  -H 'Content-Type: application/json' -d '{"sensor":"loadcell"}'

# thermometer
curl -s -X POST http://127.0.0.1:8787/api/test/read \
  -H 'Content-Type: application/json' -d '{"sensor":"thermometer"}'

# RFID (maksimal 5 detik)
curl -s -X POST http://127.0.0.1:8787/api/test/read \
  -H 'Content-Type: application/json' -d '{"sensor":"rfid"}'

# semua output off
curl -s -X POST http://127.0.0.1:8787/api/test/action \
  -H 'Content-Type: application/json' -d '{"action":"all_off"}'
```

Expected:

- `/api/status`: `status: online`, `collector_alive: true`,
  `test_agent.online: true`.
- Loadcell: `water_ml` sekitar isi aktual, `capacity_ml: 1000`.
- Thermometer: `temp_c` wajar (sekitar 25 °C pada ruangan saat snapshot).
- RFID tanpa kartu: `ok: true`, `detected: false`, `message` timeout.
- All-off: LED/buzzer/relay false.

Cek pin fisik tanpa sudo:

```sh
ssh lab@10.147.20.50 'pinctrl get 18; pinctrl get 16'
```

GPIO18 HIGH = buzzer OFF (aktif LOW). Relay pin seharusnya `ip` (input)
setelah pulse.

## 5. Cek browser

- Buka DevTools Console; tidak boleh ada error baru.
- `document.documentElement.scrollWidth <= innerWidth` pada 390/1024/1440.
- Ketiga nav berfungsi; hash `#gpio`/`#testing` benar.
- Testing: agent pill hijau; loadcell dan suhu terisi; tombol beep berhenti
  sendiri; OFF mematikan; relay pulse dengan konfirmasi.
- Keluar dari Testing → output off.
- Tutup tab → `beforeunload` all-off (keepalive).

## 6. Troubleshooting

### Buzzer berbunyi terus dan OFF tidak mematikan

Penyebab yang sudah terjadi: `buzzer.active_high` salah. Hardware aktif LOW,
tetapi config mengatakan aktif HIGH; jadi OFF (LOW) justru menyalakan.

Perbaikan yang benar:

1. `devices.json`:
   ```json
   "buzzer": { "pin": 18, "active_high": false }
   ```
2. Restart server.
3. Pastikan GPIO18 HIGH saat idle:
   ```sh
   ssh lab@10.147.20.50 'pinctrl get 18'
   ```
   Harus `op ... | hi` atau kondisi off yang aman.
4. Uji beep 0,4 detik dan OFF; buzzer harus berhenti.
5. Jangan membalik polaritas tanpa mengecek tipe buzzer.

Jika masih berbunyi saat pin HIGH, hardware mungkin bukan aktif LOW atau ada
konflik wiring. Jangan biarkan menyala lama; lepaskan daya buzzer.

### Loadcell salah / kapasitas salah

- Capacity ada di file kalibrasi, bukan UI:
  `/home/lab/ot-lab/hx711_calibration.json`
- Cek `dt_pin: 5`, `sck_pin: 6`, `offset`, `scale_factor`, `capacity_ml`.
- Rumus: `grams = (raw - offset) / scale_factor`.
- Snapshot saat ini: offset 433018.0, scale 74.04, capacity 1000 mL,
  isi ±243 mL.
- Jika wadah diganti, hitung ulang offset; jangan hanya mengubah capacity.
- Backup file lama sebelum menulis.
- Jika raw tidak stabil, periksa wiring HX711, power, dan kestabilan mekanik.

### Relay tidak klik atau beban tidak menyala

- Pastikan VCC modul relay di **5V (pin fisik 2 atau 4)** dan GND ke pin 6.
  Dengan 3.3V koil hanya menarik ~2 detik lalu lepas dan COM–NO tidak pernah
  menutup.
- Board ini **aktif LOW**: pompa/beban harus aktif saat pin LOW. Bunyi klik
  bukan bukti polaritas — klik juga terjadi saat relay lepas.
- Setelah pulse, pin ditahan di level OFF (HIGH) sebagai output; ini normal,
  bukan dilepas ke input.
- Jangan menahan relay ON untuk “melihat apakah bekerja” tanpa pengawasan.

Jejak relay di Pi: `/tmp/otlab_relay_trace.log` mencatat setiap `set_relay`
(nama, on/off, durasi), `auto_off`, dan `release_relay` dengan timestamp —
dipakai untuk memastikan perintah dan durasi yang benar-benar diterima agent.

### Agent testing offline

Cek `/api/test/status` dan `/api/status`. Penyebab umum:

- `devices.json` invalid (pin duplikat/di luar 0–27);
- venv `/home/lab/ot-lab/.venv` tidak ada;
- `RPi.GPIO`, `hx711`, atau `mfrc522` tidak terpasang di venv;
- upload SSH gagal;
- port/uptime Pi bermasalah.

Jangan menambal dengan membuat agent permanen di Pi; server mengelola upload
dan lifecycle.

### GPIO kosong / beku

- `pinctrl` dan `gpioinfo` harus ada di Pi.
- Jika SSH putus, cache GPIO tetap disajikan dengan `age_s`; banner harus
  menunjukkan reconnecting.
- Jangan menganggap pin `free` pasti kosong secara fisik; lihat
  [HARDWARE.md](HARDWARE.md).

### Dashboard offline

- Cek Pi menyala dan SSH dapat dijangkau.
- Cek `ssh/.env` tanpa mencetak nilainya.
- Server mencoba key dulu; jika key tidak authorized, fallback password.
- Port 8787 bentrok: `set PORT=8790 && py -3 server.py`.
- `BrokenPipeError: [Errno 32] Broken pipe` berulang + log Pi penuh
  `Failed password`: server memakai `C:\Windows\System32\OpenSSH\ssh.exe`
  (jalur `start.bat` dari Explorer), yang tidak bisa menjalankan askpass
  `#!/bin/sh` (`CreateProcessW failed error:193`). Key ber-passphrase tidak
  pernah terbuka, lalu fallback password memakai passphrase → ditolak dan
  `PerSourcePenalties` memblokir PC. Server sekarang otomatis memilih ssh dari
  Git (`…\Git\usr\bin\ssh.exe`); startup log mencetak baris `SSH: …`. Paksa
  manual dengan `set SSH_BIN=C:\Program Files\Git\usr\bin\ssh.exe`.

### UI masih menampilkan kode lama

File statis memakai `Cache-Control: no-cache`, tetapi browser kadang tetap
memakai cache. Hard refresh `Ctrl+F5`. Jika mengubah HTML/JS, pastikan server
tidak perlu restart; cukup refresh.

### Login RFID tidak membuka dashboard

- Pastikan startup log menampilkan `Login RFID: aktif (N akun)`. Jika `0 akun`,
  isi `auth.json` dengan UID admin lalu restart (seed hanya saat tabel kosong).
- `Kartu belum terdaftar` → login sebagai Admin, buka menu **Akun**, scan kartu
  user tersebut, isi nama/email/role, lalu daftarkan.
- `Akun nonaktif` → admin harus mengaktifkan kembali lewat menu Akun.
- `Reader RFID tidak siap` berarti agent GPIO/RC522 offline; cek bagian agent
  testing dan wiring SPI.
- Sesi disimpan di memori: restart server membuat semua pengguna harus tap
  ulang. Perubahan role/nonaktif berlaku langsung tanpa menunggu sesi habis.
- Tidak ada admin yang bisa login: stop server, hapus `data/users.db` (biarkan
  `auth.json`), start lagi untuk seed admin dari `auth.json`.

## 7. Kalibrasi loadcell (prosedur aman)

1. Kosongkan wadah; tunggu stabil; baca raw lewat endpoint.
2. Isi air dengan volume diketahui (misalnya 243 mL); baca raw lagi.
3. Hitung `offset = raw_empty` dan
   `scale_factor = (raw_full - raw_empty) / V_ml`.
4. Tulis JSON dengan `dt_pin`, `sck_pin`, `offset`, `scale_factor`,
   `capacity_ml`.
5. Baca ulang; cocokkan volume.
6. Simpan backup file lama.

Jangan mengubah `capacity_ml` untuk “memperbaiki” pembacaan berat; capacity
hanya batas tampilan/peringatan.

## 8. Backup dan data

- Database metrik: `data/monitor.db` (WAL); retensi 90 hari, sampel 15 detik.
- Database log: `data/logs.db` (WAL); retensi 180 hari (env
  `LOG_RETENTION_DAYS`). Hapus file ini saat server berhenti untuk mereset log.
- Database akun: `data/users.db` (WAL); berisi UID, nama, email, role. Backup
  file ini; jangan diedit saat server berjalan.
- Backup saat server berhenti, atau pakai salinan SQLite yang konsisten.
- Kalibrasi: `/home/lab/ot-lab/hx711_calibration.json` dan `.bak`.
- Jangan commit `data/`, `ssh/`, atau `auth.json`.

## 9. Snapshot operasional (2026-12-07)

- Dashboard/agent berjalan; URL http://127.0.0.1:8787.
- Loadcell 243 mL / 1000 mL.
- Buzzer OFF (GPIO18 HIGH); relay pin input.
- Temuan yang sudah diperbaiki: polaritas buzzer, kapasitas/offset loadcell,
  inversi level relay, pelepasan pin relay, dan hitungan GPIO mapping.

Lihat [CHANGELOG.md](CHANGELOG.md) untuk kronologi.
