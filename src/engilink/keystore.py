"""Penyimpanan API key di Windows Credential Manager (lewat `keyring`), bukan di berkas biasa."""
from __future__ import annotations

import os

SERVICE = "EngiLink"
ACCOUNT = "anthropic-api-key"


def _kr():
    import keyring

    return keyring


def get_key(service: str = SERVICE) -> str | None:
    """Key tersimpan; untuk pengembang, ANTHROPIC_API_KEY di lingkungan dipakai bila tidak ada."""
    try:
        value = _kr().get_password(service, ACCOUNT)
    except Exception:  # noqa: BLE001 - backend keyring tidak tersedia
        value = None
    return value or os.environ.get("ANTHROPIC_API_KEY") or None


def set_key(key: str, service: str = SERVICE) -> None:
    _kr().set_password(service, ACCOUNT, key.strip())


def delete_key(service: str = SERVICE) -> None:
    try:
        _kr().delete_password(service, ACCOUNT)
    except Exception:  # noqa: BLE001 - sudah tidak ada
        pass


def looks_like_key(key: str) -> bool:
    key = key.strip()
    return key.startswith("sk-ant-") and len(key) >= 20 and " " not in key


def hint(key: str | None) -> str:
    """Tampilan aman, mis. 'sk-ant-…a1b2'."""
    if not key:
        return ""
    return f"{key[:7]}…{key[-4:]}"
