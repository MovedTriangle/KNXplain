"""The products a factory-new device can get. Without a loaded application the device reports only its mask, its serial
number (the first four hex characters are the manufacturer id) and maybe an order info. Pure apart from reading the
product databases; the user confirms the choice."""

from __future__ import annotations

import logging
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from knxplain.products.application import ProductInfo, list_applications, pick_product, read_products
from knxplain.products.database import ProductDatabaseError

log = logging.getLogger("knxplain")
SERIAL_MANUFACTURER_DIGITS = 4


@dataclass(frozen=True, slots=True)
class Candidate:
    file: str
    application_id: str
    application_name: str
    product_text: str
    hardware_name: str
    order_number: str


def _mask(value: str | None) -> int | None:
    try:
        return int((value or "").removeprefix("MV-"), 16)
    except ValueError:
        return None


def _applications(path: Path, prefix: str, mask: int) -> list[dict]:
    try:
        headers = list_applications(path)
    except (zipfile.BadZipFile, ElementTree.ParseError, OSError, ProductDatabaseError) as error:
        log.warning("Product file %s: %s", path.name, error)
        return []
    return [h for h in headers if (h["Id"] or "").startswith(prefix) and _mask(h["MaskVersion"]) == mask]


def factory_candidates(files: list[Path], serial_number: str | None, mask: int | None) -> list[Candidate]:
    """One candidate per product of every application with the manufacturer of the serial number and the mask."""
    if not serial_number or len(serial_number) < SERIAL_MANUFACTURER_DIGITS or mask is None:
        return []
    prefix = f"M-{serial_number[:SERIAL_MANUFACTURER_DIGITS].upper()}_"
    found = []
    for path in files:
        for header in _applications(path, prefix, mask):
            found.extend(
                Candidate(path.name, header["Id"], header["Name"] or "", p.product_text, p.hardware_name,
                          p.order_number)
                for p in read_products(path, header["Id"])
            )
    return sorted(found, key=lambda c: (c.product_text.casefold(), c.order_number, c.application_id))


def preselected(candidates: list[Candidate], order_info: str) -> Candidate | None:
    """The candidate whose order number the order info names clearly (pick_product), or the only one."""
    infos = [ProductInfo(c.hardware_name, c.product_text, c.order_number) for c in candidates]
    chosen = pick_product(infos, order_info)
    return None if chosen is None else candidates[infos.index(chosen)]
