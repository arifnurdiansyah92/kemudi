# NAMA PROYEK

Satu kalimat: aplikasi ini untuk siapa dan menyelesaikan apa.

## Menjalankan

- Pasang: `...`
- Jalankan: `...`
- Sebelum PR: lint `...`, test `...`, acceptance `...`

## Peta kode

- `...`: ...

Pola yang ditiru untuk fitur baru: `...`

## Konvensi

- Commit `TG-123 <pesan>`. Pindah kolom: `TG-123 #waiting-for-review <pesan>`.
- Branch agent `awak/123-nama-pendek`, branch orang `feat/123-nama-pendek`.
- Satu PR maksimal 400 baris. Deskripsinya memakai template.

## Jebakan

Tulis sebagai kalimat spesifik dengan lokasinya, setiap kali agent atau orang tersandung.

- Contoh: tabel `ref_unit` memakai soft delete, selalu filter `deleted_at IS NULL`.

## Untuk agent

- Acceptance test di `tests/acceptance/` adalah definisi selesai dan ditulis manusia. Jangan diubah, dilewati, atau dihapus.
- Jangan menambah dependensi atau mengubah versinya.
- Bila aturan bisnis, teks untuk pengguna, batas, atau hak akses tidak jelas: berhenti dan tanyakan, jangan memilih sendiri.
- Tidak ada data klien di kode, test, atau prompt. Data contoh selalu fiktif.
