"""A bus telegram in plain text for the monitor: sender, function with its room, value.

Pure: reads only the project model and a telegram dict (the fields of `web.app.enrich`: source, destination, service,
value,
unit, raw). Nothing is sent and nothing is stored. The function is the project function unit that owns the group
address;
an address without a unit gives `function` and `room` as None. The lookup tables are built once per model, because the
monitor
asks for every telegram.
"""
from __future__ import annotations

from typing import Any
from weakref import WeakKeyDictionary

from knxplain.i18n import t
from knxplain.projects.addressing import space_index
from knxplain.projects.model import ProjectModel, clean_text

Row = dict[str, Any]
PATH_SEPARATOR = " › "
ON, OFF = {"ON", "TRUE"}, {"OFF", "FALSE"}


class _Index:
    """Per model: the function unit of every group address, and the device of every individual address."""

    def __init__(self, functions: dict[str, tuple[str, str | None, str]], devices: dict[str, str]) -> None:
        self.functions = functions
        self.devices = devices


_INDEXES: WeakKeyDictionary[ProjectModel, _Index] = WeakKeyDictionary()


def _build_index(model: ProjectModel) -> _Index:
    raw = model.project_data()
    rooms = space_index(raw)
    functions: dict[str, tuple[str, str | None, str]] = {}
    for unit in raw.get("function_units", {}).values():
        room = rooms.get(unit.get("room_id") or "")
        where = PATH_SEPARATOR.join(room["path"]) if room else None
        for binding in unit.get("roles", {}).values():
            functions.setdefault(binding["address"], (unit["name"], where, unit["id"]))
    devices = {device["individual_address"]: device_id for device_id, device in raw["devices"].items()}
    return _Index(functions, devices)


def _index(model: ProjectModel) -> _Index:
    found = _INDEXES.get(model)
    if found is None:
        found = _INDEXES[model] = _build_index(model)
    return found


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _value_text(value: str, unit: str, raw: str) -> str:
    """Switch values as Ein/Aus, other values as they are with their unit, no value: the raw bytes."""
    if not value:
        return raw
    symbol = value.removeprefix("Switch.").upper()
    if symbol in ON:
        return "Ein"  # i18n-ok: canonical value; the interface translates its display
    if symbol in OFF:
        return "Aus"  # i18n-ok: canonical value; the interface translates its display
    return f"{value} {unit}".strip()


def _sender(model: ProjectModel, index: _Index, source: str, destination: str) -> tuple[str | None, str]:
    """(device name or None, the text of the sender): the device and, when it has a sending object on the address, that
    object."""
    device = index.devices.get(source)
    name = model.device_name(device) if device else ""
    if not name:
        return None, source or t("Unknown sender")
    group = model.group_addresses.get(destination)
    sending = (
        sorted((p for p in group.participants if p.device == device and p.sends), key=lambda p: p.object_number)
        if group
        else []
    )
    label = clean_text(sending[0].object_text) if sending else ""
    return name, f"{name}, {label}" if label else name


def _target(model: ProjectModel, index: _Index, destination: str) -> tuple[str | None, str | None, str | None, str]:
    function = index.functions.get(destination)
    if function:
        return function[0], function[1], function[2], function[0]
    group = model.group_addresses.get(destination)
    if group and group.name:
        return None, None, None, group.name
    return None, None, None, t("{destination} (unknown group address)", destination=destination or t("no target"))


def _sentence(sender: str, service: str, target: str, value: str) -> str:
    if service == "Read":
        return t("{sender} reads {target}", sender=sender, target=target)
    if service == "Response":
        sentence = t("{sender} reports {target}", sender=sender, target=target)
    elif value in ("Ein", "Aus"):  # i18n-ok: compares the canonical value
        sentence = t("{sender} switches {target}", sender=sender, target=target)
    else:
        sentence = t("{sender} sets {target}", sender=sender, target=target)
    return sentence + (f": {value}" if value else "")


def describe_telegram(model: ProjectModel, event: Row) -> Row:
    """`{function, function_id, room, sender_name, plain}` of one telegram. Total for odd input: missing fields give a
    plain text anyway."""
    index = _index(model)
    source, destination = _text(event.get("source")), _text(event.get("destination"))
    service = _text(event.get("service")).removeprefix("GroupValue")
    value = _value_text(_text(event.get("value")), _text(event.get("unit")), _text(event.get("raw")))
    sender_name, sender = _sender(model, index, source, destination)
    function, room, function_id, target = _target(model, index, destination)
    return {
        "function": function,
        "function_id": function_id,
        "room": room,
        "sender_name": sender_name,
        "plain": _sentence(sender, service, target, value),
    }
