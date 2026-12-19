import base64
import io

import pytest
from PIL import Image

from engilink import attachments as att
from engilink.attachments import AttachmentError, AttachmentStore


def minimal_pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 50 100 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return out


def png_bytes(w=3000, h=1000, fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(buf, fmt)
    return buf.getvalue()


@pytest.fixture
def store(tmp_path):
    return AttachmentStore(tmp_path / "att")


def test_image_is_downscaled_and_described(store):
    a = store.add_bytes("sketsa.png", png_bytes())
    assert a.kind == "image" and "3000x1000" in a.summary
    r = store.read("sketsa.png")
    assert not r.is_error and r.image_b64
    img = Image.open(io.BytesIO(base64.b64decode(r.image_b64)))
    assert max(img.size) <= att.IMAGE_MAX_SIDE


def test_text_csv_and_paging(store):
    a = store.add_bytes("data.csv", ("a,b\n" + "1,2\n" * 8000).encode())
    assert a.kind == "text" and "baris" in a.summary
    first = store.read("data.csv")
    assert "dipotong" in first.text
    assert not store.read("data.csv", page=2).is_error
    assert store.read("data.csv", page=99).is_error


def test_cp1252_text_decodes(store):
    store.add_bytes("catatan.txt", "Tinggi 5 m — beton".encode("cp1252"))
    assert "beton" in store.read("catatan.txt").text


def test_excel_sheets(store):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.title = "Kolom"
    wb.active.append(["id", "tinggi"])
    wb.active.append(["K1", 400])
    wb.create_sheet("Balok").append(["B1", 250])
    buf = io.BytesIO()
    wb.save(buf)
    a = store.add_bytes("rencana.xlsx", buf.getvalue())
    assert a.kind == "sheet" and a.pages == 2 and "Kolom" in a.summary and "Balok" in a.summary
    assert "K1\t400" in store.read("rencana.xlsx").text
    assert "B1" in store.read("rencana.xlsx", page=2).text
    assert store.read("rencana.xlsx", page=5).is_error


def test_pdf_text_and_image_modes(store):
    a = store.add_bytes("spek.pdf", minimal_pdf("Tinggi lantai 3200 mm"))
    assert a.kind == "pdf" and a.pages == 1 and "ada teks" in a.summary
    assert "3200" in store.read("spek.pdf").text
    r = store.read("spek.pdf", page=1, as_image=True)
    assert r.image_b64 and not r.is_error
    assert store.read("spek.pdf", page=3).is_error


def test_scanned_pdf_falls_back_to_image(store):
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), (255, 255, 255)).save(buf, "PDF")
    a = store.add_bytes("scan.pdf", buf.getvalue())
    assert "scan" in a.summary
    r = store.read("scan.pdf")
    assert r.image_b64 and "gambar" in r.text


def test_dxf_summary_and_listing(store, tmp_path):
    import ezdxf

    doc = ezdxf.new()
    doc.layers.add("DINDING")
    msp = doc.modelspace()
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "DINDING"})
    msp.add_circle((50, 50), 10)
    msp.add_lwpolyline([(0, 0), (10, 0), (10, 10)], close=True)
    msp.add_text("Ruang A", dxfattribs={"insert": (5, 5)})
    p = tmp_path / "denah.dxf"
    doc.saveas(p)
    a = store.add_path(p)
    assert a.kind == "dxf" and "4 entitas" in a.summary and "DINDING" in a.summary
    text = store.read("denah.dxf").text
    assert "LINE [DINDING] (0,0)-(100,0)" in text and "r=10" in text and "Ruang A" in text


@pytest.mark.parametrize("name,data,msg", [
    ("model.dwg", b"AC1027xxxx", "DXF atau PDF"),
    ("virus.exe", b"MZ", "tidak didukung"),
    ("kosong.txt", b"", "kosong"),
    ("rusak.pdf", b"bukan pdf", "tidak bisa dibaca"),
])
def test_rejects_bad_files(store, name, data, msg):
    with pytest.raises(AttachmentError, match=msg):
        store.add_bytes(name, data)
    assert not store.items and not list(store.folder.iterdir())


def test_size_limit_and_safe_name(store, monkeypatch):
    monkeypatch.setattr(att, "MAX_BYTES", 100)
    with pytest.raises(AttachmentError, match="terlalu besar"):
        store.add_bytes("besar.txt", b"x" * 500)
    monkeypatch.setattr(att, "MAX_BYTES", 10_000)
    a = store.add_bytes("../../etc/pass wd?.txt", b"halo")
    assert a.path.parent == store.folder and "/" not in a.name and "?" not in a.name


def test_lookup_by_partial_name_and_missing(store):
    store.add_bytes("denah_lantai_1.txt", b"a")
    assert store.read("lantai_1").text == "a"
    r = store.read("tidak-ada")
    assert r.is_error and "denah_lantai_1.txt" in r.text


def test_clear_removes_files(store):
    a = store.add_bytes("a.txt", b"x")
    store.clear()
    assert not a.path.exists() and not store.items
