# Changelog dan Catatan Perbaikan

Catatan ini fokus pada perubahan yang memengaruhi perilaku hardware, API, dan
cara kerja dashboard. Tanggal memakai waktu lokal proyek.

## 2026-12-12 — Relay aktif LOW + pulse 20 detik dengan hitung mundur

- Polaritas relay diverifikasi ulang dengan beban pompa: board ini **aktif
  LOW** (GPIO LOW = pompa jalan, HIGH = berhenti). Kesimpulan awal "aktif
  HIGH" salah karena bunyi klik juga muncul saat kontak lepas, bukan hanya
  saat menempel. `devices.json` memakai `"relay_active_low": true`.
- Modul relay wajib disuplai 5V di VCC (pin fisik 2/4): dengan 3.3V koil
  hanya menarik ~2 detik lalu lepas dan COM–NO tidak pernah menutup. Setelah
  VCC dipindah ke pin 2, pompa berjalan penuh.
- `relay_release_to_input: false`: pin ditahan di level OFF (HIGH) sebagai
  output. Agent sekarang juga men-drive semua pin relay ke OFF saat start dan
  sesudah `GPIO.cleanup()`, karena cleanup mengembalikan pin ke input dan
  kondisi mengambang sempat membuat pompa menyala terus setelah restart.
- Tombol **Pulse** di kartu Relay sekarang 20 detik, bukan 1 detik, dan
  menampilkan hitung mundur `ON Ns` di kolom status (state `testRelayUntil`,
  diperbarui oleh polling 1 detik). `OFF` membatalkan hitung mundur.
- Batas durasi relay dinaikkan: server `50–20000 ms`, agent
  `set_relay` maksimum 20 detik.
- `testAction()` sekarang mengembalikan status berhasil/gagal agar hitung
  mundur hanya dimulai saat perintah benar-benar diterima.
- Respons klik relay diperbaiki: pembaca stdin agent tidak lagi memblokir.
  Perintah output dijawab di thread sendiri, perintah sensor masuk satu
  worker serial (HX711 ~450 ms, DS18B20 ~790 ms). Uji harness dengan sensor
  tiruan 1,9 detik: respons relay turun dari 2302 ms menjadi 301 ms. Respons
  juga ditulis ke stdout asli (bukan `sys.stdout`) agar tidak terbelokkan
  `redirect_stdout` library sensor. UI tidak lagi menunggu lock sensor
  (`fast: true`) dan langsung menampilkan ON + hitung mundur.
- Hitung mundur relay sekarang dimulai setelah POST sukses (saat relay ON),
  bukan saat tombol diklik, supaya angka 20 tidak tampil mendahului relay.
  Pesan status menampilkan durasi request (`· N ms`) untuk diagnosis.

## 2026-12-08 — Akun, role, dan registrasi RFID

- Akun disimpan di `data/users.db` (`userstore.py`): UID unik, nama, email,
  role, active, last_login.
- Role **Observer**, **Tester**, **Admin** dengan izin server-side per prefix
  API (`testing`, `logs`, `users`) dan nav UI yang mengikuti izin.
- Registrasi oleh admin memakai scan kartu (token 5 menit, sekali pakai) +
  nama, email, role. Menu **Akun** untuk daftar, edit, aktif/nonaktif.
- Sesi menyimpan `user_id` dan memuat ulang user tiap request, sehingga
  demosi/nonaktif langsung berlaku.
- Admin terakhir yang aktif tidak bisa diturunkan/dinonaktifkan.
- `auth.json` kini hanya bootstrap: saat tabel users kosong, UID-nya dibuat
  sebagai Admin.
- Log kategori `user` untuk pembuatan dan perubahan akun.

## 2026-12-08 — Database log + menu Log

- Menambahkan `logstore.py` dan `data/logs.db` (SQLite WAL, tabel `logs`,
  retensi default 180 hari).
- Mencatat login RFID berhasil/ditolak, logout, transisi collector/agent,
  aksi hardware di menu Testing, dan lifecycle server.
