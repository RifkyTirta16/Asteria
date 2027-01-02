# Roadmap Asteria

**Acuan awal [093042b](https://github.com/RifkyTirta16/Asteria/commit/093042b0e024f50a35b854bd5438d5aea1820aa1)**

M1–M5, M6.5 dan M7 sudah terintegrasi di main. M6 tetap eksperimen simulasi. M8 menambahkan pemantauan paper dari ponsel dan Telegram pribadi. Hasil riset tidak boleh mengaktifkan strategi pada worker. Eksekusi uang asli tetap dilarang.

**Mulai dari [pembagian tugas](docs/DEVELOPMENT_TASKS.md)** · [Arsitektur](docs/ARCHITECTURE.md) · [Cara menguji](docs/TESTING.md) · [Cara menjalankan](README.md)

## Posisi saat ini

Nomor di tabel pertama mengikuti [roadmap lama yang diarsipkan di Git](https://github.com/RifkyTirta16/Asteria/blob/093042b0e024f50a35b854bd5438d5aea1820aa1/ROADMAP.md). “Tersedia” berarti ada implementasi yang bisa diperiksa. Kesiapan operasi jangka panjang dinilai terpisah.

| Fase lama | Status | Bukti dan batasan |
| --- | --- | --- |
| 0–2 | Tersedia | [CLI](custom/cli.py), [data dan WebSocket](custom/data), [RiskGate](custom/engine/risk_gate.py), [backtester](custom/engine/backtester.py) |
| 2B–3 | Tersedia sebagian | [Copilot](custom/engine/copilot.py), filter rezim dan [integrasi desktop](custom/integration). Build Qt belum diverifikasi di sini. |
| 4–5C | Eksperimen | [Riset ranging](custom/research/fase5c_ranging_research.py), [snapshot](custom/data/snapshot_store.py) dan [laporan walk-forward](custom/reports/walk_forward_ranging_180d_report.md) tersedia. |
| 6 | Tersedia | [Penyimpanan per pengguna dan migrasi](custom/storage). Lihat C2 dan C3 untuk uji klaim serta idempotensi. |
| 7–8 | Tersedia | [FastAPI](custom/api/routers), [web](web/app), [tes browser](web/tests), dan pekerjaan backtest persisten (`fb08`) yang direkonsiliasi saat restart. |
| 9 | Tersedia | [CI](.github/workflows/ci.yml), [panduan deployment](DEPLOY.md), retensi snapshot, backup SQLite terverifikasi, supervisor M9, dan bukti soak riil 24 jam tanpa pengawasan (`1.441/1.441` healthy, `100.00%`, `0` crash) di [laporan soak 24 jam](custom/reports/m9_soak_24h_report.md). |

[Laporan strategi v2](custom/reports/strategy_research_v2_180d_report.md) mencatat **0 dari 4 profil** lolos keenam kriteria pada data di luar periode pengembangan. Simpan hasil tersebut sebagai pembanding saat menguji strategi baru.

## Urutan pengembangan

Status implementasi mengikuti daftar tugas. Hasil eksperimen dinilai terpisah dari kelulusan tes kode.

| Target | Hasil yang ingin dicapai | Syarat selesai |
| --- | --- | --- |
| M0 · Selesai | Refactor, README dan CI | [CI acuan](https://github.com/RifkyTirta16/Asteria/actions/runs/52131379734) lulus |
| M1 · Selesai | [Risiko dan konsistensi ledger](docs/RISK_MANAGEMENT.md) | C1 (`3df908a`): matriks margin terkunci, lantai ekuitas isolated, pergantian hari, penolakan order & klaim atomik diuji di web & CLI (`205/205` pytest offline lulus) |
| M2 · Selesai | [Autonomous Core](docs/AUTONOMOUS_CORE.md) | C2 (`4f20a8b`) & C3 (`6dc8673`) + I1: migrasi `fb03`, keputusan bertahan setelah restart FastAPI, lease dua worker tanpa duplikasi, kontrol idempoten & default `stopped`/`observe` (operasi 24 jam tetap dinilai terpisah di M9) |
| M3 · Selesai | [Mission Control](docs/MISSION_CONTROL.md) | G1 (`bb2f365`), G2 (`f8a338e`), G3 (`cbab599`) & I1: telemetri nyata, staleness heartbeat, timeline dedup cursor, kontrol terkonfirmasi server, `409` multi-tab & modal `Emergency Stop` (`15/15` Playwright + integrasi live lulus) |
| M4 · Selesai | [Jurnal dan memori AI](docs/AI_MEMORY.md) | Migrasi `fb04`, `AIMemoryRepository`, redaksi rahasia/prompt, reservasi anggaran AI atomik & hold `UNCERTAIN_BILLING`, evaluasi terpisah, pencarian anti-look-ahead, fallback deterministik vs `HOLD` wajib AI, ekspor/hapus memori, dan `DecisionJournalPanel` di Mission Control (`210/210` pytest offline + `17/17` Playwright + E2E live `M4_LIVE_E2E_PASSED`) |
| M5 · Selesai | [Strategy Arena](docs/STRATEGY_ARENA.md) | Mesin `custom/engine/arena.py`, migrasi `fb05` (`arena_runs`), manifest beku (`dataset_hash`, `assumptions_fingerprint`, deteksi celah `incomplete`), pemetaan deterministik `order_key`, verifikasi replay bit-for-bit, uji zero-lookahead, larangan peringkat beda asumsi, `NO_AUTO_PROMOTION=True`, serta halaman `/arena` dengan tabel perbandingan, kurva ekuitas tersinkronisasi & rincian keputusan (`215/215` pytest offline + `19/19` Playwright + `M5_LIVE_E2E_PASSED`) |
| M6 · Eksperimen | [Studi rezim lanjutan](docs/REGIME_STUDY.md) | [Uji 30 dan 180 hari](custom/reports/regime_study_180d.md) selesai. Kandidat tertinggal 2,22 poin persentase pada evaluasi 180 hari. Pertahankan sebagai eksperimen. |
| M6.5 · Selesai | [Operasi paper](docs/OPERATIONS_M65.md) | PR #4 (`eac770d`) & PR #5 (`69ee0b4`) di `main`. Backend lulus 235 tes offline & 4 tes publik; UI Mission Control, FIX-10 & FIX-11 lulus `28/28` Playwright + integrasi live `fb06` mode `observe` + isolasi 2 akun. |
| M7 · Selesai | [Replay interaktif](docs/INTERACTIVE_REPLAY.md) | Branch `tirta/interactive-replay-m7`: `custom/engine/replay.py`, `GET /api/v1/arena/runs/{run_id}/replay`, `InteractiveReplayPanel` di `/arena` (jeda, langkah `-1/+1`, `OOS`, kecepatan `0.5×–8×`, scrubber, anti-lookahead server & verifikasi `replay_state_hash`). |
| M8 · Selesai | [Pemantauan seluler dan Telegram](docs/M8_MONITORING.md) | PR #7 (`2ea5985`), Vercel Daemons (`435cbb9`, `706e28c`) & sinkronisasi kolom `fb04`/`fb06` Neon Postgres (`be441f7`). Migrasi `fb07`, `MobileMonitoringCard`, `/settings#telegram`, PWA strict allowlist SW + `/offline.html`, suite Playwright M8 aktif di CI, dan alur `/start` + `/status` terverifikasi live di `https://asteria-psi-nine.vercel.app`. |
| M9 · Uji cloud berjalan | [Operasi 24 jam](docs/OPERATIONS_M9.md) | [Lokal](custom/reports/m9_soak_24h_report.md) lulus 1.441/1.441 probe, nol restart, +23,52 MiB. Database uji lokal tidak berisi keputusan. Observasi Vercel + Neon menggunakan akun uji terpisah, mulai 1 Januari 2027 pukul 15.03 WIB dengan batas 24 jam. Verifikasi jeda otomatis, kesinambungan candle BTC 1 jam, nol duplikat, nol order dan nol pemakaian AI setelah selesai. |
| M10 · Eksperimen | [Audit strategi](docs/M10_FOUNDATION.md) | [Pengukuran v2](custom/reports/m10_audit_90d.md) memisahkan 432 jam validasi dan 432 jam uji akhir dari dataset 90 hari. Keempat profil merugi, sementara beli dan tahan naik 4,13%. [M10-4 pra-terdaftar](docs/M10_4_PREREGISTERED_STUDY.md) menguji `BTC` 1j arah (`U1+U2`, 31 trx, `INSUFFICIENT_SAMPLE`, SHORT justru `+842,93 USD` di U2) dan 4 hipotesis 4j pada 550 hari disjoint (`37–112` trx/jendela, **0/4 lulus**; `funding_carry_trend_4h` gagal `-14,30%` OOS & `-23,16%` val karena `0` SHORT). Anggaran USD 0. Promosi otomatis tetap mati. |
| M10.5 · Eksperimen | [Diagnosis per transaksi](docs/M10_5_TRADE_DIAGNOSTICS.md) | Dua uji akhir BTC 1 jam mencatat 13 transaksi, 10 rugi. Sembilan sudah rugi pada harga acuan dan satu menjadi rugi setelah biaya eksekusi. Catat sampel long dan short terpisah pada periode baru. Strategi dan worker tetap sama. |
| Eksperimen lokal | [OpenCode dan Ollama](docs/OPENCODE_TRIAL.md) | Enam jawaban valid menyetujui seluruh usulan yang dinilai, tiga panggilan kehabisan waktu. Simulasi parsial mencatat lima kerugian dari enam transaksi. Pertahankan AI di luar worker. Uji manfaat pada data terpisah setelah semua panggilan stabil. |
| M11 · Eksperimen lokal | [Lab AI lokal (Ollama / GGUF)](docs/M11_LOCAL_AI_LAB.md) | [Hasil 4 periode BTC 1j](../custom/reports/m11_local_ai.md) (`24` sinyal): kontrol tanpa AI `+937,62 USD` (`8,00%` DD); `qwen2.5-coder:3b` (`24/24`) `+529,76 USD` (`−407,86 USD`, `3,64%` DD) karena menahan seluruh `14/14` SHORT dan menyetujui `10/10` LONG. `qwen3.5:4b` (`--text-gguf`) & `nemotron-3-nano:4b` (`--preload --mmap`) masing-masing `4/24` lalu timeout di sinyal #5 pada RAM 7,1 GiB. AI tetap di luar worker. |
| M11 · Gemini publik | [Uji 24 sinyal memakai BYOK](docs/M11_GEMINI_PREVIEW.md#hasil-2-januari-2027) | Gemini 3.5 Flash-Lite memberi 24/24 jawaban valid di Preview. Simulasi BTC 1 jam mencatat 7/13 menang (53,85%) dan +USD 1.174,14. Tanpa AI, 11/24 menang (45,83%) dan +USD 937,62. Hasil eksploratif ini perlu diuji pada periode baru. Worker tetap tanpa filter M11. |
| M12 · Uji paper 24 jam | [BTC dengan dan tanpa filter Gemini](docs/M12_LIVE_PAPER.md) | Preview privat siap untuk aktivasi pemilik. Dua saldo virtual USD 10.000, sinyal 1 jam, konfirmasi 4 jam, maksimal 24 panggilan. Verifikasi harga awal, celah data, jurnal, biaya, posisi akhir dan win rate setelah penutupan. |

## Cara memperbarui

Catat pekerjaan aktif dan hambatan di [daftar tugas](docs/DEVELOPMENT_TASKS.md). Saat target tercapai, tambahkan bukti tes atau PR di sini dan perbarui panduan terkait. Jangan menandai fitur selesai hanya karena spesifikasi atau tampilannya sudah tersedia.
