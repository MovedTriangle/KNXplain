"""Domain model built from project data. Immutable: drafts produce a new model."""
from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from knxplain.i18n import t
from knxplain.projects.format import read_project, validate_device_identities
from knxplain.projects.changes import Change, apply_change
from knxplain.projects.addressing import validate_addressing
from knxplain.projects.function_groups import validate_function_groups
from knxplain.projects.object_flags import pending_flag_changes
from knxplain.devices.datapoint_types import specific_dpts
from knxplain.devices.facts import is_identity_only
from knxplain.devices.tables import DeviceTables, expected_tables
from knxplain.products.collection import PLACEHOLDER_HARDWARE
from knxplain.projects.dummies import describe_dummy_object

Raw = dict[str, Any]
TextValues = Mapping[str, "str | None"]
_ACTUATOR = re.compile(r"actuator|aktor|dimm|rollladen|shutter|jalousie|blind", re.IGNORECASE)


def clean_text(text: str) -> str:
    """Remove template placeholders such as {{ChNo}} and trailing colons."""
    return re.sub(r"[:\s]+$", "", re.sub(r"\{\{.*?\}\}", "", text or "")).strip()


_TEXT_PARAMETER = re.compile(r"\{\{0(?::([^}]*))?\}\}")


def fill_text_parameter(text: str, value: str | None) -> str:
    """Fill `{{0}}` / `{{0:default}}` as ETS does: the value of the object's text parameter, else the inline default.
    With neither the placeholder goes together with a trailing ": ". Named placeholders such as {{ChNo}} stay.
    A trailing ": " without placeholder is the trace of an older import that filled {{0}} with an empty value."""
    found = _TEXT_PARAMETER.search(text or "")
    if found is None:
        return re.sub(r":\s*$", "", text) if text else text
    replacement = value or found.group(1) or ""
    filled = _TEXT_PARAMETER.sub(lambda _: replacement, text)
    return filled if replacement else re.sub(r"[:\s]+$", "", filled)


def dpt_label(dpt: Raw | None) -> str | None:
    if not dpt:
        return None
    sub = dpt.get("sub")
    return f"{dpt['main']}.{sub:03d}" if sub is not None else str(dpt["main"])


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    id: str
    device: str
    device_name: str
    number: int
    text: str
    function: str
    dpts: tuple[str, ...]
    sends: bool
    receives: bool
    group_addresses: tuple[str, ...]
    location: tuple[str, ...]

    @property
    def label(self) -> str:
        function = f" – {self.function}" if self.function else ""
        return f"{clean_text(self.text)}{function} (Objekt {self.number})"


@dataclass(frozen=True, slots=True)
class Participant:
    object_id: str
    device: str
    device_name: str
    object_number: int
    object_text: str
    function: str
    sends: bool
    receives: bool


@dataclass(frozen=True, slots=True)
class GroupAddress:
    address: str
    name: str
    dpt: str | None
    main_group: str
    middle_group: str
    participants: tuple[Participant, ...]

    @property
    def senders(self) -> tuple[Participant, ...]:
        return tuple(p for p in self.participants if p.sends)

    @property
    def receivers(self) -> tuple[Participant, ...]:
        return tuple(p for p in self.participants if p.receives)


def _group_names(ranges: Raw, address: str) -> tuple[str, str]:
    parts = address.split("/")
    main_key, middle_key = parts[0], "/".join(parts[:2])
    main = ranges.get(main_key, {})
    middle = main.get("group_ranges", {}).get(middle_key, {})
    return main.get("name", main_key), middle.get("name", middle_key)


def _spaces(spaces: Raw) -> list[Raw]:
    return [
        {"id": s.get("identifier"), "name": name, "type": s["type"], "devices": s["devices"], "spaces": _spaces(s["spaces"])}
        for name, s in spaces.items()
    ]


def _device_space_ids(spaces: Raw) -> dict[str, str]:
    """Device address -> identifier of the room (or other space) it is assigned to."""
    found: dict[str, str] = {}
    for space in spaces.values():
        found.update({address: space.get("identifier") for address in space["devices"]})
        found.update(_device_space_ids(space["spaces"]))
    return found


def _device_locations(spaces: Raw, path: tuple[str, ...] = ()) -> dict[str, tuple[str, ...]]:
    found: dict[str, tuple[str, ...]] = {}
    for name, space in spaces.items():
        here = path if space["type"] == "Building" else (*path, name)
        found.update({ia: here for ia in space["devices"]})
        found.update(_device_locations(space["spaces"], here))
    return found


