"""Changes that a draft applies on top of the imported project. Pure data, no I/O."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import copy
from typing import Any

from knxplain.i18n import LANGUAGES, catalog, t


@dataclass(frozen=True, slots=True)
class CreateGroupAddress:
    address: str
    name: str
    dpt: dict[str, Any] | None
    reservation_override: str | None = None


@dataclass(frozen=True, slots=True)
class LinkObject:
    object_id: str
    address: str


@dataclass(frozen=True, slots=True)
class AddFunctionUnit:
    function: dict[str, Any]
    area: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class RemoveFunctionUnit:
    function_id: str


@dataclass(frozen=True, slots=True)
class RestoreObjectLinkOrder:
    object_id: str
    preferred: list[str]


Change = CreateGroupAddress | LinkObject | AddFunctionUnit | RemoveFunctionUnit | RestoreObjectLinkOrder
_KINDS: dict[str, type] = {"create_group_address": CreateGroupAddress, "link_object": LinkObject,
                           "add_function_unit": AddFunctionUnit, "remove_function_unit": RemoveFunctionUnit,
                           "restore_object_link_order": RestoreObjectLinkOrder}
_NAMES = {cls: kind for kind, cls in _KINDS.items()}


def change_to_dict(change: Change) -> dict[str, Any]:
    return {"kind": _NAMES[type(change)], **asdict(change)}


def change_from_dict(data: dict[str, Any]) -> Change:
    fields = {key: value for key, value in data.items() if key != "kind"}
    return _KINDS[data["kind"]](**fields)


def apply_change(raw: dict[str, Any], change: Change) -> None:
    """Apply one change to a raw project dict in place. Raises KeyError or ValueError if it does not fit."""
    if isinstance(change, CreateGroupAddress):
        _create_group_address(raw, change)
    elif isinstance(change, AddFunctionUnit):
        _add_function_unit(raw, change)
    elif isinstance(change, RemoveFunctionUnit):
        _remove_function_unit(raw, change)
    elif isinstance(change, RestoreObjectLinkOrder):
        obj = raw["communication_objects"][change.object_id]
        links = obj["group_address_links"]
        obj["group_address_links"] = list(dict.fromkeys([a for a in change.preferred if a in links] + links))
    else:
        _link_object(raw, change)


def _add_function_unit(raw: dict[str, Any], change: AddFunctionUnit) -> None:
    from knxplain.projects.addressing import AddressingConfig
    from knxplain.projects.function_templates import trades
    from knxplain.projects.function_groups import group_catalog

    unit = copy.deepcopy(change.function)
    units = raw.setdefault("function_units", {})
    if unit["id"] in units:
        raise ValueError(t("This function was already created."))
    config = raw.setdefault("addressing", AddressingConfig().model_dump())
    if change.area is not None:
        area = copy.deepcopy(change.area)
        previous = config["areas"].get(area["space_id"])
        if previous is not None and previous != area:
            raise ValueError(t("The assignment of the address area changed in the meantime."))
        if any(a["middle"] == area["middle"] and sid != area["space_id"] for sid, a in config["areas"].items()):
            raise ValueError(t("This area number is taken in the meantime."))
        config["areas"][area["space_id"]] = area
    units[unit["id"]] = unit
    if unit.get("origin") == "adopted":
        return  # its addresses stay where the devices have them, range names included
    # Range names are presentation derived from the function groups (the Gewerke of the project) and the room tree.
    from knxplain.projects.addressing import space_index
    spaces = space_index(raw)
    middle = 7 if unit["scope"] == "central" else config["areas"][unit["area_id"]]["middle"]
    main_key = str(unit["trade"])
    title = next((group["name"] for group in group_catalog(raw) if group["main_group"] == unit["trade"]), trades().get(unit["trade"]) or t("Trade {number}", number=unit['trade']))
    main = raw.setdefault("group_ranges", {}).setdefault(main_key, {"name": title, "group_ranges": {}})
    main["name"] = title
    name = t("Cross-area") if middle == 7 else spaces[unit["area_id"]]["name"]
    main.setdefault("group_ranges", {})[f"{main_key}/{middle}"] = {"name": name, "group_ranges": {}}


def placeholder_group_name(address: str) -> str:
    """The name of a group address that a device reading created before the project knew it (devices/adoption.py)."""
    return t("Unnamed {address}", address=address)


def is_device_placeholder(address: str, entry: dict[str, Any]) -> bool:
    """A group address a device reading created under the placeholder name of `placeholder_group_name`. The name is stored
    in the project, so it is recognized in every language, not only in the current one."""
    source = "Unnamed {address}"
    return entry.get("name") in {catalog(code).get(source, source).format(address=address) for code in LANGUAGES}


def _create_group_address(raw: dict[str, Any], change: CreateGroupAddress) -> None:
    existing = raw["group_addresses"].get(change.address)
    if existing is not None and is_device_placeholder(change.address, existing):
        # The device holds the address already; the user's name and type replace the placeholder (project-only data).
        existing.update(name=change.name, dpt=change.dpt if change.dpt is not None else existing.get("dpt"))
        if change.reservation_override is not None:
            existing["reservation_override"] = change.reservation_override
        return
    if existing is not None:
        raise ValueError(t("Group address {address} already exists.", address=change.address))
    raw["group_addresses"][change.address] = {
        "name": change.name,
        "dpt": change.dpt,
        "communication_object_ids": [],
    }
    if change.reservation_override is not None:
        raw["group_addresses"][change.address]["reservation_override"] = change.reservation_override


def _remove_function_unit(raw: dict[str, Any], change: RemoveFunctionUnit) -> None:
    unit = raw.get("function_units", {}).pop(change.function_id, None)
    if unit is None:
        raise ValueError(t("This function no longer exists."))
    if unit.get("origin") == "adopted":
        return  # only the ownership goes: the addresses and links came from the devices
    addresses = {binding["address"] for binding in unit["roles"].values()}
    for obj in raw["communication_objects"].values():
        obj["group_address_links"] = [a for a in obj["group_address_links"] if a not in addresses]
    for address in addresses:
        raw["group_addresses"].pop(address, None)


def _link_object(raw: dict[str, Any], change: LinkObject) -> None:
    group_address = raw["group_addresses"][change.address]
    obj = raw["communication_objects"][change.object_id]
    if change.address in obj["group_address_links"]:
        raise ValueError(t("{object_id} is already linked to {address}.", object_id=change.object_id, address=change.address))
    obj["group_address_links"].append(change.address)
    group_address["communication_object_ids"].append(change.object_id)
    for unit in raw.get("function_units", {}).values():
        for binding in unit["roles"].values():
            if binding["address"] == change.address and change.object_id not in binding["objects"]:
                binding["objects"].append(change.object_id)
