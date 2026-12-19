"""Lampiran file untuk chat: simpan salinan, ringkas, dan baca bagian yang diminta.

Prinsip: isi file tidak dimasukkan penuh ke percakapan. Model hanya diberi daftar dan ringkasan,
lalu membaca bagian yang perlu lewat tool ``baca_lampiran`` (hemat kuota penyedia gratis).
"""
from __future__ import annotations

import base64
import io
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024          # per file
MAX_PER_MESSAGE = 5
MAX_READ_CHARS = 12000                # sekali baca
IMAGE_MAX_SIDE = 1568                 # sisi terpanjang gambar yang dikirim ke model
PDF_RENDER_SCALE = 1.6
MAX_PDF_PAGES_TEXT = 400

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".scr", ".lsp", ".xml", ".log", ".yaml", ".yml", ".ini"}
SHEET_EXT = {".xlsx", ".xlsm"}
SUPPORTED_HELP = "gambar (png, jpg, webp), PDF, Excel (xlsx), CSV/teks, dan DXF"


class AttachmentError(Exception):
    """Pesan sudah dalam bahasa pengguna."""


@dataclass
class Attachment:
    id: str
    name: str
    kind: str                          # image | text | sheet | pdf | dxf
    path: Path
    size: int
    summary: str
    pages: int = 0

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "size": self.size,
                "summary": self.summary}


@dataclass
class ReadResult:
    text: str
    image_b64: str | None = None
    image_mime: str = "image/png"
    is_error: bool = False


def safe_name(name: str) -> str:
    name = Path(name or "file").name
    name = re.sub(r"[^\w.\- ]+", "_", name, flags=re.UNICODE).strip(" .") or "file"
    return name[:100]


def detect_kind(name: str) -> str | None:
    ext = Path(name).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in TEXT_EXT:
        return "text"
    if ext in SHEET_EXT:
        return "sheet"
    if ext == ".pdf":
        return "pdf"
    if ext == ".dxf":
        return "dxf"
    return None


def human_size(n: int) -> str:
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def decode_text(data: bytes) -> str:
    encs = ["utf-8-sig", "cp1252"]
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # UTF-16 hanya bila ada BOM
        encs.insert(0, "utf-16")
    for enc in encs:
        try:
            return data.decode(enc)
        except UnicodeError:
            continue
    return data.decode("latin-1", errors="replace")


def _clip(text: str, limit: int, hint: str = "") -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…[dipotong, total {len(text)} karakter]{(' ' + hint) if hint else ''}"


def _image_to_b64(img, max_side: int = IMAGE_MAX_SIDE) -> tuple[str, str]:
    from PIL import Image

    img = img.copy()
    if getattr(img, "n_frames", 1) > 1:
        img.seek(0)
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    has_alpha = img.mode in ("RGBA", "LA", "P")
    buf = io.BytesIO()
    if has_alpha:
        img.convert("RGBA").save(buf, "PNG")
        mime = "image/png"
    else:
        img.convert("RGB").save(buf, "JPEG", quality=88)
        mime = "image/jpeg"
    return base64.b64encode(buf.getvalue()).decode(), mime


# ---------------------------------------------------------------------------
# Pembaca per jenis. Masing-masing: describe(path) -> (ringkasan, jumlah_halaman)
# dan read(path, page, limit) -> ReadResult
# ---------------------------------------------------------------------------
def _describe_image(path: Path) -> tuple[str, int]:
    from PIL import Image

    with Image.open(path) as img:
        return f"gambar {img.width}x{img.height} px", 0


def _read_image(path: Path, page: int | None, limit: int) -> ReadResult:
    from PIL import Image

    with Image.open(path) as img:
        b64, mime = _image_to_b64(img)
        return ReadResult(f"Gambar {img.width}x{img.height} px.", b64, mime)


def _describe_text(path: Path) -> tuple[str, int]:
    text = decode_text(path.read_bytes())
    lines = text.count("\n") + 1
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return f"teks, {lines} baris. Awal: {first[:80]}", 0


def _read_text(path: Path, page: int | None, limit: int) -> ReadResult:
    text = decode_text(path.read_bytes())
    if page and page > 1:  # "halaman" = potongan 12000 karakter berikutnya
        start = (page - 1) * limit
        chunk = text[start:start + limit]
        if not chunk:
            return ReadResult("Tidak ada bagian itu.", is_error=True)
        return ReadResult(chunk + (f"\n…[bagian {page}, lanjut dengan page={page + 1}]" if start + limit < len(text) else ""))
    return ReadResult(_clip(text, limit, "Minta page=2 untuk bagian berikutnya."))


def _open_sheet(path: Path):
    from openpyxl import load_workbook

    return load_workbook(path, read_only=True, data_only=True)


