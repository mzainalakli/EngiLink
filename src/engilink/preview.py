"""Menggambar ulang isi AutoCAD menjadi PNG agar Claude bisa 'melihat' hasil kerjanya.

Fungsi di sini murni (tanpa COM), jadi bisa dites di mana saja. Entitas berupa dict:
  {"t": "line", "p1": (x, y), "p2": (x, y)}
  {"t": "circle", "c": (x, y), "r": r}
  {"t": "arc", "c": (x, y), "r": r, "a0": rad, "a1": rad}
  {"t": "poly", "pts": [(x, y), ...], "closed": bool}
  {"t": "text", "p": (x, y), "s": "teks", "h": tinggi}
"""
from __future__ import annotations

import io
import math

SIZE = (900, 620)
MARGIN = 48


def _arc_points(c, r, a0, a1, steps=48):
    if a1 < a0:
        a1 += 2 * math.pi
    return [(c[0] + r * math.cos(a0 + (a1 - a0) * i / steps),
             c[1] + r * math.sin(a0 + (a1 - a0) * i / steps)) for i in range(steps + 1)]


def _points_of(e: dict) -> list[tuple[float, float]]:
    t = e["t"]
    if t == "line":
        return [e["p1"], e["p2"]]
    if t == "circle":
        (x, y), r = e["c"], e["r"]
        return [(x - r, y - r), (x + r, y + r)]
    if t == "arc":
        return _arc_points(e["c"], e["r"], e["a0"], e["a1"])
    if t == "poly":
        return list(e["pts"])
    if t == "text":
        return [e["p"]]
    return []


def extents(entities: list[dict]):
    pts = [p for e in entities for p in _points_of(e)]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def describe(entities: list[dict], skipped: int = 0) -> str:
    ext = extents(entities)
    kinds: dict[str, int] = {}
    for e in entities:
        kinds[e["t"]] = kinds.get(e["t"], 0) + 1
    detail = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) or "kosong"
    text = f"{len(entities)} entitas tergambar ({detail})."
    if skipped:
        text += f" {skipped} objek lain (dimensi, blok, dll.) tidak ikut digambar di pratinjau."
    if ext:
        text += (f" Rentang X: {ext[0]:.1f} sampai {ext[2]:.1f}, "
                 f"Y: {ext[1]:.1f} sampai {ext[3]:.1f} (satuan gambar).")
    return text


def render_png(entities: list[dict], size: tuple[int, int] = SIZE) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    w, h = size
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    ext = extents(entities)
    if ext is None:
        draw.text((MARGIN, MARGIN), "Gambar kosong", fill="black", font=ImageFont.load_default(18))
    else:
        x0, y0, x1, y1 = ext
        span_x, span_y = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
        scale = min((w - 2 * MARGIN) / span_x, (h - 2 * MARGIN) / span_y)
        ox = (w - span_x * scale) / 2 - x0 * scale
        oy = (h + span_y * scale) / 2 + y0 * scale

        def px(p):
            return (ox + p[0] * scale, oy - p[1] * scale)

        # sumbu asal (0,0) sebagai acuan
        zx, zy = px((0, 0))
        if 0 <= zx <= w and 0 <= zy <= h:
            draw.line([(zx - 8, zy), (zx + 8, zy)], fill="#d33", width=1)
            draw.line([(zx, zy - 8), (zx, zy + 8)], fill="#d33", width=1)
        for e in entities:
            t = e["t"]
            if t == "line":
                draw.line([px(e["p1"]), px(e["p2"])], fill="black", width=2)
            elif t == "circle":
                cx, cy = px(e["c"])
                r = e["r"] * scale
                draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline="black", width=2)
            elif t == "arc":
                draw.line([px(p) for p in _arc_points(e["c"], e["r"], e["a0"], e["a1"])],
                          fill="black", width=2)
            elif t == "poly":
                pts = [px(p) for p in e["pts"]]
                if e.get("closed") and pts:
                    pts.append(pts[0])
                if len(pts) > 1:
                    draw.line(pts, fill="black", width=2)
            elif t == "text":
                size_px = max(9, min(40, int(e.get("h", 2.5) * scale)))
                draw.text(px(e["p"]), e["s"], fill="#0a4", font=ImageFont.load_default(size_px),
                          anchor="ls")
        draw.rectangle([0, 0, w - 1, h - 1], outline="#bbb")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
