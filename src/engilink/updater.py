"""Pembaruan otomatis dari GitHub Releases.

Alur: cek rilis terbaru -> unduh EngiLink-Setup-X.Y.Z.exe -> cocokkan SHA-256 dengan
SHA256SUMS.txt di rilis yang sama -> jalankan installer secara senyap.
Installer memakai AppId tetap, jadi versi lama diganti di tempat yang sama.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from . import GITHUB_REPO, __version__

API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
ALLOWED_HOSTS = {"github.com", "objects.githubusercontent.com",
                 "release-assets.githubusercontent.com", "api.github.com"}
INSTALLER_RE = re.compile(r"^EngiLink-Setup-.+\.exe$")
CHECKSUM_NAME = "SHA256SUMS.txt"
TIMEOUT = 30


@dataclass
class Update:
    version: str
    installer_url: str
    installer_name: str
    checksum_url: str | None
    notes: str


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.3' / '1.2.3-beta1' -> (1, 2, 3). Bagian setelah '-' atau '+' diabaikan."""
    core = re.split(r"[-+]", text.strip().lstrip("vV"), maxsplit=1)[0]
    parts = core.split(".")
    if not parts or not all(p.isdigit() for p in parts):
        raise ValueError(f"Versi tidak valid: {text!r}")
    return tuple(int(p) for p in parts)


def is_newer(candidate: str, current: str = __version__) -> bool:
    try:
        return parse_version(candidate) > parse_version(current)
    except ValueError:
        return False


def _check_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"Alamat unduhan tidak dipercaya: {url}")


def _get(url: str) -> bytes:
    _check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": f"EngiLink/{__version__}"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - https dicek
        return resp.read()


def pick_update(release: dict, current: str = __version__) -> Update | None:
    """Pilih pembaruan dari JSON rilis GitHub; None bila tidak ada yang lebih baru."""
    if release.get("draft") or release.get("prerelease"):
        return None
    tag = release.get("tag_name", "")
    if not is_newer(tag, current):
        return None
    assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    installer = next((n for n in assets if INSTALLER_RE.match(n)), None)
    if not installer:
        return None
    return Update(
        version=tag.lstrip("vV"),
        installer_url=assets[installer],
        installer_name=installer,
        checksum_url=assets.get(CHECKSUM_NAME),
        notes=release.get("body") or "",
    )


def check_for_update(current: str = __version__) -> Update | None:
    release = json.loads(_get(API_URL))
    return pick_update(release, current)


def expected_hash(checksums: str, filename: str) -> str | None:
    """Baca baris 'hash  nama-file' (format sha256sum / Get-FileHash)."""
    for line in checksums.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m and m.group(2) == filename:
            return m.group(1).lower()
    return None


def download_installer(update: Update, dest_dir: Path | None = None) -> Path:
    if not update.checksum_url:
        raise RuntimeError("Rilis tidak menyertakan SHA256SUMS.txt; pembaruan dibatalkan.")
    dest_dir = dest_dir or Path(tempfile.mkdtemp(prefix="engilink-update-"))
    data = _get(update.installer_url)
    want = expected_hash(_get(update.checksum_url).decode("utf-8", "replace"),
                         update.installer_name)
    got = hashlib.sha256(data).hexdigest()
    if want is None or want != got:
        raise RuntimeError("Checksum installer tidak cocok; pembaruan dibatalkan.")
    path = dest_dir / update.installer_name
    path.write_bytes(data)
    return path


def run_installer_silent(path: Path) -> None:
    """Jalankan installer senyap; ia menutup EngiLink yang sedang berjalan lalu menggantinya."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(  # noqa: S603
        [str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
        creationflags=flags, close_fds=True,
    )
