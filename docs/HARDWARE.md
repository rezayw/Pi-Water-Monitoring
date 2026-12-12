# Hardware dan Pemetaan GPIO

Dokumen ini adalah referensi hardware untuk Raspberry Pi 4 `lab`.
Sumber kebenaran pin untuk aplikasi adalah `devices.json`; dokumen ini
menjelaskan arti dan konsekuensinya.

## 1. Identitas target

| Item | Nilai |
|---|---|
| Host SSH | `lab@10.147.20.50` (ZeroTier) / `lab@192.168.1.50` (LAN) |
| Hostname | `lab` |
| Model | Raspberry Pi 4 Model B Rev 1.1 |
| CPU | 4 core |
| RAM | 4 GB |
| OS | Linux aarch64 (kernel 6.18.60+rpt-rpi-v8) |
| Python agent | `/home/lab/ot-lab/.venv/bin/python3` |
| GPIO library | `RPi.GPIO` |
| Sensor library | `hx711`, `mfrc522` di venv yang sama |

Script collector memakai `python3` sistem; agent testing memakai venv OT Lab.
Jangan mengasumsikan keduanya sama.

## 2. Peta header 40-pin

Status per snapshot 2026-12-07. `Mapping` berarti pin ada di `devices.json`;
`Driver` berarti diklaim `pinctrl`/`gpioinfo`/output.

| Phys | BCM | Fungsi / perangkat | Status |
|---:|---:|---|---|
| 1 | — | 3V3 | Power |
| 2 | — | 5V | Power |
| 3 | 2 | bebas (opsional I2C1 SDA) | Bebas |
| 4 | — | 5V | Power |
| 5 | 3 | bebas (opsional I2C1 SCL) | Bebas |
| 6 | — | GND | Ground |
| 7 | 4 | DS18B20 1-Wire | Dipakai |
| 8 | 14 | bebas (opsional UART TX) | Bebas |
| 9 | — | GND | Ground |
| 10 | 15 | bebas (opsional UART RX) | Bebas |
| 11 | 17 | Tombol START | Mapping |
| 12 | 18 | Buzzer | Mapping |
| 13 | 27 | Tombol STOP | Mapping |
| 14 | — | GND | Ground |
| 15 | 22 | Tombol EMERGENCY | Mapping |
| 16 | 23 | Tombol RESET | Mapping |
| 17 | — | 3V3 | Power |
| 18 | 24 | Relay K4 | Mapping |
| 19 | 10 | SPI0 MOSI | Driver |
| 20 | — | GND | Ground |
| 21 | 9 | SPI0 MISO | Driver |
| 22 | 25 | RFID RST | Mapping |
| 23 | 11 | SPI0 SCLK | Driver |
| 24 | 8 | SPI0 CE0 / RFID CS | Driver |
| 25 | — | GND | Ground |
| 26 | 7 | SPI0 CE1 | Driver |
| 27 | 0 | bebas (ID EEPROM HAT) | Bebas |
| 28 | 1 | bebas (ID EEPROM HAT) | Bebas |
| 29 | 5 | HX711 DT | Mapping |
| 30 | — | GND | Ground |
| 31 | 6 | HX711 SCK | Mapping |
| 32 | 12 | LED GREEN | Mapping |
| 33 | 13 | LED YELLOW | Mapping |
| 34 | — | GND | Ground |
| 35 | 19 | LED RED | Mapping |
| 36 | 16 | Relay K1 | Mapping |
| 37 | 26 | LED WHITE | Mapping |
| 38 | 20 | Relay K2 | Mapping |
| 39 | — | GND | Ground |
| 40 | 21 | Relay K3 | Mapping |

## 3. Ringkasan pin

- Total GPIO header: 28 pin (BCM 0–27).
- Mapping `devices.json`: 17 pin.
  - 4 tombol + 4 LED + 4 relay + 1 buzzer + 2 HX711 + 1 RFID RST + 1 DS18B20.
- Pin bus SPI0: 5 pin (GP7, GP8, GP9, GP10, GP11).
- Total dipakai: **22**.
- Bebas: **6** — GP0, GP1, GP2, GP3, GP14, GP15.
- Pin daya/GND tidak dihitung sebagai GPIO.

Angka "13 diklaim · 9 terpasang" yang terlihat di UI bergantung state runtime.
Total 22 dan bebas 6 tetap; pembagian klaim/mapping bisa berubah ketika agent
mengubah pin menjadi output atau melepas relay ke input.

## 4. Polaritas perangkat

| Perangkat | Polaritas | Konfigurasi | Catatan |
|---|---|---|---|
| Tombol | Aktif LOW | `active_low: true` | Pull-up internal; tekan = LOW |
| LED | Aktif HIGH | kode `HIGH = ON` | Verifikasi fisik jika LED diganti |
| Relay | Aktif **LOW** | `relay_active_low: true` | LOW = ON, HIGH = OFF; diverifikasi dengan beban pompa 2026-12-12 |
| Buzzer | Aktif **LOW** | `buzzer.active_high: false` | LOW = bunyi, HIGH = diam |

