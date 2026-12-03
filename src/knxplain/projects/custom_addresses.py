"""Explicit local address choices and reviewable reservation exceptions."""
from __future__ import annotations

import hashlib
import json
import re

from knxplain.devices.datapoint_catalog import canonical_dpt, describe_datapoint
from knxplain.i18n import t


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def checked_address(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9]\d*)/(?:0|[1-9]\d*)/(?:0|[1-9]\d*)", value):
        raise ValueError(t("Please enter a three-level group address such as 1/0/20."))
    main, middle, sub = map(int, value.split("/"))
    if main > 31 or middle > 7 or sub > 255 or (main, middle, sub) == (0, 0, 0):
        raise ValueError(t("Group addresses must lie within 0–31/0–7/0–255; 0/0/0 is not allowed."))
    return value


def checked_dpt(value: str) -> str:
    normalized = canonical_dpt(value) if isinstance(value, str) else None
    if normalized is None or describe_datapoint(normalized) is None:
        raise ValueError(t("Please choose a known datapoint type with main and sub type."))
    return normalized


def reservation_warning(raw: dict, address: str) -> dict | None:
    main, middle, sub = map(int, checked_address(address).split("/"))
    for unit in raw.get("function_units", {}).values():
        if unit.get("origin") == "adopted":
            continue  # no block: an adopted function reserves nothing
        area = raw.get("addressing", {}).get("areas", {}).get(unit["area_id"])
        slot = 7 if unit["scope"] == "central" else area["middle"]
        if unit["trade"] == main and slot == middle and unit["base"] <= sub < unit["base"] + unit["size"]:
            owner_id, name = unit["id"], unit["name"]
            start, end = unit["base"], unit["base"] + unit["size"] - 1
            break
    else:
        if sub > 9:
            return None
        owner_id, name, start, end = f"central:{main}/{middle}", t("Central functions"), 0, 9
    record = {"address": address, "owner_id": owner_id, "owner_name": name,
              "start": f"{main}/{middle}/{start}", "end": f"{main}/{middle}/{end}"}
    return {**record, "id": digest(record),
            "message": t("{address} lies in the reserved block {start} to {end} for “{name}”. This exception must be confirmed before saving.",
                         address=address, start=record['start'], end=record['end'], name=name)}


def confirmations_complete(warnings, confirmed: list[str]) -> bool:
    return {warning["id"] for warning in warnings}.issubset(confirmed)
