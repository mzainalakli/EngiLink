"""Jendela kecil EngiLink: status, hubungkan ke Claude, tes AutoCAD, cek pembaruan."""
from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from . import APP_NAME, GITHUB_REPO, __version__, setup_claude, updater
from .connectors.autocad import AutoCADConnector


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} {__version__}")
        self.geometry("520x360")
        self.resizable(False, False)
        self._pending = None

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=APP_NAME, font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Hubungkan Claude dengan AutoCAD.").pack(anchor="w", pady=(0, 12))

        self.status = tk.StringVar(value="Siap.")
        for text, cmd in (
            ("1. Hubungkan ke Claude Code", self.on_claude_code),
            ("2. Hubungkan ke Claude desktop", self.on_claude_desktop),
            ("3. Tes koneksi AutoCAD", self.on_test_autocad),
            ("Cek pembaruan", self.on_check_update),
        ):
            ttk.Button(frame, text=text, command=cmd).pack(fill="x", pady=3)

        ttk.Label(frame, textvariable=self.status, wraplength=480, justify="left"
                  ).pack(anchor="w", pady=(12, 0))
        ttk.Button(frame, text="Halaman proyek",
                   command=lambda: webbrowser.open(f"https://github.com/{GITHUB_REPO}")
                   ).pack(side="bottom", anchor="e")

        # cek pembaruan diam-diam saat dibuka
        self.after(1500, lambda: self.on_check_update(silent=True))

    # --- util ---
    def _bg(self, work, done) -> None:
        def runner():
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001
                result = exc
            self.after(0, lambda: done(result))
        threading.Thread(target=runner, daemon=True).start()

    def _say(self, text: str) -> None:
        self.status.set(text)

    # --- aksi ---
    def on_claude_code(self) -> None:
        self._say("Mendaftarkan ke Claude Code...")
        self._bg(setup_claude.register_claude_code, self._show_result)

    def on_claude_desktop(self) -> None:
        self._say("Mendaftarkan ke Claude desktop...")
        self._bg(setup_claude.register_claude_desktop, self._show_result)

    def _show_result(self, result) -> None:
        if isinstance(result, Exception):
            self._say(f"Gagal: {result}")
        else:
            self._say(result.message)

    def on_test_autocad(self) -> None:
        self._say("Menguji koneksi AutoCAD...")
        self._bg(lambda: AutoCADConnector().status(),
                 lambda r: self._say(r[1] if not isinstance(r, Exception) else f"Gagal: {r}"))

    def on_check_update(self, silent: bool = False) -> None:
        if not silent:
            self._say("Memeriksa pembaruan...")

        def done(result):
            if isinstance(result, Exception):
                if not silent:
                    self._say(f"Tidak bisa memeriksa pembaruan: {result}")
                return
            if result is None:
                if not silent:
                    self._say(f"Anda sudah memakai versi terbaru ({__version__}).")
                return
            self._pending = result
            self._say(f"Versi {result.version} tersedia.")
            if messagebox.askyesno(APP_NAME, f"Versi {result.version} tersedia.\n"
                                   "Unduh dan pasang sekarang? Aplikasi akan ditutup sebentar."):
                self._install_update(result)

        self._bg(updater.check_for_update, done)

    def _install_update(self, update) -> None:
        self._say("Mengunduh pembaruan...")

        def done(result):
            if isinstance(result, Exception):
                self._say(f"Pembaruan gagal: {result}")
                return
            updater.run_installer_silent(result)
            self.destroy()

        self._bg(lambda: updater.download_installer(update), done)


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
