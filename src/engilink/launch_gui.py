"""Titik masuk PyInstaller untuk EngiLink.exe (tanpa jendela konsol)."""
import sys


def selftest() -> int:
    """Dipakai CI: pastikan semua modul dan Tk ikut terbungkus. Kode 0 = sehat."""
    import tkinter

    from engilink import gui, setup_claude, updater  # noqa: F401

    root = tkinter.Tk()
    root.destroy()
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    from engilink.gui import main

    main()
