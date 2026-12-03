"""Plan complete logical function units and their group addresses without I/O."""
from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from typing import Any

from knxplain.projects.addressing import (
    AddressingConfig, FunctionUnit, SCHEME, allocate_block, consumer_area,
    dpt_matches, is_adopted, space_index, free_ten_blocks,
)
from knxplain.i18n import t, t_plural
from knxplain.projects.changes import AddFunctionUnit, Change, CreateGroupAddress, LinkObject, RemoveFunctionUnit, RestoreObjectLinkOrder, apply_change, change_to_dict
from knxplain.projects.custom_addresses import checked_address, checked_dpt, digest as _digest, reservation_warning
from knxplain.projects.function_groups import defined_trades
from knxplain.projects.function_templates import template_catalog, templates
from knxplain.projects.model import ProjectModel


@dataclass(frozen=True, slots=True)
class FunctionPlan:
    function: dict[str, Any] | None = None
    addresses: tuple[dict[str, Any], ...] = ()
    reservation: dict[str, Any] | None = None
    preview_token: str = ""
    address: str | None = None
    sender: str = ""
    receiver: str = ""
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    changes: tuple[Change, ...] = ()
    descriptions: tuple[str, ...] = ()
    reservation_warnings: tuple[dict[str, Any], ...] = ()
    address_move: dict[str, Any] | None = None  # an edit into another address area: every address changes

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.changes)


def function_plan_to_dict(plan: FunctionPlan) -> dict:
    return {"kind": "function", "ok": plan.ok, "function": copy.deepcopy(plan.function),
            "addresses": list(plan.addresses), "reservation": copy.deepcopy(plan.reservation),
            "preview_token": plan.preview_token, "address": plan.address,
            "sender": plan.sender, "receiver": plan.receiver,
            "errors": list(plan.errors), "warnings": list(plan.warnings),
            "descriptions": list(plan.descriptions), "changes": [change_to_dict(c) for c in plan.changes],
            "reservation_warnings": list(plan.reservation_warnings),
            **({"address_move": copy.deepcopy(plan.address_move)} if plan.address_move else {})}


def function_catalog(model: ProjectModel) -> dict:
    raw = model.project_data()
    trades = defined_trades(raw)  # every Gewerk of the project is available for every kind of function
    spaces = space_index(raw)
    options = []
    for sid, space in spaces.items():
        area_id = None
        if space["type"] in {"Room", "Corridor", "Stairway"}:
            try:
                area_id = consumer_area(spaces, sid)
            except ValueError:
                pass
        options.append({k: v for k, v in {**space, "area_id": area_id}.items() if k != "ancestors"})
    config = AddressingConfig.model_validate(raw.get("addressing", {}))
    return {"scheme": {"id": SCHEME, "version": 1, "label": t("Trade / floor or area / function block")},
            "trades": [{"id": key, "name": name} for key, name in sorted(trades.items())],
            "templates": [{**template, "allowed_trades": sorted(trades)} for template in template_catalog()], "spaces": options,
            "areas": [{**a.model_dump(), "name": spaces[a.space_id]["name"]} for a in config.areas.values()],
            "functions": list(copy.deepcopy(raw.get("function_units", {})).values())}


def remove_function(raw: dict, function_id: str) -> tuple[dict, list[str]]:
    """Remove local project ownership, links and addresses as one validated edit."""
    from knxplain.projects.editing import NotFound

    result = copy.deepcopy(raw)
    unit = result.get("function_units", {}).get(function_id)
    if unit is None:
        raise NotFound(t("This saved function does not exist. Planned functions are removed in the change list."))
    addresses = {binding["address"] for binding in unit["roles"].values()}
    apply_change(result, RemoveFunctionUnit(function_id))
    ProjectModel(result)
    if is_adopted(unit):
        return result, [t_plural("Function “{name}” dissolved; its {count} group address and links stay.",
                                 "Function “{name}” dissolved; its {count} group addresses and links stay.", len(addresses), name=unit['name'])]
    return result, [t_plural("Function “{name}” with {count} group address and its local links removed; {size} addresses free again.",
                             "Function “{name}” with {count} group addresses and its local links removed; {size} addresses free again.",
                             len(addresses), name=unit['name'], size=unit['size'])]


