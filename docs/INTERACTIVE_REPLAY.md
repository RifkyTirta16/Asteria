# M7 · Replay Interaktif Per Candle

[Roadmap](../ROADMAP.md) · [Strategy Arena](STRATEGY_ARENA.md) · [Mesin replay](../custom/engine/replay.py) · [Panel UI](../web/components/arena/interactive-replay-panel.tsx)

Replay interaktif memungkinkan pengguna menelusuri run [Strategy Arena](STRATEGY_ARENA.md) yang sudah tersimpan satu candle tertutup demi satu candle tertutup dengan **zero-lookahead** ketat dari sisi server. Fitur ini bersifat baca-saja, terisolasi dari portofolio pengguna, dan tetap **paper-only** (`PAPER_REPLAY_ONLY = True`, `NO_AUTO_PROMOTION = True`).

## Prinsip anti-lookahead

1. **Batas waktu keras (`cursor_close_utc`):** Setiap permintaan mengembalikan hanya candle 1h yang sudah tutup, kurva ekuitas `[:cursor + 1]`, keputusan hingga `cursor_close_utc`, serta marker masuk/keluar yang sudah terjadi.
2. **Posisi terbuka tanpa bocoran exit:** Model `ReplayOpenPosition` sengaja tidak menyertakan `exit_time_utc`, `exit_price`, `close_reason`, maupun `net_pnl_usd` terealisasi. Return belum terealisasi dihitung dari harga tutup candle terakhir yang sudah teramati (`mark_price`).
3. **Verifikasi akhir hanya di bar terakhir:** Field `final_matches_frozen_run` bernilai `null` pada seluruh bar perantara (`cursor < total_bars - 1`), dan hanya diverifikasi terhadap metrik `overall` manifest beku ketika `cursor == total_bars - 1`.
4. **Integritas dataset:** Setiap frame memvalidasi `dataset_hash` SHA-256 terhadap manifest beku run. Mutasi satu candle masa depan akan ditolak dengan HTTP `409`.
5. **Invariansi langkah & kecepatan:** Melangkah maju (`+1`), mundur (`-1`), melompat ke `OOS`, menggeser scrubber, atau mengubah kecepatan (`0.5×`–`8×`) menghasilkan `replay_state_hash` yang identik untuk indeks `cursor` yang sama.

## Kontrak HTTP

`GET /api/v1/arena/runs/{run_id}/replay?cursor=0&symbol=BTC`

- Membutuhkan sesi login aktif (`CurrentUser`). Pemilik run diperiksa ketat (`404` bila diakses akun lain).
- Tidak memodifikasi database dan tidak memerlukan body.

| Kode HTTP | Arti |
| --- | --- |
| `200` | Mengembalikan `ReplaySnapshotResponse` (`candles`, `participants`, `running_metrics`, `open_positions`, `closed_trades`, `current_bar_decisions`, `markers`, `replay_state_hash`, `final_matches_frozen_run`). |
| `400` | `cursor` di luar `[0, total_bars - 1]` atau `symbol` tidak termasuk dalam run. |
| `401` | Sesi berakhir atau belum login (UI langsung menghapus seluruh state replay). |
| `404` | Run tidak ditemukan pada akun aktif. |
| `409` | Dataset beku tidak tersimpan atau hash dataset tidak cocok. |

## Kontrol antarmuka di `/arena`

- Dimuat **hanya setelah klik** `BUKA REPLAY INTERAKTIF` (tanpa polling otomatis saat halaman dibuka).
- Tombol kontrol: `|<` (awal), `← -1` (mundur 1 candle), `PUTAR` / `JEDA` (auto-jeda saat tab tersembunyi atau mencapai bar akhir), `+1 →` (maju 1 candle), `OOS` (lompat ke batas out-of-sample), `>|` (akhir), scrubber posisi, pilihan kecepatan (`0.5×`, `1×`, `2×`, `4×`, `8×`), pemilih profil marker, serta pemilih simbol untuk run multi-simbol.
- Pintasan keyboard pada panel kontrol: `Space` (putar/jeda), `ArrowLeft` (`-1`), `ArrowRight` (`+1`).
- Loop pemutaran tidak tumpang tindih: frame berikutnya hanya dijadwalkan setelah respons frame sebelumnya selesai diterima. Pergantian run atau sesi membatalkan permintaan lama (`AbortController`).

## Pengujian

```sh
.venv/bin/python -m ruff check custom/engine/replay.py custom/api/routers/arena.py custom/tests/test_m7_interactive_replay.py
.venv/bin/python -m pytest custom/tests/test_m7_interactive_replay.py -q
npm run test:e2e --prefix web -- tests/arena.spec.ts --workers=1
```