"""Jendela EngiLink: antarmuka web (pywebview + xterm.js) yang menjalankan Claude Code
di dalam terminal tertanam (ConPTY)."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import APP_NAME, __version__, settings, setup_claude, updater
from .connectors.autocad import AutoCADConnector
from .terminal import PtySession

WEBUI = Path(__file__).parent / "webui"
INSTALL_URL = "https://claude.ai/install.ps1"
INSTALL_PS = f"irm {INSTALL_URL} | iex"
WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"


def _env() -> dict:
    env = dict(os.environ)
    local_bin = str(Path(os.environ.get("USERPROFILE") or Path.home()) / ".local" / "bin")
    env["PATH"] = local_bin + os.pathsep + env.get("PATH", "")
    env["COLORTERM"] = "truecolor"
    return env


class Api:
    """Metode publik di sini dipanggil dari JavaScript (pywebview.api.*)."""

    def __init__(self) -> None:
        self._window = None
        self._session: PtySession | None = None
        self._update = None
        self._settings = settings.load()
        self._mark = None  # dipakai selftest

    # ---------- util internal ----------
    def _js(self, func: str, *args) -> None:
        if self._window is None:
            return
        call = f"window.{func}({','.join(json.dumps(a) for a in args)})"
        try:
            self._window.evaluate_js(call)
        except Exception:  # noqa: BLE001 - jendela mungkin sedang ditutup
            pass

    def _spawn(self, argv, cwd: str, kind: str, rows: int, cols: int) -> None:
        if self._session:
            self._session.close()
        session = PtySession()
        self._session = session
        session.start(
            argv, cwd, _env(), rows, cols,
            on_data=lambda d: self._js("__termWrite", d),
            on_exit=lambda code: self._on_exit(session, kind, code),
        )

    def _on_exit(self, session: PtySession, kind: str, code) -> None:
        if session is not self._session:
            return  # sesi lama yang sudah digantikan
        if kind == "install":
            self._js("__installFinished")
        else:
            self._js("__termExit", code if code is not None else "?")

    def _close(self) -> None:
        if self._session:
            self._session.close()

    # ---------- status ----------
    def get_state(self) -> dict:
        return {
            "version": __version__,
            "folder": str(settings.work_folder(self._settings)),
            "claude_found": setup_claude.find_claude_cli() is not None,
            "git_found": shutil.which("git") is not None,
            "install_command": INSTALL_PS,
        }

    def ping(self) -> str:
        return "pong"

    def selftest_mark(self, value: str) -> None:
        self._mark = value

    # ---------- terminal ----------
    def start_terminal(self, kind: str, rows: int, cols: int) -> dict:
        rows, cols = int(rows), int(cols)
        if kind == "install":
            argv = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-Command", INSTALL_PS]
            cwd = str(Path.home())
        else:
            claude = setup_claude.find_claude_cli()
            if not claude:
                return {"ok": False, "message": setup_claude.CLAUDE_INSTALL_HINT}
            mcp = settings.write_mcp_config(setup_claude.server_command())
            argv = [claude, "--mcp-config", str(mcp)]
            cwd = str(settings.work_folder(self._settings))
        try:
            self._spawn(argv, cwd, kind, rows, cols)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Gagal memulai terminal: {exc}"}
        return {"ok": True, "message": ""}

    def write(self, data: str) -> None:
        if self._session:
            self._session.write(data)

    def resize(self, rows: int, cols: int) -> None:
        if self._session:
            self._session.resize(int(rows), int(cols))

    # ---------- folder, AutoCAD ----------
    def choose_folder(self) -> dict:
        import webview

        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if kind is None:
            kind = webview.FOLDER_DIALOG
        picked = self._window.create_file_dialog(kind, directory=str(settings.work_folder(self._settings)))
        if not picked:
            return {"ok": False}
        self._settings["folder"] = str(picked[0])
        settings.save(self._settings)
        return {"ok": True}

    def test_autocad(self) -> dict:
        ok, message = AutoCADConnector().status()
        return {"ok": ok, "message": message}

    # ---------- pembaruan ----------
    def check_update(self) -> dict:
        try:
            found = updater.check_for_update()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Tidak bisa memeriksa pembaruan: {exc}",
                    "update_available": False}
        self._update = found
        if not found:
            return {"ok": True, "message": f"Anda sudah memakai versi terbaru ({__version__}).",
                    "update_available": False}
        return {"ok": True, "message": f"Versi {found.version} tersedia.", "update_available": True}

    def check_update_quiet(self) -> None:
        def work():
            res = self.check_update()
            if res["update_available"]:
                self._js("__banner", res["message"], False, True)
        threading.Thread(target=work, daemon=True).start()

    def install_update(self) -> None:
        update = self._update
        if update is None:
            return

        def work():
            self._js("__banner", "Mengunduh pembaruan...", False, False)
            try:
                path = updater.download_installer(update)
            except Exception as exc:  # noqa: BLE001
                self._js("__banner", f"Pembaruan gagal: {exc}", True, False)
                return
            self._close()
            updater.run_installer_silent(path)
            if self._window is not None:
                self._window.destroy()
        threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------------------
def _fatal(message: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, APP_NAME, 0x10)
    except Exception:  # noqa: BLE001
        print(message, file=sys.stderr)


def _create_window(api: Api, **kw):
    import webview

    window = webview.create_window(
        APP_NAME, url=str(WEBUI / "index.html"), js_api=api,
        width=1100, height=720, min_size=(720, 480), background_color="#14161a", **kw)
    api._window = window
    window.events.closing += api._close
    return window


def main() -> None:
    import webview

    api = Api()
    _create_window(api)
    try:
        webview.start(gui="edgechromium", storage_path=str(settings.data_dir() / "webview"))
    except Exception as exc:  # noqa: BLE001
        _fatal("EngiLink tidak bisa membuka jendela. Pastikan Microsoft Edge WebView2 "
               f"Runtime terpasang ({WEBVIEW2_URL}).\n\nDetail: {exc}")
        raise SystemExit(1)


def selftest() -> int:
    """Uji menyeluruh untuk CI: jendela, xterm.js, jembatan JS<->Python, dan PTY.
    Hasil ditulis ke %TEMP%/engilink-selftest.txt. Kode 0 = sehat."""
    log_path = Path(tempfile.gettempdir()) / "engilink-selftest.txt"
    lines: list[str] = []
    result = {"code": 1}

    def log(msg: str) -> None:
        lines.append(msg)

    try:
        import webview
    except Exception as exc:  # noqa: BLE001
        log(f"import webview gagal: {exc!r}")
        log_path.write_text("\n".join(lines), encoding="utf-8")
        return 2

    api = Api()
    window = _create_window(api)

    def run() -> None:
        try:
            if not window.events.loaded.wait(60):
                return log("halaman tidak termuat dalam 60 dtk")
            ready = False
            for _ in range(60):
                ready = window.evaluate_js(
                    "typeof Terminal === 'function' && typeof FitAddon === 'object' && "
                    "!!(window.pywebview && window.pywebview.api && window.pywebview.api.ping)")
                if ready:
                    break
                time.sleep(0.5)
            if not ready:
                return log("xterm.js atau jembatan pywebview tidak siap")
            log("halaman, xterm.js, dan jembatan siap")

            window.evaluate_js("pywebview.api.selftest_mark('dari-js')")
            for _ in range(40):
                if api._mark == "dari-js":
                    break
                time.sleep(0.25)
            if api._mark != "dari-js":
                return log("panggilan JS -> Python gagal")
            log("JS -> Python ok")

            api._spawn(["cmd.exe", "/c", "echo engilink-pty-ok"], str(Path.home()),
                       "selftest", 24, 80)
            dump = ("(function(){let t='';const b=term.buffer.active;"
                    "for(let i=0;i<b.length;i++){t+=b.getLine(i).translateToString(true)+'\\n'}"
                    "return t})()")
            seen = ""
            for _ in range(60):
                seen = window.evaluate_js(dump) or ""
                if "engilink-pty-ok" in seen:
                    break
                time.sleep(0.25)
            if "engilink-pty-ok" not in seen:
                return log("keluaran PTY tidak sampai ke terminal. Isi terminal:\n" + seen)
            log("PTY -> Python -> xterm.js ok")
            result["code"] = 0
        except Exception as exc:  # noqa: BLE001
            log(f"pengecualian: {exc!r}")
        finally:
            api._close()
            try:
                window.destroy()
            except Exception:  # noqa: BLE001
                pass

    try:
        webview.start(run, gui="edgechromium",
                      storage_path=str(Path(tempfile.gettempdir()) / "engilink-selftest-wv"))
    except Exception as exc:  # noqa: BLE001
        log(f"webview.start gagal: {exc!r}")
    log_path.write_text("\n".join(lines), encoding="utf-8")
    return result["code"]


if __name__ == "__main__":
    main()
