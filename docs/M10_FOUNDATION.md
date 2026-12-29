# M10 · Fondasi Eksperimen (Dataset Berversi & Tolok Ukur Deterministik)

[Roadmap](../ROADMAP.md) · [Tugas](DEVELOPMENT_TASKS.md) · [Strategy Arena](STRATEGY_ARENA.md)

Status: **Eksperimen ($0 biaya, belum ada pelatihan model)**. Sesuai roadmap, pelatihan model lokal atau berbayar hanya boleh dimulai setelah tiga prasyarat terpenuhi:

1. **Dataset berversi & terkunci hash** — [m10_dataset.py](../custom/research/m10_dataset.py)
   - Menyusun manifest deterministik (`m10_dataset_v1`) dengan SHA-256 `dataset_hash`, penghitung celah candle (`complete: true/false`), dan pembagian kronologis tanpa tumpang tindih (`train < val < test`).
   - `load_and_verify_versioned_dataset()` menolak bundle bila ada 1 angka pun yang berubah (`Dataset hash mismatch`).
2. **Pembanding deterministik wajib** — [m10_benchmark.py](../custom/research/m10_benchmark.py)
   - Menjalankan seluruh 4 profil deterministik (`baseline_legacy`, `regime_filtered`, `range_mean_reversion`, `structural_trend_v2`) pada `dataset_hash` dan asumsi gesekan yang identik.
   - Menghasilkan JSON & Markdown scorecard (`budget_approved_usd: 0.0`, `no_auto_promotion: true`, `worker_activation_allowed: false`).
3. **Persetujuan anggaran pemilik**
   - Sebelum menyetujui anggaran GPU/cloud atau pelatihan model apa pun, kandidat baru wajib mengalahkan tolok ukur OOS terbaik dari scorecard deterministik ini.
   - Worker produksi/paper **tidak pernah** mengaktifkan hasil riset secara otomatis (`NO_AUTO_PROMOTION = True`).

## Contoh Pemakaian

```bash
.venv/bin/python -m custom.research.m10_benchmark \
  --dataset path/ke/m10ds-xxxxxxxxxxxx.json \
  --out-json runtime/m10_baseline.json \
  --out-md runtime/m10_baseline.md
```
