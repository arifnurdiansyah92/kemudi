# Alur kerja pod di Kemudi

Untuk Delivery Manager dan pod: tim kecil berisi satu Product Developer Business dan satu Product Developer Technical yang bekerja dalam *bet*, bukan sprint. Sebuah bet punya *appetite* (waktu yang kita mau habiskan) dan melewati empat gate. Halaman ini menjelaskan di mana setiap langkahnya di Kemudi, apa yang dihitung otomatis, dan apa yang tetap dikerjakan orang.

Alur ini dinyalakan per proyek. Proyek lain tidak berubah, dan penyiapannya bisa dibatalkan.

## Menyiapkan

1. **Nyalakan di proyek pertama.** Pengaturan proyek, *Alur kerja pod*. Isi nama cluster, Delivery Manager, Tech Anchor, dan pasangan PD tiap pod. *Lihat perubahannya* adalah percobaan yang tidak mengubah apa pun: ia menyebut kolom yang berganti nama, kolom dan lane baru, field yang ditambahkan, dan kartu selesai yang akan dihitung belum selesai. *Batalkan* mengembalikan nama kolom, posisi kartu, dan tanggal selesainya.
2. **Proyek berikutnya** memakai cluster yang sama. Batas WIP dan Expedite dihitung bersama untuk semua proyek di cluster.
3. **Isi sisi kliennya:** siapa yang boleh menandatangani apa (G1, UAT, CR, BAST), jenis kontrak, nilai kontrak, SLA keputusan, Account Manager.
4. **Pasang webhook repo** (Pengaturan, *Integrasi*) beserta secret-nya, untuk event push, pull request, dan review, supaya kartu bergerak dari commit dan pull request. Satu repo hanya punya satu webhook papan: bila repo itu juga terhubung ke papan lain, nomor `TG-123` di sana adalah kartu yang berbeda.
5. **Salin kit repo** ke setiap repo: `python scripts/pod-repo-kit.py ../nama-repo --host github` (atau `gitlab`). Isinya AGENTS.md, aturan perubahan, cek CI, dan template deskripsi PR, spec, bet card, rilis, dan UAT. Di Git host: lindungi branch utama, wajibkan check `kemudi-policy` dan minimal satu review.
6. **Ambil baseline.** `python scripts/pod-baseline.py features ...` membuat daftar fitur selesai dari Taiga lama untuk dikoreksi, lalu `report` menghitung lead time, change failure rate, rework, tunggu review, dan bus factor. Petunjuknya ada di awal berkas itu. Ketik hasilnya di Flow, *Flow review bulanan*, *Baseline dan angka isian*, sebelum target dikunci.
7. **Latihan satu kartu** dari Intake sampai Live dengan kedua PD, lalu arsipkan.

Kalender memakai Senin sampai Jumat, 09.00 sampai 17.00 WIB, dan libur nasional serta cuti bersama 2026 dan 2027 sesuai SKB 3 Menteri. Semuanya bisa diubah di Flow, *Cluster*.

## Langkah demi langkah

| Langkah | Di Kemudi | Yang terjadi otomatis |
|---|---|---|
| Intake dan label kontrak | Papan, *Permintaan baru*: kata-kata klien, pengirim, bukti. Label dan pasal di kartu. *Pekerjaan kita sendiri* di proyek klien (skills, tech debt) menjadi kartu Intangible tanpa gate. | Draf balasan ke klien. Permintaan yang muncul setelah sign-off disarankan sebagai calon CR. Kartu tanpa label ditandai setelah 1 hari kerja. |
| Bet review dan G0 | Flow, *Sekarang*: bet untuk review berikutnya, apa yang belum lengkap, pod mana yang punya tempat. *Catat G0* di kartu. | Kartu pindah ke Shaping di lane pod, atau menunggu di Intake bila pod penuh. Keputusan dan alasan ditulis di kartu. |
| Shaping dan G1 | Daftar G1 di kartu: spec, acceptance test, kelas data, bacaan Tech Anchor. *Catat G1* sekaligus mencatat pertanyaan ke klien. | Draf pesan ke klien dengan tenggatnya. Kartu ke Ready hanya setelah penanda tangan resmi menjawab tertulis. Kartu yang terlanjur lewat tanpa tanda tangan menjadi merah, dan G2 tidak bisa lulus. |
| Build harian | *Mulai membangun*, lalu commit `TG-123 <pesan>`. Serah terima harian dari Flow. | Jam appetite. `TG-123 #waiting-for-review` memindahkan kartu. Peringatan bila lewat separuh appetite dan test yang lulus belum separuh. |
| Review dan merge | Di Git host, dengan template deskripsi dan `.kemudi/policy.toml`. | Waktu tunggu review pertama. PR yang menunggu lebih dari 8 jam kerja naik ke Delivery Manager. |
| G2 dan rilis | Daftar G2 di kartu, *Catat G2*, lalu *Catat rilis*. | G2 tidak bisa lulus tanpa UAT, CI, review sesuai tier, dan rollback yang dicoba. Tanggal G3 dijadwalkan dua minggu setelah rilis. |
| UAT dan BAST | *Kirim UAT*, *Catat jawaban* dengan jumlah lulus dan gagal, *Kirim BAST*. | Jam appetite berhenti selama di klien. Pengingat sehari sebelum tenggat, lalu ke AM. "Disetujui dengan catatan" menahan G2 sampai catatannya ditutup. |
| G3 | *Catat G3* di kartu Live: hasil, pelajaran, biaya AI, insiden. | Waktu yang terpakai dan waktu tunggu klien sudah terisi. |
| Change request | Label calon CR membuka lembar CR di kartu. Semua CR di halaman Kontrak. | Kartu ditahan. Harga dari hari kerja manusia, buffer menurut tier, dan biaya AI sendiri. Lampiran adendum (Word) dengan jejak bukti. Bukti CR tidak dilampirkan ke kartu, dan hanya dibuka oleh yang boleh melihat harga. Lewat 10% nilai kontrak perlu keputusan PMO. |
| Expedite dan insiden | *Permintaan baru*, *Insiden produksi*. | Masuk lane Expedite, melewati WIP pod. Satu aktif per cluster; yang kedua menunggu keputusan Delivery Manager. |
| Circuit breaker | Kartu menjadi merah, *Putuskan di G0*: susun ulang, pecah, atau hentikan. | Tidak ada perpanjangan. Sesudah disusun ulang, G1 diulang: pertanyaan yang masih di klien ditarik, dan tanda tangan serta UAT lama tidak dihitung. Sisa yang dipecah menjadi bet baru. |
| Rotasi | Template serah terima di kit repo. | Bus factor dari `pod-baseline.py report`, diketik di Flow. |
| Flow review bulanan | Flow, *Flow review bulanan*: delapan metrik, target, baseline, sinyal stop, ke mana harinya habis. *Simpan angka ini* menyimpan lembarnya. | Saran go, adjust, atau stop menurut aturan yang disepakati. Keputusannya tetap di rapat. Tindakan perbaikan menjadi kartu Intangible. |

