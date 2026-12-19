"""Agen chat: percakapan dengan Claude API yang memakai tool AutoCAD."""
from __future__ import annotations

import copy
import threading
from dataclasses import dataclass, field
from typing import Callable

from .tools import ToolResult

MODELS = [
    ("claude-sonnet-5-5", "Sonnet 5.5: seimbang (disarankan)"),
    ("claude-opus-5-5", "Opus 5.5: paling pintar, lebih mahal"),
    ("claude-haiku-5-5", "Haiku 5.5: cepat dan hemat"),
]
DEFAULT_MODEL = MODELS[0][0]
MAX_STEPS = 25
MAX_TOKENS = 8192

# Tool yang hanya membaca atau mudah diurungkan berjalan otomatis; sisanya minta izin.
NEEDS_CONFIRM = {"run_command", "run_script", "save_document"}

SYSTEM_PROMPT = """Kamu adalah EngiLink, asisten teknik yang mengendalikan AutoCAD milik pengguna lewat tool.

Cara kerja:
- Jika belum yakin AutoCAD tersambung, panggil autocad_status dulu.
- Satuan bawaan adalah milimeter, kecuali pengguna menyebut lain.
- Kelompokkan gambar ke layer bernama jelas (OUTLINE, DIM, TEKS, dst.) sebelum menggambar.
- Setelah menggambar, panggil get_drawing_preview untuk memeriksa hasilnya dengan matamu sendiri, dan perbaiki bila ada yang salah.
- Jika ukuran penting tidak disebut, pakai ukuran standar yang wajar dan katakan asumsinya, atau tanya satu pertanyaan singkat bila sangat menentukan.
- Pakai tool gambar khusus (draw_*, add_text, add_dimension, create_layer) lebih dulu. Untuk bentuk dengan banyak sisi, pakai SATU panggilan draw_polyline dengan daftar titik, bukan banyak draw_line. run_command hanya bila tool khusus tidak cukup; ia meminta izin pengguna.
- Isi parameter tool persis sesuai namanya dan hanya dengan angka bila tipenya angka. Jika tool mengembalikan error, baca pesannya, perbaiki parameter, lalu coba lagi. Kerjakan satu langkah pada satu waktu.
- Jika pengguna melampirkan file, daftar dan ringkasannya ada di pesan. Baca isinya dengan tool baca_lampiran seperlunya (jangan membaca semuanya sekaligus). Untuk gambar kerja atau PDF hasil scan, pakai as_image=true. Angka yang kamu baca dari gambar bisa keliru: sebutkan ukuran yang kamu ambil dan minta pengguna memeriksanya bila penting.
- Jawab dalam bahasa yang dipakai pengguna, ringkas dan tanpa jargon. Jelaskan apa yang sudah dibuat dalam satu atau dua kalimat."""


@dataclass
class Turn:
    """Hasil satu panggilan model: isi asisten, alasan berhenti, (token masuk, token keluar)."""
    content: list[dict]
    stop_reason: str
    usage: tuple[int, int] = (0, 0)


# ---------------------------------------------------------------------------
class AnthropicProvider:
    vision = True

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL) -> None:
        import anthropic

        self.model = model
        self._client = anthropic.Anthropic(api_key=api_key, timeout=120.0, max_retries=3)

    def stream(self, messages, tools, system, on_text: Callable[[str], None],
               should_stop: Callable[[], bool], on_status: Callable[[str], None] | None = None) -> Turn:
        tool_defs = copy.deepcopy(tools)
        if tool_defs:
            tool_defs[-1]["cache_control"] = {"type": "ephemeral"}
        system_blocks = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        collected: list[str] = []
        with self._client.messages.stream(
            model=self.model, max_tokens=MAX_TOKENS, system=system_blocks,
            tools=tool_defs, messages=messages,
        ) as stream:
            for piece in stream.text_stream:
                collected.append(piece)
                on_text(piece)
                if should_stop():
                    return Turn([{"type": "text", "text": "".join(collected)}] if collected else [],
                                "stopped")
            final = stream.get_final_message()
        content: list[dict] = []
        for block in final.content:
            if block.type == "text":
                content.append({"type": "text", "text": block.text})
            elif block.type == "tool_use":
                content.append({"type": "tool_use", "id": block.id, "name": block.name,
                                "input": block.input})
        usage = (getattr(final.usage, "input_tokens", 0) or 0,
                 getattr(final.usage, "output_tokens", 0) or 0)
        return Turn(content, final.stop_reason or "end_turn", usage)


