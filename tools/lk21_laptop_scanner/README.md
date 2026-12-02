# LK21 Laptop Movie Scanner

Scanner berjalan langsung dari laptop/PC menggunakan browser Chromium melalui Playwright. Tidak perlu membuka atau menjalankan aplikasi Film Streaming, dan tidak menggunakan `requests` untuk mengambil listing.

## Windows

1. Install Python 3.11+.
2. Buka terminal pada folder ini, lalu jalankan:

```powershell
py -m pip install -r requirements.txt
py -m playwright install chromium
```

3. Scan 5 halaman terbaru dan simpan film yang belum ada ke file JSON:

```powershell
py scan_lk21.py --pages 5
```

4. Untuk scan lebih dalam:

```powershell
py scan_lk21.py --pages 30
```

5. Untuk langsung merge ke katalog lokal (buat backup otomatis `.bak`):

```powershell
py scan_lk21.py --pages 30 --catalog ..\..\assets\catalog\filmstream_catalog.json
```

Default output adalah `lk21_new_movies.json`. Jika LK21 menampilkan halaman verifikasi/akses terbatas, scanner berhenti tanpa mengubah katalog. Tidak ada bypass proteksi akses.

Jika domain atau URL listing berubah, gunakan `--start-url "https://domain-baru/latest"`.