Bet card, spec, serah terima, dan catatan G3 bisa disalin dari kartu atau Flow, terisi dengan yang sudah diketahui Kemudi.

## Yang dihitung, persis

- **Appetite**: hari kerja saat kartu berada di Building atau Waiting for review. S 5, M 10, L 20 hari. Sebuah hari dihitung bila jamnya berjalan sebentar pun di jam kerja hari itu. Berhenti di Waiting for client, dan selesai di G2.
- **SLA klien**: hari kerja pertama setelah pertanyaan dikirim adalah hari ke-1. Dikirim setelah pukul 17.00 berarti dikirim besoknya.
- **WIP**: 1 bet di Shaping dan 1 di Building ditambah Waiting for review per pod. Perubahan kecil safe zone dan Intangible tidak dihitung. Delivery Manager boleh melewati batas dengan alasan yang tertulis di kartu.
- **Lead time**: hari kerja dari pertama kali Ready sampai pertama kali Live.
- **SLE** muncul setelah 6 bet selesai. Sebelum itu batas usia kolom dipakai, dan bisa diubah di Flow, *Cluster*.

## Awak di proyek pod

Awak mati sampai dinyalakan. Sebelum itu:

1. Sepakati dengan penanggung jawab keamanan informasi host model mana yang boleh memproses apa, lalu tulis di `infra/.env`:
   `KEMUDI_LLM_ROUTES={"api.contoh.com": "company"}`. Nilainya `company` (akun perusahaan tanpa pelatihan model), `gateway` (gateway internal dengan log), atau `onprem`.
   Data internal boleh ke ketiganya. Data pribadi hanya `gateway` atau `onprem`. Rahasia klien juga begitu, ditambah izin tertulis klien yang dicatat di pengaturan alur kerja pod. Host yang tidak ditulis tidak dipakai Awak: ia membaca seluruh isi repo, jadi kartu publik pun dihitung internal.
2. Aturan yang sama berlaku untuk draf intake, baseline kontrak, dan pemeriksaan CR. Tanpa itu, semuanya tetap bisa dikerjakan sendiri.

Cara kerjanya: PD Technical memindahkan kartu ke Building, menulis tugasnya di komentar (boleh dengan baris `Boleh ubah:` dan `Jangan sentuh:`), lalu memasang tag `agent-ready`. Awak bekerja di branch kartu, melanjutkan commit orang yang sudah ada, dan berhenti setelah 3 kali atau 45 menit. Bila selesai, kartu ke Waiting for review dan teks untuk pull request ada di komentar. Orang yang membuka pull request, memeriksa, dan merge. Awak baru mulai setelah G1 ditandatangani klien, dan hanya melihat satu proyek pada satu waktu: salinan repo proyek lain dihapus sebelum ia berjalan. Untuk potongan berikutnya, tulis brief baru dan pasang lagi tag-nya.

Diff di atas 400 baris atau perubahan pada acceptance test, CI, migrasi lama, dan dependensi ditolak, begitu juga pekerjaan yang membatalkan commit orang di branch yang sama. `.kemudi/policy.toml` yang salah tulis menghentikan Awak sampai diperbaiki. Pengecualian ukuran: tag `large-diff-ok` dengan alasan di komentar.

## Bila ada yang mati

- **Kemudi AI mati** (layanan `kemudi-orchestrator`): papan, lane, batas WIP, bet card, commit, dan pull request tetap jalan. Gate dan jawaban klien dicatat setelah layanan kembali. Permintaan bisa dicatat dengan *Catat tanpa Kemudi AI*.
- **Kemudi mati seluruhnya**: pod terus bekerja dari repo. Spec, acceptance test, aturan perubahan, dan cek CI semuanya ada di sana. Setelah kembali, catat keputusan dengan tanggal sebenarnya.

## Yang sengaja tidak ada di Kemudi

- Survei pulse. Di tim kecil, survei di aplikasi tidak bisa anonim. Adakan di tempat lain, lalu ketik rata-ratanya.
- Mengirim pesan ke klien. Kemudi menyusun drafnya; orang yang mengirim.
- Angka per orang.
- Scan keamanan, lisensi, dan secret. Itu tugas CI repo.