- API `GET /api/logs` (filter kategori/level/rentang/pencarian + pagination)
  dan `GET /api/logs/export.csv` (maks 10.000 baris); keduanya butuh sesi RFID.
- Menu **Log** di dashboard: filter, pencarian, muat lebih banyak, ekspor CSV.

## 2026-12-07 — Login RFID + single instance

- Menambahkan gate login RFID di UI dan endpoint `/api/auth/status`,
  `/api/auth/rfid`, `/api/auth/logout`.
- UID diizinkan disimpan di `auth.json` (sesi 12 jam); semua `/api/*` lain
  menolak tanpa cookie sesi.
- Sesi disimpan di memori dan hilang saat server restart; hapus `auth.json`
  untuk menonaktifkan gate.
- Server memakai `allow_reuse_address = False`, jadi instance kedua tidak bisa
  bind port 8787 dan menimbulkan dua collector.
- `restart.bat` baru: menghentikan listener + ssh sisa, lalu menyalakan server.

## 2026-12-07 — Koneksi via ZeroTier + perbaikan reconnect

**Latar:** dashboard hanya dikonfigurasi ke IP LAN `192.168.1.50`, sementara PC
mengakses Pi lewat ZeroTier `10.147.20.50`.

- `ssh/.env` memakai `lab@10.147.20.50` (backup LAN: `ssh/.env.bak.lan`).
  Ganti baris `host` untuk kembali ke LAN.
- `ConnectTimeout` SSH 10 → 30 detik dan timeout upload agent 25 → 45 detik,
  agar handshake tidak gagal di jalur dengan latency tinggi.
- Collector dan agent GPIO menutup pipe serta mematikan proses ssh yang gagal
  di blok `finally`. Sebelumnya reconnect saat link buruk meninggalkan proses
  dan handle sampai `subprocess.Popen` gagal dengan `OSError: [Errno 22]`.

## 2026-12-07 — Dokumentasi lengkap

- Menambahkan `docs/`:
  - `AGENT-GUIDE.md` — panduan vibe coding dan invariant.
  - `ARCHITECTURE.md` — komponen, protokol SSH/JSON-line, database.
  - `HARDWARE.md` — peta 40-pin, polaritas, kalibrasi, safety.
  - `API.md` — kontrak endpoint dan payload.
  - `UI.md` — view, state, polling, responsive.
  - `OPERATIONS.md` — start/restart, verifikasi, troubleshooting.
- Memperbaiki dokumentasi yang salah: agent testing **bukan** socket TCP;
  komunikasi memakai stdin/stdout JSON per baris. Endpoint config/status
  adalah GET, bukan POST.
- Menambahkan dokumentasi capacity 1000 mL dan kalibrasi loadcell.

## 2026-12-07 — Perbaikan buzzer aktif LOW

**Gejala:** buzzer berbunyi terus setelah testing, tidak mengikuti durasi
0,4/1,5 detik, dan tombol OFF tidak mematikan.

**Penyebab:** `devices.json` menganggap buzzer aktif HIGH, sedangkan hardware
aktif LOW.

- Level “OFF” (LOW) justru menyalakan buzzer.
- Level “ON” (HIGH) mematikan buzzer sementara.
- Timer auto-off menulis LOW lagi, sehingga bunyi berlanjut.
- OFF juga menulis LOW, sehingga tampak tidak berfungsi.

**Perbaikan:**

- `devices.json`: `"buzzer": {"pin": 18, "active_high": false}`.
- GPIO18 dalam kondisi diam = HIGH.
- Beep 0,4/1,5 detik = LOW lalu HIGH.
- OFF, all-off, cleanup, dan auto-off = HIGH.
- Hint UI diubah menjadi “GPIO18 · aktif LOW · auto-off”.

**Verifikasi:**

- ON 1500 ms lalu OFF → pin GPIO18 HIGH, status `buzzer=false`.
- UI beep 0,4 detik → status ON lalu off.
- Semua output OFF → buzzer mati.

