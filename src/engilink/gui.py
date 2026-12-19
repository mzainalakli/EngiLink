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
import webbrowser
from pathlib import Path

from . import APP_NAME, __version__, attachments, keystore, providers, settings, setup_claude, updater
from .agent import (DEFAULT_MODEL, MODELS, Agent, friendly_error, list_models, make_provider,
                    validate_key)
from .connectors.autocad import AutoCADConnector
from .terminal import PtySession
from .tools import ToolRunner

WEBUI = Path(__file__).parent / "webui"
INSTALL_URL = "https://claude.ai/install.ps1"
INSTALL_PS = f"irm {INSTALL_URL} | iex"
WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
CONFIRM_TIMEOUT = 300
# Hanya alamat ini yang bisa dibuka dari antarmuka (JS memilih lewat nama, bukan alamat).
URLS = {
    "console_keys": "https://console.anthropic.com/settings/keys",
    "console_gemini": "https://aistudio.google.com/apikey",
    "console_groq": "https://console.groq.com/keys",
    "console_openrouter": "https://openrouter.ai/keys",
    "console_billing": "https://console.anthropic.com/settings/billing",
    "claude_install": "https://claude.ai/install",
    "git": "https://git-scm.com/download/win",
    "webview2": WEBVIEW2_URL,
    "project": "https://github.com/mzainalakli/EngiLink",
}


