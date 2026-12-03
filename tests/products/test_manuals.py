"""Technical manuals as PDF: the text per page, the product an order number points to, and the passages about a parameter
(plan Lücken, Task 5a). A full-text index, no parser of chapters or tables: a hit is a text match, never claimed as official help."""
import pytest

from knxplain.products.manuals import ManualError, find_passages, index_manual, suggest_products


def pdf(pages: list[str]) -> bytes:
    """A minimal PDF with one text line per page (Helvetica), enough for a real text extraction."""
    objects, kids = [], []
    font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objects.append(font)  # 1
    for index, text in enumerate(pages):
        lines = " ".join(f"({line}) Tj T*" for line in text.replace("(", "").replace(")", "").split("\n"))
        stream = f"BT /F1 10 Tf 14 TL 40 760 Td {lines} ET".encode("latin-1")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream")
        content = len(objects)
        objects.append(f"<< /Type /Page /Parent PAGES 0 R /MediaBox [0 0 595 842] /Contents {content} 0 R /Resources << /Font << /F1 1 0 R >> >> >>")
        kids.append(len(objects))
    pages_number = len(objects) + 1
    objects.append(f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>")
    objects.append(f"<< /Type /Catalog /Pages {pages_number} 0 R >>")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        data = body if isinstance(body, bytes) else body.replace("PAGES", str(pages_number)).encode("latin-1")
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + data + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root {len(objects)} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


MANUAL = pdf(["Technisches Handbuch\nPraesenzmelder SCN-P360K4.02",
              "4.2 Kanal Licht\nNachlaufzeit Tag\nDie Nachlaufzeit Tag bestimmt, wie lange das Licht nach der letzten Bewegung an bleibt.",
              "4.3 Helligkeit\nKorrektur Luxwert\nMit der Korrektur wird der gemessene Wert an die Raumhelligkeit angepasst."])


def test_the_text_of_every_page_is_read():
    manual = index_manual(MANUAL, "SCN-P360K4.pdf")
    assert manual["name"] == "SCN-P360K4.pdf" and len(manual["pages"]) == 3 and len(manual["sha256"]) == 64
    assert "Nachlaufzeit Tag" in manual["pages"][1]


def test_a_file_that_is_no_pdf_is_refused_with_a_text():
    with pytest.raises(ManualError, match="kein lesbares PDF"):
        index_manual(b"not a pdf", "x.pdf")


def test_the_order_number_in_the_text_suggests_the_product():
    manual = index_manual(MANUAL, "m.pdf")
    products = [{"application_id": "A-1", "label": "Präsenzmelder", "order_number": "SCN-P360K4.02"},
                {"application_id": "A-2", "label": "Schaltaktor", "order_number": "AKS-1210.03"}]
    assert [p["application_id"] for p in suggest_products(manual["pages"], products)] == ["A-1"]
    assert suggest_products(manual["pages"], [{"application_id": "A-3", "label": "x", "order_number": ""}]) == []


def test_without_an_order_number_the_product_name_suggests_the_product():
    # The real Enertex manual names no order number, only "Enertex® KNX PowerSupply 960³" (found 30.11.2026).
    manual = index_manual(pdf(["Enertex KNX PowerSupply 960 Handbuch", "Inbetriebnahme"]), "m.pdf")
    products = [{"application_id": "E", "label": "Enertex KNX PowerSupply 960³", "order_number": "1152-3"},
                {"application_id": "M", "label": "Präsenzmelder", "order_number": "SCN-P360K4.02"}]
    assert [p["application_id"] for p in suggest_products(manual["pages"], products)] == ["E"]


def test_short_words_and_parts_of_words_are_no_passage():
    manual = index_manual(pdf(["The time at noon", "Variante 1: Netzteil 960"]), "m.pdf")
    assert find_passages(manual["pages"], ["at", "The"]) == []  # too short: noise, not help
    assert find_passages(manual["pages"], ["Varian"]) == []  # only whole words
    assert [p["page"] for p in find_passages(manual["pages"], ["Variante"])] == [2]


def test_the_passages_about_a_parameter_name_page_and_text():
    manual = index_manual(MANUAL, "m.pdf")
    passages = find_passages(manual["pages"], ["Nachlaufzeit Tag"])
    assert [p["page"] for p in passages] == [2]
    assert "wie lange das Licht" in passages[0]["text"]
    assert find_passages(manual["pages"], ["korrektur   luxwert"])[0]["page"] == 3  # case and spaces do not matter
    assert find_passages(manual["pages"], ["Gibt es nicht"]) == []
    assert find_passages(manual["pages"], ["", "  "]) == []
