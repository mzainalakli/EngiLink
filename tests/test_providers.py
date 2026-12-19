import json

import httpx
import pytest

from engilink import providers
from engilink.llm_openai import (OpenAICompatProvider, ProviderError, clean_schema,
                                 friendly_provider_error, to_openai_messages, to_openai_tools)


def sse(*chunks):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def provider(handler, pid="gemini", sleep=lambda s: None):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenAICompatProvider(providers.get(pid), "KEY-" + "x" * 20, "m1", client=client, sleep=sleep)


def run(p, messages=None, tools=None, stop=lambda: False):
    got, status = [], []
    turn = p.stream(messages or [{"role": "user", "content": "halo"}], tools or [], "SISTEM",
                    got.append, stop, on_status=status.append)
    return turn, "".join(got), status


def test_streams_text_and_usage():
    def handler(req):
        body = json.loads(req.content)
        assert body["stream"] and body["messages"][0] == {"role": "system", "content": "SISTEM"}
        assert req.headers["authorization"].startswith("Bearer KEY-")
        assert req.url.path.endswith("/chat/completions")
        return sse({"choices": [{"delta": {"content": "Ha"}}]},
                   {"choices": [{"delta": {"content": "lo"}, "finish_reason": "stop"}]},
                   {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 4}})
    turn, text, _ = run(provider(handler, "groq"))
    assert text == "Halo" and turn.stop_reason == "end_turn"
    assert turn.content == [{"type": "text", "text": "Halo"}] and turn.usage == (11, 4)


def test_tool_call_assembled_from_fragments():
    def handler(req):
        return sse(
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "draw_line", "arguments": '{"x1": 0,'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ' "y1": 5}'}}]}, "finish_reason": "tool_calls"}]})
    turn, _, _ = run(provider(handler))
    assert turn.stop_reason == "tool_use"
    assert turn.content == [{"type": "tool_use", "id": "c1", "name": "draw_line", "input": {"x1": 0, "y1": 5}}]


def test_tool_call_without_index_or_id_still_works():
    def handler(req):
        return sse({"choices": [{"delta": {"tool_calls": [
            {"function": {"name": "a", "arguments": "{}"}}, {"function": {"name": "b", "arguments": "{}"}}]}}]})
    turn, _, _ = run(provider(handler))
    names = [b["name"] for b in turn.content]
    ids = [b["id"] for b in turn.content]
    assert names == ["a", "b"] and len(set(ids)) == 2 and all(ids)


def test_retry_on_429_then_success_reports_status():
    calls = {"n": 0}
    waited = []

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": {"message": "rate"}}, headers={"retry-after": "7"})
        return sse({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]})
    turn, text, status = run(provider(handler, sleep=waited.append))
    assert text == "ok" and calls["n"] == 2 and waited == [8.0]
    assert status and "Menunggu" in status[0]


def test_long_quota_wait_is_not_retried_and_message_is_friendly():
    def handler(req):
        return httpx.Response(429, json={"error": {"message": "quota"}}, headers={"retry-after": "3600"})
    with pytest.raises(ProviderError) as e:
        run(provider(handler))
    msg = friendly_provider_error(e.value, providers.get("gemini"))
    assert "Kuota" in msg and "Google Gemini" in msg


@pytest.mark.parametrize("status,word", [(401, "menolak permintaan"), (404, "Model tidak ditemukan"),
                                         (402, "Saldo"), (503, "bermasalah")])
def test_error_messages(status, word):
    err = ProviderError(status, "x")
    assert word in friendly_provider_error(err, providers.get("groq"))


def test_error_body_variants_are_parsed():
    def handler(req):
        return httpx.Response(400, json=[{"error": {"message": "tools are not supported"}}])
    with pytest.raises(ProviderError) as e:
        run(provider(handler))
    assert "tools are not supported" in e.value.message
    assert "tidak mendukung pemanggilan tool" in friendly_provider_error(e.value)


def test_stop_returns_partial():
    def handler(req):
        return sse({"choices": [{"delta": {"content": "satu"}}]}, {"choices": [{"delta": {"content": "dua"}}]})
    turn, text, _ = run(provider(handler), stop=lambda: True)
    assert turn.stop_reason == "stopped" and text == "satu"