def _describe_sheet(path: Path) -> tuple[str, int]:
    wb = _open_sheet(path)
    try:
        parts = [f"{ws.title} ({ws.max_row or 0} baris x {ws.max_column or 0} kolom)" for ws in wb.worksheets]
        return "Excel, sheet: " + "; ".join(parts[:8]), len(wb.worksheets)
    finally:
        wb.close()


def _read_sheet(path: Path, page: int | None, limit: int) -> ReadResult:
    wb = _open_sheet(path)
    try:
        idx = (page or 1) - 1
        if idx < 0 or idx >= len(wb.worksheets):
            return ReadResult(f"Sheet {page} tidak ada. File punya {len(wb.worksheets)} sheet.", is_error=True)
        ws = wb.worksheets[idx]
        rows, size = [], 0
        for n, row in enumerate(ws.iter_rows(values_only=True), start=1):
            line = "\t".join("" if v is None else str(v) for v in row).rstrip()
            rows.append(f"{n}: {line}")
            size += len(line) + 8
            if size > limit:
                rows.append("…[dipotong; sheet lebih panjang]")
                break
        return ReadResult(f"Sheet '{ws.title}' ({idx + 1}/{len(wb.worksheets)}):\n" + "\n".join(rows))
    finally:
        wb.close()


def _pdf(path: Path):
    import pypdfium2 as pdfium

    return pdfium.PdfDocument(str(path))


def _describe_pdf(path: Path) -> tuple[str, int]:
    doc = _pdf(path)
    try:
        n = len(doc)
        sample = ""
        for i in range(min(n, 3)):
            sample += doc[i].get_textpage().get_text_range()
        scanned = len(sample.strip()) < 20
        note = "tampaknya hasil scan, baca sebagai gambar" if scanned else "ada teks"
        return f"PDF {n} halaman, {note}", n
    finally:
        doc.close()


def _read_pdf(path: Path, page: int | None, limit: int, as_image: bool = False) -> ReadResult:
    doc = _pdf(path)
    try:
        n = len(doc)
        p = page or 1
        if p < 1 or p > n:
            return ReadResult(f"Halaman {p} tidak ada. PDF punya {n} halaman.", is_error=True)
        pg = doc[p - 1]
        text = pg.get_textpage().get_text_range().strip()
        if text and not as_image:
            return ReadResult(f"Halaman {p}/{n}:\n" + _clip(text, limit))
        bitmap = pg.render(scale=PDF_RENDER_SCALE)
        b64, mime = _image_to_b64(bitmap.to_pil())
        return ReadResult(f"Halaman {p}/{n} dirender sebagai gambar." + ("" if text or as_image else " (tidak ada teks di halaman ini)"),
                          b64, mime)
    finally:
        doc.close()


def _dxf_doc(path: Path):
    import ezdxf

    return ezdxf.readfile(str(path))


