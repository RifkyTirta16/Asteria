# M11 · Evaluasi AI lokal untuk BTC

[Roadmap](../ROADMAP.md) · [Status pengujian](DEVELOPMENT_TASKS.md) · [Uji awal OpenCode](OPENCODE_TRIAL.md) · [Hasil M11](../custom/reports/m11_local_ai.md)

## Pertanyaan uji

Apakah hasil simulasi setelah biaya membaik jika model lokal dapat menahan sebagian sinyal BTC dari strategi `regime_filtered`? Berapa banyak transaksi untung ikut terlewat? Apakah hasilnya konsisten antarperiode dan saat biaya eksekusi digandakan?

M11 adalah eksperimen historis. Model hanya dapat menahan usulan. API, bot akun, Telegram, worker, observasi M9 dan mode paper-only tetap berjalan dengan konfigurasi sebelumnya. Keluaran model tidak dapat mengganti arah, ukuran posisi, harga, leverage, stop atau target. Tidak ada pelatihan, pembaruan bobot, promosi otomatis atau kunci bursa.

## Rancangan

1. Mesin memeriksa hash, kelengkapan dan batas waktu setiap dataset M10. Hanya bagian `test` dipakai untuk pengukuran. Candle sebelumnya menjadi riwayat indikator. Setiap periode dimulai dengan saldo simulasi USD 10.000 dan posisi kosong. Jendela uji yang tumpang tindih ditolak.
2. Strategi tanpa AI menyusun daftar sinyal acuan secara kronologis. Usulan sudah lolos `RiskGate` dan pemeriksaan kas. Keempat jalur memakai daftar yang sama. Ketika suatu sinyal dilewati, jalur AI tidak mendapat kesempatan tambahan sebelum sinyal acuan berikutnya. Ini mengukur penyaringan pada jadwal tetap. Bot yang mencari sinyal baru setiap jam setelah menahan transaksi dapat menghasilkan jalur berbeda.
3. **AI Analyst** membaca arah usulan, tren dan ADX 1 jam serta 4 jam, rezim, efisiensi dan ATR 1 jam, jarak stop dan target, funding dan biaya standar. Verdict tersedia dalam tiga nilai, yaitu `support`, `mixed` dan `oppose`.
4. **AI Skeptic** memilih risiko utama dari `chop`, `weak`, `conflict`, `cost`, `uncertain`, atau `clear`. Kedua penilaian berasal dari satu respons terstruktur model per sinyal. Keduanya dapat berkorelasi. Hanya kombinasi `support` dan `clear` yang diizinkan untuk diteruskan ke simulator. Kegagalan teknis menghentikan rangkaian panggilan. Hasil parsial tidak memiliki skor.
5. Simulator menjalankan ulang setiap jalur dengan pemeriksaan risiko, saldo, biaya, ukuran dan aturan keluar yang sama. Fee dan slippage standar masing-masing 5 bps per sisi. Uji stres menggandakan keduanya dengan suara model dan jadwal sinyal yang tetap. Simulasi menghitung ulang risiko di setiap jalur. Persetujuan model tidak menjamin posisi dibuka.
6. **AI Learning Journal** mengaitkan keputusan dengan hasil *setelah* replay. Jurnal mencatat penyebab rugi sesuai M10.5, penolakan transaksi untung dan rugi, hasil transaksi yang dibuka, serta ringkasan arah dan rezim. Jurnal tidak kembali ke prompt. Model tidak menerima identitas, saldo, harga absolut, tanggal, keluaran transaksi atau data candle mendatang.

## Periode uji

Gunakan bagian uji akhir dari empat bundle lokal berikut. Data pernah dianalisis di M10.4 atau M10.5. Untuk dua bundle U1 dan U2, batas uji akhir manifest lebih sempit dibandingkan studi arah M10.4. Ini adalah uji eksploratif pada data yang sudah dikenal.

| Dataset | Awal UTC | Akhir eksklusif UTC | Jam | Sinyal |
| --- | --- | --- | ---: | ---: |
| `m10ds-9582f48121ef` | 12 Agu 2026 07.00 | 28 Agu 2026 17.00 | 394 | 4 |
| `m10ds-cb6a44205ebe` | 15 Sep 2026 17.00 | 3 Okt 2026 17.00 | 432 | 4 |
| `m10ds-958154c01b39` | 7 Nov 2026 21.00 | 25 Nov 2026 17.00 | 428 | 7 |
| `m10ds-db5d1102dc11` | 13 Des 2026 17.00 | 31 Des 2026 17.00 | 432 | 9 |

## Hasil 1 Januari 2027

Rekaman review lokal terbaik diarsipkan di [m11_reviews](../custom/reports/m11_reviews/) dan diputar ulang tanpa memanggil model ke [m11_local_ai.md](../custom/reports/m11_local_ai.md) ([JSON](../custom/reports/m11_local_ai.json)).

| Model | Jawaban valid | Transaksi | Untung / Rugi | Bersih USD | Selisih USD | DD maks. | Biaya 2× USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tanpa AI (kontrol) | — | 24 | 11 / 13 | +937,62 | — | 8,00% | +623,39 |
| `qwen2.5-coder:3b` | 24/24 | 10 | 4 / 6 | +529,76 | −407,86 | 3,64% | +418,90 |
| `qwen3.5:4b` (`--text-gguf`) | 4/24 | INCOMPLETE | — | — | — | — | — |
| `nemotron-3-nano:4b` (`--preload --mmap`) | 4/24 | INCOMPLETE | — | — | — | — | — |

