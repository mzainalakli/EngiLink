"""Menjalankan tool konektor di dalam proses (tanpa MCP stdio) untuk chat bawaan.

Satu thread khusus dengan event loop sendiri menjalankan semua tool, sehingga panggilan COM
AutoCAD selalu terjadi di thread yang sama dan satu sumber kebenaran dipakai bersama server MCP.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from typing import Callable

TOOL_TIMEOUT = 120


@dataclass
class ToolResult:
    text: str
    image_b64: str | None = None
    image_mime: str = "image/png"
    is_error: bool = False


def _split_content(blocks) -> ToolResult:
    texts, image, mime = [], None, "image/png"
    for b in blocks:
        kind = getattr(b, "type", None)
        if kind == "text":
            texts.append(b.text)
        elif kind == "image" and image is None:
            image, mime = b.data, b.mimeType
    return ToolResult("\n".join(texts), image, mime)


class ToolRunner:
    def __init__(self, build: Callable | None = None, connectors: Callable | None = None) -> None:
        self._build = build
        self._connectors = connectors
        self._loop: asyncio.AbstractEventLoop | None = None
        self._mcp = None
        self._group_connectors: list = []
        self._lock = threading.Lock()

    # --- thread dan loop ---
    def _ensure(self) -> None:
        with self._lock:  # seluruh inisialisasi di bawah kunci agar pemanggil lain menunggu
            if self._loop is not None:
                return
            loop = asyncio.new_event_loop()
            threading.Thread(target=loop.run_forever, name="engilink-tools", daemon=True).start()
            self._loop = loop
            if self._build is None:
                from .server import build_server
                self._build = build_server
            self._mcp = self._submit(self._make())
            if self._connectors is None:
                from .connectors import all_connectors
                self._connectors = all_connectors
            self._group_connectors = list(self._connectors())

    async def _make(self):
        return self._build()

    def _submit(self, coro, timeout: float = TOOL_TIMEOUT):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def _on_loop(self, fn: Callable) -> None:
        async def wrapper():
            fn()
        self._submit(wrapper(), timeout=30)

    # --- API ---
    def definitions(self) -> list[dict]:
        """Daftar tool dalam format Claude API."""
        self._ensure()
        tools = self._submit(self._mcp.list_tools())
        return [{"name": t.name, "description": t.description or t.name,
                 "input_schema": t.inputSchema} for t in tools]

    def call(self, name: str, arguments: dict) -> ToolResult:
        self._ensure()
        try:
            out = self._submit(self._mcp.call_tool(name, arguments))
        except Exception as exc:  # noqa: BLE001 - dikembalikan ke model agar bisa memperbaiki
            return ToolResult(str(exc) or type(exc).__name__, is_error=True)
        blocks = out[0] if isinstance(out, tuple) else out
        if isinstance(blocks, dict):  # tanpa blok konten
            return ToolResult(str(blocks))
        return _split_content(blocks)

    def begin_turn(self) -> None:
        """Awal satu giliran AI: kelompokkan perubahan agar satu Urungkan membatalkan semuanya."""
        self._ensure()
        for c in self._group_connectors:
            if hasattr(c, "begin_group"):
                self._on_loop(c.begin_group)

    def end_turn(self) -> None:
        for c in self._group_connectors:
            if hasattr(c, "end_group"):
                try:
                    self._on_loop(c.end_group)
                except Exception:  # noqa: BLE001
                    pass
