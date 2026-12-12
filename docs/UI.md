# UI dan Frontend

Frontend adalah HTML/CSS/JavaScript vanilla tanpa build step, framework, CDN,
atau dependency eksternal. Semua grafik digambar di canvas.

## 1. File

| File | Fungsi |
|---|---|
| `static/index.html` | Struktur topbar, nav, tiga view, semua card |
| `static/app.js` | State, SSE, chart, semua render + event listener |
| `static/style.css` | Theme, layout, responsive |
| `static/favicon.svg` | Ikon |

Halaman di-serve langsung oleh `server.py`; tidak ada bundling.

## 2. Lima view

Nav di topbar:

- **Ringkasan** — default; hash kosong.
- **GPIO** — hash `#gpio`.
- **Testing** — hash `#testing`; hanya role yang punya izin `testing`.
- **Log** — hash `#log`; hanya role dengan izin `logs`.
- **Akun** — hash `#users`; hanya role dengan izin `users`.

Tombol nav yang tidak diizinkan disembunyikan oleh `applyAuthUI()`. Jika hash
menunjuk view terlarang, `setView()` jatuh ke Ringkasan dan membersihkan hash.

`setView(view, updateHash)`:

1. toggle `.hidden` pada `#view-overview`, `#view-gpio`, `#view-testing`, `#view-log`, `#view-users`;
2. set tombol nav `.active`;
3. start/stop polling GPIO, testing, atau log;
4. update `history.replaceState` hash;
5. jika kembali ke Ringkasan, jadwalkan draw ulang;
6. jika meninggalkan Testing, kirim `all_off` (keepalive).

Jangan menambah view baru tanpa menangani start/stop polling dan hash.

## 2b. Login RFID

- Overlay `#login-gate` tampil sebelum dashboard diinisialisasi jika
  `/api/auth/status` mengembalikan `enabled: true, authenticated: false`.
- Polling `POST /api/auth/rfid` berjalan berurutan; satu request bisa 5 detik,
  jeda 600 ms setelah respons. Spinner menyala selama request.
- UID cocok → cookie `pi_session`, gate hilang, `initDashboard()` dipanggil.
- Respons login berisi `user` dan `permissions`; `applyAuthUI()` menampilkan
  chip nama/role dan menyembunyikan nav yang tidak diizinkan.
- Sesi habis saat dashboard terbuka: fetch 401 memunculkan gate lagi; login
  berikutnya reload halaman agar state bersih.
- Tombol `#logout-btn` memanggil `/api/auth/logout` lalu reload.
- Jangan menaruh UID/nama/email/role di HTML/JS; akun hanya di
  `data/users.db` dan dikelola lewat API `/api/users*`.

## 3. State global

`const S` di awal `app.js` adalah satu-satunya state UI:

| Field | Arti |
|---|---|
| `latest` | payload collector terakhir |
| `ticks` | buffer 120 detik untuk chart |
| `status`, `statusError` | status koneksi |
| `summary`, `history`, `historyHours` | data capacity/history |
| `view` | `overview` / `gpio` / `testing` |
| `gpio`, `gpioTimer`, `selectedPhys`, `pinFilter` | state GPIO |
| `testConfig`, `testStatus` | mapping + status agent |
| `testTimer`, `testTempTimer`, `testLoadTimer`, `testLoadStart` | timer testing |
| `testBusy` | lock operasi manual/otomatis |
| `testRelayActiveLow` | polaritas relay dari server |
| `testRelayUntil` | deadline hitung mundur pulse relay per nama |

State tidak disimpan ke localStorage; reload mengembalikan default.

## 4. Koneksi dan render Ringkasan

- `connect()` membuat `EventSource("/api/stream")`.
- Event `hello`/`tick` memanggil handler data; `status` memperbarui banner.
- `onerror` menampilkan status reconnecting; EventSource mencoba lagi.
- `loadSummary()` dan `loadHistory()` dimuat saat start (retry 6/20/40 detik),
  lalu setiap 60 detik selama tab terlihat.
- Buffer `S.ticks` menyimpan maksimal 900 tick; chart live hanya menggambar
  jendela 120 detik.
- Chart live: CPU+RAM, suhu, network RX/TX, disk I/O. Chart history: CPU+RAM
  dan disk used %. Skala suhu 0–100 °C dan threshold 80 °C.