def validate_key(api_key: str, provider_id: str = "anthropic") -> tuple[bool, str]:
    """Uji key dengan satu permintaan ringan. Mengembalikan (ok, pesan)."""
    from . import providers

    info = providers.get(provider_id)
    try:
        if info.kind == "anthropic":
            import anthropic

            anthropic.Anthropic(api_key=api_key, timeout=30.0, max_retries=1).models.list(limit=1)
        else:
            from .llm_openai import OpenAICompatProvider

            OpenAICompatProvider(info, api_key, "").list_models()
        return True, "API key valid."
    except Exception as exc:  # noqa: BLE001
        return False, friendly_error(exc, info)


def list_models(provider_id: str, api_key: str) -> list[str]:
    """Daftar id model yang layak dipakai untuk penyedia ini."""
    from . import providers

    info = providers.get(provider_id)
    if info.kind == "anthropic":
        return [m for m, _ in MODELS]
    from .llm_openai import OpenAICompatProvider

    return providers.filter_models(provider_id, OpenAICompatProvider(info, api_key, "").list_models())


def make_provider(provider_id: str, api_key: str, model: str):
    from . import providers

    info = providers.get(provider_id)
    if info.kind == "anthropic":
        return AnthropicProvider(api_key, model or DEFAULT_MODEL)
    from .llm_openai import OpenAICompatProvider

    return OpenAICompatProvider(info, api_key, model)


def friendly_error(exc: Exception, provider=None) -> str:
    """Pesan yang bisa dipahami pengguna awam, dengan langkah perbaikan."""
    from .llm_openai import friendly_provider_error

    generic = friendly_provider_error(exc, provider)
    if generic:
        return generic
    try:
        import anthropic
    except Exception:  # noqa: BLE001
        return str(exc)
    if isinstance(exc, anthropic.AuthenticationError):
        return "API key tidak valid atau sudah dicabut. Periksa key di Pengaturan."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "API key ini tidak punya izin untuk model tersebut. Coba model lain di Pengaturan."
    if isinstance(exc, getattr(anthropic, "PaymentRequiredError", ())):
        return "Saldo API habis. Isi saldo di Anthropic Console (menu Billing), lalu coba lagi."
    if isinstance(exc, anthropic.RateLimitError):
        return "Terlalu banyak permintaan dalam waktu singkat. Tunggu sebentar lalu coba lagi."
    if isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError)):
        return "Tidak bisa terhubung ke internet atau ke server Claude. Periksa koneksi Anda."
    if isinstance(exc, anthropic.BadRequestError):
        text = str(exc).lower()
        if "credit" in text or "balance" in text:
            return "Saldo API habis. Isi saldo di Anthropic Console (menu Billing), lalu coba lagi."
        if "too long" in text or "context" in text or "tokens" in text:
            return "Percakapan sudah terlalu panjang. Klik “Percakapan baru” untuk memulai lagi."
        return f"Permintaan ditolak: {exc}"
    if isinstance(exc, anthropic.APIStatusError):
        return f"Server Claude bermasalah ({exc.status_code}). Coba lagi beberapa saat."
    return f"Terjadi kesalahan: {exc}"


