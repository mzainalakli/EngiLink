import json
import queue
import threading
import time

import pytest

from engilink import settings, setup_claude
from engilink.terminal import PtySession


class FakePty:
    """Pengganti winpty.PtyProcess untuk pengujian."""

    def __init__(self, chunks, exitstatus=0, eof=True):
        self.q = queue.Queue()
        for c in chunks:
            self.q.put(c)
        if eof:
            self.q.put(None)  # tanda EOF; tanpa ini proses 'hidup' sampai terminate()
        self.written, self.size, self.terminated = [], None, False
        self.exitstatus = exitstatus

    def read(self, n=1024):
        item = self.q.get(timeout=5)
        if item is None:
            raise EOFError
        return item

    def write(self, s):
        self.written.append(s)

    def setwinsize(self, rows, cols):
        self.size = (rows, cols)

    def terminate(self, force=False):
        self.terminated = True
        self.q.put(None)


def _run(chunks, exitstatus=0):
    fake = FakePty(chunks, exitstatus)
    got, done = [], threading.Event()
    exits = []
    session = PtySession(spawn=lambda *a: fake)
    session.start(["x"], "/", {}, 24, 80, on_data=got.append,
                  on_exit=lambda c: (exits.append(c), done.set()))
    assert done.wait(5)
    return fake, session, "".join(got), exits


def test_output_is_delivered_in_order_then_exit():
    chunks = [f"<{i}>" for i in range(200)]
    _, _, text, exits = _run(chunks, exitstatus=3)
    assert text == "".join(chunks)
    assert exits == [3]


def test_write_and_resize_forwarded():
    fake = FakePty(["a"])
    session = PtySession(spawn=lambda *a: fake)
    done = threading.Event()
    session.start(["x"], "/", {}, 24, 80, on_data=lambda d: None, on_exit=lambda c: done.set())
    done.wait(5)
    # setelah proses selesai, penulisan diabaikan tanpa error
    session.write("tidak dikirim")
    assert fake.written == []

    fake2 = FakePty([], eof=False)
    s2 = PtySession(spawn=lambda *a: fake2)
    s2.start(["x"], "/", {}, 24, 80, on_data=lambda d: None, on_exit=lambda c: None)
    s2.write("halo\r")
    s2.resize(40, 120)
    assert fake2.written == ["halo\r"] and fake2.size == (40, 120)
    s2.close()
    assert fake2.terminated


def test_close_does_not_report_exit():
    fake = FakePty([], eof=False)
    exits = []
    s = PtySession(spawn=lambda *a: fake)
    s.start(["x"], "/", {}, 24, 80, on_data=lambda d: None, on_exit=exits.append)
    s.close()
    time.sleep(0.2)
    assert exits == []


# ---------- pengaturan & konfigurasi MCP ----------
@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: tmp_path))
    return tmp_path


def test_work_folder_falls_back_when_saved_folder_missing(home):
    assert settings.work_folder({"folder": str(home / "hilang")}) == home / "Documents" / "EngiLink"
    real = home / "proyek"
    real.mkdir()
    assert settings.work_folder({"folder": str(real)}) == real


def test_write_mcp_config(home):
    path = settings.write_mcp_config(["C:\\x\\engilink-server.exe"])
    data = json.loads(path.read_text())
    assert data == {"mcpServers": {"engilink": {"command": "C:\\x\\engilink-server.exe", "args": []}}}
    path = settings.write_mcp_config(["python", "-m", "engilink", "serve"])
    assert json.loads(path.read_text())["mcpServers"]["engilink"]["args"] == ["-m", "engilink", "serve"]


# ---------- Api ----------
def test_api_state_and_start_terminal(home, monkeypatch):
    from engilink import gui

    monkeypatch.setattr(setup_claude, "find_claude_cli", lambda: None)
    api = gui.Api()
    state = api.get_state()
    assert state["claude_found"] is False and state["folder"].endswith("EngiLink")
    assert "install.ps1" in state["install_command"]
    res = api.start_terminal("claude", 24, 80)
    assert res["ok"] is False and "Claude Code" in res["message"]

    # dengan Claude Code ada: argumen harus memuat --mcp-config yang menunjuk berkas nyata
    spawned = {}
    monkeypatch.setattr(setup_claude, "find_claude_cli", lambda: "C:\\claude.exe")
    monkeypatch.setattr(api, "_spawn", lambda argv, cwd, kind, rows, cols: spawned.update(
        argv=argv, cwd=cwd, kind=kind))
    assert api.start_terminal("claude", 30, 100)["ok"]
    assert spawned["argv"][0] == "C:\\claude.exe" and spawned["argv"][1] == "--mcp-config"
    assert json.loads(open(spawned["argv"][2]).read())["mcpServers"]["engilink"]
    assert spawned["kind"] == "claude"