def plan_function(model: ProjectModel, *, template_id: str, name: str, room_id: str | None = None,
                  area_id: str | None = None, trade: int | None = None, scope: str | None = None,
                  bindings: dict[str, list[str]] | None = None, addresses: dict[str, str] | None = None,
                  dpts: dict[str, str] | None = None, unbound: bool = False) -> FunctionPlan:
    """A new function. `unbound` with no objects at all: block and required role address now, objects later (list import)."""
    try:
        return _plan_function(model, template_id, name, room_id, area_id, trade, scope, bindings or {}, addresses or {}, dpts or {},
                              unbound=unbound)
    except (ValueError, KeyError, TypeError) as error:
        return FunctionPlan(errors=(str(error),))


def plan_function_edit(model: ProjectModel, function_id: str, *, name: str,
                       dpts: dict[str, str] | None = None, addresses: dict[str, str] | None = None,
                       bindings: dict[str, list[str]] | None = None, room_id: str | None = None,
                       bindings_override: dict[str, list[str]] | None = None) -> FunctionPlan:
    """A changed function. `bindings` and `room_id` replace the stored ones; None keeps them."""
    existing = model.project_data().get("function_units", {}).get(function_id)
    if existing is None:
        return FunctionPlan(errors=(t("This function no longer exists."),))
    if is_adopted(existing):
        return _plan_adopted_edit(model, existing, name, dpts or {}, addresses or {}, bindings or {}, room_id)
    try:
        template = templates()[existing["template_id"]]
        definitions = {r.id: r for r in template.roles}
        selected_dpts = {role: binding.get("dpt") or definitions[role].dpt for role, binding in existing["roles"].items()}
        selected_dpts.update(dpts or {})
        selected_addresses = {role: binding["address"] for role, binding in existing["roles"].items()}
        selected_addresses.update(addresses or {})
        current = bindings_override if bindings_override is not None else {
            role: binding["objects"] for role, binding in existing["roles"].items()}
        chosen = {**current, **(bindings or {})}  # per role: a named role is replaced, an empty list drops it
        room = existing["room_id"] if room_id is None else room_id
        area = existing["area_id"]
        if room != existing["room_id"] and existing["scope"] == "area":
            spaces = space_index(model.project_data())
            ancestors = spaces[room]["ancestors"] if room in spaces else []
            area = area if area in ancestors else None  # keep the chosen area while it holds the new room
        return _plan_function(model, existing["template_id"], name, room, area, existing["trade"], existing["scope"],
                              chosen, selected_addresses, selected_dpts, existing, explicit_addresses=addresses or {})
    except (ValueError, KeyError, TypeError) as error:
        return FunctionPlan(errors=(str(error),))


def _plan_adopted_edit(model, existing, name, dpts, addresses, bindings, room_id) -> FunctionPlan:
    """Only the name and the room of an adopted function change. Addresses, types and links stay as the devices have them."""
    roles = existing["roles"]
    if (any(addresses[r] != roles.get(r, {}).get("address") for r in addresses)
            or any(dpts[r] != roles.get(r, {}).get("dpt") for r in dpts)
            or any(list(bindings[r]) != roles.get(r, {}).get("objects") for r in bindings)):
        return FunctionPlan(errors=(t("Adopted functions keep their addresses."),))
    cleaned = " ".join(name.split())
    if not cleaned or len(cleaned) > 120:
        return FunctionPlan(errors=(t("Please give a name of at most 120 characters."),))
    unit = {**copy.deepcopy(existing), "name": cleaned, "room_id": existing["room_id"] if room_id is None else room_id}
    changes = (RemoveFunctionUnit(existing["id"]), AddFunctionUnit(unit, None))
    try:
        model.with_changes(list(changes))
    except (ValueError, KeyError, TypeError) as error:
        return FunctionPlan(errors=(str(error),))
    labels = {role.id: role.label for role in templates()[existing["template_id"]].roles}
    rows = tuple({"role": r, "label": labels.get(r, r), "address": b["address"], "dpt": b.get("dpt"), "objects": list(b["objects"])}
                 for r, b in roles.items())
    return FunctionPlan(function=unit, addresses=rows, preview_token=_digest({"raw": model.project_data(), "unit": unit}),
                        address=rows[0]["address"], changes=changes,
                        descriptions=(t("Adopted function “{name}”", name=cleaned), t("The group addresses stay unchanged.")))