## 2026-12-07 — Loadcell 1000 mL dan kalibrasi ulang

**Gejala:** kapasitas terbaca 250 mL dan volume terbaca ±423 mL padahal isi
aktual 243 mL.

**Perbaikan:**

- `capacity_ml` diubah 250 → 1000.
- Offset dikalibrasi ulang agar titik 243 mL terbaca 243 mL.
- Pin kalibrasi disesuaikan dari metadata lama GPIO12/18 ke wiring aktual
  GPIO5/6.
- Scale factor tetap 74.04.

Nilai file saat ini:

```json
{
  "dt_pin": 5,
  "sck_pin": 6,
  "offset": 433018.0,
  "scale_factor": 74.04,
  "capacity_ml": 1000.0
}
```

**Verifikasi:** raw ±450.991 → grams ±242.75 → water ±242.7 mL; UI
menampilkan `243 mL / 1000 mL`.

**Catatan:** offset mengasumsikan wadah ikut ditimbang pada titik kalibrasi.
Jika wadah diganti, lakukan kalibrasi dua titik; jangan hanya mengubah
capacity.

## 2026-12-07 — Perbaikan level relay dan pelepasan pin

**Gejala/perbaikan:**

- Level ON/OFF relay sempat terbalik: `relay_off_level()` mengembalikan LOW
  untuk mode aktif LOW.
- Diperbaiki menjadi:
  - OFF = HIGH jika aktif LOW;
  - ON = LOW jika aktif LOW.
- Hanya relay target yang diinisialisasi, bukan seluruh bank relay.
- Setelah pulse/off, pin relay dilepas ke input agar polaritas yang salah
  tidak menahan beban lama.
- Mode relay tetap bisa diganti dari UI (aktif LOW/HIGH) dengan konfirmasi.

## 2026-12-07 — Menu Testing perangkat

- Agent `gpio_agent.py` di-upload otomatis saat server start.
- UI Testing untuk:
  - 4 LED (GREEN/YELLOW/RED/WHITE);
  - 4 relay (K1–K4) dengan pulse + konfirmasi;
  - buzzer 0,4/1,5 detik;
  - 4 tombol + hitungan event + reset;
  - RFID RC522 5 detik;
  - loadcell HX711 raw/gram/mL + kapasitas;
  - DS18B20 suhu.
- Polling status 1 detik; sensor lambat 5 detik; aksi manual menunggu sensor
  idle agar klik tidak hilang.
- Semua output off saat keluar Testing, all-off, dan `beforeunload`.

## 2026-12-07 — GPIO mapping dan koreksi hitungan

- Menambahkan overlay `assignments` dari `devices.json` ke `/api/gpio`.
- Status pin sekarang membedakan **Dipakai**, **Terpasang**, dan **Bebas**.
- Hitungan UI menjadi gabungan pin diklaim + pin mapping:
  - 17 pin mapping + 5 pin SPI0 = 22 dipakai;
  - 6 bebas: GP0, GP1, GP2, GP3, GP14, GP15.
- Kartu “Perangkat terpasang” menampilkan 7 grup; kartu “Driver terdeteksi”
  menampilkan driver yang benar-benar dikenali.
- Jawaban atas pertanyaan “kok cuma 6 pin?”: 6 adalah pin yang diklaim driver
  sebelum mapping LED/tombol/relay/HX711/RFID dimasukkan. Dengan mapping
  lengkap, total terpakai 22 pin.

## 2026-12-07 — Dashboard awal

- Dashboard capacity planning realtime: CPU, RAM, disk, suhu, network, disk
  I/O, proses, throttle, OOM.
- SSE 1 Hz, SQLite 15 detik, retensi 90 hari.
- Forecast disk 14 hari; history 1 jam–30 hari.
- Menu GPIO: peta 40-pin, detail pin, driver, bus, overlay, filter.
- Collector dan UI tanpa dependency eksternal.
