"""Pengaturan pengguna dan berkas konfigurasi yang ditulis EngiLink."""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import MCP_NAME


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "share"
    path = root / "EngiLink"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_folder() -> Path:
    path = Path.home() / "Documents" / "EngiLink"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load() -> dict:
    try:
        return json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save(values: dict) -> None:
    (data_dir() / "settings.json").write_text(
        json.dumps(values, indent=2, ensure_ascii=False), encoding="utf-8")


def work_folder(settings: dict | None = None) -> Path:
    """Folder kerja Claude Code; kembali ke bawaan bila folder tersimpan sudah hilang."""
    settings = load() if settings is None else settings
    saved = settings.get("folder")
    if saved and Path(saved).is_dir():
        return Path(saved)
    return default_folder()


def mcp_config(command: list[str]) -> dict:
    return {"mcpServers": {MCP_NAME: {"command": command[0], "args": command[1:]}}}


def write_mcp_config(command: list[str]) -> Path:
    """Tulis konfigurasi MCP yang diberikan ke `claude --mcp-config`.

    Ditulis ulang setiap sesi agar path server selalu mengikuti versi yang terpasang."""
    path = data_dir() / "mcp.json"
    path.write_text(json.dumps(mcp_config(command), indent=2), encoding="utf-8")
    return path
