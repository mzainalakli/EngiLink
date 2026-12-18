"""Titik masuk PyInstaller untuk EngiLink.exe (tanpa jendela konsol)."""
import sys

if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        from engilink.gui import selftest

        sys.exit(selftest())
    from engilink.gui import main

    main()
