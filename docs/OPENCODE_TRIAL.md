# Uji OpenCode untuk simulasi BTC

Uji ini mengukur dua hal. Apakah OpenCode bisa menilai usulan transaksi dari Asteria di laptop? Apakah keputusan model mengubah hasil strategi setelah biaya?

## Hasil 1 Januari 2027

Periode uji BTC dalam dataset `m10ds-db5d1102dc11` mencakup 432 jam mulai 13 Desember 2026 pukul 17.00 UTC. Modal simulasi awal USD 10.000. [Strategi acuan M10.5](../custom/reports/m10_diagnostics_90d.md) membuka sembilan posisi, tujuh di antaranya rugi. Hasil bersih seluruh periode sebesar −USD 255,57.

Pada uji awal tiga usulan, ketiga jawaban model valid. Ketiganya menyetujui usulan SHORT persis seperti strategi acuan.

| Waktu masuk UTC | Durasi penilaian | Penutupan | Hasil bersih simulasi |
| --- | ---: | --- | ---: |
| 14 Des 2026 14.00 | 23,77 detik | Target | +USD 268,87 |
| 15 Des 2026 05.00 | 22,19 detik | Stop | −USD 120,84 |
| 16 Des 2026 09.00 | 25,80 detik | Stop | −USD 111,50 |

Jumlah tiga transaksi pertama adalah +USD 36,53 pada kedua strategi. Setelah batas tiga jawaban tercapai, 51 usulan dilewati. Sampel ini hanya menguji alur teknis. Pengulangan pada data yang sama tidak menambah jumlah transaksi independen.

### Uji sembilan panggilan

Pengulangan dengan batas sembilan panggilan bertepatan dengan pengujian regresi di laptop. Model memakai sekitar 2,2 GB, berjalan di CPU dan memori tersedia sempat turun ke sekitar 300 MB. Keenam jawaban yang valid menyetujui usulan. Tiga panggilan untuk 24 Desember pukul 10.00, 11.00 dan 12.00 UTC melewati 90 detik. Posisi berikutnya dibuka pada 13.00 UTC, sehingga rangkaian posisi sudah berbeda dari strategi acuan.

| Ukuran | Hasil |
| --- | ---: |
| Durasi jawaban valid | 27,74–58,47 detik |
| Usulan ditahan karena waktu habis | 3 |
| Usulan dilewati setelah batas panggilan | 25 |
| Transaksi ditutup dengan laba / rugi | 1 / 5 |
| Hasil bersih simulasi parsial | −USD 274,89 |
| Selisih dengan acuan seluruh periode | Tidak dapat dinilai |

Belum ada bukti model menyaring transaksi yang rugi. Jalankan uji awal dengan satu panggilan dan pisahkan waktunya dari pekerjaan berat lainnya. Pertahankan mode observasi cloud tanpa AI.

Sesudah percobaan ini, CLI diubah agar berhenti memanggil model setelah kegagalan teknis pertama. Saat jawaban yang telah tercatat diputar ulang, CLI baru menerima lima persetujuan, mendeteksi satu timeout dan melewati 37 usulan berikutnya. Pemeriksaan ini tidak memanggil model lagi. Uji tiga jawaban valid tetap menghasilkan tiga transaksi yang sama.

## Cara menjalankan

Gunakan Python 3.14 dengan dependensi Asteria dan [dataset M10 v2](M10_FOUNDATION.md) yang sudah tersimpan. Pengujian lokal memakai OpenCode 2.7.0 dan model `qwen2.5-coder:3b` yang sudah terpasang di Ollama. Periksa ketersediaan model dengan `ollama list`. OpenCode perlu tersedia di PATH atau di `~/.opencode/bin/opencode`.

Dari root proyek utama yang memiliki checkout eksperimen di `runtime/worktrees/local-opencode`, jalankan perintah berikut.

```sh
(
  root="$PWD"
  cd "$root/runtime/worktrees/local-opencode" || exit 1
  "$root/.venv/bin/python" -m custom.research.opencode_trial \
    --dataset "$root/runtime/m10_datasets/m10ds-db5d1102dc11.json" --limit 1
)
```

Jika eksperimen sudah berada di checkout aktif, jalankan langsung dari root checkout tersebut dengan jalur dataset yang sesuai.

```sh
.venv/bin/python -m custom.research.opencode_trial \
  --dataset runtime/m10_datasets/m10ds-db5d1102dc11.json --limit 1
```

Tanpa `--limit` model menilai satu usulan. Batas yang tersedia 1 sampai 9. Satu kali eksekusi memutar satu periode dan selesai. Model lokal dapat memberi jawaban berbeda saat diulang.

## Yang boleh dilakukan model

1. Strategi `regime_filtered` mengevaluasi candle BTC 1 jam yang sudah ditutup. Mesin menentukan arah, harga, batas rugi, target dan ukuran posisi. Usulan harus lolos `RiskGate`, pemeriksaan kas dan filter masuk yang ada.
2. OpenCode menerima waktu, simbol, arah, harga masuk, stop, target, kondisi pasar 1 jam, tren 4 jam dan funding. Proses memakai direktori sementara, konfigurasi tersendiri, akses alat ditolak dan penyedia di `127.0.0.1:11434/v1`. Data akun, hasil transaksi dan candle mendatang tidak masuk ke prompt.
3. Hanya `APPROVE` yang meneruskan usulan semula ke simulator. Jawaban `HOLD`, kegagalan proses, keluaran yang tidak sesuai format atau waktu tunggu di atas 90 detik menahan usulan tersebut. Proses ini tidak mengaktifkan bot akun maupun worker cloud.

## Cara membaca hasil

- `votes` mencatat waktu UTC, arah, jawaban, sumber dan durasi. Hanya `source=model` yang menunjukkan jawaban model berhasil dibaca. Kode keluar 2 bisa menandakan masukan CLI tidak valid, tidak ada usulan yang dinilai, atau setidaknya satu kegagalan model.
- `held_after_limit` menghitung usulan yang dilewati karena batas panggilan. Setelah satu usulan ditahan, mesin bisa kembali menemukan peluang pada jam berikutnya. Angka ini tidak mewakili jumlah transaksi terpisah yang ditolak AI.
- `held_after_error` menghitung usulan yang ditahan setelah kegagalan teknis pertama. CLI menghentikan pemanggilan model untuk sisa periode itu. Jawaban `HOLD` yang valid tetap memungkinkan penilaian berikutnya. Posisi yang sudah terbuka tetap dikelola oleh mesin simulasi.
- `paper_trades` memuat hasil simulasi. `net_usd` dihitung sebelum pembulatan per transaksi. `baseline_full_window` memakai modal awal, data, profil dan biaya yang sama tanpa penyaring AI.
- `difference_usd` hanya terisi jika setidaknya satu usulan dinilai, seluruh jawaban valid dan tidak ada usulan terlewat. Selisih positif menunjukkan hasil simulasi dengan AI lebih tinggi pada periode itu. Sampel kecil dan data yang sudah dianalisis tidak cukup untuk menyimpulkan kinerja mendatang.