class _Emitter:
    """Menggabungkan potongan teks kecil agar UI tidak dibanjiri panggilan JavaScript."""

    def __init__(self, send, interval: float = 0.05) -> None:
        self._send, self._interval = send, interval
        self._buf: list[str] = []
        self._last = 0.0
        self._lock = threading.Lock()

    def __call__(self, event: dict) -> None:
        with self._lock:
            if event["type"] == "text":
                self._buf.append(event["delta"])
                if time.monotonic() - self._last >= self._interval:
                    self._flush()
                return
            self._flush()
            self._send(event)

    def _flush(self) -> None:
        if self._buf:
            self._send({"type": "text", "delta": "".join(self._buf)})
            self._buf = []
        self._last = time.monotonic()

    def flush(self) -> None:
        with self._lock:
            self._flush()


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
        # chat
        self._agent: Agent | None = None
        self._agent_key: str | None = None
        self._tool_runner: ToolRunner | None = None
        self._provider_factory = None  # bisa diganti untuk pengujian
        self._attach_store = None
        self._busy = threading.Event()
        self._stop = threading.Event()
        self._confirms: dict[str, dict] = {}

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
        self._stop.set()
        if self._session:
            self._session.close()

    # ---------- status ----------
    def _provider_id(self) -> str:
        pid = self._settings.get("provider", providers.DEFAULT_PROVIDER)
        return pid if pid in providers.PROVIDERS else providers.DEFAULT_PROVIDER

    def _model_for(self, pid: str) -> str | None:
        chosen = (self._settings.get("models") or {}).get(pid)
        if not chosen and pid == "anthropic":
            chosen = self._settings.get("model") or DEFAULT_MODEL  # pengaturan lama
        return chosen

    def get_state(self) -> dict:
        pid = self._provider_id()
        key = keystore.get_key(pid)
        info = providers.get(pid)
        return {
            "version": __version__,
            "folder": str(settings.work_folder(self._settings)),
            "claude_found": setup_claude.find_claude_cli() is not None,
            "git_found": shutil.which("git") is not None,
            "install_command": INSTALL_PS,
            "has_key": bool(key),
            "key_hint": keystore.hint(key),
            "provider": pid,
            "provider_label": info.label,
            "providers": providers.public_list(),
            "model": self._model_for(pid) or "",
            "mode": self._settings.get("mode", "chat"),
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

    # ---------- chat ----------
    def _runner(self) -> ToolRunner:
        if self._tool_runner is None:
            self._tool_runner = ToolRunner()
        return self._tool_runner

    def _resolve_model(self, pid: str, key: str) -> str:
        """Model terpilih; bila belum ada, ambil yang terbaik dari daftar penyedia."""
        model = self._model_for(pid)
        if model:
            return model
        if self._provider_factory:
            return "test-model"
        found = list_models(pid, key)
        if not found:
            raise RuntimeError("Tidak ada model yang tersedia untuk key ini.")
        self._settings.setdefault("models", {})[pid] = found[0]
        settings.save(self._settings)
        return found[0]

    def _get_agent(self) -> Agent | None:
        pid = self._provider_id()
        key = keystore.get_key(pid)
        if not key:
            return None
        model = self._resolve_model(pid, key)
        signature = (pid, key)
        factory = self._provider_factory or (lambda k, m: make_provider(pid, k, m))
        if self._agent is None:
            self._agent = Agent(factory(key, model), self._runner())
        elif self._agent_key != signature:
            self._agent.provider = factory(key, model)  # riwayat netral: tetap dibawa
        self._agent_key = signature
        self._agent.provider.model = model
        return self._agent

    # ---------- lampiran ----------
    def _store(self) -> attachments.AttachmentStore:
        if self._attach_store is None:
            folder = settings.data_dir() / "attachments"
            if folder.is_dir():  # sisa sesi sebelumnya
                for old in folder.iterdir():
                    if old.is_file():
                        old.unlink(missing_ok=True)
            self._attach_store = attachments.AttachmentStore(folder)
        return self._attach_store

    def attach_pick(self) -> dict:
        """Dialog pilih file (tombol klip)."""
        import webview

        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if kind is None:
            kind = webview.OPEN_DIALOG
        exts = ";".join("*" + e for e in sorted(attachments.IMAGE_EXT | attachments.TEXT_EXT
                                                | attachments.SHEET_EXT | {".pdf", ".dxf"}))
        picked = self._window.create_file_dialog(
            kind, allow_multiple=True, file_types=(f"Dokumen dan gambar ({exts})", "Semua file (*.*)"))
        if not picked:
            return {"ok": True, "items": [], "errors": []}
        items, errors = [], []
        for path in list(picked)[: attachments.MAX_PER_MESSAGE]:
            try:
                items.append(self._store().add_path(path).public())
            except attachments.AttachmentError as exc:
                errors.append(str(exc))
        return {"ok": True, "items": items, "errors": errors}

    def attach_data(self, name: str, data_b64: str) -> dict:
        """File dari seret-letakkan atau tempel gambar (isi dikirim sebagai base64)."""
        import base64
        import binascii

        try:
            raw = base64.b64decode((data_b64 or "").split(",")[-1], validate=False)
        except (binascii.Error, ValueError):
            return {"ok": False, "message": "File tidak bisa dibaca."}
        try:
            return {"ok": True, "item": self._store().add_bytes(name, raw).public()}
        except attachments.AttachmentError as exc:
            return {"ok": False, "message": str(exc)}

    def attach_remove(self, attachment_id: str) -> dict:
        att = self._store().items.pop(attachment_id, None)
        if att:
            att.path.unlink(missing_ok=True)
        return {"ok": True}

    def terminal_upload(self, name: str, data_b64: str) -> dict:
        """Seret file ke terminal Claude Code: simpan di folder kerja/uploads, kembalikan rujukan @path."""
        import base64

        raw = base64.b64decode((data_b64 or "").split(",")[-1], validate=False)
        if len(raw) > attachments.MAX_BYTES * 3:
            return {"ok": False, "message": "File terlalu besar (maks 30 MB)."}
        clean = attachments.safe_name(name).replace(" ", "_")
        folder = settings.work_folder(self._settings) / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / clean
        n = 1
        while target.exists():
            target = folder / f"{Path(clean).stem}_{n}{Path(clean).suffix}"
            n += 1
        target.write_bytes(raw)
        return {"ok": True, "ref": f"@uploads/{target.name}", "path": str(target)}

    def chat_send(self, text: str, attachment_ids: list | None = None) -> dict:
        text = (text or "").strip()
        ids = [i for i in (attachment_ids or []) if i in self._store().items][: attachments.MAX_PER_MESSAGE]
        if not text and ids:
            text = "Tolong lihat lampiran ini."
        if not text:
            return {"ok": False, "message": ""}
        if self._busy.is_set():
            return {"ok": False, "message": "Masih memproses permintaan sebelumnya."}
        try:
            agent = self._get_agent()
        except Exception as exc:  # noqa: BLE001 - mis. gagal mengambil daftar model
            return {"ok": False, "message": friendly_error(exc, providers.get(self._provider_id()))}
        if agent is None:
            return {"ok": False, "need_key": True,
                    "message": "Masukkan API key dulu di Pengaturan."}
        self._busy.set()
        self._stop.clear()
        agent.attachments = self._store()
        threading.Thread(target=self._chat_worker, args=(agent, text, ids), daemon=True).start()
        return {"ok": True}

    def _chat_worker(self, agent: Agent, text: str, ids: list[str] | None = None) -> None:
        emit = _Emitter(lambda ev: self._js("__chat", ev))
        try:
            agent.run_turn(text, emit, self._stop, self._confirm, ids)
        except Exception as exc:  # noqa: BLE001
            agent.repair()
            emit({"type": "error",
                  "message": friendly_error(exc, providers.get(self._provider_id()))})
        finally:
            emit.flush()
            self._busy.clear()
            self._js("__chat", {"type": "done"})

    def _confirm(self, tid: str, name: str, args: dict) -> tuple[bool, bool]:
        slot = {"event": threading.Event(), "allow": False, "always": False}
        self._confirms[tid] = slot
        self._js("__chat", {"type": "confirm", "id": tid, "name": name, "input": args})
        deadline = time.monotonic() + CONFIRM_TIMEOUT
        while not slot["event"].wait(0.25):
            if self._stop.is_set() or time.monotonic() > deadline:
                break
        self._confirms.pop(tid, None)
        return slot["allow"], slot["always"]

    def chat_confirm(self, tid: str, allow: bool, always: bool = False) -> None:
        slot = self._confirms.get(tid)
        if slot:
            slot["allow"], slot["always"] = bool(allow), bool(always)
            slot["event"].set()

    def chat_stop(self) -> None:
        self._stop.set()

    def chat_reset(self) -> dict:
        if self._busy.is_set():
            return {"ok": False, "message": "Tunggu sampai selesai atau klik Berhenti."}
        if self._agent:
            self._agent.reset()
        if self._attach_store is not None:
            self._attach_store.clear()
        return {"ok": True}

    def undo(self) -> dict:
        if self._busy.is_set():
            return {"ok": False, "message": "Tunggu sampai selesai atau klik Berhenti."}
        result = self._runner().call("run_command", {"command": "_.U"})
        return {"ok": not result.is_error,
                "message": "Perubahan terakhir diurungkan." if not result.is_error else result.text}

    # ---------- API key & pengaturan ----------
    def save_key(self, provider: str, key: str) -> dict:
        if provider not in providers.PROVIDERS:
            return {"ok": False, "message": "Penyedia tidak dikenal."}
        key = (key or "").strip()
        info = providers.get(provider)
        if not providers.looks_like_key(provider, key):
            return {"ok": False, "message": f"Key ini tidak cocok untuk {info.label}. Pastikan Anda menyalin seluruh key dari penyedia yang dipilih."}
        ok, message = validate_key(key, provider)
        if not ok:
            return {"ok": False, "message": message}
        try:
            keystore.set_key(key, provider)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Tidak bisa menyimpan key dengan aman: {exc}"}
        self._settings["provider"] = provider
        settings.save(self._settings)
        return {"ok": True, "message": "API key valid dan tersimpan.", "key_hint": keystore.hint(key)}

    def delete_key(self, provider: str | None = None) -> dict:
        keystore.delete_key(provider or self._provider_id())
        return {"ok": True}

    def set_provider(self, provider: str) -> dict:
        if provider not in providers.PROVIDERS:
            return {"ok": False}
        self._settings["provider"] = provider
        settings.save(self._settings)
        return {"ok": True}

    def list_models(self) -> dict:
        pid = self._provider_id()
        key = keystore.get_key(pid)
        if not key:
            return {"ok": False, "models": [], "current": "", "message": "Masukkan API key dulu."}
        try:
            ids = list_models(pid, key)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "models": [], "current": self._model_for(pid) or "",
                    "message": friendly_error(exc, providers.get(pid))}
        labels = dict(MODELS)
        current = self._model_for(pid) or (ids[0] if ids else "")
        return {"ok": True, "current": current,
                "models": [{"id": m, "label": labels.get(m, m)} for m in ids]}

    def set_model(self, model: str) -> dict:
        model = (model or "").strip()
        if not model or len(model) > 200:
            return {"ok": False}
        self._settings.setdefault("models", {})[self._provider_id()] = model
        settings.save(self._settings)
        return {"ok": True}

    def set_mode(self, mode: str) -> None:
        if mode in ("chat", "term"):
            self._settings["mode"] = mode
            settings.save(self._settings)

    def open_url(self, name: str) -> None:
        url = URLS.get(name)
        if url:
            webbrowser.open(url)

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