- `renderSummary()` menampilkan disk, peak RAM, CPU p95, suhu max, OOM,
  throttle.
- `renderProcs()` mendukung mode CPU/RAM.

## 5. GPIO

### Data

`loadGpio()` fetch `/api/gpio` (`cache: no-store`) setiap 3 detik hanya saat
view GPIO aktif. Server meng-cache snapshot dari collector setiap 5 detik.

`renderGpio()`:

- `updateGpioStats()` — kartu statistik;
- `renderBoard()` — 2×20 tombol pin;
- `renderPinDetail()` — detail pin terpilih;
- `renderDevices()` — driver terdeteksi;
- `renderConfig()` — bus, overlay, HAT, catatan internal;
- `renderPinTable()` — tabel semua pin + filter.

### Status tampilan

Fungsi penting:

- `pinAssignment(p)` — cari `p.bcm` di `S.gpio.assignments`.
- `pinDisplayState(p)` — `used` / `assigned` / `free` / `power` / `ground`.
- `pinStatusText()` — label Indonesia.
- `pinStatusClass()` / `pinTagClass()` — warna.

Aturan:

- `used` → **Dipakai** (biru).
- `assigned` (ada di devices.json, belum used) → **Terpasang** (violet).
- `free` tanpa mapping → **Bebas** (teal).
- Power/GND → kuning/abu.

Jangan memakai `p.status` mentah untuk warna pin; selalu lewat
`pinDisplayState()` agar mapping tidak hilang.

### Hitungan

`updateGpioStats()` menghitung ulang:

```text
usedPins      = pin dengan status "used"
assignedIdle  = pin yang tidak used tapi ada di assignments
freePins      = pin "free" dan tidak ada di assignments
Pin dipakai   = usedPins + assignedIdle
Pin bebas     = freePins
```

Subtitle top card menampilkan `X diklaim · Y terpasang`; kartu perangkat
menampilkan jumlah grup `devices.json` dan jumlah pin mapping. Jangan
menampilkan `counts.free` mentah sebagai "Pin bebas" karena akan salah saat
mapping aktif.

## 6. Testing

### Render

- `loadTestConfig()` → `/api/test/config`, mengisi `S.testConfig`, mapping,
  source label, dan polaritas relay.
- `loadTestStatus(force)` → `/api/test/status`; jika `testBusy` dan tidak
  force, poll dilewati.
- `renderTestLists()` membuat baris LED/relay/tombol dari `S.testStatus`.
- `renderTestMapping()` membuat chip grup perangkat dari `devices.json`.
- `setTestAgent()` menampilkan pill Agent online/offline.
- `setTestMsg()` menampilkan pesan status aksi.

### Polling

`startTestPolling()`:

- `loadTestConfig()`;
- `loadTestStatus(true)`;
- `readTemperature()` langsung;
- status interval 1 detik (kecuali tab hidden);
- suhu interval 5 detik;
- loadcell pertama setelah 3 detik, lalu interval 5 detik.

Loadcell dan suhu sengaja diberi offset agar tidak saling mengunci.
`stopTestPolling()` membersihkan semua timer.

### Aksi manual

`postTestJSON()` mengirim POST JSON. `testAction()`:

- jika `S.testBusy`, tunggu maksimal 3 detik (`waitForTestIdle`);
- set `testBusy`;
- kirim `/api/test/action`;
- tampilkan pesan sukses/gagal;
- `loadTestStatus(true)` setelah selesai.

`readRfid()`:

- disable tombol;
- tunggu idle maksimal 5 detik;
- panggil `/api/test/read` sensor `rfid`;
- render UID/firmware atau timeout;
- enable tombol kembali.

Jangan menghapus antrean `waitForTestIdle`; tanpa itu klik manual bisa hilang
saat sensor otomatis sedang membaca.

### Kontrol dan safety

- LED: tombol ON/OFF per channel, event delegation `#led-list`.
- Relay: Pulse 20 detik + `window.confirm`, dengan hitung mundur di kolom
  status (`S.testRelayUntil`, ikut polling 1 detik), OFF per relay. Hitung
  mundur baru dimulai setelah POST sukses (relay benar-benar ON), jadi angka
  20 tampil bersamaan dengan klik relay. Pesan status menyertakan durasi
  request (`· N ms`) untuk mendiagnosis jeda.
