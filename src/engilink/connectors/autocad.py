"""Konektor AutoCAD lewat COM (Windows, AutoCAD penuh; LT tidak didukung)."""
from __future__ import annotations

import math
import os
import re
import threading

# Perintah yang bisa menjalankan program/kode lain. AI tidak boleh memakainya.
BLOCKED_COMMANDS = {
    "SHELL", "STARTAPP", "RUN", "VBARUN", "VBALOAD", "VBAMAN", "NETLOAD",
    "APPLOAD", "ARX", "ARXLOAD", "LISP", "VLISP", "VLIDE", "BROWSER",
    "HYPERLINK", "OPEN", "QUIT", "EXIT", "CLOSE", "CLOSEALL",
}


def check_command(command: str) -> str | None:
    """Kembalikan alasan penolakan, atau None kalau perintah boleh dikirim."""
    if not command or not command.strip():
        return "Perintah kosong."
    if "\n" in command or "\r" in command:
        return "Hanya satu baris perintah per panggilan."
    stripped = command.strip()
    if stripped[0] in "(!":
        return "Ekspresi LISP tidak diizinkan."
    first = re.split(r"\s+", stripped, maxsplit=1)[0]
    name = first.lstrip("_.-'").upper()
    if name in BLOCKED_COMMANDS:
        return f"Perintah {name} diblokir karena bisa menjalankan program lain."
    return None


def check_script_path(path: str) -> str | None:
    if not path.lower().endswith(".scr"):
        return "Hanya file .scr yang boleh dijalankan."
    if not os.path.isfile(path):
        return f"File tidak ditemukan: {path}"
    if '"' in path:
        return "Path tidak boleh mengandung tanda kutip."
    return None