# ---------------------------------------------------------------------------
class ScriptedProvider:
    """Provider palsu berisi jawaban yang sudah ditentukan (untuk tes dan selftest)."""

    model = "scripted"
    vision = True

    def __init__(self, turns: list[Turn]) -> None:
        self._turns = list(turns)
        self.requests: list[list[dict]] = []

    def stream(self, messages, tools, system, on_text, should_stop, on_status=None) -> Turn:
        self.requests.append(copy.deepcopy(messages))
        turn = self._turns.pop(0)
        for block in turn.content:
            if block["type"] == "text":
                on_text(block["text"])
        return turn


def prune_old_images(messages: list[dict], keep_last: int = 1) -> None:
    """Hapus gambar dari hasil tool lama agar biaya token tidak membengkak."""
    holders = [m for m in messages if m["role"] == "user" and isinstance(m["content"], list)
               and any(b.get("type") == "tool_result" for b in m["content"])]
    for message in holders[:-keep_last] if keep_last else holders:
        for block in message["content"]:
            if block.get("type") != "tool_result" or not isinstance(block.get("content"), list):
                continue
            block["content"] = [
                {"type": "text", "text": "[gambar pratinjau lama dihapus]"}
                if part.get("type") == "image" else part
                for part in block["content"]
            ]


def prune_user_images(messages: list[dict]) -> None:
    """Gambar lampiran hanya disimpan pada pesan terbaru yang memuatnya; sisanya jadi catatan teks."""
    holders = [m for m in messages if m["role"] == "user" and isinstance(m["content"], list)
               and any(b.get("type") == "image" for b in m["content"])]
    for message in holders[:-1]:
        message["content"] = [
            {"type": "text", "text": "[gambar lampiran lama dihapus; baca lagi dengan baca_lampiran bila perlu]"}
            if b.get("type") == "image" else b for b in message["content"]]


MAX_IMAGES_PER_MESSAGE = 3


