import asyncio
import io
import json
import threading

import pytest

from engilink import agent as agent_mod
from engilink import preview, keystore
from engilink.agent import Agent, ScriptedProvider, Turn, prune_old_images
from engilink.connectors import autocad
from engilink.tools import ToolResult, ToolRunner


# ---------- penghubung tool ----------
class FakeRunner:
    def __init__(self, results=None):
        self.calls, self.turns = [], []
        self.results = results or {}

    def definitions(self):
        return [{"name": "draw_line", "description": "x", "input_schema": {"type": "object"}}]

    def call(self, name, args):
        self.calls.append((name, args))
        return self.results.get(name, ToolResult("ok"))

    def begin_turn(self):
        self.turns.append("begin")

    def end_turn(self):
        self.turns.append("end")


def _tool(name, args=None, tid="t1"):
    return Turn([{"type": "tool_use", "id": tid, "name": name, "input": args or {}}], "tool_use", (5, 2))


def _text(s):
    return Turn([{"type": "text", "text": s}], "end_turn", (7, 3))


def _run(agent, text="halo", confirm=None, stop=None):
    events = []
    agent.run_turn(text, events.append, stop or threading.Event(),
                   confirm or (lambda *a: (True, False)))
    return events


def test_tool_loop_and_group_marks():
    runner = FakeRunner()
    prov = ScriptedProvider([_tool("draw_line", {"x1": 0}), _text("selesai")])
    ag = Agent(prov, runner)
    ev = _run(ag)
    assert runner.calls == [("draw_line", {"x1": 0})]
    assert runner.turns == ["begin", "end"]
    kinds = [e["type"] for e in ev]
    assert kinds.count("tool_start") == 1 and kinds.count("tool_result") == 1
    assert "".join(e["delta"] for e in ev if e["type"] == "text") == "selesai"
    # tool_result harus dikirim balik ke model, dengan id yang sama
    second_req = prov.requests[1]
    assert second_req[-1]["content"][0]["tool_use_id"] == "t1"


def test_risky_tool_asks_and_deny_is_reported_to_model():
    runner = FakeRunner()
    prov = ScriptedProvider([_tool("run_command", {"command": "_.U"}), _text("baik")])
    asked = []
    ag = Agent(prov, runner)
    _run(ag, confirm=lambda tid, name, args: (asked.append(name) or (False, False)))
    assert asked == ["run_command"] and runner.calls == []
    last = prov.requests[1][-1]["content"][0]
    assert last["is_error"] is True and "menolak" in last["content"][-1]["text"]


def test_always_allow_skips_later_prompts():
    runner = FakeRunner()
    prov = ScriptedProvider([_tool("run_command", tid="a"), _tool("run_command", tid="b"), _text("x")])
    asked = []
    ag = Agent(prov, runner)
    _run(ag, confirm=lambda *a: (asked.append(1) or (True, True)))
    assert len(asked) == 1 and len(runner.calls) == 2


def test_safe_tools_never_ask():
    runner = FakeRunner()
    ag = Agent(ScriptedProvider([_tool("draw_line"), _text("x")]), runner)
    _run(ag, confirm=lambda *a: pytest.fail("tidak boleh bertanya"))


def test_stop_flag_still_answers_every_tool_use():
    runner = FakeRunner()
    prov = ScriptedProvider([_tool("draw_line")])
    stop = threading.Event()
    stop.set()
    ag = Agent(prov, runner)
    _run(ag, stop=stop)
    assert runner.calls == []
    # riwayat tetap valid: setiap tool_use punya tool_result
    assert ag.messages[-1]["content"][0]["type"] == "tool_result"


def test_step_limit(monkeypatch):
    monkeypatch.setattr(agent_mod, "MAX_STEPS", 3)
    prov = ScriptedProvider([_tool("draw_line", tid=str(i)) for i in range(10)])
    ev = _run(Agent(prov, FakeRunner()))
    assert any("terlalu banyak langkah" in e.get("delta", "") for e in ev)


def test_prune_old_images_keeps_latest_only():
    def img_msg(tid):
        return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": [
            {"type": "image", "source": {"data": "AAA"}}, {"type": "text", "text": "t"}]}]}
    msgs = [img_msg("1"), {"role": "assistant", "content": []}, img_msg("2")]
    prune_old_images(msgs)
    assert msgs[0]["content"][0]["content"][0]["type"] == "text"
    assert msgs[2]["content"][0]["content"][0]["type"] == "image"


