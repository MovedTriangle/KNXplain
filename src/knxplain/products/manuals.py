"""Technical manuals of the manufacturers as PDF: a full-text index, no parser of chapters or tables (spec Stufe 4, help
texts).

A manual is read once when it is added: the text of every page. The parameter view then shows the passages where the
text of a
parameter occurs, with the page. A passage is a text match, never claimed as the official help of the parameter. The
product of a
manual is suggested by the order numbers found in its text; the user confirms it. No I/O here except reading the given
bytes."""

from __future__ import annotations

import hashlib
import io
import re
from typing import Any

from knxplain.i18n import t

Raw = dict[str, Any]
MAX_BYTES = 50 * 1024 * 1024  # a manual is a few MB; more is refused
PASSAGE_CHARS = 420  # the text shown around a hit
MAX_PASSAGES = 3


class ManualError(ValueError):
    """A manual that cannot be read, with a text for the user."""


MIN_TERM = 4  # shorter terms ("at", "The") are noise, not help
SYMBOLS = re.compile(
    r"[®™©³²¹]"
)  # "Enertex® KNX PowerSupply 960³" and "Enertex KNX PowerSupply 960" are the same product


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", SYMBOLS.sub("", text)).strip().casefold()


def index_manual(data: bytes, filename: str) -> Raw:
    """{name, sha256, pages: [text per page]} of a PDF. Raises ManualError when the file is no readable PDF or has no
    text."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not data or len(data) > MAX_BYTES:
        raise ManualError(t("The manual is empty or larger than 50 MB."))
    try:
        pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as error:
        raise ManualError(t("The file is not a readable PDF.")) from error
    if not any(text.strip() for text in pages):
        raise ManualError(t("The PDF holds no readable text (maybe only scanned images)."))
    return {"name": filename, "sha256": hashlib.sha256(data).hexdigest(), "pages": pages}


def suggest_products(pages: list[str], products: list[Raw]) -> list[Raw]:
    """The products whose order number or name occurs in the manual, most hits first (an order number counts more than a
    name; a
    manual may name no order number at all). products: [{application_id, label, order_number}]."""
    text = _fold(" ".join(pages))
    scored = []
    for product in products:
        number, name = _fold(product.get("order_number") or ""), _fold(product.get("label") or "")
        hits = (10 * text.count(number) if len(number) >= MIN_TERM else 0) + (
            text.count(name) if len(name) >= 2 * MIN_TERM else 0
        )
        if hits:
            scored.append((hits, product))
    return [product for _, product in sorted(scored, key=lambda item: -item[0])]


def _passage(text: str, start: int, length: int) -> str:
    left = max(0, start - PASSAGE_CHARS // 3)
    snippet = text[left:start + length + PASSAGE_CHARS * 2 // 3]
    return (
        ("… " if left else "") + snippet.strip() + (" …" if start + length + PASSAGE_CHARS * 2 // 3 < len(text) else "")
    )


def find_passages(pages: list[str], terms: list[str], limit: int = MAX_PASSAGES) -> list[Raw]:
    """Passages that contain one of the terms (case and spaces do not matter): [{page (1-based), text}], first pages
    first."""
    wanted = [
        re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)")
        for term in dict.fromkeys(_fold(raw) for raw in terms if isinstance(raw, str))
        if len(term) >= MIN_TERM
    ]  # whole words only: "Varian" is no hit in "Variante"
    found = []
    for number, page in enumerate(pages, start=1):
        flat = re.sub(r"\s+", " ", SYMBOLS.sub("", page))
        folded = flat.casefold()
        for term in wanted:
            match = term.search(folded)
            if match:
                found.append({"page": number, "text": _passage(flat, match.start(), match.end() - match.start())})
                break
        if len(found) >= limit:
            break
    return found
