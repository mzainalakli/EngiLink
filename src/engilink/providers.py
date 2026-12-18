"""Daftar penyedia model yang bisa dipilih pengguna, dan penyaring daftar modelnya."""
from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_PROVIDER = "gemini"
FREE_NOTE = "Kuota gratis dibatasi dan syaratnya bisa berubah. Isi gambar Anda dikirim ke penyedia ini."


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    label: str
    kind: str                     # "openai" (kompatibel OpenAI) atau "anthropic"
    base_url: str
    free: bool
    badge: str
    key_url: str                  # nama di gui.URLS
    key_prefix: str               # awalan key, untuk deteksi salah tempel
    steps: tuple[str, ...]
    prefer: tuple[str, ...]       # urutan preferensi model (cocokkan sebagian nama)
    vision: bool = True           # dapat menerima gambar pratinjau
    stream_usage: bool = True     # mendukung stream_options.include_usage
    only_free_models: bool = False
    exclude: tuple[str, ...] = ("embed", "whisper", "tts", "guard", "moderation", "imagen",
                                "veo", "aqa", "learnlm", "audio", "transcribe", "image", "robotics",
                                "computer-use", "live", "native", "thinking-exp")
    note: str = FREE_NOTE


PROVIDERS: dict[str, ProviderInfo] = {p.id: p for p in (
    ProviderInfo(
        id="gemini", label="Google Gemini", kind="openai",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        free=True, badge="gratis · disarankan", key_url="console_gemini", key_prefix="AIza",
        steps=("Buka Google AI Studio dan masuk dengan akun Google.",
               "Klik “Create API key”, lalu salin key-nya.",
               "Tempel di kolom di bawah."),
        prefer=("gemini-2.5-flash", "gemini-2.0-flash", "flash", "gemini"),
        stream_usage=False,
    ),
    ProviderInfo(
        id="groq", label="Groq", kind="openai",
        base_url="https://api.groq.com/openai/v1",
        free=True, badge="gratis · sangat cepat", key_url="console_groq", key_prefix="gsk_",
        steps=("Buka Groq Console dan daftar atau masuk.",
               "Buat API key baru, lalu salin.",
               "Tempel di kolom di bawah."),
        prefer=("llama-3.3-70b", "70b", "llama", "qwen", "gpt-oss"),
        vision=False,
    ),
    ProviderInfo(
        id="openrouter", label="OpenRouter (model gratis)", kind="openai",
        base_url="https://openrouter.ai/api/v1",
        free=True, badge="gratis · banyak pilihan", key_url="console_openrouter", key_prefix="sk-or-",
        steps=("Buka OpenRouter dan daftar atau masuk.",
               "Buat API key, lalu salin.",
               "Tempel di bawah. EngiLink hanya menampilkan model berlabel gratis."),
        prefer=("llama-3.3-70b", "gemini", "qwen", "deepseek", "gpt-oss", "llama"),
        vision=False, only_free_models=True,
    ),
    ProviderInfo(
        id="anthropic", label="Anthropic Claude", kind="anthropic",
        base_url="https://api.anthropic.com",
        free=False, badge="berbayar · kualitas terbaik", key_url="console_keys", key_prefix="sk-ant-",
        steps=("Buka Anthropic Console dan masuk atau daftar.",
               "Isi saldo di menu Billing. Biaya sesuai pemakaian.",
               "Buat API key baru, salin, lalu tempel di bawah."),
        prefer=("claude-sonnet",),
        note="Biaya sesuai pemakaian dan ditagih langsung oleh Anthropic ke Anda.",
    ),
)}


def get(provider_id: str) -> ProviderInfo:
    return PROVIDERS.get(provider_id) or PROVIDERS[DEFAULT_PROVIDER]


def looks_like_key(provider_id: str, key: str) -> bool:
    """Cek kasar. Format key bisa berubah (Google punya format baru selain "AIza"),
    jadi awalan tidak diwajibkan; yang ditolak hanya key yang jelas milik penyedia lain.
    Keabsahan sebenarnya diuji lewat panggilan ke penyedia."""
    key = key.strip()
    if len(key) < 20 or any(c.isspace() for c in key):
        return False
    for pid, other in PROVIDERS.items():
        if pid != provider_id and key.startswith(other.key_prefix):
            return False
    return True


def filter_models(provider_id: str, payload: dict) -> list[str]:
    """Ambil id model yang layak dipakai dari respons GET /models, urut sesuai preferensi."""
    info = get(provider_id)
    items = payload.get("data") if isinstance(payload, dict) else None
    items = items if isinstance(items, list) else (payload.get("models", []) if isinstance(payload, dict) else [])
    ids: list[str] = []
    for item in items:
        mid = item.get("id") if isinstance(item, dict) else str(item)
        if not mid:
            continue
        mid = mid[len("models/"):] if mid.startswith("models/") else mid
        low = mid.lower()
        if any(word in low for word in info.exclude):
            continue
        if provider_id == "gemini" and not low.startswith("gemini"):
            continue
        if info.only_free_models:
            if not low.endswith(":free"):
                continue
            params = item.get("supported_parameters") if isinstance(item, dict) else None
            if params is not None and "tools" not in params:
                continue
        ids.append(mid)
    return sort_by_preference(ids, info.prefer)


def sort_by_preference(ids: list[str], prefer: tuple[str, ...]) -> list[str]:
    """Urut: nama persis di daftar preferensi dulu, lalu yang mengandung kata preferensi;
    versi preview/eksperimental dan varian ringan diturunkan karena sering ditolak atau dibatasi."""
    def rank(mid: str) -> tuple[int, int, str]:
        low = mid.lower()
        risky = 1 if any(w in low for w in ("preview", "exp", "latest", "-0")) else 0
        if low in prefer:
            return (prefer.index(low), risky, mid)
        for i, word in enumerate(prefer):
            if word in low:
                return (len(prefer) + i, risky, mid)
        return (2 * len(prefer), risky, mid)
    return sorted(set(ids), key=rank)


def public_list() -> list[dict]:
    """Bentuk yang dikirim ke antarmuka."""
    return [{"id": p.id, "label": p.label, "badge": p.badge, "free": p.free,
             "steps": list(p.steps), "key_url": p.key_url, "note": p.note,
             "placeholder": p.key_prefix + "…" if p.id != "gemini" else "AIza… atau AQ.…"} for p in PROVIDERS.values()]