### Relay

- Modul relay K1–K4 di board ini **aktif LOW**: GPIO LOW = koil aktif, kontak
  menutup. Pin input modul punya pull-up, jadi saat pin mengambang (input)
  relay OFF.
- Jangan menentukan polaritas dari bunyi klik. Klik juga terjadi saat relay
  lepas. Verifikasi dengan beban: pompa harus jalan ketika pin LOW.
- `relay_off_level()` = HIGH jika aktif LOW.
- `relay_on_level()` = LOW jika aktif LOW.
- Hanya relay target yang diinisialisasi, bukan semua relay sekaligus.
- Setelah pulse/off, `release_relay()` melepas pin ke input **hanya jika**
  `relay_release_to_input` bernilai true. Board ini memakai `false`: pin
  ditahan di level OFF (HIGH) sebagai output, supaya kondisi idle tidak
  bergantung pada level mengambang.
- Modul relay wajib disuplai **5V (pin fisik 2 atau 4)** dan GND (pin 6).
  Dengan 3.3V relay hanya menarik sebentar lalu lepas dan kontak tidak
  menutup (gejala: klik ~2 detik, continuity COM–NO tidak pernah nyambung).
- UI meminta konfirmasi sebelum pulse; server membatasi durasi 50–20000 ms.
  Tombol Pulse memakai 20 detik dengan hitung mundur di kartu Relay.
- Relay adalah saklar kering: kontak NO tidak mengeluarkan tegangan. Pompa
  harus disuplai lewat **5V → COM**, **NO → +pompa**, **−pompa → GND**. Tanpa
  kabel di COM, relay tetap klik tapi beban tidak mendapat arus.
- Jika relay tidak klik, cek mode logika relay di kartu Relay, lalu pulse
  pendek lagi.
- Jangan pernah menempelkan relay ON tanpa pengawasan.

### Buzzer

- Hardware saat ini aktif LOW: GPIO LOW = berbunyi, HIGH = diam.
- `devices.json`: `"buzzer": {"pin": 18, "active_high": false}`.
- Agent memakai `buzzer_level()` untuk menerjemahkan ON/OFF ke level yang
  benar.
- OFF, all-off, cleanup, dan auto-off semuanya menulis HIGH.
- Jika buzzer diganti dengan tipe aktif HIGH, ubah `active_high` menjadi
  `true`, restart server, dan uji OFF secara fisik.

## 5. Loadcell HX711

### Wiring dan library

| Sinyal | GPIO | Physical |
|---|---|---|
| DT | GP5 | 29 |
| SCK | GP6 | 31 |

Library: `hx711` di venv `/home/lab/ot-lab/.venv`.
Pembacaan memakai median dari 5 sampel `get_raw_data(5)`.

### File kalibrasi

Lokasi di Pi:

```text
/home/lab/ot-lab/hx711_calibration.json
/home/lab/ot-lab/hx711_calibration.json.bak
```

Nilai saat snapshot:

```json
{
  "dt_pin": 5,
  "sck_pin": 6,
  "offset": 433018.0,
  "scale_factor": 74.04,
  "capacity_ml": 1000.0
}
```

Rumus:

```text
grams    = (raw - offset) / scale_factor
water_ml = max(0, grams)       # asumsi 1 g air = 1 mL
```

Pada snapshot, raw ±450.991 menghasilkan ±242.75 g / 242.7 mL.
UI membulatkan menjadi ±243 mL dan menampilkan `243 mL / 1000 mL`.

### Arti offset

Offset saat ini dihitung dari titik kalibrasi 243 mL pada snapshot, sehingga
wadah ikut tertimbang dan tampilan volume air menjadi 243 mL. Ini **belum**
tentu membuat wadah kosong terbaca tepat 0 jika berat/posisi wadah berubah.
Karena itu:

- Jika wadah diganti atau dipindah, lakukan kalibrasi dua titik (kosong +
  volume diketahui).
- Jika hanya ingin mengosongkan tampilan tanpa mengubah skala, jangan
  mengubah `capacity_ml`; hitung ulang `offset`.
- Jangan menganggap angka 243 mL sebagai konstanta; itu adalah keadaan isi
  saat kalibrasi.

### Prosedur kalibrasi dua titik

1. Kosongkan wadah, biarkan stabil, baca `raw_empty`.
2. Isi air dengan volume diketahui `V_ml` (misalnya 243 mL), baca `raw_full`.
3. Hitung:
   ```text
   offset      = raw_empty
   scale_factor = (raw_full - raw_empty) / V_ml
   ```