def _object_info(object_id: str, obj: Raw, raw: Raw, locations: dict[str, tuple[str, ...]]) -> ObjectInfo:
    device = obj["device_id"]
    return ObjectInfo(
        id=object_id,
        device=device,
        device_name=raw["devices"][device]["name"],
        number=obj["number"],
        text=obj["text"],
        function=obj["function_text"],
        dpts=specific_dpts(label for d in obj.get("dpts") or [] if (label := dpt_label(d))),
        sends=obj["flags"]["transmit"],
        receives=obj["flags"]["write"],
        group_addresses=tuple(obj["group_address_links"]),
        location=locations.get(device, ()),
    )


class ProjectModel:
    def __init__(self, raw: Raw) -> None:
        validate_device_identities(raw['devices'])
        validate_addressing(raw)
        validate_function_groups(raw)
        for oid, obj in raw['communication_objects'].items():
            owner = obj.get('device_id')
            if owner not in raw['devices'] or not oid.startswith(owner + '/') or 'device_address' in obj:
                raise ValueError(t("Objects must be referenced by permanent device ids."))
        self._raw = raw
        self.info = raw["info"]
        self.tree = _spaces(raw["locations"])
        self._locations = _device_locations(raw["locations"])
        self._space_ids = _device_space_ids(raw["locations"])
        self.objects: dict[str, ObjectInfo] = {
            oid: _object_info(oid, obj, raw, self._locations) for oid, obj in raw["communication_objects"].items()
        }
        self._by_number: dict[tuple[str, int], ObjectInfo] = {}
        for obj in self.objects.values():
            self._by_number.setdefault((obj.device, obj.number), obj)
        self.group_addresses: dict[str, GroupAddress] = {
            address: self._build_group_address(address, ga) for address, ga in raw["group_addresses"].items()
        }

    def _build_group_address(self, address: str, ga: Raw) -> GroupAddress:
        main_group, middle_group = _group_names(self._raw["group_ranges"], address)
        participants = (
            Participant(o.id, o.device, o.device_name, o.number, o.text, o.function, o.sends, o.receives)
            for o in (self.objects[oid] for oid in ga["communication_object_ids"])
        )
        return GroupAddress(
            address=address,
            name=ga["name"],
            dpt=dpt_label(ga.get("dpt")),
            main_group=main_group,
            middle_group=middle_group,
            participants=tuple(sorted(participants, key=lambda p: (p.device_name, p.object_number))),
        )

    @classmethod
    def load(cls, path: Path) -> ProjectModel:
        return cls(read_project(path))

    def with_changes(self, changes: list[Change]) -> ProjectModel:
        raw = copy.deepcopy(self._raw)
        for change in changes:
            apply_change(raw, change)
        return ProjectModel(raw)

    def project_data(self) -> Raw:
        """An isolated input for pure project planners; callers cannot mutate this model."""
        return copy.deepcopy(self._raw)

    def is_dummy(self, device_id: str) -> bool:
        """A dummy device has the placeholder hardware 'Dummy'. It is no physical device: knxplain never reads,
        programs, addresses or answers for it."""
        return self._raw["devices"].get(device_id, {}).get("hardware_name") in PLACEHOLDER_HARDWARE

    def real_devices(self) -> list[str]:
        """Permanent IDs of the devices that exist on the bus. Every device action starts from this list."""
        return [device_id for device_id in self._raw["devices"] if not self.is_dummy(device_id)]

    def individual_address(self, device_id: str) -> str:
        return self._raw['devices'][device_id]['individual_address']

    def device_id_at_address(self, individual_address: str) -> str | None:
        matches = [key for key, row in self._raw['devices'].items() if row['individual_address'] == individual_address]
        if len(matches) > 1:
            raise ValueError(t("Ambiguous individual address."))
        return matches[0] if matches else None

    def expected_tables(self, address: str) -> DeviceTables:
        return expected_tables(self._raw, address)

    def has_device(self, address: str) -> bool:
        return address in self._raw["devices"]

    def project_application_version(self, address: str) -> tuple[int, int] | None:
        """(application number, version) the project assigns to a device, from its application id like M-0083_A-0137-20-7EB2."""
        application = self._raw["devices"].get(address, {}).get("application") or ""
        fields = application.partition("_A-")[2].split("-")
        try:
            return int(fields[0], 16), int(fields[1], 16)
        except (IndexError, ValueError):
            return None

    def table_capacity(self, address: str) -> Raw | None:
        """Maximum table sizes the device's application declares, or None if the import did not record them."""
        return self._raw["devices"].get(address, {}).get("table_capacity")

    def object_by_number(self, device: str, number: int) -> ObjectInfo | None:
        return self._by_number.get((device, number))

    def group_range_options(self) -> list[Raw]:
        """Middle groups ("1/1") with a readable label, for choosing where a new address goes."""
        options = []
        for main_key, main in self._raw["group_ranges"].items():
            for middle_key, middle in main.get("group_ranges", {}).items():
                options.append({"key": middle_key, "label": f"{main['name']} › {middle['name']} ({middle_key})"})
        return options

    @property
    def dpt_mapping(self) -> dict[str, Raw]:
        return {a: ga["dpt"] for a, ga in self._raw["group_addresses"].items() if ga.get("dpt")}

    def is_actuator(self, address: str) -> bool:
        return bool(_ACTUATOR.search(self._raw["devices"].get(address, {}).get("hardware_name", "")))

    def device_name(self, address: str) -> str:
        return self._raw["devices"].get(address, {}).get("name", "")

    def device_summaries(self) -> list[Raw]:
        return [self._summary(ia, d) for ia, d in self._raw["devices"].items()]

    def _summary(self, address: str, device: Raw) -> Raw:
        return {
            "id": address,
            "address": device["individual_address"],
            "profile_name": device["profile_name"],
            "profile_problem": copy.deepcopy(device.get("profile_problem")),
            "name": device["name"],
            "manufacturer": device["manufacturer_name"],
            "hardware": device["hardware_name"],
            "location": list(self._locations.get(address, ())),
            "space_id": self._space_ids.get(address),
            "identity_only": is_identity_only(device),
            "serial_known": isinstance(device.get("knx_serial_number"), str) and bool(device.get("knx_identity")),
        }

    def device_detail(self, address: str, text_values: TextValues | None = None) -> Raw | None:
        device = self._raw["devices"].get(address)
        if device is None:
            return None
        objects = sorted((self.objects[i] for i in device["communication_object_ids"]), key=lambda o: o.number)
        return {
            **self._summary(address, device),
            "order_number": device["order_number"],
            "flag_changes": pending_flag_changes(self._raw, address),
            **({'knx_serial_number': device['knx_serial_number'],
                'knx_identity': copy.deepcopy(device.get('knx_identity'))} if device.get('knx_serial_number') else {}),
            "objects": [{**self._object_dict(o, text_values),
                         "flags": copy.deepcopy(self._raw["communication_objects"][o.id]["flags"])} for o in objects],
        }

    def device_configuration_identity(self, address: str) -> Raw:
        """A snapshot for invalidating configuration proposals after project changes."""
        return {**copy.deepcopy(self._raw["devices"][address]),
                'communication_flags': {key: copy.deepcopy(self._raw['communication_objects'][key]['flags'])
                                        for key in self._raw['devices'][address]['communication_object_ids']}}

    @staticmethod
    def _object_dict(obj: ObjectInfo, text_values: TextValues | None = None) -> Raw:
        """`text_values`: object id -> value of its ETS text parameter. Without one `{{0}}` takes its inline default."""
        value = (text_values or {}).get(obj.id)
        obj = replace(obj, text=fill_text_parameter(obj.text, value), function=fill_text_parameter(obj.function, value))
        return {
            "id": obj.id,
            "number": obj.number,
            "text": obj.text,
            "function": obj.function,
            "label": obj.label,
            "dpts": list(obj.dpts),
            "sends": obj.sends,
            "receives": obj.receives,
            "group_addresses": list(obj.group_addresses),
        }

    def object_list(self, text_values: TextValues | None = None) -> list[Raw]:
        return [self._object_entry(o, text_values) for o in self.objects.values()]

    def _object_entry(self, obj: ObjectInfo, text_values: TextValues | None = None) -> Raw:
        flags = self._raw["communication_objects"][obj.id]["flags"]
        return {
            **self._object_dict(obj, text_values),
            # The editor of dummy devices shows value type and directions; the server alone maps them (dummies.py).
            **(describe_dummy_object(list(obj.dpts), flags) if self.is_dummy(obj.device) else {}),
            "flags": copy.deepcopy(flags),
            "device": obj.device,
            "device_name": obj.device_name,
            "device_kind": "actuator" if self.is_actuator(obj.device) else "sensor",
            "location": list(obj.location),
            "links": [{"address": a, "name": self.group_addresses[a].name} for a in obj.group_addresses],
        }

    def group_address_list(self) -> list[Raw]:
        return [asdict(ga) for ga in self.group_addresses.values()]

    def reactions(self, address: str, exclude_device: str | None = None) -> list[Raw]:
        ga = self.group_addresses.get(address)
        if ga is None:
            return []
        return [asdict(p) for p in ga.receivers if p.device != exclude_device]
