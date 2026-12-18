"""Penyimpanan API key di Windows Credential Manager (lewat `keyring`), bukan di berkas biasa.

Satu key per penyedia model. Anthropic memakai nama akun lama agar key yang sudah tersimpan tetap terbaca."""
from __future__ import annotations

import os

SERVICE = "EngiLink"


def _account(provider: str) -> str:
    return "anthropic-api-key" if provider == "anthropic" else f"{provider}-api-key"


def _kr():
    import keyring

    return keyring


def get_key(provider: str = "anthropic", service: str = SERVICE) -> str | None:
    """Key tersimpan. Khusus Anthropic, ANTHROPIC_API_KEY di lingkungan dipakai bila tidak ada."""
    try:
        value = _kr().get_password(service, _account(provider))
    except Exception:  # noqa: BLE001 - backend keyring tidak tersedia
        value = None
    if not value and provider == "anthropic":
        value = os.environ.get("ANTHROPIC_API_KEY")
    return value or None


def set_key(key: str, provider: str = "anthropic", service: str = SERVICE) -> None:
    _kr().set_password(service, _account(provider), key.strip())


def delete_key(provider: str = "anthropic", service: str = SERVICE) -> None:
    try:
        _kr().delete_password(service, _account(provider))
    except Exception:  # noqa: BLE001 - sudah tidak ada
        pass


def hint(key: str | None) -> str:
    """Tampilan aman, mis. 'sk-ant-…a1b2'."""
    if not key:
        return ""
    return f"{key[:6]}…{key[-4:]}"