@dataclass
class Agent:
    provider: object
    runner: object
    system: str = SYSTEM_PROMPT
    messages: list[dict] = field(default_factory=list)
    always_allow: bool = False
    _tools: list[dict] | None = None
    attachments: object | None = None   # AttachmentStore

    @property
    def vision(self) -> bool:
        return bool(getattr(self.provider, "vision", True))

    def reset(self) -> None:
        self.messages.clear()
        self.always_allow = False
        if self.attachments is not None:
            self.attachments.clear()

    def _user_content(self, text: str, attachment_ids: list[str]):
        store = self.attachments
        if not attachment_ids or store is None:
            return text
        listing = store.listing(list(attachment_ids))
        body = text + "\n\n[Lampiran dari pengguna]\n" + listing
        images = [store.get(i) for i in attachment_ids]
        images = [a for a in images if a is not None and a.kind == "image"]
        parts: list[dict] = []
        if images and self.vision:
            for a in images[:MAX_IMAGES_PER_MESSAGE]:
                r = store.read(a.name)
                if r.image_b64:
                    parts.append({"type": "image", "source": {
                        "type": "base64", "media_type": r.image_mime, "data": r.image_b64}})
            if len(images) > MAX_IMAGES_PER_MESSAGE:
                body += f"\n(Hanya {MAX_IMAGES_PER_MESSAGE} gambar pertama yang dilampirkan langsung; sisanya lewat baca_lampiran.)"
        elif images:
            body += ("\n(Model ini tidak bisa melihat gambar. Jelaskan itu kepada pengguna dan sarankan "
                     "memilih model/penyedia yang mendukung gambar, misalnya Google Gemini, di Pengaturan.)")
        return [{"type": "text", "text": body}] + parts

    def repair(self) -> None:
        """Setelah galat di tengah giliran: pastikan riwayat tetap valid untuk permintaan berikutnya."""
        if not self.messages:
            return
        last = self.messages[-1]
        if last["role"] == "assistant" and isinstance(last["content"], list):
            pending = [b for b in last["content"] if b.get("type") == "tool_use"]
            if pending:
                self.messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b["id"], "is_error": True,
                     "content": [{"type": "text", "text": "Dibatalkan karena terjadi galat."}]}
                    for b in pending]})

    def run_turn(self, text: str, emit: Callable[[dict], None],
                 stop: threading.Event,
                 confirm: Callable[[str, str, dict], tuple[bool, bool]],
                 attachment_ids: list[str] | None = None) -> None:
        """Satu giliran: pesan pengguna -> (model -> tool)* -> jawaban akhir."""
        if self._tools is None:
            self._tools = list(self.runner.definitions())
        if self.attachments is not None and not any(t["name"] == "baca_lampiran" for t in self._tools):
            from .attachments import TOOL_DEFINITION
            self._tools.append(dict(TOOL_DEFINITION))
        self.messages.append({"role": "user", "content": self._user_content(text, attachment_ids or [])})
        self.runner.begin_turn()
        try:
            for _ in range(MAX_STEPS):
                prune_old_images(self.messages)
                prune_user_images(self.messages)
                turn = self.provider.stream(
                    self.messages, self._tools, self.system,
                    on_text=lambda d: emit({"type": "text", "delta": d}),
                    should_stop=stop.is_set,
                    on_status=lambda t: emit({"type": "status", "text": t}))
                if turn.content:
                    self.messages.append({"role": "assistant", "content": turn.content})
                emit({"type": "usage", "input": turn.usage[0], "output": turn.usage[1]})
                if turn.stop_reason != "tool_use":
                    return
                self.messages.append({"role": "user", "content": self._run_tools(
                    turn.content, emit, stop, confirm)})
                if stop.is_set():
                    return
            emit({"type": "text", "delta": "\n\n(Berhenti: terlalu banyak langkah dalam satu permintaan.)"})
        finally:
            self.runner.end_turn()

    def _read_attachment(self, args: dict) -> ToolResult:
        if self.attachments is None:
            return ToolResult("Tidak ada lampiran.", is_error=True)
        try:
            page = int(args["page"]) if args.get("page") is not None else None
        except (TypeError, ValueError):
            return ToolResult("Parameter page harus angka.", is_error=True)
        r = self.attachments.read(str(args.get("name", "")), page, bool(args.get("as_image")))
        if r.image_b64 and not self.vision:
            return ToolResult(r.text + "\nModel ini tidak bisa melihat gambar, jadi isi gambar tidak terbaca. "
                              "Beri tahu pengguna dan sarankan memakai model yang mendukung gambar.", is_error=True)
        return ToolResult(r.text, r.image_b64, r.image_mime, r.is_error)

    def _run_tools(self, content, emit, stop, confirm) -> list[dict]:
        results = []
        for block in content:
            if block["type"] != "tool_use":
                continue
            name, args, tid = block["name"], block["input"], block["id"]
            emit({"type": "tool_start", "id": tid, "name": name, "input": args})
            if stop.is_set():
                result = ToolResult("Dibatalkan oleh pengguna.", is_error=True)
            elif name == "baca_lampiran":
                result = self._read_attachment(args)
            elif name in NEEDS_CONFIRM and not self.always_allow:
                allowed, always = confirm(tid, name, args)
                self.always_allow = self.always_allow or (allowed and always)
                result = (self.runner.call(name, args) if allowed
                          else ToolResult("Pengguna menolak aksi ini.", is_error=True))
            else:
                result = self.runner.call(name, args)
            emit({"type": "tool_result", "id": tid, "ok": not result.is_error,
                  "text": result.text[:500], "image": result.image_b64,
                  "mime": result.image_mime})
            parts: list[dict] = []
            if result.image_b64:
                parts.append({"type": "image", "source": {
                    "type": "base64", "media_type": result.image_mime, "data": result.image_b64}})
            parts.append({"type": "text", "text": result.text or "(selesai)"})
            results.append({"type": "tool_result", "tool_use_id": tid, "content": parts,
                            "is_error": result.is_error})
        return results
