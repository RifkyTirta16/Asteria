# M6 · Perbandingan filter pada BTC, ETH dan SOL

**Keputusan riset: pertahankan kandidat sebagai eksperimen.** Dalam bagian evaluasi simulasi 180 hari, penolakan tambahan menurunkan return neto 2,22 poin persentase dan memperbesar drawdown maksimum 2,16 poin persentase. Kedua strategi merugi. Hasil ini tidak mendukung pengaktifan kandidat pada worker.

[Laporan 180 hari](regime_study_180d.json) · [Pemeriksaan 30 hari](regime_study_30d.json) · [Rumus, kontrak dan batasan](../../docs/REGIME_STUDY.md)

## Hasil simulasi

| Dataset | Periode | Kebijakan | Return neto | Drawdown maks. | Transaksi ditutup |
| --- | --- | --- | ---: | ---: | ---: |
| 180 hari | Pengembangan | regime_filtered | −14,46% | 20,73% | 61 |
| 180 hari | Pengembangan | volume_range_v1 | −14,54% | 20,86% | 61 |
| 180 hari | Evaluasi | regime_filtered | −9,21% | 10,61% | 46 |
| 180 hari | Evaluasi | volume_range_v1 | −11,43% | 12,77% | 45 |
| 30 hari | Evaluasi | regime_filtered | −7,56% | 7,92% | 7 |
| 30 hari | Evaluasi | volume_range_v1 | −7,56% | 7,92% | 7 |

Pada evaluasi 180 hari terdapat 1.706 jam per simbol, atau 5.118 pengamatan. Kandidat mendeteksi 217 lonjakan rentang dan 120 jam dengan nilai transaksi rendah. Hanya 10 lonjakan terjadi ketika sebuah entry memenuhi semua pemeriksaan sebelumnya. Tidak ada entry yang ditolak karena volume rendah. Dampak filter volume saja belum dapat dinilai dari hasil ini.

Menolak 10 entry mengubah peluang dan posisi pada jam berikutnya. Jumlah transaksi akhir berbeda satu. Pada uji 30 hari, tidak ada penolakan tambahan selama evaluasi. Sampel 30 hari bertumpang tindih dengan 180 hari dan hanya memuat tujuh transaksi evaluasi per kebijakan.

## Protokol

- Sumber data publik Hyperliquid, candle 1h dan 4h serta riwayat funding per jam. Akhir data 28 Desember 2026 12.00 UTC. Pembagian kronologis 60/40 setelah pemanasan 55 candle 1h. Riwayat 4h tambahan 60 candle.
- Uji 180 hari mulai dievaluasi setelah pemanasan pada 3 Juli 2026 19.00 UTC. Periode di luar sampel mulai 18 Oktober 2026 10.00 UTC. Untuk uji 30 hari, waktunya masing-masing 30 November 2026 19.00 UTC dan 17 Desember 2026 10.00 UTC.
- Setiap simulasi mulai dengan saldo 10.000 USD, leverage diminta 3×, konfigurasi risiko default, taker fee dan slippage masing-masing 5 basis poin per sisi. Posisi diteruskan di batas periode dan ditutup pada akhir simulasi. Kedua kebijakan menggunakan pengaturan trailing stop yang sama.
- Versi pertama memakai ambang 25% median nilai transaksi dan 3× median true range relatif yang ditetapkan sebelum melihat hasil. Uji panjang memperluas pemeriksaan 30 hari dengan ambang tetap. Hasil tidak mencakup kedalaman historis L2, dampak order terhadap pasar atau opini AI berbayar.

## Reproduksi

Contoh Python ini dijalankan dari root repo dengan dependensi lokal. Permintaan hanya membaca data pasar publik. API web dibatasi pada run 7, 14 atau 30 hari. Uji 180 hari memakai fungsi Python langsung. Repo menyimpan laporan dan hash, tanpa menyalin seluruh riwayat pasar. Jika riwayat publik sudah bergeser, cocokkan hash sebelum menyatakan hasil identik.

```python
import json
from datetime import datetime, timezone
from pathlib import Path

from custom.data.historical import fetch_backtest_dataset
from custom.engine.arena import run_strategy_arena
from custom.research.regime_study import run_regime_study

days = 180  # ganti menjadi 30 untuk pemeriksaan pendek
data = fetch_backtest_dataset(
    ["BTC", "ETH", "SOL"],
    days=days,
    timeframes=("1h", "4h"),
    end_time_utc=datetime(2026, 12, 28, 12, tzinfo=timezone.utc),
)
run = run_strategy_arena(data)
saved = json.loads(Path(f"custom/reports/regime_study_{days}d.json").read_text())
assert run.manifest.dataset_hash == saved["dataset_hash"]
assert run.manifest.assumptions_fingerprint == saved["assumptions_fingerprint"]
study = run_regime_study(run.manifest, data)
print(study.model_dump_json(indent=2))
```
