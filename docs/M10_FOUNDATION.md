# M10 · Audit strategi dan pembanding deterministik

[Roadmap](../ROADMAP.md) · [Tugas](DEVELOPMENT_TASKS.md) · [Strategy Arena](STRATEGY_ARENA.md)

**Status per 1 Januari 2027 — tetap eksperimen.** Keempat strategi merugi pada periode uji akhir. Anggaran pelatihan dan inferensi tambahan USD 0. Hasil riset tidak dapat mengubah strategi worker atau membuka posisi.

## Apa yang berubah pada hasil Gemini

[Manifest Hyperliquid](../custom/reports/m10_dataset_90d.manifest.json) memuat BTC, ETH dan SOL. Setiap aset memiliki 2.160 candle 1 jam, 599 candle 4 jam termasuk riwayat awal, serta 2.160 catatan funding. Hash data `m10ds-db5d1102dc11` cocok saat diperiksa ulang.

[Laporan v1](../custom/reports/m10_baseline_90d.md) dan [JSON aslinya](../custom/reports/m10_baseline_90d.json) dapat diproduksi ulang identik dengan implementasi `92d898c`. V1 mengambil 40% terakhir dari 2.105 jam setelah pemanasan 55 jam. Akibatnya, 410 jam validasi dan 432 jam uji akhir masuk ke satu angka. Portofolio juga berjalan terus melintasi batas periode. Angka terbaik −0,32% dari empat transaksi berlaku untuk pengukuran lama tersebut.

[Laporan audit v2](../custom/reports/m10_audit_90d.md) dan [JSON](../custom/reports/m10_audit_90d.json) mengukur ketiga bagian sesuai manifest. Batas akhir waktu bersifat eksklusif.

| Bagian | Waktu WIB | Jam | Penggunaan |
| --- | --- | ---: | --- |
| Riwayat awal | 3 Oktober – 26 November 2026 | 1.296 | Riwayat indikator. Belum ada pelatihan model. |
| Validasi | 26 November – 14 Desember 2026 | 432 | Simulasi independen untuk membandingkan profil. |
| Uji akhir | 14 Desember 2026 – 1 Januari 2027 | 432 | Dua simulasi independen dengan biaya standar dan biaya ganda. |

Setiap periode dimulai tanpa posisi, dengan USD 10.000 simulasi dan permintaan leverage 3×. Hanya candle tertutup yang tersedia pada waktunya. Semua posisi tersisa ditutup di akhir. Biaya standar per eksekusi terdiri dari 5 bps taker dan 5 bps slippage. Uji tekanan memakai 10 bps masing-masing. Funding historis tetap berlaku. Pembanding beli dan tahan adalah rata-rata perubahan harga, dengan risiko dan mekanisme biaya yang berbeda.

**Hasil** — Tidak ada profil dengan return bersih positif pada uji akhir. Beli dan tahan naik 4,13%. Profil dengan kerugian terkecil, `structural_trend_v2`, turun 1,88% dengan tiga transaksi. Pada biaya ganda, hasilnya −2,09%. V1 sudah mengevaluasi tanggal-tanggal ini. V2 memperbaiki pengukuran, tetapi periode ini sudah pernah terlihat oleh pengembang.

## Diagnosis kerugian

Pemeriksaan terpisah memakai `WalkForwardBacktester.run_detailed` pada 432 jam yang sama. Jumlah laba rugi bersih seluruh transaksi sesuai dengan perubahan ekuitas hingga toleransi USD 0,02. Kolom terakhir mengulang simulasi tanpa taker dan slippage. Jalur transaksi bisa berubah saat biaya mengubah saldo dan keputusan risiko. Funding tetap aktif.

| Cakupan dan profil | Bersih | Keluar lewat stop / total | Long (USD) | Short (USD) | Tanpa taker dan slippage |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tiga aset · `baseline_legacy` | −11,49% | 20/27 | −1.025,50 | −123,71 | −6,89% |
| Tiga aset · `regime_filtered` | −8,51% | 11/12 | −646,59 | −204,90 | −12,02% |
| Tiga aset · `range_mean_reversion` | −7,93% | 8/10 | −196,39 | −596,33 | −10,23% |
| Tiga aset · `structural_trend_v2` | −1,88% | 3/3 | −82,06 | −106,22 | −2,76% |
| BTC saja · `regime_filtered` | −2,56% | 7/9 | +18,95 | −274,52 | −1,70% |

Stop yang bergerak juga dapat menutup posisi untung. Baris BTC mengikuti aset dan profil default runner untuk diagnosis historis. Uji M9 di Vercel hanya mencatat keputusan dan tidak memiliki hasil transaksi. Sampel lima short BTC terlalu kecil untuk menyimpulkan bahwa menonaktifkan short akan menguntungkan.

