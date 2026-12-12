# Panduan Vibe Coding — Pi Capacity Monitor

Dokumen ini adalah titik masuk untuk siapa pun (termasuk AI) yang akan
melakukan vibe coding di proyek ini. Baca dokumen ini dulu, lalu buka dokumen
rinci di folder `docs/`.

## Proyek ini apa?

Dashboard monitoring realtime + capacity planning untuk Raspberry Pi 4
`lab` (LAN 192.168.1.50 / ZeroTier 10.147.20.50), plus dua menu operasional:

- **Ringkasan** — metrik CPU/RAM/disk/suhu, grafik realtime, riwayat, forecast.
- **GPIO** — peta 40-pin, status pin, consumer/driver, bus, overlay.
- **Testing** — LED, relay, buzzer, tombol, RFID RC522, loadcell HX711, dan
  DS18B20 dari browser.

Server berjalan di Windows dan mengambil data Pi lewat SSH. Tidak ada agent
yang perlu di-install permanen di Pi; script dikirim saat server start.

## Baca ini sebelum mengubah kode

1. `docs/ARCHITECTURE.md` — komponen, alur data, protokol SSH/JSON-line.
2. `docs/HARDWARE.md` — pin, polaritas, kalibrasi loadcell, aturan safety.
3. `docs/API.md` — kontrak endpoint; jangan ubah bentuk response tanpa update UI.
4. `docs/UI.md` — struktur view, state, polling, dan perilaku testing.
5. `docs/OPERATIONS.md` — cara start/restart, verifikasi, troubleshooting.
6. `docs/CHANGELOG.md` — bug yang sudah pernah terjadi dan perbaikannya.

## Aturan keras

- **Jangan pernah** mencetak, menyalin, atau menuliskan isi `ssh/.env` ke log,
  dokumen, argumen command, database, atau browser. File itu hanya dibaca
  runtime oleh server.
- **Login RFID & role:** akun disimpan di `data/users.db` (`userstore.py`),
  `auth.json` hanya bootstrap admin. Jangan hard-code UID, nama, email, atau
  role di HTML/JS. Izin per prefix: `/api/test/*` → `testing`, `/api/logs*` →
  `logs`, `/api/users*` → `users`; jangan menambah endpoint tanpa pemeriksaan
  izin. Registrasi akun wajib memakai `scan_token` sekali pakai (5 menit),
  jangan menerima UID mentah dari body.
- **Log:** tulis lewat `log_event()` ke `data/logs.db`; jangan pernah mencatat
  password, passphrase, atau token sesi. Level hanya `info`/`warn`/`error`,
  kategori `auth`/`server`/`connection`/`hardware`/`user`/`other`. Jangan log
  polling sensor atau percobaan kartu kosong — itu membanjiri database.
- **Jangan mengarang pin atau polaritas.** Sumber kebenaran pin adalah
  `devices.json`. Polaritas harus diverifikasi ke hardware; lihat
  `docs/HARDWARE.md`.
- **Relay:** aktifkan hanya dengan konfirmasi, pulse singkat, lalu tahan pin di
  level OFF setelah auto-off (`relay_release_to_input: false`). Jangan melepas
  pin ke input pada board ini: input mengambang bisa menyalakan relay. Jangan
  pernah menahan relay dalam keadaan ON tanpa pengawasan.
- **Buzzer:** perangkat saat ini **aktif LOW**. OFF = GPIO HIGH. Jangan
  membalik `active_high` tanpa mengecek hardware; bug “buzzer berbunyi terus”
  pernah terjadi karena flag ini salah.
- **Semua output OFF** harus tetap berlaku saat tombol all-off ditekan, saat
  meninggalkan menu Testing, dan saat halaman ditutup.
- **Jangan menambah dependency eksternal** ke UI; project ini sengaja memakai
  HTML/CSS/JS vanilla dan canvas.
- **Jangan mengubah API GET menjadi POST** atau sebaliknya. Kontrak saat ini:
  - GET: `/api/status`, `/api/stream`, `/api/summary`, `/api/gpio`,
    `/api/history`, `/api/test/config`, `/api/test/status`,
    `/api/auth/status`, `/api/logs`, `/api/logs/export.csv`, `/api/users`
  - POST JSON: `/api/test/action`, `/api/test/read`, `/api/auth/rfid`,
    `/api/auth/logout`, `/api/users/scan`, `/api/users`, `/api/users/update`
- **Jangan binding ke 0.0.0.0** secara default. Dashboard didesain untuk
  `127.0.0.1`; jika diekspos ke LAN, pastikan login RFID aktif dan akun
  dikelola lewat menu Akun. Origin POST harus cocok dengan Host.request.
- Setelah mengubah `devices.json`, `server.py`, atau `gpio_agent.py`, restart
  server (`restart.bat` atau Ctrl+C lalu `start.bat`). Setelah mengubah file
  statis, hard refresh browser.
