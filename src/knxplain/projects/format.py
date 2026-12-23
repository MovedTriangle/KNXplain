"""KNXplain's disk contract and the adapter to the existing in-memory model.

Only this module knows both representations. See docs/developer/projects/project-format.md.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from knxplain.devices.facts import links_of, merge_device_state, strip_facts
from knxplain.devices.keys import ID, NAME
from knxplain.i18n import message, t
from knxplain.i18n.validation import error_text
from knxplain.projects.addressing import AddressingConfig, FunctionUnit, validate_addressing
from knxplain.projects.function_groups import FunctionGroup, validate_function_groups
from knxplain.projects.room_templates import RoomTemplate, validate_room_templates
from knxplain.projects.logic_cases import LogicCase, validate_test_cases
from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import IndividualAddress

FORMAT = "knxplain-project"
SCHEMA_VERSION = 6
META_KEY = "knxplain"
Raw = dict[str, Any]


class ProjectFormatError(ValueError):
    """An unsupported or inconsistent project; safe to display without saving it."""


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class HistoryEntry(Record):
    at: str
    action: str
    detail: str


class Metadata(Record):
    name: str
    created: str
    modified: str
    sources: list[str]
    history: list[HistoryEntry]
    settings: dict[str, Any] = Field(default_factory=dict)
    extensions: dict[str, Any] = Field(default_factory=dict)


class DeviceDetails(Record):
    id: str
    address: str
    profile_name: str
    name: str
    work_excluded: bool = False
    address_changes: list[dict[str, Any]] = Field(default_factory=list)
    extensions: dict[str, Any] = Field(default_factory=dict)


class Dpt(Record):
    main: int = Field(ge=0)
    sub: int | None = Field(default=None, ge=0)


class Device(DeviceDetails):
    # The objects themselves (text, datapoint types, flags) live in the device profile. The project keeps their links.
    links: dict[str, list[str]] = Field(default_factory=dict)




class GroupAddress(Record):
    name: str
    dpt: Dpt | None = None
    secure: bool = False
    reservation_override: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


class Space(Record):
    name: str
    id: str | None = None
    type: str
    devices: list[str]
    children: list[Space]
    extensions: dict[str, Any] = Field(default_factory=dict)


class Range(Record):
    name: str
    children: dict[str, Range]
    extensions: dict[str, Any] = Field(default_factory=dict)


class ProjectDocument(Record):
    format: str
    schema_version: int
    metadata: Metadata
    info: dict[str, Any]
    devices: dict[str, Device]
    group_addresses: dict[str, GroupAddress]
    spaces: list[Space]
    ranges: dict[str, Range]
    addressing: AddressingConfig = Field(default_factory=AddressingConfig)
    function_units: dict[str, FunctionUnit] = Field(default_factory=dict)
    function_groups: dict[str, FunctionGroup] | None = None
    room_templates: dict[str, RoomTemplate] | None = None
    test_cases: dict[str, LogicCase] | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)




_DEVICE = {"id": "device_id", "address": "individual_address", "profile_name": "profile_name", "name": "name",
           "work_excluded": "work_excluded", "address_changes": "address_changes"}
_GROUP = {"name": "name", "dpt": "dpt", "secure": "data_secure", "reservation_override": "reservation_override"}
_META = {k: k for k in ("name", "created", "modified", "sources", "history", "settings")}
_TOP = {"info", "devices", "communication_objects", "group_addresses", "locations", "group_ranges", "addressing", "function_units", "function_groups", META_KEY}
_TOP = _TOP | {"room_templates"}
_TOP = _TOP | {"test_cases"}


def _pack(raw: Raw, mapping: dict[str, str], omit: set[str] | None = None) -> Raw:
    known = set(mapping.values()) | (omit or set())
    extensions = {k: copy.deepcopy(v) for k, v in raw.items() if k not in known}
    return {**{native: copy.deepcopy(raw[old]) for native, old in mapping.items() if old in raw},
            **({"extensions": extensions} if extensions else {})}


def _unpack(record: Raw, mapping: dict[str, str], reserved: set[str] | None = None) -> Raw:
    extras = record.get("extensions", {})
    if set(extras) & (set(mapping.values()) | (reserved or set())):
        raise ProjectFormatError(t("Extensions must not override defined fields."))
    return {**copy.deepcopy(extras), **{old: copy.deepcopy(record[native]) for native, old in mapping.items() if native in record}}


def _spaces_to_disk(spaces: Raw) -> list[Raw]:
    return [{"name": name, **_pack(space, {"id": "identifier", "type": "type", "devices": "devices"}, {"spaces"}),
             "children": _spaces_to_disk(space["spaces"])} for name, space in spaces.items()]


def _spaces_from_disk(spaces: list[Raw]) -> Raw:
    result: Raw = {}
    for space in spaces:
        if space["name"] in result:
            raise ProjectFormatError(t("Duplicate space name among siblings: {name}", name=space['name']))
        result[space["name"]] = {**_unpack(space, {"id": "identifier", "type": "type", "devices": "devices"}, {"spaces"}),
                                  "spaces": _spaces_from_disk(space["children"])}
    return result


def _ranges_to_disk(ranges: Raw) -> Raw:
    return {key: {**_pack(value, {"name": "name"}, {"group_ranges"}),
                  "children": _ranges_to_disk(value.get("group_ranges", {}))} for key, value in ranges.items()}


def _ranges_from_disk(ranges: Raw) -> Raw:
    return {key: {**_unpack(value, {"name": "name"}, {"group_ranges"}), "group_ranges": _ranges_from_disk(value["children"])}
            for key, value in ranges.items()}


def _validate_shape(document: Raw) -> None:
    if document.get("format") != FORMAT:
        raise ProjectFormatError(t("Unknown project format: {format}", format=repr(document.get('format'))))
    version = document.get("schema_version")
    if type(version) is not int:
        raise ProjectFormatError(t("Unknown project schema {version}. This version reads schema {supported}.",
                                   version=repr(version), supported=SCHEMA_VERSION))
    if version != SCHEMA_VERSION:
        older = t("The project comes from an older version (schema {version}). This version reads schema {supported} and does not convert it. The file stays unchanged.",
                  version=version, supported=SCHEMA_VERSION)
        newer = t("The project comes from a newer version (schema {version}). This version reads schema {supported} and does not convert it. The file stays unchanged.",
                  version=version, supported=SCHEMA_VERSION)
        raise ProjectFormatError(older if version < SCHEMA_VERSION else newer)
    try:
        ProjectDocument.model_validate(document)
    except ValidationError as err:
        raise ProjectFormatError(t("Invalid project structure: {details}", details=error_text(err))) from err


def validate_device_identities(devices: Raw) -> None:
    addresses = set()
    for identifier, device in devices.items():
        if not ID.fullmatch(identifier) or device.get('device_id') != identifier:
            raise ProjectFormatError(t("Devices must be referenced by their permanent id."))
        address = device.get('individual_address')
        try:
            valid_address = isinstance(address, str) and str(IndividualAddress(address)) == address
        except (ValueError, TypeError, CouldNotParseAddress):
            valid_address = False
        if not valid_address or address in addresses:
            raise ProjectFormatError(t("Individual addresses must be valid and unique in the project."))
        addresses.add(address)
        name = device.get('profile_name', '')
        if not NAME.fullmatch(name) or not name.endswith('_' + identifier):
            raise ProjectFormatError(t("Invalid stable profile name."))


def validate_references(raw: Raw) -> None:
    """Check all links and indexes, including references hidden in an imported room tree."""
    devices, objects, groups = (raw.get(k, {}) for k in ("devices", "communication_objects", "group_addresses"))
    validate_device_identities(devices)
    indexed: set[str] = set()
    for address, device in devices.items():
        ids = device.get("communication_object_ids", [])
        if len(ids) != len(set(ids)):
            raise ProjectFormatError(t("Duplicate object reference in device {device}", device=address))
        for oid in ids:
            if oid not in objects or objects[oid].get("device_id") != address:
                raise ProjectFormatError(t("Invalid object reference {object_id} in device {device}", object_id=oid, device=address))
            indexed.add(oid)
    if indexed != set(objects):
        raise ProjectFormatError(t("Every object must belong to exactly one device."))
    expected: dict[str, set[str]] = {address: set() for address in groups}
    for oid, obj in objects.items():
        if 'device_address' in obj:
            raise ProjectFormatError(t("Old object references are not accepted."))
        links = obj["group_address_links"]
        if len(links) != len(set(links)):
            raise ProjectFormatError(t("Duplicate link in object {object_id}", object_id=oid))
        for address in links:
            if address not in groups:
                raise ProjectFormatError(t("Unknown group address {address} in object {object_id}", address=address, object_id=oid))
            expected[address].add(oid)
    for address, group in groups.items():
        ids = group.get("communication_object_ids", [])
        if len(ids) != len(set(ids)) or set(ids) != expected[address]:
            raise ProjectFormatError(t("Inconsistent participant index for group address {address}", address=address))
    identifiers: set[str] = set()
    assigned: set[str] = set()

    def visit(spaces: Raw) -> None:
        for space in spaces.values():
            identifier = space.get("identifier")
            if identifier is not None:
                if identifier in identifiers:
                    raise ProjectFormatError(t("Duplicate space id {identifier}", identifier=identifier))
                identifiers.add(identifier)
            for address in space["devices"]:
                if address not in devices or address in assigned:
                    raise ProjectFormatError(t("Invalid or repeated room assignment for device {device}", device=address))
                assigned.add(address)
            visit(space["spaces"])

    visit(raw.get("locations", {}))
    try:
        validate_addressing(raw)
        validate_function_groups(raw)
        validate_room_templates(raw)
        validate_test_cases(raw)
    except ValidationError as invalid:
        raise ProjectFormatError(t("Invalid project structure: {details}", details=error_text(invalid))) from invalid
    except ValueError as invalid:
        raise ProjectFormatError(message(invalid)) from invalid


def encode_project(raw: Raw) -> Raw:
    """Create a validated native document. Never changes the input."""
    validate_references(raw)
    document = {
        "format": FORMAT, "schema_version": SCHEMA_VERSION,
        "metadata": _pack(raw[META_KEY], _META, {"schema_version"}),
        "info": copy.deepcopy(raw.get("info", {})),
        "devices": {
            address: {
                **_pack(strip_facts(device), _DEVICE, {"communication_object_ids"}),
                "links": links_of(raw, address),
            }
            for address, device in raw.get("devices", {}).items()
        },
        "group_addresses": {a: _pack(g, _GROUP, {"communication_object_ids"}) for a, g in raw.get("group_addresses", {}).items()},
        "spaces": _spaces_to_disk(raw.get("locations", {})),
        "ranges": _ranges_to_disk(raw.get("group_ranges", {})),
        "addressing": copy.deepcopy(raw.get("addressing", AddressingConfig().model_dump())),
        "function_units": copy.deepcopy(raw.get("function_units", {})),
        **({"function_groups": copy.deepcopy(raw["function_groups"])} if raw.get("function_groups") is not None else {}),
        **({"room_templates": copy.deepcopy(raw["room_templates"])} if raw.get("room_templates") is not None else {}),
        **({"test_cases": copy.deepcopy(raw["test_cases"])} if raw.get("test_cases") is not None else {}),
        **({"extensions": {k: copy.deepcopy(v) for k, v in raw.items() if k not in _TOP}}
           if any(k not in _TOP for k in raw) else {}),
    }
    _validate_shape(document)
    return document


def decode_project(document: Raw, profiles_folder: Path | None = None) -> Raw:
    """Validate a native document and rebuild the project data, the participant indexes included.

    Facts and objects of the devices come from the profiles in `profiles_folder`. Without one every device has a
    profile problem and shows its links as placeholder objects.
    """
    _validate_shape(document)
    if set(document.get("extensions", {})) & _TOP:
        raise ProjectFormatError(t("Top-level extensions must not override defined fields."))
    raw = {
        **copy.deepcopy(document.get("extensions", {})),
        META_KEY: {**_unpack(document["metadata"], _META, {"schema_version"}), "schema_version": document["schema_version"]},
        "info": copy.deepcopy(document["info"]),
        "devices": {},
        "communication_objects": {},
        "group_addresses": {a: {**_unpack(g, _GROUP, {"communication_object_ids"}), "communication_object_ids": []} for a, g in document["group_addresses"].items()},
        "locations": _spaces_from_disk(document["spaces"]), "group_ranges": _ranges_from_disk(document["ranges"]),
        "addressing": copy.deepcopy(document.get("addressing", AddressingConfig().model_dump())),
        "function_units": copy.deepcopy(document.get("function_units", {})),
        **({"function_groups": copy.deepcopy(document["function_groups"])} if document.get("function_groups") is not None else {}),
        **({"room_templates": copy.deepcopy(document["room_templates"])} if document.get("room_templates") is not None else {}),
        **({"test_cases": copy.deepcopy(document["test_cases"])} if document.get("test_cases") is not None else {}),
    }
    links: Raw = {}
    for address, device in document["devices"].items():
        raw["devices"][address] = _unpack(device, _DEVICE, {"communication_object_ids"})
        links[address] = copy.deepcopy(device["links"])
        if any(not local or local.startswith(f"{address}/") for local in device["links"]):
            raise ProjectFormatError(t("Expected a local object id in device {device}", device=address))
    validate_device_identities(raw["devices"])
    merge_device_state(raw, profiles_folder, links)
    for oid, obj in raw["communication_objects"].items():
        for address in obj["group_address_links"]:
            if address not in raw["group_addresses"]:
                raise ProjectFormatError(t("Unknown group address {address} in object {object_id}", address=address, object_id=oid))
            raw["group_addresses"][address]["communication_object_ids"].append(oid)
    validate_references(raw)
    return raw


def read_project(path: Path, *, profiles_folder: Path | None = None) -> Raw:
    """Read only the current native project format, without modifying it.

    The facts and objects of each device (manufacturer, product, serial number, communication objects with flags) come
    from its profile in `device-profiles/`. A missing or damaged profile does not stop the project and never affects
    another device. The device carries `profile_problem` instead.
    """
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ProjectFormatError(t("A project must be a JSON object."))
    if "format" in document or "schema_version" in document:
        return decode_project(document, profiles_folder or Path(path).parent / "device-profiles")
    raise ProjectFormatError(t("Old project format is not supported; format 6 required."))


def json_schema() -> Raw:
    schema = ProjectDocument.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["properties"]["format"]["const"] = FORMAT
    schema["properties"]["schema_version"]["const"] = SCHEMA_VERSION
    schema['properties']['devices']['propertyNames'] = {'pattern': ID.pattern}
    return schema