def _describe_dxf(path: Path) -> tuple[str, int]:
    doc = _dxf_doc(path)
    msp = doc.modelspace()
    kinds: dict[str, int] = {}
    for e in msp:
        kinds[e.dxftype()] = kinds.get(e.dxftype(), 0) + 1
    layers = [la.dxf.name for la in doc.layers]
    top = ", ".join(f"{k} {v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])[:6])
    return f"DXF, {sum(kinds.values())} entitas ({top}); layer: {', '.join(layers[:8])}", 0


def _fmt(v) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _read_dxf(path: Path, page: int | None, limit: int) -> ReadResult:
    doc = _dxf_doc(path)
    lines: list[str] = []
    for e in doc.modelspace():
        t, layer = e.dxftype(), e.dxf.layer
        try:
            if t == "LINE":
                s, en = e.dxf.start, e.dxf.end
                d = f"({_fmt(s.x)},{_fmt(s.y)})-({_fmt(en.x)},{_fmt(en.y)})"
            elif t == "CIRCLE":
                c = e.dxf.center
                d = f"pusat ({_fmt(c.x)},{_fmt(c.y)}) r={_fmt(e.dxf.radius)}"
            elif t == "ARC":
                c = e.dxf.center
                d = f"pusat ({_fmt(c.x)},{_fmt(c.y)}) r={_fmt(e.dxf.radius)} {_fmt(e.dxf.start_angle)}..{_fmt(e.dxf.end_angle)} derajat"
            elif t == "LWPOLYLINE":
                pts = " ".join(f"({_fmt(x)},{_fmt(y)})" for x, y, *_ in e.get_points())
                d = ("tertutup " if e.closed else "") + pts
            elif t in ("TEXT", "MTEXT"):
                ins = e.dxf.insert
                d = f"({_fmt(ins.x)},{_fmt(ins.y)}) \"{(e.dxf.text if t == 'TEXT' else e.text)[:80]}\""
            else:
                d = ""
        except Exception:  # noqa: BLE001 - entitas aneh jangan menggagalkan seluruh baca
            d = ""
        lines.append(f"{t} [{layer}] {d}".rstrip())
    start = ((page or 1) - 1) * 300
    chunk = lines[start:start + 300]
    if not chunk:
        return ReadResult("Tidak ada entitas di bagian itu.", is_error=True)
    more = f"\n…[lanjut dengan page={(page or 1) + 1}]" if start + 300 < len(lines) else ""
    return ReadResult(_clip("\n".join(chunk), limit) + more)


_READERS = {
    "image": (_describe_image, _read_image),
    "text": (_describe_text, _read_text),
    "sheet": (_describe_sheet, _read_sheet),
    "pdf": (_describe_pdf, _read_pdf),
    "dxf": (_describe_dxf, _read_dxf),
}


# ---------------------------------------------------------------------------
@dataclass
class AttachmentStore:
    folder: Path
    items: dict[str, Attachment] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.folder = Path(self.folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    # ----- menambah -----
    def add_bytes(self, name: str, data: bytes) -> Attachment:
        name = safe_name(name)
        kind = detect_kind(name)
        if kind is None:
            raise AttachmentError(f"“{name}” tidak didukung. Yang bisa: {SUPPORTED_HELP}. "
                                  "Untuk DWG, simpan dulu sebagai DXF atau PDF di AutoCAD.")
        if len(data) > MAX_BYTES:
            raise AttachmentError(f"“{name}” terlalu besar ({human_size(len(data))}). Batasnya {human_size(MAX_BYTES)}.")
        if not data:
            raise AttachmentError(f"“{name}” kosong.")
        aid = uuid.uuid4().hex[:8]
        path = self.folder / f"{aid}_{name}"
        path.write_bytes(data)
        try:
            summary, pages = _READERS[kind][0](path)
        except Exception as exc:  # noqa: BLE001
            path.unlink(missing_ok=True)
            raise AttachmentError(f"“{name}” tidak bisa dibaca ({type(exc).__name__}). Pastikan file tidak rusak "
                                  "atau diproteksi sandi.") from exc
        att = Attachment(aid, name, kind, path, len(data), summary, pages)
        self.items[aid] = att
        return att

    def add_path(self, src: str | Path) -> Attachment:
        src = Path(src)
        if not src.is_file():
            raise AttachmentError(f"File “{src.name}” tidak ditemukan.")
        if src.stat().st_size > MAX_BYTES:
            raise AttachmentError(f"“{src.name}” terlalu besar ({human_size(src.stat().st_size)}). "
                                  f"Batasnya {human_size(MAX_BYTES)}.")
        return self.add_bytes(src.name, src.read_bytes())

    # ----- memakai -----
    def get(self, key: str) -> Attachment | None:
        if key in self.items:
            return self.items[key]
        key_l = (key or "").strip().lower()
        for att in self.items.values():
            if att.name.lower() == key_l or att.id == key_l:
                return att
        hits = [a for a in self.items.values() if key_l and key_l in a.name.lower()]
        return hits[0] if len(hits) == 1 else None

    def listing(self, ids: list[str]) -> str:
        rows = []
        for i in ids:
            a = self.items.get(i)
            if a:
                rows.append(f"- {a.name} ({a.kind}, {human_size(a.size)}): {a.summary}")
        return "\n".join(rows)

    def all_listing(self) -> str:
        return self.listing(list(self.items))

    def read(self, name: str, page: int | None = None, as_image: bool = False) -> ReadResult:
        att = self.get(name)
        if att is None:
            names = ", ".join(a.name for a in self.items.values()) or "(belum ada)"
            return ReadResult(f"Lampiran “{name}” tidak ditemukan. Lampiran yang ada: {names}", is_error=True)
        try:
            if att.kind == "pdf":
                return _read_pdf(att.path, page, MAX_READ_CHARS, as_image)
            return _READERS[att.kind][1](att.path, page, MAX_READ_CHARS)
        except Exception as exc:  # noqa: BLE001
            return ReadResult(f"Gagal membaca {att.name}: {type(exc).__name__}: {exc}", is_error=True)

    def clear(self) -> None:
        for a in self.items.values():
            a.path.unlink(missing_ok=True)
        self.items.clear()


TOOL_DEFINITION = {
    "name": "baca_lampiran",
    "description": ("Baca isi lampiran file yang diunggah pengguna. Untuk PDF: page = nomor halaman "
                    "(as_image=true bila perlu melihat gambarnya, mis. gambar kerja atau hasil scan). "
                    "Untuk Excel: page = nomor sheet. Untuk DXF atau teks panjang: page = bagian ke-N. "
                    "Untuk gambar: dikembalikan sebagai gambar (hanya terlihat bila model mendukung gambar)."),
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Nama file lampiran persis seperti di daftar"},
            "page": {"type": "integer", "description": "Halaman, sheet, atau bagian (mulai 1)"},
            "as_image": {"type": "boolean", "description": "Render halaman PDF sebagai gambar"},
        },
        "required": ["name"],
    },
}
