"""Penyedia model berformat OpenAI (Gemini, Groq, OpenRouter, dll.) dengan streaming dan tool use.

Riwayat percakapan disimpan dalam format netral (blok gaya Anthropic); modul ini mengubahnya
ke format chat.completions pada setiap panggilan, sehingga penyedia bisa diganti di tengah jalan.
"""
from __future__ import annotations

import json
import time
from typing import Callable

import httpx

from .agent import Turn
from .providers import ProviderInfo

MAX_TOKENS = 4096
MAX_RETRIES = 3
MAX_WAIT = 65          # detik; batas per menit di kuota gratis biasanya pulih dalam ~1 menit


class ProviderError(Exception):
    def __init__(self, status: int, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status, self.message, self.retry_after = status, message, retry_after


def clean_schema(node):
    """Buang kata kunci JSON Schema yang ditolak sebagian penyedia (title, default, ...)."""
    if isinstance(node, dict):
        return {k: clean_schema(v) for k, v in node.items()
                if k not in ("title", "default", "additionalProperties", "$schema")}
    if isinstance(node, list):
        return [clean_schema(v) for v in node]
    return node


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": t["name"], "description": t.get("description") or t["name"],
        "parameters": clean_schema(t.get("input_schema") or {"type": "object", "properties": {}}),
    }} for t in tools]


def to_openai_messages(system: str, messages: list[dict], vision: bool) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if m["role"] == "assistant":
            text = "".join(b["text"] for b in content if b["type"] == "text")
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                     for b in content if b["type"] == "tool_use"]
            msg: dict = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        if isinstance(content, str):
            out.append({"role": "user", "content": content})
            continue
        images: list[dict] = []
        user_text: list[str] = []
        user_images: list[dict] = []
        for b in content:
            if b["type"] == "tool_result":
                parts = b.get("content") or []
                text = "\n".join(p["text"] for p in parts if p.get("type") == "text")
                if b.get("is_error"):
                    text = "ERROR: " + text
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": text or "(selesai)"})
                if vision:
                    images += [p for p in parts if p.get("type") == "image"]
            elif b["type"] == "text":
                user_text.append(b["text"])
            elif b["type"] == "image" and vision:
                user_images.append(b)
        if user_text or user_images:
            if user_images:
                out.append({"role": "user", "content": [{"type": "text", "text": "\n".join(user_text) or "(gambar)"}] + [
                    {"type": "image_url", "image_url": {"url": f"data:{p['source']['media_type']};base64,{p['source']['data']}"}}
                    for p in user_images]})
            else:
                out.append({"role": "user", "content": "\n".join(user_text)})
        if images:
            out.append({"role": "user", "content": [{"type": "text", "text": "Pratinjau gambar dari hasil tool di atas:"}] + [
                {"type": "image_url", "image_url": {"url": f"data:{p['source']['media_type']};base64,{p['source']['data']}"}}
                for p in images]})
    return out


def _error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, list) and data:
            data = data[0]
        err = data.get("error", data) if isinstance(data, dict) else {}
        return str(err.get("message") or err) if isinstance(err, dict) else str(err)
    except Exception:  # noqa: BLE001
        return resp.text[:300]


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers.get("retry-after", ""))
    except ValueError:
        return None


