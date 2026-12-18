# Acceptance test

Ditulis orang sebelum G1, satu test per aturan bernomor di spec (R1, R2, ...). Inilah definisi selesai untuk agent.

- Nama test menyebut aturannya, misalnya `test_r1_nik_harus_16_digit`.
- Commit pertama di branch kartu, sebelum agent mulai.
- Agent tidak boleh mengubah, melewati, atau menghapusnya. CI dan Awak memeriksa itu. Bila test salah, orang yang memperbaikinya.
- Data contoh fiktif.
