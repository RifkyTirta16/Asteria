# Laporan Uji Ketahanan (Soak) Asteria · M9 (`M9-SOAK-24H`)

- **Periode UTC**: `2026-12-29T19:52:42.167579+00:00` → `2026-12-30T19:52:42.167926+00:00` (24 jam penuh; supervisi berhenti bersih pada `2026-12-31T02:04:30.179485+00:00`)
- **Paper-Only & Hard-Lock Live**: **YA (TERVERIFIKASI)**
- **Revisi Skema Database**: SQLite `fb08` (`data/asteria_soak_m9.db`)

> **Cakupan verifikasi ulang 1 Januari 2027.** Seluruh 1.441 probe menunjukkan API dan data pasar sehat. Database lokal uji ini berisi nol status otomasi dan nol keputusan. Duplikasi keputusan antar-candle pada akun aktif belum dapat dinilai dari laporan ini. [Observasi terpisah](../../docs/OPERATIONS_M9.md) menguji runner di Vercel.

## Ringkasan Ketersediaan

| Metrik | Nilai |
| --- | --- |
| Total sampel | 1441 |
| Sehat (`healthy`) | 1441 |
| Degraded (snapshot lama/kosong) | 0 |
| Outage (`/healthz` atau `/readyz` gagal) | 0 |
| Ketersediaan API | 100.00% |
| Latensi maksimum API | 69.84 ms |
| Umur snapshot maksimum | 34.69 dtk |
| Rangkaian outage | 0 |
| Pemulihan teramati | 0 |
| Ukuran DB awal → akhir | 736.0 KiB → 24.24 MiB |
| Pertumbuhan DB | 23.52 MiB |
| Pertumbuhan DB / jam | 1003.7 KiB |
| Crash / restart supervisor | 0 / 0 |

## Evaluasi Kriteria M9-SOAK-24H

| Kriteria | Status |
| --- | --- |
| Total sampel >= 1.400 | **LULUS** (1.441/1.400) |
| Ketersediaan API >= 99,0% | **LULUS** (100.00%) |
| Paper-Only & Hard-Lock Live | **LULUS** |
| Crash-loop supervisor = 0 | **LULUS** (0 crash / 0 restart) |

## Verifikasi Database & Backup

- **`PRAGMA quick_check`**: `('ok',)`
- **Validasi backup online (`backup_db.py --verify-only`)**: `BACKUP_OK` (`25,542,656` B, izin `0600`)
- **Dampak retensi & kompaksi `M9-5`**: pertumbuhan DB turun **~96,5%** dari ~650–680 MiB/hari (sebelum retensi) menjadi **23.52 MiB / 24 jam** (`1003.7 KiB/jam`).
- **Jumlah baris akhir**:
  - `market_snapshots`: `7.680` (`7.662` terkompresi `raw_json = {}`, `18` terbaru penuh)
  - `orderbook_l2_snapshots`: `177`
  - `whale_position_snapshots`: `354`
  - `exchange_flow_snapshots`: `59`
  - `whale_delta_events`: `118`

## Catatan

- Laporan ini tidak memuat kredensial, token, email, identitas chat, atau data saldo pengguna.
- Hasil soak dipakai untuk menilai stabilitas proses dan pertumbuhan disk sebelum memilih VPS.