def test_list_models_and_auth_failure():
    p = provider(lambda req: httpx.Response(200, json={"data": [{"id": "models/gemini-2.0-flash"}]}))
    assert p.list_models()["data"][0]["id"] == "models/gemini-2.0-flash"
    bad = provider(lambda req: httpx.Response(401, json={"error": {"message": "no"}}))
    with pytest.raises(ProviderError) as e:
        bad.list_models()
    assert e.value.status == 401


# ---------- konversi pesan ----------
IMG = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}


def history():
    return [
        {"role": "user", "content": "gambar"},
        {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                          {"type": "tool_use", "id": "t1", "name": "draw_line", "input": {"x1": 1}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": False,
                                      "content": [IMG, {"type": "text", "text": "Garis dibuat"}]}]},
    ]


def test_message_conversion_with_vision():
    out = to_openai_messages("S", history(), vision=True)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool", "user"]
    assert out[2]["tool_calls"][0]["function"] == {"name": "draw_line", "arguments": '{"x1": 1}'}
    assert out[3] == {"role": "tool", "tool_call_id": "t1", "content": "Garis dibuat"}
    assert out[4]["content"][1]["image_url"]["url"] == "data:image/png;base64,AAAA"


def test_message_conversion_without_vision_drops_images():
    out = to_openai_messages("S", history(), vision=False)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool"]


def test_error_tool_result_is_marked():
    h = history()
    h[2]["content"][0]["is_error"] = True
    assert to_openai_messages("S", h, False)[3]["content"].startswith("ERROR: ")


def test_schema_is_cleaned_for_strict_providers():
    schema = {"title": "X", "type": "object", "additionalProperties": False,
              "properties": {"limit": {"title": "Limit", "type": "integer", "default": 50}}}
    cleaned = clean_schema(schema)
    assert cleaned == {"type": "object", "properties": {"limit": {"type": "integer"}}}
    tools = to_openai_tools([{"name": "t", "description": "", "input_schema": schema}])
    assert tools[0]["function"]["name"] == "t" and tools[0]["function"]["description"] == "t"


# ---------- registri & penyaring model ----------
def test_filter_models_per_provider():
    gem = {"data": [{"id": "models/gemini-2.5-flash"}, {"id": "models/gemini-embedding-001"},
                    {"id": "models/gemini-2.0-flash"}, {"id": "models/gemma-3"}, {"id": "models/imagen-3"}]}
    assert providers.filter_models("gemini", gem) == ["gemini-2.5-flash", "gemini-2.0-flash"]

    groq = {"data": [{"id": "whisper-large-v3"}, {"id": "llama-3.3-70b-versatile"},
                     {"id": "llama-guard-4"}, {"id": "llama-3.1-8b-instant"}]}
    assert providers.filter_models("groq", groq)[0] == "llama-3.3-70b-versatile"
    assert "whisper-large-v3" not in providers.filter_models("groq", groq)

    orr = {"data": [{"id": "meta/llama-3.3-70b:free", "supported_parameters": ["tools"]},
                    {"id": "x/notools:free", "supported_parameters": ["temperature"]},
                    {"id": "paid/model"}]}
    assert providers.filter_models("openrouter", orr) == ["meta/llama-3.3-70b:free"]


def test_key_prefix_checks_and_public_list():
    assert providers.looks_like_key("gemini", "AIza" + "b" * 30)
    assert providers.looks_like_key("gemini", "AQ.Ab8" + "b" * 40)  # format key baru Google
    assert not providers.looks_like_key("gemini", "sk-ant-" + "b" * 30)
    assert not providers.looks_like_key("gemini", "pendek")
    assert providers.looks_like_key("anthropic", "sk-ant-api03-" + "b" * 20)
    ids = [p["id"] for p in providers.public_list()]
    assert ids[0] == providers.DEFAULT_PROVIDER == "gemini" and "anthropic" in ids


def test_user_images_are_sent_only_to_vision_models():
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAA"}}
    msgs = [{"role": "user", "content": [{"type": "text", "text": "lihat"}, img]}]
    with_vision = to_openai_messages("sys", msgs, True)
    assert with_vision[-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    without = to_openai_messages("sys", msgs, False)
    assert without[-1] == {"role": "user", "content": "lihat"}
