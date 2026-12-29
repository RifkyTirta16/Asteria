# Panduan pengujian

[Perintah lengkap](../README.md#pengujian) · [Workflow GitHub](../.github/workflows/ci.yml) · [Tugas](DEVELOPMENT_TASKS.md)

Jalankan dari root repo setelah [instalasi lokal](../README.md#mulai-lokal). Gunakan database sementara tanpa kredensial produksi. Tes bertanda live hanya membaca layanan pasar publik.

## Pilih pemeriksaan berdasarkan perubahan

| Perubahan | Pemeriksaan |
| --- | --- |
| Markdown | Periksa tautan, contoh JSON, kesesuaian rute dan git diff --check |
| C1 | Jalankan tes risiko di bawah, lalu seluruh suite offline. Tambahkan kasus yang belum ada di [matriks](RISK_MANAGEMENT.md). |
| C2–C3 | Uji migrasi database kosong dan upgrade, rollback transaksi, akses lintas akun, restart serta dua worker di PostgreSQL |
| G1–G3 | TypeScript, lint, format, build dan Playwright. Periksa sesi berubah, keyboard, layar sempit, status kosong dan kegagalan jaringan. |
| M6 | [Uji studi rezim](REGIME_STUDY.md#validasi-dan-pengulangan) mencakup batas rasio, data hilang, pemisahan periode, otorisasi dan dampak pada ledger. |
| M6.5 | Jalankan `.venv/bin/python -m pytest -q custom/tests/test_m65_operational.py`. Gunakan database uji, akun sementara dan transport HTTP tiruan untuk BYOK. Periksa satu keputusan per candle setelah restart dan pembatalan saat menunggu AI. [Panduan operasi](OPERATIONS_M65.md). |
| M8 | Jalankan `.venv/bin/python -m pytest -q custom/tests/test_m8_monitoring.py`. Gunakan Telegram tiruan dan database sementara. Periksa migrasi `fb06 → fb07 → fb06 → fb07`, dua akun, pencabutan saat kirim, persaingan worker serta [uji privasi PWA](M8_MONITORING.md#privasi-pwa-dan-uji-penerimaan). |
| I1 | Jalankan kedua suite, server sementara dan [tes browser lengkap](../README.md#tes-browser). Cocokkan UI, keputusan dan ledger. |

### Tes terarah untuk C1

```sh
.venv/bin/python -m pytest -q custom/tests/test_risk_gate.py custom/tests/test_paper_trader.py custom/tests/test_storage_multi_tenant.py custom/tests/test_api.py
```

### Pemeriksaan frontend

```sh
npm run typecheck --prefix web
npm run lint --prefix web
npm run format:check --prefix web
npm run build --prefix web
```

Ikuti [langkah Chromium](../README.md#tes-browser) untuk menjalankan Playwright. CI saat ini menjalankan `terminal-offline.spec.ts`, `mission-control.spec.ts`, dan `arena.spec.ts`. Saat menambah spec baru, jalankan secara lokal dan perbarui cakupan CI bersama.

## Sebelum menggabungkan perubahan

Catat SHA, konfigurasi tanpa rahasia, perintah, jumlah lulus, gagal dan dilewati, serta alasan. Periksa kedua job GitHub pada SHA yang sama. CI offline tidak membuktikan koneksi pasar, biaya provider, operasi 24 jam atau integrasi cloud. Jangan mematikan tes untuk memperoleh hasil hijau.

Untuk pengujian 24 jam gunakan akun simulasi khusus. Mulai dari observe, catat heartbeat, candle terlewat, duplikasi keputusan, perubahan saldo, restart dan waktu pemulihan. Hentikan eksperimen jika ada mutasi tak terduga. Simpan hasil anonim dan prosedur reproduksi.
