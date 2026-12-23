"""Room book and project documents (bill of materials, terminal plan, address list) as data, JSON or CSV.

Pure views of the project model. Nothing is stored: every call derives the document from the model it is given, so a change of the
project shows in the next call without another step. `build_document` adds what a printed page needs in its footer: the project name, a
project version and `as_of` (the change time of the project file, given by the caller). PDF comes from the print dialog of the browser.

The terminal plan lists the communication objects ("channels") of the actuators with room, individual address and group addresses. The
project holds no physical terminal labels, so there are none in it.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from typing import TYPE_CHECKING, Any

from knxplain.i18n import t
from knxplain.projects.addressing import space_index
from knxplain.projects.function_groups import defined_trades
from knxplain.projects.function_templates import templates

if TYPE_CHECKING:
    from knxplain.projects.model import ProjectModel

Row = dict[str, Any]
SEPARATOR = " › "
MAX_SPACE_ID = 200
_PLACEHOLDER = re.compile(r"\{\{.*?\}\}")
_NUMBER = re.compile(r"^-?\d+([.,]\d+)?$")
_FORMULA_START = re.compile(r"^[=+\-@\t\r]")


def _clean(text: Any) -> str:
    return re.sub(r"[:\s]+$", "", _PLACEHOLDER.sub("", text if isinstance(text, str) else "")).strip()


def _object_label(device_name: str, object_text: str) -> str:
    name, text = _clean(device_name), _clean(object_text)
    return f"{name}, {text}" if name and text else name or text


def _address_key(address: str) -> tuple[int, ...]:
    return tuple(int(part) if part.isdigit() else 0 for part in address.split("/"))


# --- the units of the project -------------------------------------------------------------------------------------------

def _units_by_address(raw: Row) -> dict[str, Row]:
    found: dict[str, Row] = {}
    for unit in raw.get("function_units", {}).values():
        for binding in unit.get("roles", {}).values():
            found.setdefault(binding["address"], unit)
    return found


def _devices_by_room(spaces: Row, found: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    found = {} if found is None else found
    for space in spaces.values():
        if space.get("identifier"):
            found.setdefault(space["identifier"], []).extend(space.get("devices", []))
        _devices_by_room(space.get("spaces", {}), found)
    return found


def _chosen_rooms(rooms: dict[str, Row], space_id: str | None) -> list[Row]:
    if space_id is None:
        chosen = [room for room in rooms.values() if room["type"] == "Room"]
    elif space_id not in rooms:
        raise ValueError(t("Room or area not found."))
    else:
        chosen = [room for room in rooms.values() if room["type"] == "Room" and (room["id"] == space_id or space_id in room["ancestors"])]
    return sorted(chosen, key=lambda room: (room["path"], room["id"]))


# --- room book ----------------------------------------------------------------------------------------------------------

def _function_row(unit: Row) -> Row:
    template = templates().get(unit.get("template_id"))
    return {"id": unit["id"], "name": unit["name"], "template": template.name if template else str(unit.get("template_id", "")),
            "addresses": sorted(binding["address"] for binding in unit.get("roles", {}).values())}


def _rockers(model: ProjectModel, device_ids: list[str], units: dict[str, Row]) -> list[Row]:
    """The sending objects of the sensors of a room with the addresses they send on and who listens there."""
    found = []
    for obj in sorted((o for o in model.objects.values() if o.device in device_ids and o.sends and o.group_addresses), key=lambda o: (o.device_name, o.number)):
        address = obj.group_addresses[0]
        group = model.group_addresses.get(address)
        targets = sorted({_object_label(p.device_name, p.object_text) for p in (group.participants if group else ()) if p.receives and p.object_id != obj.id})
        unit = next((units[a] for a in obj.group_addresses if a in units), None)
        found.append({"device": obj.device_name, "object": _clean(obj.text), "address": address, "function": unit["name"] if unit else "", "targets": targets})
    return found


def _room_entry(model: ProjectModel, raw: Row, room: Row, device_ids: list[str], units: dict[str, Row]) -> Row:
    devices = [{"id": d, "name": raw["devices"][d]["name"], "hardware": raw["devices"][d].get("hardware_name", ""), "address": raw["devices"][d]["individual_address"]}
               for d in sorted((d for d in device_ids if d in raw["devices"]), key=lambda d: raw["devices"][d]["name"])]
    functions = [_function_row(unit) for unit in sorted(raw.get("function_units", {}).values(), key=lambda u: u["name"]) if unit.get("room_id") == room["id"]]
    return {"id": room["id"], "name": room["name"], "path": list(room["path"]), "devices": devices, "functions": functions, "rockers": _rockers(model, device_ids, units)}


def room_book(model: ProjectModel, space_id: str | None = None) -> Row:
    """`{"rooms": [...]}` for every room, or the rooms of one space (a room, a floor, a building). ValueError for an unknown space.
    Per room: its devices, its functions and the assignment of its rockers (sender object, address, function, receivers)."""
    raw = model.project_data()
    rooms = _chosen_rooms(space_index(raw), space_id)
    members = _devices_by_room(raw.get("locations", {}))
    units = _units_by_address(raw)
    return {"rooms": [_room_entry(model, raw, room, members.get(room["id"], []), units) for room in rooms]}


def room_book_rows(book: Row) -> list[Row]:
    """The room book as flat rows (room, kind, name, detail) for the CSV."""
    rows = []
    for room in book["rooms"]:
        where = SEPARATOR.join(room["path"])
        rows += [{"room": where, "kind": t("Device"), "name": d["name"], "detail": f"{d['hardware']} · {d['address']}".strip(" ·")} for d in room["devices"]]
        rows += [{"room": where, "kind": t("Function"), "name": f["name"], "detail": f"{f['template']} · {', '.join(f['addresses'])}"} for f in room["functions"]]
        rows += [{"room": where, "kind": t("Rocker"), "name": f"{r['device']}, {r['object']}".strip(", "), "detail": " · ".join(
            part for part in (t("sends on {address}", address=r["address"]), r["function"], ", ".join(r["targets"])) if part)} for r in room["rockers"]]
    return rows


# --- tables -------------------------------------------------------------------------------------------------------------

def bill_of_materials(model: ProjectModel) -> list[Row]:
    """The devices counted per product (manufacturer, hardware, order number), with their names."""
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for device in model.project_data()["devices"].values():
        key = (device.get("manufacturer_name", ""), device.get("hardware_name", ""), device.get("order_number", ""))
        grouped.setdefault(key, []).append(device["name"])
    return [{"manufacturer": key[0], "hardware": key[1], "order_number": key[2], "count": len(names), "devices": ", ".join(sorted(names))}
            for key, names in sorted(grouped.items(), key=lambda item: tuple(part.casefold() for part in item[0]))]


def terminal_plan(model: ProjectModel) -> list[Row]:
    """The objects (channels) of the actuators: device, individual address, room, object number and text, function text, group addresses."""
    raw = model.project_data()
    found = []
    for obj in sorted(model.objects.values(), key=lambda o: (o.device_name.casefold(), o.device, o.number)):
        if not model.is_actuator(obj.device):
            continue
        found.append({"device": obj.device_name, "address": raw["devices"][obj.device]["individual_address"], "room": SEPARATOR.join(obj.location),
                      "object_number": obj.number, "channel": _clean(obj.text), "function_text": _clean(obj.function), "group_addresses": ", ".join(obj.group_addresses)})
    return found


def button_list(model: ProjectModel) -> list[Row]:
    """The sending objects of the devices that are no actuators (buttons, sensors): the counterpart of the terminal plan."""
    raw = model.project_data()
    units = _units_by_address(raw)
    found = []
    for obj in sorted(model.objects.values(), key=lambda o: (o.device_name.casefold(), o.device, o.number)):
        if model.is_actuator(obj.device) or not obj.sends or not obj.group_addresses:
            continue
        unit = next((units[a] for a in obj.group_addresses if a in units), None)
        found.append({"device": obj.device_name, "address": raw["devices"][obj.device]["individual_address"], "room": SEPARATOR.join(obj.location),
                      "object_number": obj.number, "button": _clean(obj.text), "function": unit["name"] if unit else "",
                      "group_addresses": ", ".join(obj.group_addresses)})
    return found


def _role_label(unit: Row, role: str) -> str:
    template = templates().get(unit.get("template_id"))
    return next((r.label for r in template.roles if r.id == role), role) if template else role


def function_list(model: ProjectModel) -> list[Row]:
    """Every function with kind, room, trade, the address of each role and the devices of its objects ("without devices" for none)."""
    raw = model.project_data()
    spaces, trades = space_index(raw), defined_trades(raw)
    rows = []
    for unit in sorted(raw.get("function_units", {}).values(), key=lambda u: (u["name"].casefold(), u["id"])):
        template = templates().get(unit.get("template_id"))
        room = spaces.get(unit.get("room_id"))
        devices = sorted({model.device_name(oid.split("/", 1)[0]) for binding in unit["roles"].values() for oid in binding["objects"]})
        rows.append({"function": unit["name"], "kind": template.name if template else str(unit.get("template_id", "")),
                     "room": SEPARATOR.join(room["path"]) if room else t("Cross-area"),
                     "trade": f"{unit['trade']} · {trades.get(unit['trade'], '')}".strip(" ·"),
                     "addresses": "; ".join(f"{_role_label(unit, role)}: {binding['address']}" for role, binding in unit["roles"].items()),
                     "devices": "; ".join(devices) if devices else t("without devices")})
    return rows


def _device_rooms(raw: Row) -> dict[str, str]:
    spaces = space_index(raw)
    return {device: SEPARATOR.join(spaces[space_id]["path"]) for space_id, devices in _devices_by_room(raw.get("locations", {})).items()
            if space_id in spaces for device in devices}


def handover(model: ProjectModel, facts: dict[str, Row] | None = None) -> list[Row]:
    """Per device: address, room, serial number, last reading and open changes. `facts` come from outside the project model
    (stored readings, drafts): {device_id: {"reading": iso or None, "plans": int, "configuration_draft": bool}}. Without them: "unknown"."""
    raw = model.project_data()
    rooms = _device_rooms(raw)
    rows = []
    for device_id, device in sorted(raw["devices"].items(), key=lambda item: (item[1]["name"].casefold(), item[0])):
        fact = (facts or {}).get(device_id) if facts is not None else None
        known = facts is not None
        reading = (fact or {}).get("reading")
        rows.append({"device": device["name"], "address": device["individual_address"], "room": rooms.get(device_id, ""),
                     "serial": t("known") if device.get("knx_serial_number") else t("missing"),
                     "reading": reading[:10] if reading else (t("none") if known else t("unknown")),
                     "plans": int((fact or {}).get("plans", 0)),
                     "configuration_draft": (t("yes") if (fact or {}).get("configuration_draft") else t("no")) if known else t("unknown")})
    return rows


def address_list(model: ProjectModel) -> list[Row]:
    """Every group address with name, datapoint type, groups, function and the objects that send and receive on it."""
    units = _units_by_address(model.project_data())
    rows = []
    for address, group in sorted(model.group_addresses.items(), key=lambda item: _address_key(item[0])):
        label = lambda p: _object_label(p.device_name, p.object_text)  # noqa: E731
        unit = units.get(address)
        rows.append({"address": address, "name": group.name, "dpt": group.dpt or "", "main_group": group.main_group, "middle_group": group.middle_group,
                     "function": unit["name"] if unit else "", "senders": "; ".join(sorted(label(p) for p in group.senders)),
                     "receivers": "; ".join(sorted(label(p) for p in group.receivers))})
    return rows


# --- documents ----------------------------------------------------------------------------------------------------------

def _columns(*pairs: tuple[str, str]) -> list[Row]:
    return [{"key": key, "label": label} for key, label in pairs]


def documents() -> dict[str, Row]:
    """The documents in the current language: title, download file, builder and columns, in the agreed order."""
    return {
        "room-book": {"title": t("Room book"), "file": "raumbuch",
                      "columns": _columns(("room", t("Room")), ("kind", t("Kind")), ("name", t("Name")), ("detail", t("Details of the entry")))},
        "function-list": {"title": t("Function list"), "file": "funktionsliste", "build": function_list,
                          "columns": _columns(("function", t("Function")), ("kind", t("Kind")), ("room", t("Room")), ("trade", t("Trade")),
                                              ("addresses", t("Group addresses")), ("devices", t("Devices")))},
        "button-list": {"title": t("Button list"), "file": "tasterliste", "build": button_list,
                        "columns": _columns(("device", t("Device")), ("address", t("Device address")), ("room", t("Room")), ("object_number", t("Object")),
                                            ("button", t("Button or rocker")), ("function", t("Function")), ("group_addresses", t("Group addresses")))},
        "terminal-plan": {"title": t("Terminal plan (channels of the actuators)"), "file": "klemmenplan", "build": terminal_plan,
                          "columns": _columns(("device", t("Actuator")), ("address", t("Device address")), ("room", t("Room")), ("object_number", t("Object")),
                                              ("channel", t("Channel")), ("function_text", t("Function")), ("group_addresses", t("Group addresses")))},
        "address-list": {"title": t("Address list"), "file": "adressliste", "build": address_list,
                         "columns": _columns(("address", t("Group address of the list")), ("name", t("Name")), ("dpt", t("Datapoint type")), ("main_group", t("Main group")),
                                             ("middle_group", t("Middle group")), ("function", t("Function")), ("senders", t("Sender")), ("receivers", t("Receivers")))},
        "bill-of-materials": {"title": t("Bill of materials"), "file": "stueckliste", "build": bill_of_materials,
                              "columns": _columns(("manufacturer", t("Manufacturer")), ("hardware", t("Device")), ("order_number", t("Order number")),
                                                  ("count", t("Count")), ("devices", t("Devices in the project")))},
        "handover": {"title": t("Handover report"), "file": "uebergabeprotokoll", "build": handover, "facts": True,
                     "columns": _columns(("device", t("Device")), ("address", t("Device address")), ("room", t("Room")), ("serial", t("Serial number")),
                                         ("reading", t("Reading")), ("plans", t("Open plans")), ("configuration_draft", t("Configuration draft")))},
    }


def build_document(name: str, model: ProjectModel, *, as_of: str, version: str, project_name: str, space_id: str | None = None,
                   facts: dict[str, Row] | None = None) -> Row:
    """One document with what its printed page shows: name, title, project name, project version and `as_of`. The room book has `rooms`,
    the others `columns` and `rows`. `facts` reach only documents that declare them (the handover report).
    KeyError for an unknown document, ValueError for an unknown space."""
    entry = documents()[name]
    head = {"name": name, "title": entry["title"], "project_name": project_name, "project_version": version, "as_of": as_of}
    if name == "room-book":
        return {**head, **room_book(model, space_id)}
    rows = entry["build"](model, facts) if entry.get("facts") else entry["build"](model)
    return {**head, "columns": entry["columns"], "rows": rows}


def document_rows(document: Row) -> tuple[list[Row], list[Row]]:
    """(rows, columns) of a document as the CSV has them. The room book is flattened."""
    if document["name"] == "room-book":
        return room_book_rows(document), documents()["room-book"]["columns"]
    return document["rows"], document["columns"]


# --- CSV ----------------------------------------------------------------------------------------------------------------

def _cell(value: Any) -> str:
    text = ", ".join(str(item) for item in value) if isinstance(value, (list, tuple)) else "" if value is None else str(value)
    if _FORMULA_START.match(text) and not _NUMBER.match(text):
        text = f"'{text}"  # a spreadsheet would run it as a formula
    return f'"{text.replace(chr(34), chr(34) * 2)}"' if any(char in text for char in ';"\r\n') else text


def to_csv(rows: list[Row], columns: list[str], labels: dict[str, str] | None = None) -> str:
    """German spreadsheet CSV: semicolon, CRLF, a header of the labels (or the keys). Delimiter, quotes and line breaks are quoted, a cell
    that starts with = + - or @ (not a plain number) or a tab gets a leading apostrophe against formula injection."""
    header = ";".join(_cell((labels or {}).get(key, key)) for key in columns)
    return "\r\n".join([header, *(";".join(_cell(row.get(key)) for key in columns) for row in rows), ""])


def document_csv(document: Row) -> bytes:
    """The CSV download of one document: UTF-8 with byte order mark, so a spreadsheet reads the umlauts."""
    rows, columns = document_rows(document)
    return to_csv(rows, [column["key"] for column in columns], {column["key"]: column["label"] for column in columns}).encode("utf-8-sig")


def _entry(name: str, as_of: str) -> zipfile.ZipInfo:
    """A ZIP entry with the time of the project file, so the same project gives the same bytes."""
    stamp = datetime.fromisoformat(as_of)
    info = zipfile.ZipInfo(name, date_time=(max(stamp.year, 1980), stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second))
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def documents_archive(model: ProjectModel, *, as_of: str, version: str, project_name: str, facts: dict[str, Row] | None = None) -> bytes:
    """Every document as its CSV download in one ZIP (the room book of the whole project), plus `stand.txt` with project, version and time."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, entry in documents().items():
            document = build_document(name, model, as_of=as_of, version=version, project_name=project_name, facts=facts)
            archive.writestr(_entry(f"knxplain-{entry['file']}.csv", as_of), document_csv(document))
        stand = "".join(f"{line}\r\n" for line in (t("Project: {name}", name=project_name), t("Project version: {version}", version=version),
                                                      t("Version of the project file: {time}", time=as_of)))
        archive.writestr(_entry("stand.txt", as_of), stand.encode("utf-8"))
    return buffer.getvalue()