- Aksi manual (relay/LED/buzzer/all-off) dikirim dengan `fast: true`: tidak
  menunggu `S.testBusy` dari pembacaan sensor (yang bisa sampai 3 detik).
- Buzzer: 0,4 dtk, 1,5 dtk, OFF. Hardware aktif LOW; hint UI harus konsisten.
- Tombol: status live + reset hitungan.
- RFID: baca 5 detik.
- Loadcell: RAW, gram, mL, catatan `volume / kapasitas`.
- Thermometer: suhu dan sensor ID.
- All-off: tombol danger di header Testing.
- `beforeunload` dan keluar view Testing memanggil `sendAllOffKeepalive()`.
- Jika agent offline, jangan biarkan tombol terlihat seolah berhasil; pesan
  error dari API harus tampil.

## 6b. Log

- Filter: kategori, level, rentang (1 jam–semua), dan pencarian bebas dengan
  debounce 350 ms.
- `loadLogs()` memanggil GET `/api/logs` dengan `limit` dari state; hasil
  dirender ke `#log-body`, detail JSON ditampilkan di bawah pesan.
- Polling 8 detik hanya saat view Log aktif dan tab terlihat.
- "Muat lebih banyak" menambah limit 100; "Ekspor CSV" mengunduh
  `/api/logs/export.csv` dengan filter aktif.
- Badge level: info (teal), warn (amber), error (red). Di ≤760 px kolom aktor
  dan IP disembunyikan.

## 6c. Akun

- Hanya admin; nav Akun muncul dari `permissions.users`.
- Form: UID read-only + **Scan kartu** (`POST /api/users/scan`), nama, email,
  role. Hasil scan berupa token sekali pakai (5 menit).
- **Daftarkan akun** mengirim `POST /api/users` dengan token scan.
- **Edit** mengisi form dan menyembunyikan tombol scan; simpan lewat
  `POST /api/users/update`. **Batal** mengembalikan mode daftar.
- **Nonaktifkan/Aktifkan** memanggil update dengan `active` dibalik.
- Daftar dirender dari `GET /api/users`: nama, email, role, UID, status,
  login terakhir, aksi. Role badge: observer biru, tester amber, admin teal.
- Setelah mengubah akun sendiri, halaman reload agar sesi dan nav sinkron.

## 7. Responsive

Breakpoint utama:

| Lebar | Perilaku |
|---|---|
| ≤1180 px | grid kartu menyesuaikan; testing card span 6 |
| ≤900 px | topbar wrap, nav pindah baris, GPIO head vertikal, board pin lebih kecil |
| ≤700 px | testing card menjadi satu kolom penuh |
| ≤560 px | gauge 1 kolom, chip uptime/freq disembunyikan, board card head vertikal, legend full width |

Target verifikasi: `document.documentElement.scrollWidth <= innerWidth` pada
390, 1024, dan 1440 px. Jangan menambah elemen lebar tetap yang membuat
horizontal scroll.

## 8. Menambah perangkat/aksi baru

1. Tambah pin/nama di `devices.json`; pastikan tidak ada duplikat.
2. Tambah command di `gpio_agent.py` (`handle()` + fungsi baru).
3. Tambah validasi/wrapper di `server.py` (`perform_test_action` atau
   `perform_test_read`).
4. Tambah kontrol di `index.html` + listener/render di `app.js`.
5. Update `docs/HARDWARE.md` dan `docs/API.md`.
6. Restart server, hard refresh browser, uji API dan UI.

Untuk sensor baru yang dibaca otomatis, tambahkan timer terpisah dan hormati
`S.testBusy`; jangan memblokir polling status.

## 9. Aturan UI

- Semua teks UI berbahasa Indonesia; token teknis (CPU, RAM, GPIO, LED,
  RFID, HX711) tetap.
- Tidak ada alert kecuali konfirmasi relay.
- Angka yang tidak tersedia ditampilkan `—`, bukan 0 atau angka palsu.
- Jangan menampilkan status "ok" untuk data yang belum pernah diterima.
- Jangan menaruh kredensial atau path secret di UI.
- Pertahankan dark theme dan aksesibilitas tombol (title/label).
