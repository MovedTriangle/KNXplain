"""Dry run: compute the tables a device would hold after the planned links. Reads devices, never writes."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from xknx.management import Management
from xknx.telegram import IndividualAddress

from knxplain.devices.table_data import RawTables
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.i18n import t
from knxplain.devices.reader import read_device_mask, read_raw_tables
from knxplain.devices.tables import DeviceTables, compare_tables
from knxplain.projects.model import ProjectModel
from knxplain.devices.scan import failure_reason, failure_text
from knxplain.devices.table_image import TableError, TableImage, add_links, format_group_address, parse_group_address, serialize

Row = dict[str, Any]


def planned_links(model: ProjectModel, plans: list[Row]) -> dict[str, list[tuple[int, str]]]:
    """Group the links of all plans by device: device -> [(object number, group address)]."""
    grouped: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for plan in plans:
        for change in plan["changes"]:
            if change["kind"] == "link_object":
                obj = model.objects[change["object_id"]]
                grouped[obj.device].append((obj.number, change["address"]))
    return {device: list(dict.fromkeys(links)) for device, links in grouped.items()}


def _hex(data: bytes) -> str:
    return data.hex(" ")


def _decoded(image: TableImage) -> Row:
    return {
        "addresses": [format_group_address(a) for a in image.addresses],
        "links": sorted([asap, format_group_address(address)] for asap, address in image.links()),
    }


def _capacity_problems(image: TableImage, capacity: Row | None) -> tuple[list[str], list[str]]:
    """Return (reasons to refuse, warnings) for the table sizes."""
    if not capacity or capacity.get("address_max") is None or capacity.get("association_max") is None:
        return [], [t("The table capacity of the device is unknown and was not checked.")]
    entries = len(image.addresses) + (1 if image.layout == "memory" else 0)
    problems = []
    if entries > capacity["address_max"]:
        problems.append(t("The address table would need {needed} entries, the device holds {maximum}.",
                          needed=entries, maximum=capacity['address_max']))
    if len(image.associations) > capacity["association_max"]:
        problems.append(t("The association table would need {needed} entries, the device holds {maximum}.",
                          needed=len(image.associations), maximum=capacity['association_max']))
    return problems, []


def _table_report(old: bytes, new: bytes, location: int | None) -> Row:
    return {
        "old_size": len(old),
        "new_size": len(new),
        "old_hex": _hex(old),
        "new_hex": _hex(new),
        "memory_address": None if location is None else f"{location:#06x}",
        "changed": old != new,
    }


def compute_device_dry_run(
    address: str, name: str, mask: int, raw: RawTables, additions: list[tuple[int, str]],
    capacity: Row | None = None, expected: DeviceTables | None = None,
) -> Row:
    """Pure part of the dry run: from the stored bytes and the planned links to the new bytes.

    The dry run knows only mask and table bytes, not the application. It therefore cannot warn about KNX Data
    Secure or KNX RF Multi devices; their table rebuild is refused later by
    configuration.tables.refuse_unsupported_communication when the offline image is built.
    """
    result: Row = {"device": address, "name": name, "mask": f"{mask:#06x}", "layout": raw.layout, "reasons": [], "warnings": []}
    if not MaskCatalog().resolve(mask).supports('offline_download'):
        return {**result, 'status': 'refused', 'reasons': [
            t("No table change with a download image is proven for this mask.")]}
    if raw.layout == "property_compact":
        reason = t("This device can only be read so far. How it keeps the length of its tables is not clear.")
        return {**result, "status": "refused", "reasons": [reason]}
    try:
        image = raw.image()
        planned = [(number, parse_group_address(group)) for number, group in additions]
        present = image.links()
        result["additions"] = [
            {"object_number": number, "address": group, "already_in_device": (number, parse_group_address(group)) in present}
            for number, group in additions
        ]
        new_image = add_links(image, planned)
        new_address, new_association = serialize(new_image)
    except (TableError, ValueError, IndexError) as err:
        return {**result, "status": "refused", "reasons": [t("The tables could not be calculated: {error}", error=err)]}
    problems, warnings = _capacity_problems(new_image, capacity)
    result["warnings"] = warnings
    if expected is not None and not compare_tables(raw.decode(), expected).matches:
        result["warnings"].append(t("The device already differs from the project. The calculation builds on the device state, not on the project."))
    result.update(
        before=_decoded(image),
        after=_decoded(new_image),
        address_table=_table_report(raw.address, new_address, raw.address_location),
        association_table=_table_report(raw.association, new_association, raw.association_location),
    )
    if problems:
        return {**result, "status": "refused", "reasons": problems}
    changed = result["address_table"]["changed"] or result["association_table"]["changed"]
    return {**result, "status": "ok" if changed else "unchanged"}


async def dry_run(management: Management, base: ProjectModel, effective: ProjectModel, plans: list[Row]) -> list[Row]:
    """Read every affected device and compute its new tables. Only reads. A dummy device is never read."""
    results = []
    for device, additions in planned_links(effective, plans).items():
        if base.is_dummy(device):
            continue
        name = base.device_name(device)
        try:
            async with management.connection(IndividualAddress(base.individual_address(device))) as conn:
                mask = await read_device_mask(conn)
                raw = await read_raw_tables(conn, mask)
        except Exception as err:  # one unreadable device must not hide the others
            reason = failure_reason(err)
            results.append({"device": device, "name": name, "status": "refused", "reasons": [failure_text(reason)], "technical": f"{type(err).__name__}: {err}", "warnings": []})
            continue
        results.append(compute_device_dry_run(device, name, mask, raw, additions, base.table_capacity(device), base.expected_tables(device)))
    return results