def _attachments_selftest() -> str:
    """Buat satu file tiap jenis, lalu baca lewat AttachmentStore. Mengembalikan pesan galat atau ''."""
    import io

    try:
        import ezdxf
        from openpyxl import Workbook
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = attachments.AttachmentStore(tmp_path / "att")
            buf = io.BytesIO()
            Image.new("RGB", (300, 200), (255, 255, 255)).save(buf, "PDF")
            pdf = store.add_bytes("uji.pdf", buf.getvalue())
            if pdf.pages != 1 or not store.read("uji.pdf").image_b64:
                return "PDF"
            buf = io.BytesIO()
            Image.new("RGB", (50, 50)).save(buf, "PNG")
            if not store.read(store.add_bytes("uji.png", buf.getvalue()).name).image_b64:
                return "gambar"
            wb = Workbook()
            wb.active.append(["a", 1])
            buf = io.BytesIO()
            wb.save(buf)
            store.add_bytes("uji.xlsx", buf.getvalue())
            if "a\t1" not in store.read("uji.xlsx").text:
                return "Excel"
            doc = ezdxf.new()
            doc.modelspace().add_line((0, 0), (5, 5))
            dxf_path = tmp_path / "uji.dxf"
            doc.saveas(dxf_path)
            store.add_path(dxf_path)
            if "LINE" not in store.read("uji.dxf").text:
                return "DXF"
        return ""
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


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

    from .agent import ScriptedProvider, Turn

    # Chat diuji dengan provider palsu; key palsu agar UI masuk ke tampilan chat.
    os.environ["ANTHROPIC_API_KEY"] = "sk-ant-selftest-0000000000"
    api = Api()
    api._settings["provider"] = "anthropic"
    api._provider_factory = lambda key, model: ScriptedProvider([
        Turn([{"type": "text", "text": "Memeriksa versi. "},
              {"type": "tool_use", "id": "t1", "name": "engilink_version", "input": {}}],
             "tool_use", (10, 5)),
        Turn([{"type": "text", "text": "selesai-fake"}], "end_turn", (12, 3)),
    ])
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

            # penyimpanan key aman (Credential Manager)
            keystore.set_key("sk-ant-selftest-roundtrip", service="EngiLink-selftest")
            if keystore.get_key(service="EngiLink-selftest") != "sk-ant-selftest-roundtrip":
                return log("keyring: key tidak terbaca kembali")
            keystore.delete_key(service="EngiLink-selftest")
            log("keyring ok")

            # pembaca lampiran (PDF, Excel, DXF, gambar) harus ikut terbungkus di exe
            problem = _attachments_selftest()
            if problem:
                return log("lampiran gagal: " + problem)
            log("pembaca lampiran (PDF/Excel/DXF/gambar) ok")

            # TLS ke server Claude dari dalam aplikasi (tanpa key: respons 401 pun membuktikan koneksi)
            import httpx

            resp = httpx.get("https://api.anthropic.com/v1/models", timeout=30)
            log(f"TLS ke api.anthropic.com ok (HTTP {resp.status_code})")

            # chat end-to-end lewat antarmuka: pesan -> agen -> tool nyata -> jawaban di layar
            window.evaluate_js("sendMessage('halo selftest')")
            text = ""
            for _ in range(80):
                text = window.evaluate_js("document.getElementById('messages').innerText") or ""
                if "selesai-fake" in text:
                    break
                time.sleep(0.25)
            if "selesai-fake" not in text or "Mengecek versi" not in text:
                return log("chat end-to-end gagal. Isi pesan:\n" + text)
            log("chat -> agen -> tool -> UI ok")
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
