"""Antarmuka konektor. Tiap aplikasi teknik (AutoCAD, BricsCAD, ...) = satu konektor."""
from __future__ import annotations

from typing import Protocol


class Connector(Protocol):
    name: str

    def register(self, mcp) -> None:
        """Daftarkan tool milik konektor ini ke server MCP."""

    def status(self) -> tuple[bool, str]:
        """(tersambung?, pesan singkat) untuk ditampilkan di GUI."""
