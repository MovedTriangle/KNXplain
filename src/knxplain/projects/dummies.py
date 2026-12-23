"""Dummy devices made in knxplain: a stand-in for an outside system, for example Home Assistant.

A dummy device is an ordinary device with the placeholder hardware "Dummy", in the schema of an imported ETS dummy. It
has objects and group links like any device, so every link view, matrix and function treats it the same way. What makes it
different is the hardware: knxplain never reads, programs, addresses or answers for it (ProjectModel.is_dummy).

Pure functions on project data, like editing.py: each returns a changed copy and messages, and raises EditError or
NotFound. Nothing here touches a file or the bus.
"""
from __future__ import annotations

import copy
import re
import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from knxplain.devices.keys import profile_name
from knxplain.i18n import t
from knxplain.products.collection import PLACEHOLDER_HARDWARE
from knxplain.projects.editing import EditError, NotFound, _clean_name, move_device, remove_device

Raw = dict[str, Any]
MAX_NAME_LENGTH = 40
DEFAULT_LINE = "0.0"
LAST_DEVICE_NUMBER = 255
MANUFACTURER = "KNXplain"
HARDWARE = "Dummy"
# value type -> (main, sub) of the datapoint type. The one table of the server; the frontend shows labels for the keys.
VALUE_TYPES = {"switch": (1, 1), "percent": (5, 1), "temperature": (9, 1), "number": (14, 56), "time": (10, 1),
               "scene": (17, 1)}
# direction -> flag. An object that "receives" is written to, one that "answers" is read, one that "sends" transmits.
DIRECTIONS = {"receives": "write", "answers": "read", "sends": "transmit"}
_LINE = re.compile(r"\d{1,2}\.\d{1,2}")


class _Keep:
    """Marks a room that an update leaves as it is: None already means "no room"."""

    def __repr__(self) -> str:
        return "KEEP_SPACE"


KEEP_SPACE = _Keep()


def _require_dummy(raw: Raw, device_id: str) -> Raw:
    device = raw["devices"].get(device_id)
    if device is None:
        raise NotFound(t("The device {address} does not exist in the project.", address=device_id))
    if device.get("hardware_name") not in PLACEHOLDER_HARDWARE:
        raise EditError(t("This is not a dummy device. Only a dummy device can be changed here."))
    return device


def _name(name: str, taken: Iterable[str]) -> str:
    cleaned = _clean_name(name)
    if len(cleaned) > MAX_NAME_LENGTH:
        raise EditError(t("The name may be at most {count} characters long.", count=MAX_NAME_LENGTH))
    if cleaned.casefold() in {other.casefold() for other in taken}:
        raise EditError(t("There already is an entry “{name}” here.", name=cleaned))
    return cleaned


def next_dummy_address(raw: Raw, line: str = DEFAULT_LINE) -> str:
    """The lowest free individual address of the line (0.0.1 to 0.0.255). The address only fills the schema."""
    if not _LINE.fullmatch(line):
        raise EditError(t("The line {line} is not valid.", line=line))
    used = {device.get("individual_address") for device in raw["devices"].values()}
    for number in range(1, LAST_DEVICE_NUMBER + 1):
        if f"{line}.{number}" not in used:
            return f"{line}.{number}"
    raise EditError(t("The line {line} has no free address left.", line=line))


def add_dummy(raw: Raw, name: str, space_id: str | None) -> tuple[Raw, list[str], str]:
    """Add a dummy device, in a room or (space_id None) unassigned. Returns the project, messages and the device id."""
    new = copy.deepcopy(raw)
    cleaned = _name(name, (device["name"] for device in new["devices"].values()))
    device_id = uuid.uuid4().hex
    device = {"device_id": device_id, "individual_address": next_dummy_address(new), "name": cleaned,
              "manufacturer_name": MANUFACTURER, "hardware_name": HARDWARE, "order_number": HARDWARE,
              "communication_object_ids": []}
    device["profile_name"] = profile_name(device, device_id)
    new["devices"][device_id] = device
    messages = [t("Dummy device “{name}” created", name=cleaned)]
    if space_id is not None:
        new, moved = move_device(new, device_id, space_id)
        messages += moved
    return new, messages, device_id


def _space_of(spaces: Raw, device_id: str) -> str | None:
    """The identifier of the space that holds the device, None while it is unassigned."""
    for space in spaces.values():
        if device_id in space["devices"]:
            return space.get("identifier")
        found = _space_of(space["spaces"], device_id)
        if found is not None:
            return found
    return None


def _nothing_to_change() -> EditError:
    return EditError(t("There is nothing to change."))


def update_dummy(raw: Raw, device_id: str, name: str | None = None,
                 space_id: str | None | _Keep = KEEP_SPACE) -> tuple[Raw, list[str]]:
    """Rename a dummy device (name None keeps it) and/or move it (space_id None: no room, KEEP_SPACE: unchanged).

    An update that leaves name and room as they are raises EditError: web.edit would else save a backup and a log entry."""
    new = copy.deepcopy(raw)
    device = _require_dummy(new, device_id)
    messages: list[str] = []
    if name is not None:
        others = (other["name"] for key, other in new["devices"].items() if key != device_id)
        cleaned = _name(name, others)
        if cleaned != device["name"]:
            messages.append(t("Dummy device “{old}” renamed to “{new}”", old=device["name"], new=cleaned))
            device["name"] = cleaned
    if not isinstance(space_id, _Keep) and space_id != _space_of(new["locations"], device_id):
        new, moved = move_device(new, device_id, space_id)
        messages += moved
    if not messages:
        raise _nothing_to_change()
    return new, messages


