# EngiLink

Menghubungkan Claude dengan perangkat lunak teknik. Konektor pertama: **AutoCAD** (Windows, AutoCAD penuh; AutoCAD LT tidak mendukung COM).

## Untuk pengguna

1. Unduh `EngiLink-Setup-X.Y.Z.exe` dari halaman [Releases](../../releases/latest) dan jalankan. Python tidak perlu dipasang.
2. Pasang [Claude Code](https://claude.ai/install) dan login dengan akun Claude Anda sendiri (atau pakai Claude desktop).
3. Buka EngiLink, klik **Hubungkan ke Claude Code** (atau **Claude desktop**).
4. Buka AutoCAD dengan satu gambar aktif, lalu jalankan `claude` dan minta, misalnya: "gambar persegi panjang 100x50".

EngiLink memeriksa pembaruan sendiri saat dibuka dan memasangnya setelah Anda setuju.

## Tool yang tersedia untuk Claude

`draw_line`, `draw_circle`, `draw_rectangle`, `add_text`, `list_layers`, `create_layer`, `get_entities`, `save_document`, `run_command`, `run_script`, `autocad_status`, `engilink_version`.

Pengaman: `run_command` menolak LISP, `SHELL`, `STARTAPP`, `NETLOAD`, dan perintah pemuat program lain, serta hanya menerima satu baris per panggilan. `run_script` hanya menjalankan file `.scr` yang ada. Tetap uji pada salinan gambar.

## Untuk pengembang

```
pip install -r requirements-dev.txt
python -m pytest
python -m engilink gui        # jendela
python -m engilink serve      # server MCP (stdio)
```

Struktur: `src/engilink/` (inti), `src/engilink/connectors/` (satu berkas per aplikasi; tambahkan di `connectors/__init__.py`), `packaging/` (installer Inno Setup, uji asap).

## Merilis versi baru

Dari GitHub: **Actions → Release → Run workflow**, isi versi (mis. `0.1.0`). Workflow membuat tag sendiri.
Atau dari terminal:

```
git tag v0.1.0
git push origin v0.1.0
```

GitHub Actions (`.github/workflows/release.yml`) akan mengetes, membangun `EngiLink.exe` dan `engilink-server.exe` dengan PyInstaller, membuat installer, menghitung SHA-256, dan menerbitkan rilis. Versi diambil dari nama tag. Tag dengan tanda `-` (mis. `v0.2.0-beta1`) menjadi pre-release dan tidak ditawarkan ke pembaruan otomatis.

## Pembaruan otomatis

Aplikasi membaca rilis terbaru dari GitHub, mengunduh `EngiLink-Setup-*.exe`, mencocokkan SHA-256 dengan `SHA256SUMS.txt`, lalu menjalankan installer senyap yang menimpa versi lama. Install per-pengguna sehingga tidak perlu hak admin.

## Catatan sebelum dijual

- **Tanda tangan kode (code signing)** belum ada. Tanpa itu Windows SmartScreen akan menampilkan peringatan, dan pembaruan hanya terlindungi oleh checksum dari rilis yang sama. Tambahkan penandatanganan di workflow sebelum distribusi komersial.
- Belum ada **lisensi** pada repo ini (semua hak dilindungi). Pilih lisensi atau syarat penggunaan sebelum dibagikan.
- Jangan memakai kata "AutoCAD" atau "Claude" sebagai bagian nama produk; keduanya merek pihak lain.