def _area_move(model, spaces, template, existing, area_id, roles):
    """What an edit into another address area changes: every role address and the devices that hold the objects."""
    labels = {role.id: role.label for role in template.roles}
    changed = [{"role": role, "label": labels[role], "old": existing["roles"].get(role, {}).get("address"),
                "new": roles.get(role, {}).get("address")} for role in labels if role in existing["roles"] or role in roles]
    objects = {oid for binding in [*existing["roles"].values(), *roles.values()] for oid in binding["objects"]}
    devices = sorted({oid.split("/", 1)[0] for oid in objects}, key=model.device_name)
    return {"from_area": spaces[existing["area_id"]]["name"], "to_area": spaces[area_id]["name"], "roles": changed,
            "devices": [{"id": device, "name": model.device_name(device)} for device in devices]}


def _refuse_outside_links(model, original, existing, roles):
    """An edit that changes or drops an address must not silently cut objects outside the function from it."""
    own = {oid for binding in existing["roles"].values() for oid in binding["objects"]}
    for role, binding in existing["roles"].items():
        old = binding["address"]
        if roles.get(role, {}).get("address") == old:
            continue
        for oid in original["group_addresses"].get(old, {}).get("communication_object_ids", []):
            if oid not in own:
                obj = model.objects.get(oid)
                label = f"{obj.device_name} – {obj.label}" if obj else oid
                raise ValueError(t("{label} is linked with {address} outside this function. Undo this link first or keep the address.",
                                   label=label, address=old))


def _is_unbound(requested, existing, bindings):
    """No objects at all, and either asked for (import) or kept from a function that had none."""
    had_none = existing is not None and all(not binding["objects"] for binding in existing["roles"].values())
    return (requested or had_none) and all(not objects for objects in bindings.values())


def _sender_dpt(model, objects, label: str) -> str:
    """The data type of a role without a fixed one ("Messwert auslesen"): the first declared type of its first sending object."""
    for oid in objects if isinstance(objects, list) else []:
        obj = model.objects.get(oid) if isinstance(oid, str) else None
        if obj is not None and obj.sends and obj.dpts:
            return obj.dpts[0]
    raise ValueError(t("“{role}”: the data type comes from the sending object. Please choose a sending object with a known data type.",
                       role=label))


