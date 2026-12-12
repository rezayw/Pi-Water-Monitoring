# Dokumentasi Pi Capacity Monitor

Dokumentasi lengkap untuk dashboard monitoring, GPIO, dan testing perangkat
Raspberry Pi 4 `lab`.

## Mulai dari mana?

| Dokumen | Isi | Kapan dibaca |
|---|---|---|
| [AGENT-GUIDE.md](AGENT-GUIDE.md) | Aturan vibe coding, peta file, invariant, definition of done | Sebelum mengubah kode |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Komponen, alur data, protokol SSH/JSON-line, database | Saat mengubah arsitektur |
| [HARDWARE.md](HARDWARE.md) | Peta 40-pin, polaritas, relay, buzzer, loadcell, RFID | Sebelum menyentuh GPIO |
| [API.md](API.md) | Kontrak endpoint, payload, response, error | Saat mengubah API/UI |
| [UI.md](UI.md) | View, state, polling, rendering, responsive | Saat mengubah tampilan |
| [OPERATIONS.md](OPERATIONS.md) | Start/restart, konfigurasi, verifikasi, troubleshooting | Saat menjalankan/debug |
| [CHANGELOG.md](CHANGELOG.md) | Riwayat fitur dan bug yang sudah diperbaiki | Saat mencari konteks bug |

## Apa yang sedang berjalan?

- Dashboard: http://127.0.0.1:8787
- Server: `server.py` (Python stdlib, Windows)
- Target: Raspberry Pi 4 `lab` — LAN 192.168.1.50 / ZeroTier 10.147.20.50 (aktif: LAN) lewat SSH
- Mode testing: agent GPIO dikirim ke Pi saat server start
- Login: RFID RC522, akun + role di `data/users.db` (Observer/Tester/Admin)
- Database: `data/monitor.db` (metrik) + `data/logs.db` (log) + `data/users.db` (akun)

## Snapshot terverifikasi (2026-12-07)

- Collector online, SSE 1 detik, history 15 detik, retensi 90 hari.
- Pi 4 Model B Rev 1.1, 4 core, RAM 4 GB.
- GPIO header: 22 dipakai, 6 bebas (GP0/1/2/3/14/15), 7 grup perangkat.
- DS18B20 GP4 terbaca ±25 °C.
- Loadcell: kapasitas **1000 mL**, terbaca **±243 mL** pada snapshot ini.
- Buzzer GP18 **aktif LOW**; OFF = HIGH. Buzzer yang terus berbunyi sudah
  diperbaiki dengan `active_high: false`.
- Relay aktif LOW di board ini (LOW = ON, diverifikasi dengan beban pompa);
  pin ditahan HIGH (OFF) setelah pulse.
- Akun & role: `data/users.db`; seed Admin dari `auth.json`; role Observer,
  Tester, Admin dengan izin server-side.
- RFID RC522 firmware `0x92`; pembacaan tanpa kartu timeout 5 detik.

Angka sensor dan isi wadah bisa berubah; kalibrasi loadcell dan hasil
pembacaan adalah state runtime, bukan konstanta dokumen.

## Prinsip dokumentasi

- Dokumen ini menjelaskan **perilaku yang benar**, bukan sekadar daftar file.
- Setiap bug yang sudah diperbaiki dicatat di [CHANGELOG.md](CHANGELOG.md)
  supaya tidak diperbaiki dengan cara yang salah lagi.
- Jika mengubah kontrak API, pin, atau polaritas, update dokumen terkait dalam
  commit/perubahan yang sama.
- Jangan menulis kredensial, passphrase, token, atau isi `ssh/.env`.
