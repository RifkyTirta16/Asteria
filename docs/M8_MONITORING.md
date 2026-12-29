# M8 · Pemantauan paper dari ponsel

[Roadmap](../ROADMAP.md) · [Tugas](DEVELOPMENT_TASKS.md) · [Brief UI](../GEMINI.md) · [Deployment](../DEPLOY.md#pemantauan-telegram-m8)

Tujuan M8 adalah menjawab dari ponsel apakah bot paper berjalan, apakah heartbeat masih baru dan apakah pengaman aktif. Pemilik yang sudah menautkan chat pribadi dapat meminta laporan atau memilih notifikasi perubahan. Laporan tidak memuat saldo, PnL, email, identitas chat, isi jurnal, alasan bebas dari model atau kredensial.

## Yang tersedia di backend

- [Router pemantauan](../custom/api/routers/monitoring.py) memakai sesi Asteria yang aktif. Setiap operasi tulis memerlukan cookie sesi serta header `csrf-token` yang cocok dengan cookie CSRF. Klien tidak memilih ID akun atau chat.
- [Repository](../custom/storage/repos/monitoring.py) hanya membaca data paper. Permintaan laporan tidak membuat akun atau state baru. Perubahan M8 terbatas pada `telegram_pollers` dan `telegram_links`, ditambahkan oleh [fb07](../custom/storage/migrations/versions/fb07_telegram_monitoring.py).
- [Worker Telegram](../custom/workers/telegram_monitor.py) berdiri sendiri. Tidak ada jalur untuk membuka atau menutup order, mengubah mode, mengaktifkan bot, mengubah risiko, atau memakai penyedia AI dari chat. Seluruh kontrol lama tetap di [Mission Control](MISSION_CONTROL.md).
- PWA, tombol instalasi dan formulir pemasangan Telegram adalah pekerjaan Gemini. Backend dapat diuji tanpa UI baru dan tanpa token Telegram asli.

## Kontrak HTTP

Semua rute di bawah menggunakan awalan `/api/v1/monitoring`. Respons API, termasuk kesalahan sesi, memakai `Cache-Control: private, no-store`. Browser harus mengambil ulang data saat sesi berganti. Lihat aturan service worker di bawah.

| Metode dan jalur | Isi request | Hasil saat sukses |
| --- | --- | --- |
| `GET /status` | Kosong | 200 dengan objek `report` dan `telegram`. Baca-saja, tanpa panggilan Telegram. |
| `POST /telegram/pair` | Kosong | 201 dengan `start_url` dan `expires_at` UTC. Mengganti permintaan tertunda. |
| `POST /telegram/confirm` | `{"code":"<16 digit heksadesimal kecil>"}` | 200 dengan `state="linked"` dan `notifications=false`. |
| `PUT /telegram/preferences` | `{"notifications":true}` atau `{"notifications":false}` | 200 dengan nilai `notifications` yang dikonfirmasi server. |
| `DELETE /telegram` | Kosong | 200 dengan `state="unlinked"`. Aman diulang untuk membatalkan pemasangan atau mencabut tautan. |

### Membaca status

| Field dalam `report` | Arti |
| --- | --- |
| `paper_only`, `as_of` | Selalu `true` dan waktu proyeksi server dalam ISO 8601 UTC. Waktu ini bukan heartbeat. |
| `state`, `mode` | `running`, `paused`, `degraded`, `stopped` atau null. Mode `observe`, `paper` atau null. Null berarti belum ada data. |
| `heartbeat` | `waiting` ketika bot aktif belum punya heartbeat, `fresh` ketika masih di ambang server, `stale` setelah ambang terlewati atau jam maju lebih dari 30 detik, `inactive` ketika tidak berjalan. Tampilkan status degraded secara terpisah sekalipun heartbeat fresh. |
| `heartbeat_at`, `stale_after_seconds` | Waktu UTC dan ambang dalam detik, bisa null. Hitung ulang kedaluwarsa di layar saat waktu berlalu. |
| `kill_switch_active`, `emergency_stop` | Boolean atau null. Yang kedua menandai perlunya pengakuan setelah Emergency Stop. |
| `open_positions` | Jumlah posisi paper yang masih terbuka. Nilai null berarti akun paper belum ada. Nol berarti akun ada dan tanpa posisi terbuka. |

| Field dalam `telegram` | Arti |
| --- | --- |
| `available` | Bot yang dikonfigurasi memiliki polling sukses dalam 90 detik terakhir. Ini terpisah dari heartbeat worker trading. |
| `state` | `unlinked`, `pending`, `awaiting_confirmation` atau `linked`. Tautan lama dapat tetap linked saat worker mati. |
| `expires_at`, `linked_at` | Waktu UTC atau null. Tautan awal hanya dikembalikan oleh operasi pair, tidak bisa dibaca ulang dari status. |
| `notifications`, `delivery_failed` | Persetujuan untuk notifikasi dan hasil gagal pada pengiriman laporan terakhir yang teramati. Tidak menjamin pesan sudah dibaca. |

### Kesalahan dan pemulihan

| HTTP | Penanganan UI |
| --- | --- |
| 401 / 403 | Tangani sesi dan CSRF melalui klien bersama. Bersihkan data privat ketika sesi tidak lagi sah. |
| 409 | `TELEGRAM_ALREADY_LINKED`, `TELEGRAM_PAIR_CONFLICT`, `TELEGRAM_PAIR_INVALID_OR_EXPIRED` atau `TELEGRAM_NOT_LINKED`. Baca ulang status. Jangan membuat tautan atau mengonfirmasi ulang secara otomatis. |
| 422 | Periksa kode dan tipe boolean. Payload confirm dan preferences menolak field tambahan. |
| 429 | Maksimal lima percobaan pair dan lima confirm per akun per menit. Tunggu sebelum mencoba lagi. |
| 503 | `TELEGRAM_UNAVAILABLE` jika konfigurasi atau polling belum siap. Status paper, menonaktifkan notifikasi serta mencabut akses tetap tersedia dengan sesi sah. |

## Memasangkan dan mencabut

1. Login di Asteria. Setelah pengguna menekan tombol tautkan, lakukan pair. Simpan URL hanya di memori tab. Periksa bahwa origin tepat `https://t.me`. Buka lewat tindakan eksplisit tanpa prefetch, referrer, analitik, log, riwayat navigasi internal atau salinan ke clipboard otomatis. Perlakukan tautan sebagai rahasia selama lima menit.
2. Buka bot dan tekan Start di percakapan pribadi. Worker mencocokkan pengirim dengan pemilik chat, menolak grup, pesan terusan, bot, dan pesan lama. Worker mengirim kode untuk dimasukkan ke sesi Asteria yang memulai pemasangan. Kode tidak mengubah batas waktu awal. Jika chat sudah dipakai tautan lain, cabut lewat `/unlink` dari chat itu sebelum mencoba kembali. Satu chat hanya dapat terhubung ke satu pemilik. Jangan bagikan kode.
3. Kirim confirm dari sesi pemilik. Asteria hanya menyimpan sidik kode dan tautan selama pemasangan, serta ID chat terenkripsi dan sidik berkunci untuk pencarian. Hapus kode dan URL dari UI setelah berhasil, gagal permanen, kedaluwarsa, logout atau pindah akun. Jika pesan tidak tiba, buat ulang tautan melalui tindakan pengguna.
4. Gunakan `/status` di Telegram untuk membaca laporan. Satu permintaan diterima per lima detik. Notifikasi perubahan perlu persetujuan terpisah. Saat diaktifkan, keadaan saat itu menjadi pembanding. Perubahan state, mode, kesegaran heartbeat, kill switch, Emergency Stop atau jumlah posisi memicu laporan pada polling berikutnya, maksimum satu per menit. Perubahan singkat di antara pemeriksaan dapat terlewat.
5. Matikan notifikasi untuk tetap dapat meminta laporan manual. Cabut akses lewat DELETE atau `/unlink` di chat untuk menghapus tautan dan identitas chat tersimpan. Perintah lain diabaikan. Pesan yang sudah terkirim atau sudah masuk jaringan tidak dapat ditarik lewat Asteria.

## Operasi dan batasan

Gunakan bot khusus dan satu proses polling. Ikuti [panduan setup](../DEPLOY.md#pemantauan-telegram-m8). Setelah konfigurasi, jalankan dari root repo.

```sh
.venv/bin/python -m custom.workers.telegram_monitor
```

Worker membaca environment proses, lalu `.env` dan `data/local.env` sebagai cadangan. Berikan token hanya kepada worker melalui environment proses. Jangan simpan token di kedua berkas bersama. API hanya perlu ID bot serta kunci dan database yang sama. Worker memeriksa `getMe`, melakukan [long polling](https://core.telegram.org/bots/api#getupdates) dan menerima [tautan Start](https://core.telegram.org/bots/features#deep-linking). Polling tidak bisa digunakan bersamaan dengan webhook. Asteria tidak menghapus webhook atau mengambil alih bot lain.

`--once` melakukan satu polling sungguhan dan dapat mengirim pesan. Untuk tes aman gunakan suite tiruan. Worker menyimpan offset sebelum proses perintah dan mengklaim laporan sebelum I/O. Asteria memeriksa ulang izin sesaat sebelum pengiriman. Kegagalan atau mati mendadak dapat membuat laporan hilang. Pengiriman dengan hasil tidak pasti tidak diputar ulang otomatis. Cabut lewat web bila konfirmasi pencabutan di chat belum terlihat di status. Worker yang mati tidak dapat melaporkan kematiannya sendiri.

## Privasi PWA dan uji penerimaan

Gunakan daftar aset statis publik yang eksplisit. [Cache API tidak mengikuti header cache HTTP secara otomatis](https://developer.mozilla.org/en-US/docs/Web/API/Cache). Lewati semua API, health, readiness, WebSocket, navigasi privat, data RSC, URL berparameter, permintaan non-GET dan origin lain. Sediakan halaman offline generik tanpa data akun. Jangan menyimpan atau mengantrekan aksi saat offline.

- Jalankan `.venv/bin/python -m pytest -q custom/tests/test_m8_monitoring.py`. Seluruh interaksi Telegram pada tes ini menggunakan transport tiruan.
- Untuk integrasi UI gunakan dua akun uji, database sementara, browser baru serta worker tiruan di tes. Buktikan logout, ganti akun, tombol Back, muat ulang offline, koneksi pulih, polling kedaluwarsa, kode sekali pakai, pembatalan, dan pencabutan saat laporan menunggu.
- Periksa Cache Storage, IndexedDB, localStorage, sessionStorage dan URL. Tidak boleh ada data privat atau tautan pemasangan. Verifikasi bahwa navigasi privat saat offline tidak menampilkan data sebelumnya.
- Uji perangkat dengan bot Telegram sungguhan memerlukan konfigurasi bot khusus dan persetujuan pemilik untuk mengirim pesan. Catat hasil secara terpisah tanpa menyimpan identitas chat, tautan atau kode.
