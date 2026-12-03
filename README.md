# Sortir Foto

Aplikasi desktop sederhana untuk menyeleksi foto dengan cepat.

- Foto asli berada di **Folder A**.
- Foto yang kamu pilih akan **dipindahkan (cut)** ke **Folder B**.
- Foto yang dilewati **tetap** berada di Folder A.

Cocok untuk memilah hasil pemotretan: lihat satu per satu, tekan tombol
untuk memindahkan yang layak simpan ke Folder B, lewati sisanya.

## Fitur

- Tampilan berfokus pada pratinjau: foto mengisi hampir seluruh jendela.
- Pratinjau ringan: foto dibaca langsung pada ukuran layar, disimpan dalam
  cache, dan foto berikutnya/sebelumnya disiapkan di latar belakang sehingga
  tombol panah terasa instan.
- Panel pengaturan folder bisa disembunyikan lewat tombol **Atur folder**.
- Nama file, ukuran, dan posisi foto ditampilkan sebagai overlay di atas pratinjau.
- Navigasi bebas maju/mundur dengan tombol panah `←` dan `→`.
- Pindah file sungguhan (`cut`), bukan salin.
- Nama file bentrok ditangani otomatis (`foto (1).jpg`, `foto (2).jpg`, ...).
- Undo (`Ctrl+Z`) untuk mengembalikan foto terakhir dari B ke A.
- Opsi menyertakan subfolder di Folder A.
- Format yang tidak bisa dipratinjau (mis. RAW/HEIC tanpa plugin) tetap
  ditampilkan sebagai placeholder dan tetap bisa dipindahkan.
- Folder terakhir yang dipakai diingat di `~/.config/sortirfoto/config.json`.
- Mendukung rotasi otomatis berdasarkan EXIF.

## Kebutuhan

- Python 3.9 atau lebih baru
- Tkinter (biasanya sudah termasuk Python)
- [Pillow](https://python-pillow.org/) untuk membaca foto

## Instalasi

```bash
pip install -r requirements.txt
```

Jika Tkinter belum ada di Linux (Debian/Ubuntu):

```bash
sudo apt install python3-tk
```

Pillow dari repositori distro kadang terpisah menjadi dua paket. Bila
pratinjau bermasalah, pasang juga:

```bash
sudo apt install python3-pil python3-pil.imagetk
```

> Program tetap berjalan tanpa `python3-pil.imagetk` karena ada fallback
> pratinjau lewat PNG, hanya sedikit lebih lambat.

## Menjalankan

```bash
python3 sortir_foto.py
```

Atau langsung dengan folder awal:

```bash
python3 sortir_foto.py /path/ke/folder-A /path/ke/folder-B
```

Kemudian:

1. Klik **Atur folder** jika panel folder belum tampil. Pilih **Folder A**
   (sumber foto) dan **Folder B** (tujuan) lewat tombol **Pilih**, atau ketik
   path-nya lalu tekan Enter. Panel otomatis tertutup setelah kedua folder
   diisi agar pratinjau lebih luas.
2. Tinjau foto yang tampil. Gunakan `←` / `→` untuk melihat foto sebelumnya
   atau berikutnya.
3. Tekan **Pindahkan ke B** (atau `Spasi`) untuk memindahkan foto, atau
   **Lewati** untuk membiarkannya di A.

## Pintasan keyboard

| Tombol | Aksi |
| --- | --- |
| `→` / `S` | Foto berikutnya (foto ini tetap di Folder A) |
| `←` / `P` | Foto sebelumnya |
| `Spasi` / `Enter` / `D` | Pindahkan foto ke Folder B |
| `Ctrl+Z` | Undo pemindahan terakhir |
| `O` | Buka foto dengan aplikasi penampil bawaan |
| `R` | Pindai ulang Folder A |

## Catatan

- **Pindah, bukan salin.** File benar-benar dipindahkan dari A ke B.
  Jika A dan B berada di disk berbeda, prosesnya menyalin lalu menghapus
  file asli (lebih lambat, tetapi aman).
- **Folder A dan B tidak boleh sama.** Program akan menolaknya.
- Jika Folder B berada di dalam Folder A, Folder B otomatis dikecualikan
  saat pemindaian agar foto yang sudah dipindah tidak muncul lagi.
- Setelah semua foto ditinjau, layar akan menampilkan ringkasan. Tekan `R`
  untuk memindai ulang, atau `←` untuk melihat foto terakhir.
- File selain foto diabaikan. Ekstensi yang dikenali: JPG/JPEG, PNG, GIF,
  BMP, WEBP, TIFF, ICO, HEIC/HEIF, AVIF, JXL, serta RAW umum
  (CR2/CR3, NEF, ARW, DNG, RAF, ORF, RW2, SRW, PEF).