class AutoCADConnector:
    name = "autocad"

    # --- akses COM (import malas agar modul ini bisa dites di non-Windows) ---
    _com = threading.local()

    @classmethod
    def _doc(cls):
        import pythoncom
        import win32com.client

        if not getattr(cls._com, "ready", False):
            pythoncom.CoInitialize()
            cls._com.ready = True
        try:
            # Hanya menyambung ke AutoCAD yang sudah berjalan (tidak menjalankannya sendiri).
            app = win32com.client.GetActiveObject("AutoCAD.Application")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "AutoCAD belum berjalan. Buka AutoCAD (bukan LT) dengan satu gambar aktif."
            ) from exc
        return app.ActiveDocument

    @staticmethod
    def _pt(x: float, y: float, z: float = 0.0):
        import pythoncom
        import win32com.client

        return win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, (x, y, z))

    @staticmethod
    def _flat(values):
        import pythoncom
        import win32com.client

        return win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, values)

    def status(self) -> tuple[bool, str]:
        try:
            doc = self._doc()
            return True, f"Tersambung ke AutoCAD (gambar: {doc.Name})"
        except ImportError:
            return False, "Komponen COM Windows tidak tersedia."
        except Exception as exc:  # noqa: BLE001 - tampilkan apa adanya ke pengguna
            return False, str(exc) or "AutoCAD tidak terdeteksi."

    # --- satu Urungkan membatalkan seluruh giliran AI ---
    def begin_group(self) -> None:
        try:
            self._doc().StartUndoMark()
        except Exception:  # noqa: BLE001 - tidak semua versi mendukung
            pass

    def end_group(self) -> None:
        try:
            self._doc().EndUndoMark()
        except Exception:  # noqa: BLE001
            pass

    def collect_entities(self, limit: int = 3000) -> tuple[list[dict], int]:
        """Baca geometri model space menjadi dict sederhana (lihat preview.py)."""
        ms = self._doc().ModelSpace
        out: list[dict] = []
        skipped = 0
        for i in range(min(ms.Count, limit)):
            e = ms.Item(i)
            kind = e.ObjectName
            try:
                if kind == "AcDbLine":
                    out.append({"t": "line", "p1": tuple(e.StartPoint)[:2], "p2": tuple(e.EndPoint)[:2]})
                elif kind == "AcDbCircle":
                    out.append({"t": "circle", "c": tuple(e.Center)[:2], "r": e.Radius})
                elif kind == "AcDbArc":
                    out.append({"t": "arc", "c": tuple(e.Center)[:2], "r": e.Radius,
                                "a0": e.StartAngle, "a1": e.EndAngle})
                elif kind in ("AcDbPolyline", "AcDb2dPolyline"):
                    c = list(e.Coordinates)
                    out.append({"t": "poly", "pts": list(zip(c[0::2], c[1::2])),
                                "closed": bool(e.Closed)})
                elif kind in ("AcDbText", "AcDbMText"):
                    out.append({"t": "text", "p": tuple(e.InsertionPoint)[:2],
                                "s": e.TextString, "h": getattr(e, "Height", 2.5)})
                else:
                    skipped += 1
            except Exception:  # noqa: BLE001 - satu objek aneh tidak boleh menggagalkan semuanya
                skipped += 1
        skipped += max(ms.Count - limit, 0)
        return out, skipped

    def register(self, mcp) -> None:
        doc = self._doc
        pt = self._pt

        @mcp.tool()
        def autocad_status() -> str:
            """Cek apakah AutoCAD tersambung dan nama gambar aktif."""
            return self.status()[1]

        @mcp.tool()
        def draw_line(x1: float, y1: float, x2: float, y2: float) -> str:
            """Gambar garis di model space."""
            doc().ModelSpace.AddLine(pt(x1, y1), pt(x2, y2))
            return "Garis dibuat"

        @mcp.tool()
        def draw_circle(cx: float, cy: float, radius: float) -> str:
            """Gambar lingkaran dengan pusat (cx, cy) dan jari-jari radius."""
            doc().ModelSpace.AddCircle(pt(cx, cy), radius)
            return "Lingkaran dibuat"

        @mcp.tool()
        def draw_rectangle(x: float, y: float, width: float, height: float) -> str:
            """Gambar persegi panjang tertutup dengan sudut kiri bawah (x, y)."""
            coords = [x, y, x + width, y, x + width, y + height, x, y + height]
            poly = doc().ModelSpace.AddLightWeightPolyline(self._flat(coords))
            poly.Closed = True
            return "Persegi panjang dibuat"

        @mcp.tool()
        def draw_polyline(points: list[list[float]], closed: bool = False) -> str:
            """Gambar polyline dari daftar titik [[x, y], [x, y], ...]. closed=true untuk bentuk tertutup.

            Cara terbaik menggambar badan, profil, atau denah dengan banyak sisi dalam satu langkah."""
            if len(points) < 2 or any(len(p) != 2 for p in points):
                raise ValueError("Butuh minimal 2 titik, masing-masing berisi [x, y].")
            coords = [float(c) for p in points for c in p]
            poly = doc().ModelSpace.AddLightWeightPolyline(self._flat(coords))
            poly.Closed = bool(closed)
            return f"Polyline dibuat ({len(points)} titik{', tertutup' if closed else ''})"

        @mcp.tool()
        def draw_arc(cx: float, cy: float, radius: float,
                     start_angle_deg: float, end_angle_deg: float) -> str:
            """Gambar busur berlawanan arah jarum jam dari sudut awal ke sudut akhir (derajat, 0 = kanan)."""
            doc().ModelSpace.AddArc(pt(cx, cy), radius,
                                    math.radians(start_angle_deg), math.radians(end_angle_deg))
            return "Busur dibuat"

        @mcp.tool()
        def add_dimension(x1: float, y1: float, x2: float, y2: float, offset: float = 10.0) -> str:
            """Tambahkan dimensi (ukuran) antara dua titik; offset = jarak garis dimensi dari objek."""
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / length, dx / length
            text = pt((x1 + x2) / 2 + nx * offset, (y1 + y2) / 2 + ny * offset)
            doc().ModelSpace.AddDimAligned(pt(x1, y1), pt(x2, y2), text)
            return f"Dimensi dibuat (panjang {length:.1f})"

        @mcp.tool()
        def add_text(x: float, y: float, text: str, height: float = 2.5) -> str:
            """Tambahkan teks satu baris."""
            doc().ModelSpace.AddText(text, pt(x, y), height)
            return "Teks ditambahkan"

        @mcp.tool()
        def list_layers() -> list[str]:
            """Daftar nama layer pada gambar aktif."""
            layers = doc().Layers
            return [layers.Item(i).Name for i in range(layers.Count)]

        @mcp.tool()
        def create_layer(name: str, color_index: int = 7) -> str:
            """Buat layer baru dengan warna ACI (1-255)."""
            layer = doc().Layers.Add(name)
            layer.Color = color_index
            return f"Layer '{name}' dibuat"

        @mcp.tool()
        def get_entities(limit: int = 50) -> list[dict]:
            """Ringkasan entitas di model space (jenis dan layer)."""
            ms = doc().ModelSpace
            return [
                {"type": ms.Item(i).ObjectName, "layer": ms.Item(i).Layer}
                for i in range(min(ms.Count, limit))
            ]

        @mcp.tool()
        def get_drawing_preview() -> list:
            """Gambar ulang isi model space menjadi gambar PNG untuk diperiksa secara visual."""
            from mcp.server.fastmcp import Image

            from .. import preview

            entities, skipped = self.collect_entities()
            return [Image(data=preview.render_png(entities), format="png"),
                    preview.describe(entities, skipped)]

        @mcp.tool()
        def save_document() -> str:
            """Simpan gambar aktif."""
            doc().Save()
            return "Gambar disimpan"

        @mcp.tool()
        def run_command(command: str) -> str:
            """Kirim satu perintah AutoCAD, misalnya "_.CIRCLE 0,0 50".

            Pakai awalan "_." agar tidak tergantung bahasa AutoCAD. LISP, SHELL,
            dan perintah pemuat program diblokir.
            """
            reason = check_command(command)
            if reason:
                return f"Ditolak: {reason}"
            doc().SendCommand(command.strip() + "\n")
            return f"Perintah dikirim: {command.strip()}"

        @mcp.tool()
        def run_script(path: str) -> str:
            """Jalankan file .scr (path lengkap Windows) di gambar aktif."""
            reason = check_script_path(path)
            if reason:
                return f"Ditolak: {reason}"
            document = doc()
            # Dengan FILEDIA=1, SCRIPT membuka dialog dan mengabaikan path yang diketik.
            # Matikan sementara, jalankan, lalu kembalikan nilai semula setelah script selesai.
            try:
                previous = int(document.GetVariable("FILEDIA"))
            except Exception:  # noqa: BLE001
                previous = 1
            document.SendCommand(
                f'FILEDIA 0\n_.SCRIPT "{path}"\nFILEDIA {previous}\n')
            return f"Script dijalankan: {path}"
