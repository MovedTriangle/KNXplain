"""The product files of a project per device type: one block per application with its product database and its manuals.

Pure: the web route collects the devices, the files and the manuals. Twelve devices of one product are one block. A
product
database no device uses and a manual for no product of the project are listed apart, so nothing uploaded is ever
invisible."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

Raw = dict[str, Any]


@dataclass(frozen=True)
class DeviceProduct:
    """One device of the project. Without product data: application_id "" and product_file None."""

    name: str
    application_id: str
    product_file: str | None
    label: str
    manufacturer: str
    order_number: str


def _knxprod(name: str, used_by: int) -> Raw:
    return {"kind": "knxprod", "name": name, "href": f"/api/project/product-data/{quote(name)}/file",
            "deletable": used_by == 0 and name.lower().endswith(".knxprod"), "used_by": used_by}


def _pdf(manual: Raw) -> Raw:
    return {
        "kind": "pdf",
        "id": manual["sha256"],
        "name": manual["name"],
        "href": f"/api/project/manuals/{manual['sha256']}/file",
        "pages": len(manual["pages"]),
    }


def _block(group: list[DeviceProduct], used: Counter, manuals: list[Raw]) -> Raw:
    first = group[0]
    block = {
        "application_id": first.application_id,
        "label": first.label or first.name,
        "manufacturer": first.manufacturer,
        "order_number": first.order_number,
        "devices": len(group),
    }
    if not first.application_id:
        return {**block, "files": [], "missing": True}
    files = [_knxprod(first.product_file, used[first.product_file])] if first.product_file else []
    pdfs = sorted(
        (m for m in manuals if first.application_id in m["application_ids"]), key=lambda m: m["name"].casefold()
    )
    return {**block, "files": files + [_pdf(m) for m in pdfs]}


def _groups(devices: list[DeviceProduct]) -> list[list[DeviceProduct]]:
    groups: dict[tuple[str, str], list[DeviceProduct]] = {}
    for device in devices:
        groups.setdefault((device.application_id, "" if device.application_id else device.name), []).append(device)
    return list(groups.values())


def _order(block: Raw) -> tuple:
    return block.get("missing", False), block["manufacturer"].casefold(), block["label"].casefold()


def overview(devices: list[DeviceProduct], product_files: list[str], manuals: list[Raw]) -> Raw:
    used = Counter(d.product_file for d in devices if d.product_file)
    blocks = sorted((_block(group, used, manuals) for group in _groups(devices)), key=_order)
    known = {d.application_id for d in devices if d.application_id}
    loose_files = [_knxprod(name, 0) for name in sorted(product_files, key=str.casefold) if not used[name]]
    loose_manuals = sorted(
        (m for m in manuals if not known.intersection(m["application_ids"])), key=lambda m: m["name"].casefold()
    )
    return {"products": blocks, "unassigned": {"files": loose_files + [_pdf(m) for m in loose_manuals]}}
