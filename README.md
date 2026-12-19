# EngiLink

Menghubungkan Claude dengan perangkat lunak teknik. Konektor pertama: **AutoCAD** (Windows, AutoCAD penuh; AutoCAD LT tidak mendukung COM).

## Untuk pengguna

1. Unduh `EngiLink-Setup-X.Y.Z.exe` dari halaman [Releases](../../releases/latest) dan jalankan. Python tidak perlu dipasang.
2. Buka EngiLink dan pilih penyedia AI. **Google Gemini** dan **Groq** punya jatah gratis (cukup akun, tanpa kartu), **OpenRouter** menyediakan model gratis, dan **Anthropic Claude** berbayar dengan kualitas terbaik. Layar sambutan memandu cara membuat API key untuk tiap penyedia; key diuji otomatis dan disimpan aman di Windows (Credential Manager). Jatah gratis dibatasi penyedia dan syaratnya bisa berubah; saat kuota habis EngiLink menunggu atau memberi tahu Anda. Model gratis lebih lemah, jadi hasil gambar rumit bisa kurang rapi.
3. Buka AutoCAD (bukan LT) dengan satu gambar aktif. Titik hijau "AutoCAD" di bar atas menandakan sudah tersambung.
4. Di tab **Chat**, tulis permintaan dalam bahasa biasa, mis. "gambar persegi panjang 100x50 mm". Ada contoh perintah yang bisa diklik.

Di chat:
- Claude menggambar langsung, lalu **memeriksa hasilnya sendiri** lewat pratinjau gambar dan memperbaikinya bila perlu.
- Tombol **↶ Urungkan** membatalkan seluruh perubahan dari permintaan terakhir dalam satu klik.
- Aksi yang lebih berisiko (menjalankan perintah AutoCAD bebas, menjalankan script, menyimpan) **meminta izin** dulu.
- Model AI bisa diganti di **Pengaturan** (Sonnet, Opus, atau Haiku yang lebih hemat).

Sudah punya langganan Claude? Tab **Claude Code** menjalankan Claude Code resmi di dalam jendela ini tanpa API key; Anda login dengan akun sendiri. Folder kerjanya bisa diganti lewat tombol folder.

EngiLink memeriksa pembaruan sendiri dan memasangnya setelah Anda setuju.

Syarat: Windows 10/11 dan Microsoft Edge WebView2 Runtime (sudah ada di Windows 11 dan hampir semua Windows 10). Tab Claude Code juga membutuhkan Git for Windows.

## Tool yang tersedia untuk Claude

`draw_line`, `draw_circle`, `draw_rectangle`, `add_text`, `list_layers`, `create_layer`, `get_entities`, `get_drawing_preview`, `save_document`, `run_command`, `run_script`, `autocad_status`, `engilink_version`.

Tool yang sama dipakai chat bawaan (dalam proses) dan server MCP `engilink-server.exe` (untuk Claude Code/Claude desktop).

Pengaman: `run_command` menolak LISP, `SHELL`, `STARTAPP`, `NETLOAD`, dan perintah pemuat program lain, serta hanya menerima satu baris per panggilan. `run_script` hanya menjalankan file `.scr` yang ada. Tetap uji pada salinan gambar.

## Untuk pengembang

```
pip install -r requirements-dev.txt
python -m pytest
python -m engilink gui        # jendela
python -m engilink serve      # server MCP (stdio)
```

Struktur: `src/engilink/` (inti), `src/engilink/webui/` (antarmuka: HTML/JS + xterm.js), `src/engilink/connectors/` (satu berkas per aplikasi; tambahkan di `connectors/__init__.py`), `packaging/` (build, installer Inno Setup, uji asap).

Jendela memakai pywebview (WebView2) dengan xterm.js; Claude Code dijalankan di ConPTY lewat pywinpty. `EngiLink.exe --selftest` menguji end-to-end di Windows (dijalankan otomatis di CI): jendela, xterm.js, jembatan JS↔Python, PTY, penyimpanan key, koneksi TLS ke Claude API, dan satu percakapan chat lengkap dengan provider palsu. Chat memakai `agent.py` (loop Claude API dengan streaming dan tool use), `tools.py` (menjalankan tool konektor dalam proses), dan `keystore.py` (Credential Manager).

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

## Melampirkan file

Di tab **Chat**, klik 📎, seret file ke jendela, atau tempel gambar (Ctrl+V). Yang didukung: gambar (png, jpg, webp), PDF, Excel (xlsx), CSV/teks, dan DXF; maksimal 5 file per pesan, 10 MB per file. Isi file tidak dikirim semuanya: AI mendapat daftar dan ringkasan, lalu membaca bagian yang perlu. Gambar hanya terbaca oleh model yang mendukung gambar (Gemini dan Claude); model lain diberi tahu agar menyarankan ganti model. File DWG belum bisa dibaca langsung; simpan dulu sebagai DXF atau PDF dari AutoCAD. Isi lampiran dikirim ke penyedia AI yang Anda pilih.

Di tab **Claude Code**, seret file ke terminal: file disalin ke folder `uploads` di folder kerja dan rujukan `@uploads/nama-file` diketikkan otomatis.