# ---------- pesan error ----------
def test_friendly_errors():
    import anthropic
    import httpx

    def make(cls, status):
        req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        return cls("x", response=httpx.Response(status, request=req), body=None)

    assert "tidak valid" in agent_mod.friendly_error(make(anthropic.AuthenticationError, 401))
    assert "Terlalu banyak" in agent_mod.friendly_error(make(anthropic.RateLimitError, 429))
    msg = agent_mod.friendly_error(anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")))
    assert "internet" in msg


# ---------- key ----------
def test_key_helpers():
    from engilink import providers

    assert providers.looks_like_key("anthropic", "sk-ant-api03-abcdefghijklmnop")
    assert not providers.looks_like_key("anthropic", "abc")
    assert not providers.looks_like_key("anthropic", "sk-ant- spasi di dalam ya")
    assert keystore.hint("sk-ant-api03-abcdefghijkl1234") == "sk-ant…1234"


# ---------- ToolRunner dengan server asli ----------
def test_toolrunner_real_tools_and_errors():
    runner = ToolRunner()
    defs = {d["name"]: d for d in runner.definitions()}
    assert "draw_line" in defs and defs["draw_line"]["input_schema"]["type"] == "object"
    res = runner.call("engilink_version", {})
    assert not res.is_error and res.text
    bad = runner.call("tidak_ada", {})
    assert bad.is_error
    blocked = runner.call("run_command", {"command": "(command \"SHELL\")"})
    assert "Ditolak" in blocked.text


# ---------- pratinjau ----------
ENTS = [
    {"t": "line", "p1": (0, 0), "p2": (100, 0)},
    {"t": "circle", "c": (50, 25), "r": 20},
    {"t": "arc", "c": (0, 0), "r": 30, "a0": 0.0, "a1": 1.5},
    {"t": "poly", "pts": [(0, 0), (100, 0), (100, 50), (0, 50)], "closed": True},
    {"t": "text", "p": (10, 10), "s": "Halo", "h": 5},
]


def test_preview_renders_png_and_describes():
    from PIL import Image
    png = preview.render_png(ENTS)
    img = Image.open(io.BytesIO(png))
    assert img.size == preview.SIZE and img.convert("L").getextrema()[0] < 128  # ada garis gelap
    text = preview.describe(ENTS, skipped=2)
    assert "5 entitas" in text and "2 objek lain" in text and "100.0" in text
    assert Image.open(io.BytesIO(preview.render_png([]))).size == preview.SIZE


def test_preview_tool_returns_image_through_runner(monkeypatch):
    class Ent:
        def __init__(self, name, **kw):
            self.ObjectName = name
            self.__dict__.update(kw)

    class MS:
        Count = 3
        items = [Ent("AcDbLine", StartPoint=(0, 0, 0), EndPoint=(10, 0, 0)),
                 Ent("AcDbCircle", Center=(5, 5, 0), Radius=3),
                 Ent("AcDbDimension")]

        def Item(self, i):
            return self.items[i]

    class Doc:
        ModelSpace = MS()

    monkeypatch.setattr(autocad.AutoCADConnector, "_doc", classmethod(lambda cls: Doc()))
    res = ToolRunner().call("get_drawing_preview", {})
    assert not res.is_error and res.image_b64 and "2 entitas" in res.text and "1 objek lain" in res.text


# ---------- tool tingkat tinggi ----------
def test_high_level_tools_call_com_correctly(monkeypatch):
    import math
    calls = []

    class Poly:
        Closed = False

    class MS:
        def AddLightWeightPolyline(self, coords):
            calls.append(("poly", tuple(coords.value if hasattr(coords, "value") else coords)))
            return Poly()

        def AddArc(self, c, r, a0, a1):
            calls.append(("arc", r, round(a0, 4), round(a1, 4)))

        def AddDimAligned(self, p1, p2, t):
            calls.append(("dim",))

    class Doc:
        ModelSpace = MS()

    # pythoncom tidak ada di Linux: ganti pembungkus titik dan larik dengan tuple biasa
    monkeypatch.setattr(autocad.AutoCADConnector, "_doc", classmethod(lambda cls: Doc()))
    monkeypatch.setattr(autocad.AutoCADConnector, "_pt", staticmethod(lambda x, y, z=0.0: (x, y, z)))
    monkeypatch.setattr(autocad.AutoCADConnector, "_flat", staticmethod(lambda v: tuple(v)))
    runner = ToolRunner()
    r = runner.call("draw_polyline", {"points": [[0, 0], [10, 0], [10, 5]], "closed": True})
    assert not r.is_error and "3 titik" in r.text and calls[0] == ("poly", (0.0, 0.0, 10.0, 0.0, 10.0, 5.0))
    assert runner.call("draw_polyline", {"points": [[0, 0]]}).is_error
    assert not runner.call("draw_arc", {"cx": 0, "cy": 0, "radius": 5,
                                        "start_angle_deg": 0, "end_angle_deg": 90}).is_error
    assert calls[1] == ("arc", 5, 0.0, round(math.pi / 2, 4))
    assert "10.0" in runner.call("add_dimension", {"x1": 0, "y1": 0, "x2": 10, "y2": 0}).text


# ---------- lampiran ----------
def _png():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (200, 100), (10, 20, 30)).save(buf, "PNG")
    return buf.getvalue()


