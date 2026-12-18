"""Mendaftarkan server EngiLink ke Claude Code dan Claude desktop milik pengguna."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import MCP_NAME

CLAUDE_INSTALL_HINT = (
    "Claude Code belum ditemukan. Pasang dulu dari claude.ai/install lalu login "
    "dengan akun Claude Anda, kemudian klik tombol ini lagi."
)


@dataclass
class Result:
    ok: bool
    message: str


def server_command() -> list[str]:
    """Perintah untuk menjalankan server MCP, baik dari installer maupun dari source."""
    if getattr(sys, "frozen", False):
        server = Path(sys.executable).parent / "server" / "engilink-server.exe"
        return [str(server)]
    return [sys.executable, "-m", "engilink", "serve"]


def find_claude_cli() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    for candidate in (home / ".local" / "bin" / "claude.exe", home / ".local" / "bin" / "claude"):
        if candidate.is_file():
            return str(candidate)
    return None


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def claude_code_registered(claude: str | None = None) -> bool:
    claude = claude or find_claude_cli()
    if not claude:
        return False
    try:
        out = subprocess.run(
            [claude, "mcp", "list"], capture_output=True, text=True, timeout=60,
            creationflags=_no_window(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line.strip().startswith(f"{MCP_NAME}:") for line in out.stdout.splitlines())


def register_claude_code() -> Result:
    claude = find_claude_cli()
    if not claude:
        return Result(False, CLAUDE_INSTALL_HINT)
    run = lambda *args: subprocess.run(  # noqa: E731
        [claude, *args], capture_output=True, text=True, timeout=120,
        creationflags=_no_window(),
    )
    try:
        run("mcp", "remove", MCP_NAME, "--scope", "user")  # abaikan jika belum ada
        proc = run("mcp", "add", "--scope", "user", MCP_NAME, "--", *server_command())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Result(False, f"Gagal menjalankan Claude Code: {exc}")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return Result(False, f"Claude Code menolak pendaftaran: {detail}")
    return Result(True, "Terdaftar di Claude Code. Buka ulang sesi `claude` Anda.")


def claude_desktop_config_path() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    return root / "Claude" / "claude_desktop_config.json"


def merge_desktop_config(existing: dict, command: list[str]) -> dict:
    """Gabungkan entri EngiLink ke konfigurasi tanpa menghapus server lain."""
    merged = dict(existing)
    servers = dict(merged.get("mcpServers") or {})
    servers[MCP_NAME] = {"command": command[0], "args": command[1:]}
    merged["mcpServers"] = servers
    return merged


def register_claude_desktop(path: Path | None = None) -> Result:
    path = path or claude_desktop_config_path()
    existing: dict = {}
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError:
            return Result(False, f"File konfigurasi rusak, tidak diubah: {path}")
        shutil.copy2(path, path.with_suffix(".json.bak"))
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = merge_desktop_config(existing, server_command())
    path.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    return Result(True, "Terdaftar di Claude desktop. Tutup lalu buka lagi aplikasi Claude.")