## Aturan perbandingan

- [Penyusun dataset](../custom/research/m10_dataset.py) menghitung SHA-256 atas data. Metadata pembagian waktu berada di luar hash ini. [Benchmark v2](../custom/research/m10_benchmark.py) menghitung ulang batas dari jumlah bar, memeriksa jarak dan keselarasan candle, cakupan 4 jam, funding per jam, konsistensi manifest dan durasi pengukuran. Bandingkan pula manifest dengan arsip yang disepakati sebelum menilai kandidat.
- `evaluate_candidate_vs_baseline` membutuhkan `dataset_hash` dan objek `evaluation` identik dengan laporan v2. Sertakan return bersih `oos_return_pct`, jumlah transaksi bulat `oos_trades` dan penurunan maksimum `oos_max_drawdown_pct`. Laporan v1, pembanding yang menghilangkan salah satu dari empat profil, nilai tidak terbatas dan penurunan negatif ditolak.
- Untuk masuk tinjauan pemilik, kandidat harus positif, melampaui profil terbaik, menutup minimal 20 transaksi dan memiliki penurunan maksimum paling tinggi 15%. Ini pemeriksaan atas metrik yang dilaporkan. Tinjau juga asal data, kode, bukti replay dan sensitivitas biaya. `NO_AUTO_PROMOTION=True` dan `worker_activation_allowed=False` tetap berlaku sekalipun pemeriksaan lolos.
- **Berikutnya** — Tetapkan satu hipotesis sebelum melihat data baru, misalnya apakah arah sinyal BTC saat tren 4 jam tidak sejalan berkaitan dengan kerugian. Catat juga sinyal yang dilewatkan. Bandingkan dengan aturan lama dan tanpa transaksi pada beberapa periode baru tanpa mengubah RiskGate, leverage atau stop selama pengukuran. Jangan memilih aturan dari uji akhir ini dan mengklaimnya sebagai bukti baru.

## Eksperimen Hipotesis Struktural 4H (`M10-H1`)

Tiga hipotesis struktural (`donchian_4h_trend`, `funding_carry_trend_4h`, `rel_strength_rotation_4h`) diuji tanpa *tuning* parameter pada **dua window 90 hari terpisah** (protokol identik `m10_baseline_v2`, termasuk biaya ganda):

- **Window A (Recent 90d, `m10ds-db5d1102dc11`)**: [m10_hypotheses_recent90d.md](../custom/reports/m10_hypotheses_recent90d.md)
- **Window B (Unseen Prior 90d, `m10ds-cb6a44205ebe`, `2026-07-05 → 2026-10-03 UTC`)**: [m10_audit_prior90d.md](../custom/reports/m10_audit_prior90d.md) & [m10_hypotheses_prior90d.md](../custom/reports/m10_hypotheses_prior90d.md)

**Kesimpulan jujur (anti-cherry-picking):**
- `funding_carry_trend_4h` mengalahkan baseline `1h` terbaik di **kedua uji akhir (`test`)** dan tetap positif di biaya ganda (`+1.06%` / stres `+0.88%`, PF `1.84`; dan `+5.56%` / stres `+5.03%`, PF `2.75`), **tetapi rugi besar di kedua periode validasi (`val`)**: `-6.73%` (`5` trx) dan `-12.19%` (`8` trx).
- **0 dari 3 hipotesis lulus gerbang promosi M10** (seluruhnya gagal `sufficient_sample >= 20` transaksi OOS per window 18 hari). `NO_AUTO_PROMOTION=True` tetap mengunci worker produksi/paper.

## Reproduksi

Bundle mentah di `runtime/m10_datasets` tersimpan lokal dan tidak masuk Git. Untuk mereproduksi hasil, gunakan **bundle yang sama** dan periksa hash lengkap terhadap manifest arsip. Menarik data hari ini menghasilkan periode lain. Simpan hasil percobaan di `runtime` agar arsip tetap utuh.

```bash
.venv/bin/python -m custom.research.m10_benchmark \
  --dataset runtime/m10_datasets/m10ds-db5d1102dc11.json \
  --out-json runtime/m10_audit_90d.json \
  --out-md runtime/m10_audit_90d.md \
  --train-ratio 0.6
cmp runtime/m10_audit_90d.json custom/reports/m10_audit_90d.json
cmp runtime/m10_audit_90d.md custom/reports/m10_audit_90d.md
```

`--train-ratio` bersifat opsional dan hanya memeriksa kecocokan batas latih. Untuk membekukan dataset **baru**, jalankan perintah berikut dan gunakan nama bundle dari hasil CLI.

```bash
.venv/bin/python -m custom.research.m10_dataset \
  --symbols BTC,ETH,SOL --days 90 --timeframes 1h,4h \
  --out-dir runtime/m10_datasets
```