def test_public_api_surface_is_only_intended_methods():
    from engilink import gui

    public = {n for n in dir(gui.Api) if not n.startswith("_")}
    assert public == {"get_state", "ping", "selftest_mark", "start_terminal", "write", "resize",
                      "choose_folder", "test_autocad", "check_update", "check_update_quiet",
                      "install_update", "chat_send", "chat_stop", "chat_confirm", "chat_reset",
                      "undo", "save_key", "delete_key", "set_model", "set_mode", "open_url",
                      "set_provider", "list_models", "attach_pick", "attach_data",
                      "attach_remove", "terminal_upload"}


# ---------- chat lewat Api ----------
def _chat_api(monkeypatch, turns, runner=None):
    from engilink import gui, keystore
    from engilink.agent import ScriptedProvider

    sent = []
    api = gui.Api()
    api._js = lambda func, *a: sent.append((func, a[0] if a else None))
    api._provider_factory = lambda key, model: ScriptedProvider(turns)
    api._tool_runner = runner
    monkeypatch.setattr(keystore, "get_key", lambda provider="anthropic", service="EngiLink": "sk-ant-test-key-0000000000")
    return api, sent


def _wait_done(sent, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if any(a and a.get("type") == "done" for _, a in sent):
            return
        time.sleep(0.02)
    raise AssertionError("chat tidak selesai")


def test_chat_send_streams_events_and_finishes(home, monkeypatch):
    from engilink.agent import Turn
    from tests.test_agent import FakeRunner

    turns = [Turn([{"type": "tool_use", "id": "t1", "name": "draw_line", "input": {}}], "tool_use"),
             Turn([{"type": "text", "text": "beres"}], "end_turn", (3, 4))]
    api, sent = _chat_api(monkeypatch, turns, FakeRunner())
    assert api.chat_send("gambar garis")["ok"]
    _wait_done(sent)
    types = [a["type"] for _, a in sent]
    assert types.index("tool_start") < types.index("tool_result") and types[-1] == "done"
    assert "".join(a["delta"] for _, a in sent if a["type"] == "text") == "beres"
    assert not api._busy.is_set()


def test_chat_confirm_roundtrip(home, monkeypatch):
    from engilink.agent import Turn
    from tests.test_agent import FakeRunner

    turns = [Turn([{"type": "tool_use", "id": "c1", "name": "run_command",
                    "input": {"command": "_.U"}}], "tool_use"),
             Turn([{"type": "text", "text": "ok"}], "end_turn")]
    runner = FakeRunner()
    api, sent = _chat_api(monkeypatch, turns, runner)
    api.chat_send("urungkan")
    end = time.monotonic() + 5
    while not any(a and a.get("type") == "confirm" for _, a in sent) and time.monotonic() < end:
        time.sleep(0.02)
    assert runner.calls == []  # belum jalan sebelum diizinkan
    api.chat_confirm("c1", True, False)
    _wait_done(sent)
    assert runner.calls == [("run_command", {"command": "_.U"})]


def test_chat_error_is_friendly_and_history_repaired(home, monkeypatch):
    from engilink import gui
    from engilink.agent import Agent

    class Boom:
        model = "x"

        def stream(self, *a, **k):
            raise RuntimeError("kaboom")

    from tests.test_agent import FakeRunner
    api, sent = _chat_api(monkeypatch, [], FakeRunner())
    api._provider_factory = lambda key, model: Boom()
    api.chat_send("halo")
    _wait_done(sent)
    errors = [a for _, a in sent if a["type"] == "error"]
    assert errors and "kaboom" in errors[0]["message"]
    assert not api._busy.is_set()


def test_chat_without_key_asks_for_key(home, monkeypatch):
    from engilink import gui, keystore

    monkeypatch.setattr(keystore, "get_key", lambda provider="anthropic", service="EngiLink": None)
    api = gui.Api()
    res = api.chat_send("halo")
    assert res["ok"] is False and res["need_key"] is True


def test_save_key_validates_before_storing(home, monkeypatch):
    from engilink import gui, keystore

    stored = {}
    monkeypatch.setattr(keystore, "set_key",
                        lambda k, provider="anthropic", service="EngiLink": stored.update(k=k, p=provider))
    monkeypatch.setattr(gui, "validate_key", lambda k, p="anthropic": (False, "ditolak"))
    api = gui.Api()
    assert api.save_key("gemini", "bukan-key")["ok"] is False
    assert api.save_key("tidak-ada", "AIza" + "x" * 30)["ok"] is False
    assert api.save_key("gemini", "AIza" + "x" * 30)["message"] == "ditolak"
    assert stored == {}
    monkeypatch.setattr(gui, "validate_key", lambda k, p="anthropic": (True, "ok"))
    res = api.save_key("gemini", "AIza" + "x" * 30)
    assert res["ok"] and stored["p"] == "gemini" and stored["k"].startswith("AIza")
    assert api.get_state()["provider"] == "gemini"


def test_provider_and_model_selection_persist_per_provider(home, monkeypatch):
    from engilink import gui, keystore

    monkeypatch.setattr(keystore, "get_key", lambda provider="anthropic", service="EngiLink": "K" * 30)
    api = gui.Api()
    assert api.set_provider("groq")["ok"] and not api.set_provider("nope")["ok"]
    api.set_model("llama-3.3-70b-versatile")
    api.set_provider("gemini")
    api.set_model("gemini-2.0-flash")
    state = gui.Api().get_state()  # dimuat ulang dari disk
    assert state["provider"] == "gemini" and state["model"] == "gemini-2.0-flash"
    assert [p["id"] for p in state["providers"]][0] == "gemini"
    api.set_provider("groq")
    assert gui.Api().get_state()["model"] == "llama-3.3-70b-versatile"


def test_model_list_is_fetched_and_first_choice_is_remembered(home, monkeypatch):
    from engilink import gui, keystore
    from engilink.agent import ScriptedProvider

    monkeypatch.setattr(keystore, "get_key", lambda provider="anthropic", service="EngiLink": "K" * 30)
    monkeypatch.setattr(gui, "list_models", lambda pid, key: ["gemini-2.5-flash", "gemini-2.0-flash"])
    monkeypatch.setattr(gui, "make_provider", lambda pid, key, model: ScriptedProvider([]))
    api = gui.Api()
    res = api.list_models()
    assert res["ok"] and res["current"] == "gemini-2.5-flash" and len(res["models"]) == 2
    api._runner = lambda: object()
    api._get_agent()
    assert api.get_state()["model"] == "gemini-2.5-flash"


def test_switching_provider_keeps_conversation_history(home, monkeypatch):
    from engilink import gui, keystore
    from engilink.agent import ScriptedProvider

    monkeypatch.setattr(keystore, "get_key", lambda provider="anthropic", service="EngiLink": provider + "K" * 30)
    made = []
    monkeypatch.setattr(gui, "make_provider", lambda pid, key, model: made.append(pid) or ScriptedProvider([]))
    api = gui.Api()
    api._runner = lambda: object()
    api.set_model("m1")
    agent = api._get_agent()
    agent.messages.append({"role": "user", "content": "halo"})
    api.set_provider("groq")
    api.set_model("m2")
    assert api._get_agent() is agent and agent.messages == [{"role": "user", "content": "halo"}]
    assert made == ["gemini", "groq"]


def test_open_url_only_allows_known_names(monkeypatch):
    from engilink import gui

    opened = []
    monkeypatch.setattr(gui.webbrowser, "open", opened.append)
    api = gui.Api()
    api.open_url("console_keys")
    api.open_url("https://jahat.example.com")
    api.open_url("../etc/passwd")
    assert opened == [gui.URLS["console_keys"]]


def test_attach_data_and_chat_send_with_attachment(home, monkeypatch):
    import base64
    import threading

    from engilink import gui, keystore
    from engilink.agent import ScriptedProvider, Turn

    monkeypatch.setattr(keystore, "get_key", lambda provider="anthropic", service="EngiLink": "K" * 30)
    prov = ScriptedProvider([Turn([{"type": "text", "text": "ok"}], "end_turn", (1, 1))])
    api = gui.Api()
    api._provider_factory = lambda key, model: prov
    api._runner = lambda: type("R", (), {"definitions": lambda s: [], "begin_turn": lambda s: None,
                                         "end_turn": lambda s: None})()
    events, done = [], threading.Event()
    api._js = lambda fn, ev=None: (events.append(ev), ev and ev.get("type") == "usage" and done.set())

    bad = api.attach_data("virus.exe", base64.b64encode(b"MZ").decode())
    assert bad["ok"] is False and "tidak didukung" in bad["message"]
    res = api.attach_data("catatan.txt", "data:text/plain;base64," + base64.b64encode(b"judul\n" + b"x" * 200 + b"\nRAHASIA-DI-BARIS-DUA").decode())
    assert res["ok"]
    assert api.chat_send("", [res["item"]["id"], "id-palsu"])["ok"]
    assert done.wait(5)
    first = prov.requests[0][0]["content"]
    assert "catatan.txt" in first[0]["text"] and "RAHASIA-DI-BARIS-DUA" not in first[0]["text"]  # isi tidak ikut dikirim
    assert api.attach_remove(res["item"]["id"])["ok"]


def test_terminal_upload_saves_under_work_folder_with_unique_names(home):
    import base64

    from engilink import gui

    api = gui.Api()
    data = base64.b64encode(b"x").decode()
    a = api.terminal_upload("Denah Lantai 1.png", data)
    b = api.terminal_upload("Denah Lantai 1.png", data)
    assert a["ref"] == "@uploads/Denah_Lantai_1.png" and b["ref"] == "@uploads/Denah_Lantai_1_1.png"
    from pathlib import Path
    assert Path(a["path"]).read_bytes() == b"x"


def test_css_keeps_terminal_view_absolutely_positioned():
    """Regresi v0.5.0: aturan ID `#view-term{position:relative}` menimpa .view dan membuat terminal setinggi 0."""
    import re
    from pathlib import Path

    css = (Path(__file__).parent.parent / "src" / "engilink" / "webui" / "style.css").read_text(encoding="utf-8")
    for block in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        selectors, body = block
        if "#view-term" in selectors.replace("#view-term #term", "") and "position" in body:
            raise AssertionError(f"#view-term tidak boleh mengatur position: {selectors.strip()}")