- **`qwen2.5-coder:3b`** (median `5,784` detik) unggul di `3/4` jendela (`+534,45` vs `+411,75`, `−24,17` vs `−147,93`, `+19,48` vs `−255,57`) dan menurunkan drawdown maksimum ke `3,64%`, **tetapi tertinggal `−407,86 USD` secara total** karena menahan **seluruh 14 usulan `SHORT`** (`14/14 HOLD`, termasuk seluruh jendela `2026-11-07` senilai `+929,37 USD`) dan menyetujui **seluruh 10 usulan `LONG`** (`10/10 APPROVE`). Jurnal mencatat 7 rugi dihindari (`903,68 USD` di ukuran kontrol) dan 7 untung terlewat (`1.318,00 USD`).
- **`qwen3.5:4b`** (`load 10,906` detik, median `14,904` detik) dan **`nemotron-3-nano:4b`** (`load 36,840` detik, median `24,745` detik) keduanya menyelesaikan `4/4` sinyal pada jendela pertama (`m10ds-9582f48121ef`, menahan semua usulan sehingga `0` transaksi / `+0,00 USD`) lalu berhenti pada sinyal #5 (`2026-09-15T18:00:00Z`) akibat batas waktu 90 detik pada laptop RAM 7,1 GiB.
- **Kesimpulan:** periode ini eksploratif dan sudah pernah diamati; belum ada bukti AI lokal mengalahkan kontrol tanpa AI. Pertahankan `PAPER ONLY`, `NO_AUTO_PROMOTION=True`, dan AI lokal di luar worker.

## Pengulangan di laptop

Untuk instalasi biasa, aktifkan virtualenv proyek dan arahkan `data` ke folder bundle M10. Untuk checkout `runtime/worktrees/m11` di laptop pengujian, buka terminal dari root repo utama lalu siapkan variabel berikut. Perintah menggunakan Bash atau Zsh.

```sh
root="$PWD"
py="$root/.venv/bin/python"
data="$root/runtime/m10_datasets"
cd "$root/runtime/worktrees/m11" || exit 1
bundles=(
  "$data/m10ds-9582f48121ef.json" "$data/m10ds-cb6a44205ebe.json"
  "$data/m10ds-958154c01b39.json" "$data/m10ds-db5d1102dc11.json"
)
```

### Meninjau hasil tersimpan

Untuk menghitung ulang dengan jawaban yang disimpan, cukup sediakan keempat bundle asli. Langkah ini tidak menjalankan Ollama.

```sh
"$py" -m custom.research.m11_lab report --datasets "${bundles[@]}" \
  --reviews custom/reports/m11_reviews --out runtime/m11/replay
```

Buka `runtime/m11/replay.md` untuk tabel dan `runtime/m11/replay.json` untuk jurnal. Program menolak urutan sinyal, hash masukan, versi protokol atau format jawaban yang tidak sesuai. Kode keluar 2 jika ada model hilang atau terputus. Tidak ada pemeringkatan dari data yang hilang. Kolom `delta_usd` membandingkan jumlah hasil bersih di portofolio terpisah, bukan return majemuk.

### Mengumpulkan respons baru

Gunakan Ollama lokal di `127.0.0.1:11434` dengan model GGUF yang sudah tersedia. Uji awal memakai OpenCode. M11 memakai [API chat Ollama](https://docs.ollama.com/api/chat) dan [keluaran terstruktur](https://docs.ollama.com/capabilities/structured-outputs) langsung agar setiap model mendapat prompt serta format yang sama tanpa membuka sesi agen per sinyal. Tidak ada pengunduhan model atau layanan cadangan eksternal.

Pilih satu model per eksekusi. Pastikan Ollama sedang kosong dan hentikan pengujian jika laptop kesulitan merespons. Pisahkan waktu pengujian dari build, tes regresi dan inferensi lain.

```sh
reviews="$(mktemp -d)"
for model in qwen2.5-coder:3b qwen3.5:4b nemotron-3-nano:4b; do
  "$py" -m custom.research.m11_lab collect --datasets "${bundles[@]}" \
    --reviews "$reviews" --model "$model" --preload --mmap || break
done
"$py" -m custom.research.m11_lab report --datasets "${bundles[@]}" \
  --reviews "$reviews" --out runtime/m11/new
```

Setiap eksekusi menilai paling banyak 48 sinyal. Setelah kegagalan pertama, program menyimpan status, berhenti dan tidak mencoba ulang otomatis. Jawaban di folder yang sama tidak ditimpa. `--preload` memuat bobot dengan pesan kosong sebelum mengukur jawaban pertama. `--mmap` meminta pemetaan file dan ukuran batch 128. `--text-gguf` ([m11_gguf.py](../custom/research/m11_gguf.py)) adalah opsi fallback Linux yang menjalankan bobot teks lokal GGUF terverifikasi melalui `llama-server` Ollama di Unix socket privat (`--offline`, tanpa UI/agen). Parameter keputusan tetap sama, termasuk temperatur 0, seed 11 dan batas 90 detik. Perbedaan versi, perangkat dan cara pemuatan tetap bisa memengaruhi keluaran.
