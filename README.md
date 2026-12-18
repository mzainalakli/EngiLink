# EngiLink

Menghubungkan Claude dengan perangkat lunak teknik. Konektor pertama: **AutoCAD** (Windows, AutoCAD penuh; AutoCAD LT tidak mendukung COM).

## Untuk pengguna

1. Unduh `EngiLink-Setup-X.Y.Z.exe` dari halaman [Releases](../../releases/latest) dan jalankan. Python tidak perlu dipasang.
2. Buka EngiLink. Di dalam jendelanya ada terminal yang menjalankan **Claude Code**. Jika Claude Code belum terpasang, klik **Pasang Claude Code**: pemasang resmi dijalankan di terminal itu dan Anda bisa melihat semuanya. Lalu login dengan akun Claude Anda sendiri.
3. Buka AutoCAD (bukan LT) dengan satu gambar aktif. Titik hijau "AutoCAD" di bar atas menandakan sudah tersambung.
4. Di terminal EngiLink, minta misalnya: "gambar persegi panjang 100x50".

Folder kerja Claude Code bisa diganti lewat tombol folder di bar atas. Tombol **Mulai ulang** memulai sesi baru. EngiLink memeriksa pembaruan sendiri dan memasangnya setelah Anda setuju.

Syarat: Windows 10/11, Microsoft Edge WebView2 Runtime (sudah ada di Windows 11 dan hampir semua Windows 10), dan Git for Windows (dibutuhkan Claude Code di Windows).

Alat EngiLink dipasang ke sesi lewat `claude --mcp-config`, jadi tidak mengubah pengaturan global Claude Code Anda.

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

Struktur: `src/engilink/` (inti), `src/engilink/webui/` (antarmuka: HTML/JS + xterm.js), `src/engilink/connectors/` (satu berkas per aplikasi; tambahkan di `connectors/__init__.py`), `packaging/` (build, installer Inno Setup, uji asap).

Jendela memakai pywebview (WebView2) dengan xterm.js; Claude Code dijalankan di ConPTY lewat pywinpty. `python -m engilink` atau `EngiLink.exe --selftest` menguji jendela, xterm.js, jembatan JS↔Python, dan keluaran PTY end-to-end (dijalankan otomatis di CI).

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
