"""CLI: python -m engilink [gui|serve|setup|update|version]"""
from __future__ import annotations

import argparse
import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="engilink")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="buka jendela EngiLink (default)")
    sub.add_parser("serve", help="jalankan server MCP (stdio)")
    setup = sub.add_parser("setup", help="daftarkan ke Claude")
    setup.add_argument("target", choices=["claude-code", "claude-desktop"])
    upd = sub.add_parser("update", help="cek/pasang pembaruan")
    upd.add_argument("--install", action="store_true", help="unduh dan pasang jika ada")
    sub.add_parser("version")
    args = parser.parse_args(argv)

    cmd = args.cmd or "gui"
    if cmd == "version":
        print(__version__)
    elif cmd == "serve":
        from .server import main as serve
        serve()
    elif cmd == "gui":
        from .gui import main as gui
        gui()
    elif cmd == "setup":
        from . import setup_claude
        fn = (setup_claude.register_claude_code if args.target == "claude-code"
              else setup_claude.register_claude_desktop)
        result = fn()
        print(result.message)
        return 0 if result.ok else 1
    elif cmd == "update":
        from . import updater
        found = updater.check_for_update()
        if not found:
            print(f"Sudah versi terbaru ({__version__}).")
            return 0
        print(f"Versi {found.version} tersedia.")
        if args.install:
            updater.run_installer_silent(updater.download_installer(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
