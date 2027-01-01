# M11 · Uji AI lokal pada sinyal BTC 1 jam

Sebanyak 24 usulan pada 4 periode terpisah. Modal simulasi diulang dari USD 10.000 per periode. Hasil bersih dijumlahkan dalam USD. Penurunan maksimum diambil dari periode terburuk tiap baris.

| Model | Transaksi | Untung | Rugi | Bersih USD | Selisih USD | Imbal hasil rata-rata | Penurunan maksimum | Biaya 2× USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tanpa AI | 24 | 11 | 13 | +937.62 | — | +2.34% | 8.00% | +623.39 |
| qwen2.5-coder:3b | 10 | 4 | 6 | +529.76 | -407.86 | +1.32% | 3.64% | +418.90 |
| qwen3.5:4b | INCOMPLETE | — | — | — | — | — | — | — |
| nemotron-3-nano:4b | INCOMPLETE | — | — | — | — | — | — | — |

## Hasil tiap periode

| Mulai UTC | Sinyal | Tanpa AI | qwen2.5-coder:3b | qwen3.5:4b | nemotron-3-nano:4b |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2026-08-12 | 4 | +411.75 | +534.45 | — | — |
| 2026-09-15 | 4 | -147.93 | -24.17 | — | — |
| 2026-11-07 | 7 | +929.37 | +0.00 | — | — |
| 2026-12-13 | 9 | -255.57 | +19.48 | — | — |

## Jurnal penyaringan

| Model | Jawaban valid | Median detik | Rugi dihindari | Untung terlewat | Periode di atas acuan |
| --- | ---: | ---: | ---: | ---: | ---: |
| qwen2.5-coder:3b | 24/24 | 5.784 | 7 | 7 | 3 |
| qwen3.5:4b | 4/24 | 14.904 | — | — | — |
| nemotron-3-nano:4b | 4/24 | 24.745 | — | — | — |

## Periode yang diselesaikan semua model

Hanya periode utuh dengan jawaban lengkap dari ketiga model. Jumlah sinyal 4 pada m10ds-9582f48121ef. Sampel ini merupakan bagian dari data di atas. Jangan menjumlahkannya lagi.

| Model | Transaksi | Untung | Rugi | Bersih USD | Biaya 2× USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tanpa AI | 4 | 2 | 2 | +411.75 | +358.47 |
| qwen2.5-coder:3b | 3 | 2 | 1 | +534.45 | +506.72 |
| qwen3.5:4b | 0 | 0 | 0 | +0.00 | +0.00 |
| nemotron-3-nano:4b | 0 | 0 | 0 | +0.00 | +0.00 |

Rugi yang dihindari dan untung yang terlewat dihitung dari transaksi acuan yang ditahan AI. Setiap portofolio menghitung ulang kas, batas risiko, ukuran posisi dan biaya. Skenario biaya 2× menggandakan fee dan slippage pada jadwal sinyal dan jawaban yang sama.

Periode historis ini sudah pernah dianalisis. Hasilnya bersifat eksploratif. Baris tanpa transaksi berarti seluruh peluang dilewati. Tidak ada promosi otomatis atau order riil.
