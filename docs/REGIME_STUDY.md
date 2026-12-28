# M6 · Studi rezim pasar

[Roadmap](../ROADMAP.md) · [Strategy Arena](STRATEGY_ARENA.md) · [Kebijakan](../custom/engine/regime_guard.py) · [Perbandingan](../custom/research/regime_study.py) · [Hasil 180 hari](../custom/reports/regime_study_180d.md)

Tujuan eksperimen ini adalah mengukur dampak menunda entry ketika aktivitas perdagangan rendah atau rentang harga melonjak. Kandidat hanya dapat membatalkan entry pada simulasi terisolasi. Worker, portofolio pengguna, AI Desk dan daftar strategi M5 tetap sama.

## Hipotesis yang diuji

Pembanding selalu memakai profil deterministik `regime_filtered`. Kandidat menjalankan profil dan konfigurasi risiko yang sama dengan satu aturan tambahan, `volume_range_v1`. Setelah RiskGate menyetujui proposal dan dana simulasi cukup, periksa candle 1h yang baru ditutup.

| Kondisi | Aturan |
| --- | --- |
| `thin_volume` | Volume dikali harga tutup kurang dari 25% median 24 jam sebelumnya. Ini proksi aktivitas transaksi. Kedalaman order book tidak diukur. |
| `volatility_spike` | True range relatif minimal tiga kali median 24 jam sebelumnya. True range relatif dihitung sebagai (maksimum high dan close sebelumnya dikurangi minimum low dan close sebelumnya) dibagi close sebelumnya. |
| `thin_and_spike` | Kedua kondisi terjadi bersamaan dan dihitung sekali. |
| `insufficient_history` | Riwayat tidak mencukupi atau median nol. Lewati entry. |
| `normal` | Tidak ada penolakan tambahan. |

Dibutuhkan 26 candle tertutup untuk menghitung satu keputusan, termasuk harga penutupan sebelum periode referensi. Candle keputusan tidak masuk median. Posisi yang sudah terbuka tetap mengikuti mekanisme exit semula. Ambang di atas adalah hipotesis riset versi pertama.

## Kontrak HTTP untuk Gemini

Dari halaman Arena yang sudah masuk akun, pilih run yang menyimpan dataset. Gunakan [klien API](../web/lib/api/client.ts) untuk mengirim **POST** ke `/api/v1/arena/runs/{run_id}/regime-study` tanpa body. Sesi dan header `csrf-token` wajib. Panggil atas tindakan pengguna, hindari polling. Studi memakai dataset tersimpan dan tidak membuat run baru.

Respons 200 mengikuti model `RegimeStudy` di OpenAPI. Lihat [contoh respons lengkap](../custom/reports/regime_study_30d.json). Gunakan `out_of_sample` untuk tampilan awal dan sediakan tab `in_sample`.

- `baseline` dan `candidate` memuat periode UTC, jumlah candle, jumlah transaksi, return, drawdown, biaya dan funding. Setiap simulasi memiliki ledger sendiri dan meneruskan posisi melewati batas periode seperti M5. Return menggunakan ekuitas saat batas periode. Statistik transaksi mengikuti waktu penutupan posisi.
- `delta_return_pp` dan `delta_drawdown_pp` adalah kandidat dikurangi pembanding dalam poin persentase. Drawdown positif lebih besar berarti penurunan lebih dalam.
- `market_counts` menghitung seluruh pasangan simbol dan jam. `veto_counts` hanya menghitung entry yang dibatalkan oleh kebijakan baru. `blocked_entries` memberi waktu tutup UTC, simbol, arah, rezim 1h dan alasan. Kategori yang tidak muncul pada respons sukses memiliki hitungan nol.
- Tampilkan peringatan jika `low_sample_size` bernilai benar (salah satu sisi kurang dari 20 transaksi). Jumlah yang lebih besar juga belum membuktikan keunggulan. Jangan menawarkan tombol promosi ke worker.
- Pastikan ID run dan sesi masih sama sebelum merender hasil permintaan lambat. Hapus hasil saat pengguna keluar atau memilih run lain.

| HTTP | Tindakan |
| --- | --- |
| 401 / 403 | Periksa sesi atau token CSRF. Jangan tampilkan hasil akun sebelumnya. |
| 404 | Run tidak ditemukan pada akun aktif. |
| 409 | Studi tidak dapat diulang dengan input yang konsisten. Tampilkan alasan dan tawarkan run baru. |
| 429 | Tunggu sebelum mencoba lagi. Batas tiga permintaan per menit per akun. |

## Validasi dan pengulangan

Studi memeriksa hash dataset dan kesesuaian asumsi, termasuk risiko, biaya dan pembagian periode. Semua simbol harus memiliki jendela yang sama, OHLC valid, seri 1h dan 4h berurutan, serta cukup candle 4h untuk EMA-50. Satu observasi funding diperlukan per jam mulai satu jam sebelum evaluasi. Pencatatan beberapa milidetik setelah awal jam diperbolehkan. Backtester tetap menggunakan waktu asli saat memilih funding yang sudah tersedia.

Uji [kebijakan dan regresi](../custom/tests/test_m6_regime_study.py) serta [API lintas akun](../custom/tests/test_m5_strategy_arena.py) dari root repo.

```sh
.venv/bin/python -m pytest -q custom/tests/test_m6_regime_study.py custom/tests/test_m5_strategy_arena.py
```