- Setiap perubahan perilaku harus diuji dengan endpoint nyata dan browser;
  jangan mengklaim perangkat fisik bekerja hanya dari response API.

## Arsitektur singkat

```
Browser
  |  HTTP + SSE (1 Hz)
  v
server.py  (Windows, stdlib, 127.0.0.1:8787)
  |-- SSH channel 1: collector_pi.py (stdin script, JSON line/detik)
  |-- SSH channel 2: gpio_agent.py (stdin/stdout JSON command/response)
  |-- SQLite: data/monitor.db (sampel 15 detik, retensi 90 hari)
  |-- static/: index.html + app.js + style.css
  v
Raspberry Pi 4 (lab)
  |-- /proc, /sys, vcgencmd, pinctrl, gpioinfo
  |-- RPi.GPIO untuk LED/relay/buzzer/tombol
  |-- HX711, MFRC522, DS18B20
```

Tidak ada socket TCP agent. `GPIOAgent` menjalankan script di Pi lewat SSH dan
berkomunikasi dengan **JSON per baris** melalui stdin/stdout.

## Di mana mengubah apa?

| Kebutuhan | File |
|---|---|
| Metrik baru dari Pi | `collector_pi.py`, lalu render di `static/app.js` |
| Endpoint/HTTP/DB/forecast | `server.py` + `docs/API.md` |
| Pin/nama/polaritas perangkat | `devices.json` + `docs/HARDWARE.md` |
| Perilaku aktuator/sensor | `gpio_agent.py` + `docs/ARCHITECTURE.md` |
| Log aktivitas / audit | `logstore.py`, `server.py`, menu Log di `static/` |
| UID RFID / login | `auth.json` (bootstrap), `userstore.py`, `data/users.db`, gate di `static/app.js` |
| Akun & role | `userstore.py`, `server.py` (`/api/users*`), view Akun di `static/` |
| Tampilan/UX | `static/index.html`, `static/app.js`, `static/style.css` |
| Start/restart/troubleshooting | `start.bat`, `docs/OPERATIONS.md` |

## Perintah penting

```sh
# jalankan
py -3 server.py          # atau start.bat

# cek sintaks
node --check static/app.js
python -m py_compile server.py gpio_agent.py collector_pi.py

# status server
curl -s http://127.0.0.1:8787/api/status
curl -s http://127.0.0.1:8787/api/test/status

# loadcell saat ini
curl -s -X POST http://127.0.0.1:8787/api/test/read \
  -H 'Content-Type: application/json' -d '{"sensor":"loadcell"}'
```

Gunakan `python`/`py -3` di Windows; shell default project ini adalah
git-bash/MSYS, jadi jangan memakai built-in PowerShell.

## Hardware saat ini (snapshot 2026-12-07)

- Pi 4 Model B Rev 1.1, 4 core, RAM 4 GB, hostname `lab`.
- LED: GREEN GP12, YELLOW GP13, RED GP19, WHITE GP26.
- Relay: K1 GP16, K2 GP20, K3 GP21, K4 GP24; board ini **aktif LOW**
  (LOW = ON, HIGH = OFF) dan pin ditahan OFF setelah pulse.
- Buzzer: GP18, **aktif LOW** (`active_high: false`).
- Tombol: START GP17, STOP GP27, EMERGENCY GP22, RESET GP23; aktif LOW.
- HX711: DT GP5, SCK GP6.
- RFID RC522: SPI0 CE0/GP8, RST GP25.
- DS18B20: GP4, 1-Wire.
- Loadcell: kapasitas 1000 mL, kalibrasi offset 433018.0, scale 74.04;
  snapshot isi 243 mL.
- 22 pin header dipakai (17 mapping + 5 SPI0), 6 pin bebas:
  GP0, GP1, GP2, GP3, GP14, GP15.

## Definition of done

- [ ] `node --check static/app.js` dan `py_compile` lulus.
- [ ] `/api/status` online; `/api/test/status` agent online.
- [ ] Role matrix diuji: observer ditolak testing/log/users, tester ditolak
      log/users, admin boleh semua.
- [ ] Login kartu terdaftar, kartu tak dikenal, dan akun nonaktif berperilaku
      benar; registrasi memakai scan token dan admin terakhir tidak bisa
      diturunkan.
- [ ] Aksi yang diubah diuji lewat API dan UI.
- [ ] Loading state, error state, dan empty state tidak rusak.
- [ ] Tidak ada overflow horizontal di 390/1024/1440 px.
- [ ] Output dimatikan setelah tes; relay OFF tertahan (bukan input); buzzer OFF.
- [ ] VCC modul relay di 5V (pin 2/4) dan polaritas diverifikasi dengan beban.
- [ ] Dokumen di `docs/` diperbarui bila kontrak/perilaku berubah.