4. Tulis `dt_pin`, `sck_pin`, `offset`, `scale_factor`, dan `capacity_ml` ke
   file kalibrasi.
5. Baca ulang lewat API/UI; pastikan volume sesuai.
6. Backup file lama sebelum mengubah.

Jangan mengubah `scale_factor` hanya untuk “memaksa” satu angka tampilan tanpa
memeriksa titik kosong; itu membuat pembacaan volume lain salah.

### Capacity

`capacity_ml` adalah nilai kalibrasi, bukan konstanta UI. Saat ini 1000 mL.
UI menampilkan volume saat ini / kapasitas dan memberi peringatan jika
volume melebihi kapasitas. Kapasitas tidak mengubah rumus berat.

## 6. RFID RC522

| Item | Nilai |
|---|---|
| Bus | SPI0 |
| CE / CS | CE0 = GP8 (physical 24) |
| RST | GP25 (physical 22) |
| Speed | 100000 Hz |
| Library | `mfrc522` |
| Firmware valid | `0x91` atau `0x92` |
| Timeout baca | 5 detik |

Pin SPI0 lain yang diklaim driver: GP7 (CE1), GP9 (MISO), GP10 (MOSI),
GP11 (SCLK). Node `spidev0.0`/`spidev0.1` hanya menandakan bus siap, bukan
bukti ada kartu atau perangkat fisik di bus.

Hasil tanpa kartu tetap sukses dengan `detected: false` dan pesan timeout;
firmware tetap dilaporkan.

## 7. DS18B20

| Item | Nilai |
|---|---|
| Pin | GP4 / physical 7 |
| Bus | 1-Wire |
| Sensor | `28-000000d82683` (snapshot) |
| Sysfs | `/sys/bus/w1/devices/28-*/w1_slave` |
| Resolusi | mengikuti sensor; dibaca dari `t=` (m°C) |

Pembacaan memeriksa baris CRC `YES`; jika gagal, agent mengembalikan error,
bukan angka palsu. Suhu CPU di dashboard berbeda dari suhu DS18B20.

## 8. GPIO di luar header

Pin ini tidak dihitung dalam 28 GPIO header, tetapi muncul di gpiochip:

| GPIO | Fungsi |
|---|---|
| GP42 | ACT LED aktivitas |
| GP34–39 | SD card |
| GP28–29, GP46–57 | Ethernet RGMII |
| GP30–33 | UART internal |
| gpiochip1 | firmware: BT_ON, WL_ON, PWR_LED_OFF, GLOBAL_RESET, VDD_SD_IO_SEL, CAM_GPIO, SD_PWR_ON, SD_OC_N |

Jangan menambahkan pin internal ke hitungan header.

## 9. Bus dan overlay

Snapshot:

- SPI0 aktif: `spidev0.0`, `spidev0.1`; pin GP7/8/9/10/11.
- 1-Wire aktif: DS18B20 di GP4.
- I2C1 header nonaktif. `/dev/i2c-20` dan `/dev/i2c-21` adalah DDC HDMI,
  bukan I2C header.
- UART header nonaktif; `/dev/serial*` tidak ada.
- Overlay: `dwc2 (dr_mode=host)`, `nospi10`, `vc4-kms-v3d`, `w1-gpio`,
  `audio=on`, `spi=on`.
- Tidak ada HAT EEPROM.

## 10. Deteksi GPIO dan batasannya

- `pinctrl get` memberi fungsi, pull, dan level.
- `gpioinfo` memberi consumer/driver.
- Sysfs memberi node 1-Wire/I2C/SPI.
- Status `free` berarti tidak ada pemakaian yang terdeteksi software, bukan
  jaminan header kosong secara fisik.
- Pin mapping di `devices.json` ditampilkan sebagai **Terpasang** meskipun
  belum diklaim driver.
- Pin yang menjadi output (LED/buzzer/relay yang sedang diinisialisasi)
  dihitung `used` oleh API mentah; UI menampilkannya sebagai **Dipakai**.
- Pin relay yang ditahan OFF sebagai output tetap **Dipakai** di UI, karena
  memang sedang diklaim driver. Pin kembali **Terpasang** hanya setelah agent
  berhenti (pin kembali input).

## 11. Aturan safety

1. Jangan mengaktifkan relay/buzzer tanpa mengetahui beban dan kondisi
   perangkat.
2. Relay hanya pulse pendek + konfirmasi; setelah itu pin dilepas.
3. Buzzer OFF harus HIGH untuk hardware aktif LOW.
4. Semua output OFF saat keluar Testing, menutup halaman, atau server shutdown.
5. Jangan mengubah polaritas di dokumen/kode tanpa cek fisik.
6. Jangan menyentuh `ssh/` atau menyalin kredensial ke dokumen.
7. Jangan memakai sudo untuk collector/agent; akses GPIO lewat group/user.