def _plan_function(model, template_id, name, room_id, area_id, trade, scope, bindings, addresses_override, dpts_override, existing=None,
                   explicit_addresses=None, unbound=False):
    raw = model.project_data()
    original = copy.deepcopy(raw)
    changes = []
    if existing is not None:
        changes.append(RemoveFunctionUnit(existing["id"]))
        apply_change(raw, changes[-1])
    template = templates().get(template_id)
    if template is None:
        raise ValueError(t("Unknown function template."))
    if scope is None:
        scope = template.default_scope
    cleaned = " ".join(name.split())
    if not cleaned or len(cleaned) > 120:
        raise ValueError(t("Please give a name of at most 120 characters."))
    if raw["info"].get("group_address_style") != "ThreeLevel":
        raise ValueError(t("The automatic scheme uses three-level group addresses."))
    trade = template.trade if trade is None else trade
    # A Gewerk the project defines (a function group, 0 to 31) fits every kind; a function that exists keeps its own even if the group is gone.
    if type(trade) is not int or not 0 <= trade <= 31:
        raise ValueError(t("The trade must have a number from 0 to 31."))
    if trade not in defined_trades(raw) and not (existing is not None and existing["trade"] == trade):
        raise ValueError(t("This trade does not exist in the project. Create it under Project → Trades."))
    config = AddressingConfig.model_validate(raw.get("addressing", {})).model_dump()
    spaces = space_index(raw)
    area = None
    if scope == "central":
        if room_id is not None or area_id is not None:
            raise ValueError(t("Cross-area functions need no single room or area."))
        middle, location = 7, t("Cross-area")
    elif scope == "area":
        area_id = consumer_area(spaces, room_id, area_id)
        area = config["areas"].get(area_id)
        if area is None:
            taken = {a["middle"] for a in config["areas"].values()}
            middle = next((slot for slot in range(7) if slot not in taken), None)
            if middle is None:
                raise ValueError(t("All seven address areas are taken. Please choose an existing area."))
            area = {"space_id": area_id, "middle": middle}
            config["areas"][area_id] = area
        middle = area["middle"]
        location = " › ".join(spaces[room_id]["path"])
    else:
        raise ValueError(t("Unknown function scope."))
    raw["addressing"] = config
    moved = existing is not None and scope == "area" and area_id != existing["area_id"]
    if moved and explicit_addresses:
        raise ValueError(t("A change of the address area assigns new addresses. Change own addresses afterwards in a second step."))
    if moved:
        addresses_override = {}  # the block of the new area decides, custom addresses fall back to its defaults
    if existing is None or moved:
        base, remaining = allocate_block(raw, trade, middle, template.block_size)
    else:
        base = existing["base"]
    role_ids = {r.id for r in template.roles}
    if (set(bindings) | set(addresses_override) | set(dpts_override)) - role_ids:
        raise ValueError(t("Unknown role in the function assignment."))
    warnings, addresses, roles, reservation_warnings = [], [], {}, []
    own_addresses = {binding["address"] for binding in (existing or {}).get("roles", {}).values()}
    seen_objects = set()
    sender, receiver = "", ""
    without_devices = _is_unbound(unbound, existing, bindings)
    for role in template.roles:
        objects = bindings.get(role.id, [])
        if not objects and not (without_devices and role.required):
            if role.required:
                raise ValueError(t("Please choose communication objects for “{role}”.", role=role.label))
            continue
        effective_dpt = checked_dpt(dpts_override.get(role.id) or role.dpt or _sender_dpt(model, objects, role.label))
        if not isinstance(objects, list) or any(not isinstance(oid, str) for oid in objects):
            raise ValueError(t("Roles need a list of object ids."))
        if len(objects) != len(set(objects)) or seen_objects.intersection(objects):
            raise ValueError(t("Communication objects may be assigned only once per function."))
        seen_objects.update(objects)
        compatible = []
        for oid in objects:
            obj = model.objects.get(oid)
            if obj is None:
                raise ValueError(t("A chosen communication object is no longer available."))
            flags = raw["communication_objects"][oid].get("flags", {})
            if not flags.get("communication") or not (obj.receives or obj.sends):
                raise ValueError(t("{object}: no fitting communication direction.", object=obj.label))
            if obj.dpts and not any(dpt_matches(dpt, effective_dpt) for dpt in obj.dpts):
                raise ValueError(t("{object}: data type does not fit “{role}” ({dpt}).", object=obj.label, role=role.label, dpt=effective_dpt))
            if not obj.dpts:
                warnings.append(t("{device} – {object}: data type unknown; {dpt} is intended for “{role}”.",
                                  device=obj.device_name, object=obj.label, role=role.label, dpt=effective_dpt))
            others = [a for a in obj.group_addresses if a not in own_addresses]  # the function's own old addresses go away
            if others:
                warnings.append(t("{device} – {object} is already linked with {addresses}; the new address is added.",
                                  device=obj.device_name, object=obj.label, addresses=", ".join(others)))
            compatible.append(obj)
        if role.direction == "command" and not without_devices and not any(o.receives for o in compatible):
            raise ValueError(t("“{role}” needs at least one receiver.", role=role.label))
        if role.direction == "status" and not without_devices and not any(o.sends for o in compatible):
            raise ValueError(t("“{role}” needs at least one sender.", role=role.label))
        default_address = f"{trade}/{middle}/{base + role.offset}"
        address = checked_address(addresses_override.get(role.id) or default_address)
        previous_binding = (existing or {}).get("roles", {}).get(role.id)
        previous_address = previous_binding["address"] if previous_binding else None
        if address in original["group_addresses"] and address != previous_address:
            raise ValueError(t("The group address {address} is already taken.", address=address))
        if any(a["address"] == address for a in addresses):
            raise ValueError(t("The group address {address} is already used for another role.", address=address))
        warning = reservation_warning(original, address) if addresses_override.get(role.id) and address != previous_address else None
        if warning:
            reservation_warnings.append(warning)
        previous_approval = original["group_addresses"].get(previous_address, {}).get("reservation_override") if address == previous_address else None
        approval = warning["owner_id"] if warning else previous_approval
        main, sub = map(int, effective_dpt.split("."))
        address_name = f"{location} · {cleaned} · {role.label}"
        changes.append(CreateGroupAddress(address, address_name, {"main": main, "sub": sub}, approval))
        changes.extend(LinkObject(oid, address) for oid in objects)
        roles[role.id] = {"address": address, "objects": list(objects), "dpt": effective_dpt,
                          "custom_address": address != default_address}
        addresses.append({"role": role.id, "label": role.label, "address": address, "dpt": effective_dpt, "objects": list(objects)})
        sender = sender or next((o.id for o in compatible if o.sends), "")
        receiver = receiver or next((o.id for o in compatible if o.receives), "")
    if existing is not None:
        _refuse_outside_links(model, original, existing, roles)
    identity = _digest({"raw": original, "template": template_id, "name": cleaned, "room": room_id,
                        "area": area_id, "trade": trade, "scope": scope, "roles": roles})
    unit = FunctionUnit(id=existing["id"] if existing else uuid.uuid5(uuid.NAMESPACE_URL, "knxplain:function:" + identity).hex,
                        name=cleaned, template_id=template_id, trade=trade, room_id=room_id,
                        area_id=area_id, scope=scope, base=base, size=template.block_size, roles=roles).model_dump(exclude={"origin"})
    changes.append(AddFunctionUnit(unit, area))
    if existing is not None:
        replacements = {old["address"]: roles[role]["address"] for role, old in existing["roles"].items() if role in roles}
        for oid, obj in original["communication_objects"].items():
            if any(address in replacements for address in obj["group_address_links"]):
                changes.append(RestoreObjectLinkOrder(oid, [replacements.get(address, address) for address in obj["group_address_links"]]))
    # Validate the whole prospective model before a plan can be added or persisted.
    prospective = model.with_changes(changes)
    remaining = len(free_ten_blocks(prospective.project_data(), trade, middle))
    end = base + template.block_size - 1
    reservation = {"start": f"{trade}/{middle}/{base}", "end": f"{trade}/{middle}/{end}",
                   "size": template.block_size, "remaining_blocks": remaining}
    descriptions = (t("{template} “{name}” in {location}", template=template.name, name=cleaned, location=location),
                    t("Reserve {size} addresses: {start} to {end}", size=template.block_size, start=reservation['start'], end=reservation['end']),
                    *(f"{a['address']} · {a['label']} ({a['dpt']})" for a in addresses),
                    t_plural("{count} complete block of ten still free in this trade and area.",
                             "{count} complete blocks of ten still free in this trade and area.", remaining))
    return FunctionPlan(function=unit, addresses=tuple(addresses), reservation=reservation, preview_token=identity,
                        address=addresses[0]["address"], sender=sender, receiver=receiver,
                        warnings=tuple(warnings), changes=tuple(changes), descriptions=descriptions,
                        reservation_warnings=tuple(reservation_warnings),
                        address_move=_area_move(model, spaces, template, existing, area_id, roles) if moved else None)
