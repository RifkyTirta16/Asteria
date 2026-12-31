# M10 · Fondasi Eksperimen (Dataset Berversi & Tolok Ukur Deterministik)

[Roadmap](../ROADMAP.md) · [Tugas](DEVELOPMENT_TASKS.md) · [Strategy Arena](STRATEGY_ARENA.md)

Status: **Eksperimen ($0 biaya, belum ada pelatihan model)**. Sesuai roadmap, pelatihan model lokal atau berbayar hanya boleh dimulai setelah tiga prasyarat terpenuhi:

1. **Dataset berversi & terkunci hash** — [m10_dataset.py](../custom/research/m10_dataset.py)
   - Menyusun manifest deterministik (`m10_dataset_v1`) dengan SHA-256 `dataset_hash`, penghitung celah candle (`complete: true/false`), dan pembagian kronologis tanpa tumpang tindih (`train < val < test`).
   - `load_and_verify_versioned_dataset()` menolak bundle bila ada 1 angka pun yang berubah (`Dataset hash mismatch`).
2. **Pembanding deterministik wajib & gerbang anti-overfit** — [m10_benchmark.py](../custom/research/m10_benchmark.py)
   - Menjalankan seluruh 4 profil deterministik (`baseline_legacy`, `regime_filtered`, `range_mean_reversion`, `structural_trend_v2`) pada `dataset_hash` dan asumsi gesekan yang identik.
   - `evaluate_candidate_vs_baseline()` mewajibkan `same_dataset_hash`, `dataset_complete`, `sufficient_sample` (`>= 20` transaksi OOS), `beats_best_deterministic_oos`, `positive_oos_return`, dan `drawdown_within_limit` (`<= 15%`).
   - Menghasilkan JSON & Markdown scorecard (`budget_approved_usd: 0.0`, `no_auto_promotion: true`, `worker_activation_allowed: false`).
3. **Persetujuan anggaran pemilik**
   - Sebelum menyetujui anggaran GPU/cloud atau pelatihan model apa pun, kandidat baru wajib lolos seluruh kriteria gerbang di atas secara OOS pada `dataset_hash` identik.
   - Worker produksi/paper **tidak pernah** mengaktifkan hasil riset secara otomatis (`NO_AUTO_PROMOTION = True`).

## Arsip Baseline 90 Hari Nyata Hyperliquid (`M10-2`)

- **Manifest**: [m10_dataset_90d.manifest.json](../custom/reports/m10_dataset_90d.manifest.json) (`m10ds-db5d1102dc11`, `BTC/ETH/SOL`, `1h+4h`, `complete: true`, `0` celah)
- **Scorecard**: [m10_baseline_90d.md](../custom/reports/m10_baseline_90d.md) & [m10_baseline_90d.json](../custom/reports/m10_baseline_90d.json)
- **Hasil jujur**: `0/4` profil mencatat return OOS positif (B&H OOS `-13.83%`); `structural_trend_v2` terbaik secara relatif (`-0.32%`, Max DD `4.59%`, namun hanya `4` transaksi sehingga belum lolos sampel minimum).

## Contoh Pemakaian

```bash
# 1. Bekukan dataset nyata Hyperliquid (baca-saja, $0)
.venv/bin/python -m custom.research.m10_dataset \
  --symbols BTC,ETH,SOL \
  --days 90 \
  --timeframes 1h,4h \
  --out-dir runtime/m10_datasets \
  --manifest-copy custom/reports/m10_dataset_90d.manifest.json

# 2. Jalankan tolok ukur deterministik 4 profil
.venv/bin/python -m custom.research.m10_benchmark \
  --dataset runtime/m10_datasets/m10ds-db5d1102dc11.json \
  --out-json custom/reports/m10_baseline_90d.json \
  --out-md custom/reports/m10_baseline_90d.md \
  --train-ratio 0.6
```