def _agent_with_files(tmp_path, turns, vision=True):
    from engilink.attachments import AttachmentStore

    store = AttachmentStore(tmp_path / "att")
    prov = ScriptedProvider(turns)
    prov.vision = vision
    ag = Agent(prov, FakeRunner())
    ag.attachments = store
    return ag, prov, store


def test_attachment_listing_and_image_go_to_vision_model(tmp_path):
    ag, prov, store = _agent_with_files(tmp_path, [_text("ok")])
    a = store.add_bytes("sketsa.png", _png())
    b = store.add_bytes("data.csv", b"a,b\n1,2")
    events = []
    ag.run_turn("gambar ini", events.append, threading.Event(), lambda *x: (True, False), [a.id, b.id])
    content = prov.requests[0][0]["content"]
    assert content[0]["type"] == "text" and "sketsa.png" in content[0]["text"] and "data.csv" in content[0]["text"]
    assert [p["type"] for p in content[1:]] == ["image"]  # hanya gambar yang dikirim langsung


def test_text_only_model_gets_warning_not_image(tmp_path):
    ag, prov, store = _agent_with_files(tmp_path, [_text("ok")], vision=False)
    a = store.add_bytes("sketsa.png", _png())
    ag.run_turn("lihat", lambda e: None, threading.Event(), lambda *x: (True, False), [a.id])
    content = prov.requests[0][0]["content"]
    assert len(content) == 1 and "tidak bisa melihat gambar" in content[0]["text"]


def test_baca_lampiran_tool_is_offered_and_answered_locally(tmp_path):
    ag, prov, store = _agent_with_files(
        tmp_path, [_tool("baca_lampiran", {"name": "data.csv"}), _text("selesai")])
    a = store.add_bytes("data.csv", b"tinggi,3200\n")
    ev = []
    ag.run_turn("baca", ev.append, threading.Event(), lambda *x: (True, False), [a.id])
    assert ag.runner.calls == []                       # tidak diteruskan ke AutoCAD
    assert any(t["name"] == "baca_lampiran" for t in ag._tools)
    result = prov.requests[1][-1]["content"][0]
    assert "3200" in result["content"][-1]["text"] and not result["is_error"]


def test_reading_image_with_text_only_model_is_an_error(tmp_path):
    ag, prov, store = _agent_with_files(
        tmp_path, [_tool("baca_lampiran", {"name": "sketsa.png"}), _text("maaf")], vision=False)
    store.add_bytes("sketsa.png", _png())
    ag.run_turn("baca", lambda e: None, threading.Event(), lambda *x: (True, False), [])
    result = prov.requests[1][-1]["content"][0]
    assert result["is_error"] and "tidak bisa melihat gambar" in result["content"][-1]["text"]


def test_old_user_images_are_pruned_keeping_latest(tmp_path):
    ag, prov, store = _agent_with_files(tmp_path, [_text("1"), _text("2")])
    a = store.add_bytes("a.png", _png())
    b = store.add_bytes("b.png", _png())
    ag.run_turn("satu", lambda e: None, threading.Event(), lambda *x: (True, False), [a.id])
    ag.run_turn("dua", lambda e: None, threading.Event(), lambda *x: (True, False), [b.id])
    imgs = [m for m in ag.messages if m["role"] == "user" and isinstance(m["content"], list)
            and any(p.get("type") == "image" for p in m["content"])]
    assert len(imgs) == 1 and "b.png" in imgs[0]["content"][0]["text"]


def test_reset_clears_attachments(tmp_path):
    ag, _, store = _agent_with_files(tmp_path, [])
    p = store.add_bytes("a.txt", b"x").path
    ag.reset()
    assert not p.exists()
