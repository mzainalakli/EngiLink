import json

import pytest

from engilink import setup_claude, updater
from engilink.connectors import autocad


# ---------- versi & pembaruan ----------
@pytest.mark.parametrize("a,b,expected", [
    ("v0.2.0", "0.1.0", True),
    ("0.1.0", "0.1.0", False),
    ("v0.10.0", "0.9.9", True),
    ("v1.0.0-beta1", "0.9.0", True),
    ("v0.0.9", "0.1.0", False),
    ("bukan-versi", "0.1.0", False),
])
def test_is_newer(a, b, expected):
    assert updater.is_newer(a, b) is expected


def _release(tag="v0.2.0", **kw):
    base = {
        "tag_name": tag, "draft": False, "prerelease": False, "body": "catatan",
        "assets": [
            {"name": "EngiLink-Setup-0.2.0.exe",
             "browser_download_url": "https://github.com/x/y/releases/download/v0.2.0/EngiLink-Setup-0.2.0.exe"},
            {"name": "SHA256SUMS.txt",
             "browser_download_url": "https://github.com/x/y/releases/download/v0.2.0/SHA256SUMS.txt"},
        ],
    }
    base.update(kw)
    return base


def test_pick_update_found():
    up = updater.pick_update(_release(), current="0.1.0")
    assert up and up.version == "0.2.0" and up.checksum_url


def test_pick_update_none_when_not_newer_or_prerelease_or_no_installer():
    assert updater.pick_update(_release(), current="0.2.0") is None
    assert updater.pick_update(_release(prerelease=True), current="0.1.0") is None
    assert updater.pick_update(_release(draft=True), current="0.1.0") is None
    assert updater.pick_update(_release(assets=[]), current="0.1.0") is None


def test_expected_hash():
    h = "a" * 64
    text = f"{h}  EngiLink-Setup-0.2.0.exe\n{'b' * 64} *lain.exe\n"
    assert updater.expected_hash(text, "EngiLink-Setup-0.2.0.exe") == h
    assert updater.expected_hash(text, "lain.exe") == "b" * 64
    assert updater.expected_hash(text, "tidak-ada.exe") is None


def test_download_rejects_untrusted_host_and_bad_checksum(monkeypatch, tmp_path):
    with pytest.raises(ValueError):
        updater._check_url("http://github.com/x")
    with pytest.raises(ValueError):
        updater._check_url("https://evil.example.com/x.exe")

    up = updater.pick_update(_release(), current="0.1.0")
    payloads = {up.installer_url: b"data", up.checksum_url: b"0" * 64 + b"  " + up.installer_name.encode()}
    monkeypatch.setattr(updater, "_get", lambda url: payloads[url])
    with pytest.raises(RuntimeError):
        updater.download_installer(up, tmp_path)

    import hashlib
    good = hashlib.sha256(b"data").hexdigest()
    payloads[up.checksum_url] = f"{good}  {up.installer_name}".encode()
    path = updater.download_installer(up, tmp_path)
    assert path.read_bytes() == b"data"


# ---------- konfigurasi Claude desktop ----------
def test_merge_desktop_config_keeps_other_servers():
    existing = {"mcpServers": {"lain": {"command": "x"}}, "theme": "dark"}
    merged = setup_claude.merge_desktop_config(existing, ["C:\\e.exe"])
    assert merged["mcpServers"]["lain"] == {"command": "x"}
    assert merged["mcpServers"]["engilink"] == {"command": "C:\\e.exe", "args": []}
    assert merged["theme"] == "dark"
    assert "engilink" not in existing["mcpServers"]  # input tidak diubah


def test_register_desktop_writes_and_backs_up(tmp_path):
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"mcpServers": {"lain": {"command": "x"}}}))
    res = setup_claude.register_claude_desktop(cfg)
    assert res.ok
    data = json.loads(cfg.read_text())
    assert set(data["mcpServers"]) == {"lain", "engilink"}
    assert cfg.with_suffix(".json.bak").exists()


def test_register_desktop_refuses_broken_json(tmp_path):
    cfg = tmp_path / "c.json"
    cfg.write_text("{rusak")
    res = setup_claude.register_claude_desktop(cfg)
    assert not res.ok and cfg.read_text() == "{rusak"


# ---------- pengaman perintah AutoCAD ----------
@pytest.mark.parametrize("cmd", [
    "_.CIRCLE 0,0 50", "LINE 0,0 10,10", "-LAYER N TEST",
])
def test_commands_allowed(cmd):
    assert autocad.check_command(cmd) is None


@pytest.mark.parametrize("cmd", [
    "", "   ", "(command \"SHELL\" \"calc\")", "!var", "_.SHELL calc", "STARTAPP notepad",
    "_.NETLOAD x.dll", "-vbarun macro", "LINE 0,0 1,1\nSHELL calc", "_.QUIT",
])
def test_commands_blocked(cmd):
    assert autocad.check_command(cmd) is not None


def test_script_path_checks(tmp_path):
    ok = tmp_path / "a.scr"
    ok.write_text("")
    assert autocad.check_script_path(str(ok)) is None
    assert autocad.check_script_path(str(tmp_path / "a.txt")) is not None
    assert autocad.check_script_path(str(tmp_path / "hilang.scr")) is not None


# ---------- server ----------
def test_server_registers_tools():
    pytest.importorskip("mcp.server.fastmcp")
    import asyncio

    from engilink.server import build_server

    tools = asyncio.run(build_server().list_tools())
    names = {t.name for t in tools}
    assert {"draw_line", "draw_circle", "draw_rectangle", "add_text", "list_layers",
            "create_layer", "get_entities", "save_document", "run_command",
            "run_script", "autocad_status", "engilink_version", "draw_polyline", "draw_arc",
            "add_dimension", "get_drawing_preview"} <= names


# ---------- run_script tidak boleh memunculkan dialog ----------
def test_run_script_disables_filedia_and_restores(tmp_path, monkeypatch):
    scr = tmp_path / "a.scr"
    scr.write_text("")
    sent = []

    class FakeDoc:
        def GetVariable(self, name):
            return 1 if name == "FILEDIA" else None

        def SendCommand(self, text):
            sent.append(text)

    tools = {}

    class FakeMcp:
        def tool(self):
            return lambda fn: tools.setdefault(fn.__name__, fn)

    monkeypatch.setattr(autocad.AutoCADConnector, "_doc", classmethod(lambda cls: FakeDoc()))
    autocad.AutoCADConnector().register(FakeMcp())
    out = tools["run_script"](str(scr))
    assert out.startswith("Script dijalankan")
    assert sent == [f'FILEDIA 0\n_.SCRIPT "{scr}"\nFILEDIA 1\n']
    assert tools["run_script"](str(tmp_path / "x.txt")).startswith("Ditolak")