def remove_dummy(raw: Raw, device_id: str) -> tuple[Raw, list[str]]:
    """Remove a dummy device with its objects and links. Refused while a function uses one of its objects."""
    _require_dummy(raw, device_id)
    return remove_device(raw, device_id)


def _dpt(value_type: str) -> Raw:
    if value_type not in VALUE_TYPES:
        raise EditError(t("This value type does not exist."))
    main, sub = VALUE_TYPES[value_type]
    return {"main": main, "sub": sub}


def _flags(directions: Iterable[str]) -> dict[str, bool]:
    chosen = set(directions)
    if not chosen:
        raise EditError(t("Please choose at least one direction."))
    if not chosen <= set(DIRECTIONS):
        raise EditError(t("This direction does not exist."))
    return {flag: direction in chosen for direction, flag in DIRECTIONS.items()}


def describe_dummy_object(dpts: Sequence[str], flags: Raw) -> Raw:
    """The value type and the directions of an object, read back from its datapoint types and flags.

    The value type is the one whose (main, sub) equals the first datapoint type exactly ("9.001" is a temperature);
    None for anything else, like "5.010" or "14.068" of an imported ETS dummy, which the UI shows as "DPT x". A main
    type alone would mislabel those. The directions are listed in the order of DIRECTIONS."""
    return {"value_type": _value_type(dpts[0]) if dpts else None,
            "directions": [name for name, flag in DIRECTIONS.items() if flags.get(flag)]}


def _value_type(dpt: str) -> str | None:
    main, _, sub = dpt.partition(".")
    if not sub:
        return None
    return next((key for key, pair in VALUE_TYPES.items() if pair == (int(main), int(sub))), None)


def _object_names(raw: Raw, device: Raw, keep: str | None = None) -> list[str]:
    return [raw["communication_objects"][oid]["text"] for oid in device["communication_object_ids"] if oid != keep]


def _next_object_number(raw: Raw, device: Raw) -> int:
    numbers = [raw["communication_objects"][oid]["number"] for oid in device["communication_object_ids"]]
    return max(numbers, default=0) + 1


def add_dummy_object(raw: Raw, device_id: str, name: str, value_type: str,
                     directions: Iterable[str]) -> tuple[Raw, list[str], str]:
    """Add an object to a dummy device. Returns the project, messages and the object id."""
    new = copy.deepcopy(raw)
    device = _require_dummy(new, device_id)
    cleaned = _name(name, _object_names(new, device))
    dpt, flags = _dpt(value_type), _flags(directions)
    number = _next_object_number(new, device)
    object_id = f"{device_id}/O-{number}"
    new["communication_objects"][object_id] = {
        "number": number, "text": cleaned, "function_text": "", "dpts": [dpt],
        "flags": {"read": False, "write": False, "communication": True, "update": False, "read_on_init": False,
                  "transmit": False, **flags},
        "device_id": device_id, "group_address_links": [],
    }
    device["communication_object_ids"].append(object_id)
    return new, [t("Object “{name}” added to “{device}”", name=cleaned, device=device["name"])], object_id


def _require_object(raw: Raw, device: Raw, object_id: str) -> Raw:
    if object_id not in device["communication_object_ids"]:
        raise NotFound(t("This object does not exist on the device."))
    return raw["communication_objects"][object_id]


def _check_links(raw: Raw, obj: Raw, dpt: Raw) -> None:
    """A group address with another datapoint type than the new one stops the change. One without a type does not."""
    for address in obj["group_address_links"]:
        linked = raw["group_addresses"][address].get("dpt")
        if linked and (linked["main"] != dpt["main"] or linked.get("sub") not in (None, dpt["sub"])):
            raise EditError(t("The group address {address} has another datapoint type. Remove the link first.",
                              address=address))


def update_dummy_object(raw: Raw, device_id: str, object_id: str, name: str | None = None,
                        value_type: str | None = None, directions: Iterable[str] | None = None) -> tuple[Raw, list[str]]:
    """Change the name, the value type and/or the direction of an object. Fields left None stay as they are.

    An update that leaves the object as it is raises EditError, like update_dummy."""
    new = copy.deepcopy(raw)
    device = _require_dummy(new, device_id)
    obj = _require_object(new, device, object_id)
    if name is not None:
        obj["text"] = _name(name, _object_names(new, device, keep=object_id))
    dpt = _dpt(value_type) if value_type is not None else None
    if dpt is not None and [dpt] != obj["dpts"]:
        _check_links(new, obj, dpt)
        obj["dpts"] = [dpt]
    if directions is not None:
        obj["flags"].update(_flags(directions))
    if obj == raw["communication_objects"][object_id]:
        raise _nothing_to_change()
    return new, [t("Object “{name}” of “{device}” changed", name=obj["text"], device=device["name"])]


def remove_dummy_object(raw: Raw, device_id: str, object_id: str) -> tuple[Raw, list[str]]:
    """Remove an object and its group links. Refused while a function uses it."""
    new = copy.deepcopy(raw)
    device = _require_dummy(new, device_id)
    obj = _require_object(new, device, object_id)
    users = [unit["name"] for unit in new.get("function_units", {}).values()
             if any(object_id in binding["objects"] for binding in unit["roles"].values())]
    if users:
        raise EditError(t("The object belongs to these functions: {names}. Remove them first in the Functions view.",
                          names=", ".join(users)))
    for address in obj["group_address_links"]:
        participants = new["group_addresses"][address]["communication_object_ids"]
        participants[:] = [other for other in participants if other != object_id]
    del new["communication_objects"][object_id]
    device["communication_object_ids"].remove(object_id)
    return new, [t("Object “{name}” removed from “{device}”", name=obj["text"], device=device["name"])]
