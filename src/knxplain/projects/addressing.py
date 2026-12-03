"""Fixed trade/area/function-block contract and pure reservation validation."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from knxplain.i18n import t
from knxplain.projects.function_templates import templates
from knxplain.projects.custom_addresses import checked_address, checked_dpt

SCHEME = "trade-area-function"
FIRST_CONSUMER = 10
LAST_CONSUMER = 249


class AddressRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AddressArea(AddressRecord):
    space_id: str
    middle: int = Field(ge=0, le=6)


class AddressingConfig(AddressRecord):
    scheme: Literal["trade-area-function"] = SCHEME
    version: Literal[1] = 1
    areas: dict[str, AddressArea] = Field(default_factory=dict)


class RoleBinding(AddressRecord):
    address: str
    objects: list[str]
    dpt: str | None = None
    custom_address: bool = False


class FunctionUnit(AddressRecord):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=200)
    template_id: str
    template_version: Literal[1] = 1
    trade: int = Field(ge=0, le=31)
    room_id: str | None
    area_id: str | None
    scope: Literal["area", "central"] = "area"
    # "adopted": the function owns addresses it found in the devices. It has no block and never changes an address.
    origin: Literal["planned", "adopted"] = "planned"
    base: int | None = Field(default=None, ge=10, le=240, multiple_of=10)
    size: int | None = Field(default=None, ge=10, multiple_of=10)
    roles: dict[str, RoleBinding]

    @model_validator(mode="after")
    def complete_block(self):
        if self.origin == "adopted":
            if self.base is not None or self.size is not None or self.scope != "area" or self.area_id is not None:
                raise ValueError(t("An adopted function has no address block."))
            if not self.roles or any(not binding.custom_address for binding in self.roles.values()):
                raise ValueError(t("An adopted function keeps its own addresses."))
            return self
        if self.base is None or self.size is None:
            raise ValueError(t("A planned function lacks its address block."))
        if self.base + self.size - 1 > LAST_CONSUMER:
            raise ValueError(t("A complete function block must lie within 10–249."))
        return self


def is_adopted(unit: dict) -> bool:
    return unit.get("origin") == "adopted"


def space_index(raw: dict) -> dict[str, dict]:
    result = {}

    def visit(spaces: dict, ancestors: tuple[str, ...], path: tuple[str, ...]):
        for name, space in spaces.items():
            sid = space.get("identifier")
            here = (*path, name)
            if sid:
                result[sid] = {"id": sid, "name": name, "type": space["type"],
                               "ancestors": ancestors, "path": list(here)}
            visit(space.get("spaces", {}), (*ancestors, sid) if sid else ancestors, here)

    visit(raw.get("locations", {}), (), ())
    return result


def consumer_area(spaces: dict, room_id: str, requested: str | None = None) -> str:
    room = spaces.get(room_id)
    if room is None or room["type"] not in {"Room", "Corridor", "Stairway"}:
        raise ValueError(t("Please choose the room of the consumer."))
    candidates = [sid for sid in room["ancestors"] if spaces[sid]["type"] in {"Floor", "BuildingPart"}]
    if requested:
        if requested not in candidates:
            raise ValueError(t("The chosen area does not contain the consumer room."))
        return requested
    floors = [sid for sid in candidates if spaces[sid]["type"] == "Floor"]
    if floors:
        return floors[-1]
    if candidates:
        return candidates[-1]
    raise ValueError(t("The room lacks a floor or a building area."))


def dpt_matches(actual: str, expected: str) -> bool:
    """A declared generic main type may be narrowed; a conflicting subtype may not."""
    return actual == expected or ("." not in actual and actual == expected.split(".")[0])


def object_dpt_fits(label: str, dpt: str, origin: str = "planned") -> bool:
    """An adopted function keeps what works in the devices: there the group address decides the type, and an object of the same
    main type fits."""
    return dpt_matches(label, dpt) or (origin == "adopted" and label.split(".")[0] == dpt.split(".")[0])


def _validate_role_dpt(raw: dict, address: str, binding: RoleBinding, role) -> None:
    effective_dpt = checked_dpt(binding.dpt) if binding.dpt is not None else role.dpt
    main, sub = map(int, effective_dpt.split("."))
    if raw["group_addresses"][address].get("dpt") != {"main": main, "sub": sub}:
        raise ValueError(t("The datapoint type does not fit the function role."))


def _validate_bindings(raw: dict, unit: FunctionUnit, template) -> None:
    definitions = {r.id: r for r in template.roles}
    if set(unit.roles) - set(definitions) or any(r.required and r.id not in unit.roles for r in template.roles):
        raise ValueError(t("The function holds unknown roles or lacks required roles."))
    area = raw.get("addressing", {}).get("areas", {}).get(unit.area_id)
    middle = None if unit.origin == "adopted" else 7 if unit.scope == "central" else area["middle"]
    unbound = all(not binding.objects for binding in unit.roles.values())
    if unbound and any(not definitions[role_id].required for role_id in unit.roles):
        raise ValueError(t("A function without devices has only its required roles."))
    seen_objects = set()
    for role_id, binding in unit.roles.items():
        role = definitions[role_id]
        address = checked_address(binding.address)
        if binding.custom_address:
            expected_address = address
        else:
            expected_address = f"{unit.trade}/{middle}/{unit.base + role.offset}"
        if address != expected_address or address not in raw["group_addresses"]:
            raise ValueError(t("Role address is not at its intended block position."))
        if unbound:
            _validate_role_dpt(raw, address, binding, role)
            continue
        if not binding.objects or len(set(binding.objects)) != len(binding.objects):
            raise ValueError(t("Roles need unique communication objects."))
        if seen_objects.intersection(binding.objects):
            raise ValueError(t("A communication object may have only one role within a function."))
        seen_objects.update(binding.objects)
        dpt = raw["group_addresses"][address].get("dpt")
        effective_dpt = checked_dpt(binding.dpt) if binding.dpt is not None else role.dpt
        main, sub = map(int, effective_dpt.split("."))
        if dpt != {"main": main, "sub": sub}:
            raise ValueError(t("The datapoint type does not fit the function role."))
        eligible = False
        unavailable = False
        for oid in binding.objects:
            obj = raw["communication_objects"].get(oid)
            if obj is None or address not in obj.get("group_address_links", []):
                raise ValueError(t("The role link is missing in the project."))
            if raw["devices"].get(obj.get("device_id"), {}).get("profile_problem"):
                unavailable = True
                continue
            flags = obj.get("flags", {})
            if not flags.get("communication") or not (flags.get("transmit") or flags.get("write")):
                raise ValueError(t("The communication object has no fitting communication direction."))
            eligible |= bool(flags.get("write" if role.direction == "command" else "transmit"))
            declared = obj.get("dpts") or []
            labels = [str(d["main"]) + (f".{d['sub']:03d}" if d.get("sub") is not None else "") for d in declared]
            if labels and not any(object_dpt_fits(label, effective_dpt, unit.origin) for label in labels):
                raise ValueError(t("The object data type does not fit the function role."))
        if not eligible and not unavailable:
            raise ValueError(t("Commands need a receiver, feedback needs a sender."))


def validate_addressing(raw: dict[str, Any]) -> None:
    config = AddressingConfig.model_validate(raw.get("addressing", {}))
    units = {key: FunctionUnit.model_validate(value) for key, value in raw.get("function_units", {}).items()}
    spaces = space_index(raw)
    slots = set()
    for key, area in config.areas.items():
        if (key != area.space_id or key not in spaces or spaces[key]["type"] not in {"Floor", "BuildingPart"}
                or area.middle in slots):
            raise ValueError(t("Address areas must refer to unique floors or building areas."))
        slots.add(area.middle)
    intervals: dict[tuple[int, int], list[tuple[int, int, set[str]]]] = {}
    role_addresses: set[str] = set()
    for key, unit in units.items():
        template = templates().get(unit.template_id)
        if key != unit.id or template is None or (unit.origin == "planned" and unit.size != template.block_size):
            raise ValueError(t("Invalid function unit or block size of the function template."))
        if not unit.name.strip():
            raise ValueError(t("A function needs a name."))
        if unit.origin == "adopted":
            _validate_adopted(raw, unit, template, spaces, role_addresses)
            continue
        if unit.scope == "central":
            if unit.area_id is not None or unit.room_id is not None:
                raise ValueError(t("Cross-area functions have no single consumer room."))
            middle = 7
        else:
            if unit.area_id not in config.areas or not unit.room_id:
                raise ValueError(t("The function lacks its address area or consumer room."))
            consumer_area(spaces, unit.room_id, unit.area_id)
            middle = config.areas[unit.area_id].middle
        entries = intervals.setdefault((unit.trade, middle), [])
        end = unit.base + unit.size - 1
        if any(unit.base <= old_end and start <= end for start, old_end, _ in entries):
            raise ValueError(t("Reserved function blocks overlap."))
        _validate_bindings(raw, unit, template)
        owned = {binding.address for binding in unit.roles.values()}
        if len(owned) != len(unit.roles) or role_addresses.intersection(owned):
            raise ValueError(t("A group address may belong to only one function role."))
        role_addresses.update(owned)
        prefix = f"{unit.trade}/{middle}/"
        if any(a not in owned and a.startswith(prefix) and unit.base <= int(a.split("/")[2]) <= end
               and group.get("reservation_override") != unit.id
               for a, group in raw["group_addresses"].items()):
            raise ValueError(t("A foreign group address takes a reserved function block."))
        entries.append((unit.base, end, owned))


def _validate_adopted(raw: dict, unit: FunctionUnit, template, spaces: dict, role_addresses: set[str]) -> None:
    """Room optional, no block: only the bindings and the single ownership of every address are checked."""
    if unit.room_id is not None and spaces.get(unit.room_id, {}).get("type") not in {"Room", "Corridor", "Stairway"}:
        raise ValueError(t("The room of the adopted function is missing in the project."))
    _validate_bindings(raw, unit, template)
    owned = {binding.address for binding in unit.roles.values()}
    if len(owned) != len(unit.roles) or role_addresses.intersection(owned):
        raise ValueError(t("A group address may belong to only one function role."))
    role_addresses.update(owned)


def free_ten_blocks(raw: dict, trade: int, middle: int) -> set[int]:
    """Adopted functions reserve nothing: their addresses count as taken like every other group address."""
    prefix = f"{trade}/{middle}/"
    occupied = {int(a.split("/")[2]) for a in raw.get("group_addresses", {}) if a.startswith(prefix)}
    for unit in raw.get("function_units", {}).values():
        if is_adopted(unit):
            continue
        area = raw.get("addressing", {}).get("areas", {}).get(unit["area_id"])
        unit_middle = 7 if unit["scope"] == "central" else area["middle"]
        if unit["trade"] == trade and unit_middle == middle:
            occupied.update(range(unit["base"], unit["base"] + unit["size"]))
    return {base for base in range(FIRST_CONSUMER, LAST_CONSUMER, 10)
            if not occupied.intersection(range(base, base + 10))}


def allocate_block(raw: dict, trade: int, middle: int, size: int) -> tuple[int, int]:
    """Return the lowest free complete block and remaining free ten-address blocks."""
    if (type(size) is not int or size < 10 or size % 10 or type(trade) is not int or not 0 <= trade <= 31
            or type(middle) is not int or not 0 <= middle <= 7):
        raise ValueError(t("Invalid address area or block: at least ten addresses in steps of ten."))
    free_tens = free_ten_blocks(raw, trade, middle)
    for base in sorted(free_tens):
        if base + size - 1 <= LAST_CONSUMER and all(part in free_tens for part in range(base, base + size, 10)):
            return base, len(free_tens) - size // 10
    raise ValueError(t("In the area {trade}/{middle} no contiguous block of {size} addresses is free. Please split the area.",
                       trade=trade, middle=middle, size=size))