class OpenAICompatProvider:
    def __init__(self, info: ProviderInfo, api_key: str, model: str,
                 client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.info, self.model = info, model
        self._key = api_key
        self._client = client or httpx.Client(timeout=httpx.Timeout(120.0, connect=20.0))
        self._sleep = sleep

    @property
    def vision(self) -> bool:
        return self.info.vision

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}

    # ----- daftar model & uji key -----
    def list_models(self) -> dict:
        resp = self._client.get(self.info.base_url + "/models", headers=self.headers, timeout=30)
        if resp.status_code != 200:
            raise ProviderError(resp.status_code, _error_message(resp), _retry_after(resp))
        return resp.json()

    # ----- satu giliran model -----
    def stream(self, messages, tools, system, on_text: Callable[[str], None],
               should_stop: Callable[[], bool], on_status: Callable[[str], None] | None = None) -> Turn:
        body = {"model": self.model, "messages": to_openai_messages(system, messages, self.info.vision),
                "stream": True, "max_tokens": MAX_TOKENS}
        if tools:
            body["tools"] = to_openai_tools(tools)
        if self.info.stream_usage:
            body["stream_options"] = {"include_usage": True}
        attempt = 0
        while True:
            try:
                return self._once(body, on_text, should_stop)
            except ProviderError as exc:
                retryable = exc.status in (429, 500, 502, 503, 504)
                wait = exc.retry_after if exc.retry_after is not None else 8 * (attempt + 1)
                if not retryable or attempt >= MAX_RETRIES or wait > MAX_WAIT or should_stop():
                    raise
                attempt += 1
                if on_status:
                    on_status(f"Kuota atau server sedang penuh. Menunggu {int(wait) + 1} detik lalu mencoba lagi…")
                self._sleep(wait + 1)

    def _once(self, body: dict, on_text, should_stop) -> Turn:
        text: list[str] = []
        calls: dict[int, dict] = {}
        finish, usage = None, (0, 0)
        with self._client.stream("POST", self.info.base_url + "/chat/completions",
                                 headers=self.headers, json=body) as resp:
            if resp.status_code != 200:
                resp.read()
                raise ProviderError(resp.status_code, _error_message(resp), _retry_after(resp))
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if chunk.get("usage"):
                    u = chunk["usage"]
                    usage = (u.get("prompt_tokens", 0) or 0, u.get("completion_tokens", 0) or 0)
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        text.append(delta["content"])
                        on_text(delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index")
                        if idx is None:
                            # Tanpa index: potongan yang membawa nama fungsi = panggilan baru,
                            # tanpa nama = lanjutan argumen dari panggilan terakhir.
                            starts_new = bool((tc.get("function") or {}).get("name")) or not calls
                            idx = len(calls) if starts_new else len(calls) - 1
                        slot = calls.setdefault(idx, {"id": "", "name": "", "args": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["args"] += fn["arguments"]
                    finish = choice.get("finish_reason") or finish
                if should_stop():
                    return Turn([{"type": "text", "text": "".join(text)}] if text else [], "stopped", usage)
        content: list[dict] = []
        if text:
            content.append({"type": "text", "text": "".join(text)})
        for n, idx in enumerate(sorted(calls)):
            c = calls[idx]
            try:
                args = json.loads(c["args"]) if c["args"].strip() else {}
            except json.JSONDecodeError:
                args = {}
            content.append({"type": "tool_use", "id": c["id"] or f"call_{int(time.time() * 1000)}_{n}",
                            "name": c["name"], "input": args if isinstance(args, dict) else {}})
        stop = "tool_use" if calls else ("max_tokens" if finish == "length" else "end_turn")
        return Turn(content, stop, usage)


def friendly_provider_error(exc: Exception, info: ProviderInfo | None = None) -> str | None:
    """Pesan ramah untuk ProviderError dan galat jaringan; None bila bukan jenis ini."""
    name = info.label if info else "penyedia model"
    if isinstance(exc, ProviderError):
        s, text = exc.status, exc.message.lower()
        if s in (401, 403):
            return (f"{name} menolak permintaan ({s}): {exc.message[:220]}. "
                    "Periksa key, atau pilih model lain di Pengaturan.")
        if s == 404:
            return "Model tidak ditemukan atau tidak tersedia untuk key ini. Pilih model lain di Pengaturan."
        if s == 429:
            return (f"Kuota {name} habis atau terlalu banyak permintaan. Tunggu beberapa menit, "
                    "atau pilih model/penyedia lain di Pengaturan.")
        if s == 402:
            return f"Saldo {name} habis. Isi saldo atau pilih penyedia gratis lain."
        if s == 400 and ("tool" in text or "function" in text):
            return ("Model ini tidak mendukung pemanggilan tool dengan baik. Pilih model lain di Pengaturan "
                    f"(detail: {exc.message[:160]})")
        if s == 400 and ("context" in text or "too long" in text or "token" in text):
            return "Percakapan sudah terlalu panjang. Klik “Percakapan baru” untuk memulai lagi."
        if s >= 500:
            return f"Server {name} sedang bermasalah ({s}). Coba lagi beberapa saat."
        return f"Permintaan ditolak oleh {name} ({s}): {exc.message[:200]}"
    if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError)):
        return "Tidak bisa terhubung ke internet atau ke server model. Periksa koneksi Anda."
    return None
