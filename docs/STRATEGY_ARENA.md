# Strategy Arena · M5–M7

[Roadmap](../ROADMAP.md) · [Backtester](../custom/engine/backtester.py) · [Laporan pembanding](../custom/reports/strategy_research_v2_180d_report.md)

Pertanyaan pertama adalah apakah filter rezim memperbaiki hasil setelah biaya dibanding baseline. Mulai dari baseline_legacy dan regime_filtered. Setiap peserta memiliki saldo simulasi, posisi dan jurnal terpisah dari akun utama.

## Protokol satu eksperimen

1. Bekukan manifest berisi ID run, commit, hash dataset, sumber dan celah data, simbol, interval, rentang UTC, modal, konfigurasi risiko, parameter, biaya, slippage dan funding. Catat seed bila ada pengacakan.
2. Pisahkan periode pengembangan dan evaluasi sebelum memilih parameter. Terapkan periode pemanasan indikator yang sama. Jangan memilih ulang parameter berdasarkan hasil evaluasi akhir.
3. Jalankan profil pada urutan candle identik. Hanya gunakan informasi yang tersedia saat keputusan. Bila data wajib hilang, tandai run tidak lengkap beserta rentang yang terdampak.
4. Simpan kurva ekuitas, return neto, drawdown maksimum, biaya, jumlah transaksi, win rate dan eksposur. Sajikan per periode dan per rezim. Tampilkan sampel kecil secara eksplisit. Hindari peringkat tunggal untuk run dengan asumsi berbeda.
5. Jalankan ulang dari manifest dan cocokkan waktu, alasan keputusan, order serta metrik. Gunakan pemetaan konsisten untuk ID acak. Jika memakai AI, rekam keluaran yang diizinkan untuk replay dan laporkan biaya terpisah.

## Studi rezim M6

Gunakan [kontrak studi rezim](REGIME_STUDY.md) untuk membandingkan filter lama dan kandidat pada dataset run yang sama. Hasil pengujian [30 dan 180 hari](../custom/reports/regime_study_180d.md) disimpan terpisah dari portofolio.

## Tampilan dan replay M7 (rencana)

Gemini menyiapkan tabel perbandingan, grafik tersinkronisasi dan rincian per keputusan. Codex menyediakan manifest, validasi kesetaraan run serta data replay. Kecepatan pemutaran hanya memengaruhi tampilan. Melompat mundur memulihkan snapshot sebelum waktu tujuan dan memutar ulang kejadian sampai batas tersebut.

Uji bahwa perubahan candle masa depan tidak mengubah keputusan sebelumnya. Bandingkan hasil putar normal, cepat dan setelah jeda. Tidak ada promosi otomatis strategi pemenang ke worker.
