"""Proposals for functions from the links found in the devices, and their adoption. Pure: no I/O, no address changes."""
from __future__ import annotations

import copy
import hashlib
import re
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from knxplain.i18n import t, t_plural
from knxplain.projects.addressing import RoleBinding, dpt_matches, object_dpt_fits, space_index
from knxplain.projects.custom_addresses import digest
from knxplain.projects.editing import EditError
from knxplain.projects.function_templates import FunctionTemplate, Role, templates
from knxplain.projects.model import GroupAddress, ProjectModel, clean_text

Raw = dict[str, Any]
ROOM_TYPES = {"Room", "Corridor", "Stairway"}
SHUTTER = re.compile(r"rollladen|rolladen|shutter|jalousie|blind|beschattung", re.IGNORECASE)  # i18n-ok: matches hardware names
SHADING_TRADE = 2


def _stale() -> str:
    return t("The project changed. Please reload the proposals.")


class StaleAdoption(EditError):
    """The proposals were made for another project state."""


@dataclass(frozen=True)
class AdoptionProposal:
    key: str
    name: str
    template_id: str
    trade: int
    room_id: str | None
    roles: dict[str, RoleBinding]
    device: str

    def to_dict(self) -> Raw:
        return {**asdict(self), "roles": {role: binding.model_dump() for role, binding in self.roles.items()}}


@dataclass(frozen=True)
class ExistingLink:
    address: str
    space_id: str | None
    participants: tuple[str, ...]

    def to_dict(self) -> Raw:
        return {**asdict(self), "participants": list(self.participants)}


def project_digest(raw: Raw) -> str:
    return digest(raw)


def owned_addresses(raw: Raw) -> set[str]:
    return {binding["address"] for unit in raw.get("function_units", {}).values() for binding in unit["roles"].values()}


def _address_order(address: str) -> tuple:
    parts = address.split("/")
    return tuple(int(p) if p.isdigit() else 0 for p in parts), address


def _channel(model: ProjectModel, oid: str) -> tuple[str, str]:
    obj = model.objects[oid]
    return obj.device, clean_text(obj.text)


def _channels(model: ProjectModel, raw: Raw, owned: set[str]) -> dict[tuple[str, str], list[GroupAddress]]:
    """Free addresses with an actuator object, grouped by (actuator device, channel text of the object). A channel that has a
    function already gets no second one: its other addresses stay existing links."""
    served = {_channel(model, oid) for unit in raw.get("function_units", {}).values() for binding in unit["roles"].values()
              for oid in binding["objects"] if oid in model.objects and model.is_actuator(model.objects[oid].device)}
    channels: dict[tuple[str, str], list[GroupAddress]] = {}
    for address in sorted(model.group_addresses, key=_address_order):
        ga = model.group_addresses[address]
        if address in owned:
            continue
        actor = next((p for p in ga.participants if model.is_actuator(p.device)), None)
        channel = _channel(model, actor.object_id) if actor is not None else None
        if channel is not None and channel not in served:
            channels.setdefault(channel, []).append(ga)
    return channels


def _usable(raw: Raw, model: ProjectModel, oid: str, role: Role) -> bool:
    flags = raw["communication_objects"][oid].get("flags", {})
    dpts = model.objects[oid].dpts
    return (bool(flags.get("communication")) and bool(flags.get("transmit") or flags.get("write"))
            and (not dpts or any(object_dpt_fits(d, role.dpt, "adopted") for d in dpts)))


def _binding(raw: Raw, model: ProjectModel, ga: GroupAddress, role: Role, channel: tuple[str, str], used: set[str]) -> RoleBinding | None:
    """The role binding of one address, or None if the type or the direction of the actuator object does not fit."""
    if not ga.dpt or "." not in ga.dpt or not dpt_matches(ga.dpt, role.dpt):
        return None
    # The channel object itself must fit: a placeholder address can carry the type of the button, not of the actuator.
    own = [p for p in ga.participants if (p.device, clean_text(p.object_text)) == channel and _usable(raw, model, p.object_id, role)]
    if role.direction == "status" and not any(p.sends and not p.receives for p in own):
        return None
    if role.direction == "command" and not any(p.receives for p in own):
        return None
    objects = [p.object_id for p in ga.participants if p.object_id not in used and _usable(raw, model, p.object_id, role)]
    flags = [raw["communication_objects"][oid]["flags"] for oid in objects]
    if not any(f.get("write" if role.direction == "command" else "transmit") for f in flags):
        return None
    return RoleBinding(address=ga.address, objects=objects, dpt=role.dpt, custom_address=True)


def _assign(raw: Raw, model: ProjectModel, template: FunctionTemplate, addresses: list[GroupAddress],
            channel: tuple[str, str]) -> dict[str, RoleBinding]:
    roles: dict[str, RoleBinding] = {}
    used: set[str] = set()
    for ga in addresses:
        for role in template.roles:
            binding = None if role.id in roles else _binding(raw, model, ga, role, channel, used)
            if binding is not None:
                roles[role.id] = binding
                used.update(binding.objects)
                break
    return roles


def _is_shutter(raw: Raw, device: str) -> bool:
    return bool(SHUTTER.search(raw["devices"].get(device, {}).get("hardware_name", "")))


def _best_template(raw: Raw, model: ProjectModel, addresses: list[GroupAddress], channel) -> tuple[FunctionTemplate, dict] | None:
    """The template whose required roles fit and that covers the most addresses. A tie keeps the earlier template. A shutter
    actuator only gets shading templates: its objects often declare no type, then the button alone would decide."""
    best = None
    shutter = _is_shutter(raw, channel[0])
    for template in templates().values():
        if template.default_scope != "area" or (shutter and template.trade != SHADING_TRADE):
            continue
        if any(not role.dpt for role in template.roles):  # "Messwert auslesen" would fit every leftover value: never proposed
            continue
        roles = _assign(raw, model, template, addresses, channel)
        if all(role.id in roles for role in template.roles if role.required) and (best is None or len(roles) > len(best[1])):
            best = (template, roles)
    return best


def _room(model: ProjectModel, spaces: dict, ga: GroupAddress, device_spaces: dict[str, str | None]) -> str | None:
    """The room of the senders that are no actuators, if they all stand in one room. Never a guess."""
    rooms = {device_spaces.get(p.device) for p in ga.participants if p.sends and not model.is_actuator(p.device)}
    room = rooms.pop() if len(rooms) == 1 else None
    return room if spaces.get(room, {}).get("type") in ROOM_TYPES else None


def _key(roles: dict[str, RoleBinding]) -> str:
    return hashlib.sha256("|".join(sorted(b.address for b in roles.values())).encode()).hexdigest()[:16]


def _proposal(model, spaces, device_spaces, channel, template, roles) -> AdoptionProposal:
    required = next(roles[r.id] for r in template.roles if r.required)
    room = _room(model, spaces, model.group_addresses[required.address], device_spaces)
    device, text = channel
    name = f"{template.name} {spaces[room]['name']}" if room else " ".join(filter(None, (template.name, model.device_name(device), text)))
    return AdoptionProposal(key=_key(roles), name=name, template_id=template.id, trade=template.allowed_trades[0],
                            room_id=room, roles=roles, device=device)


def _unique_names(proposals: list[AdoptionProposal]) -> list[AdoptionProposal]:
    """Two proposals of the same kind in one room get a number: "Licht schalten Küche 2"."""
    seen: dict[str, int] = {}
    result = []
    for proposal in proposals:
        seen[proposal.name] = seen.get(proposal.name, 0) + 1
        count = seen[proposal.name]
        result.append(proposal if count == 1 else AdoptionProposal(**{**proposal.__dict__, "name": f"{proposal.name} {count}"}))
    return result


def propose_adoptions(model: ProjectModel) -> tuple[list[AdoptionProposal], list[ExistingLink]]:
    raw = model.project_data()
    owned = owned_addresses(raw)
    spaces = space_index(raw)
    device_spaces = {d["id"]: d["space_id"] for d in model.device_summaries()}
    proposals, taken = [], set()
    for channel, addresses in _channels(model, raw, owned).items():
        best = _best_template(raw, model, addresses, channel)
        if best is not None:
            proposals.append(_proposal(model, spaces, device_spaces, channel, *best))
            taken.update(b.address for b in best[1].values())
    path = lambda p: " › ".join(spaces[p.room_id]["path"]) if p.room_id else ""  # noqa: E731
    proposals.sort(key=lambda p: (p.room_id is None, path(p), p.name, p.key))
    links = []
    for address in sorted(model.group_addresses, key=_address_order):
        ga = model.group_addresses[address]
        if address in owned or address in taken or not ga.participants:
            continue
        devices = tuple(dict.fromkeys(p.device for p in ga.participants))
        links.append(ExistingLink(address=address, space_id=device_spaces.get(devices[0]), participants=devices))
    return _unique_names(proposals), links


def _unit(proposal: AdoptionProposal, pick: Raw, spaces: dict) -> Raw:
    name = " ".join(str(pick.get("name") or proposal.name).split())
    if not name or len(name) > 120:
        raise EditError(t("Please give a name of at most 120 characters."))
    room = pick.get("room_id", proposal.room_id) or None
    if room is not None and spaces.get(room, {}).get("type") not in ROOM_TYPES:
        raise EditError(t("Please choose a room of the project."))
    return {"id": uuid.uuid5(uuid.NAMESPACE_URL, "knxplain:adopted:" + proposal.key).hex, "name": name,
            "template_id": proposal.template_id, "template_version": 1, "trade": proposal.trade, "room_id": room,
            "area_id": None, "scope": "area", "origin": "adopted", "base": None, "size": None,
            "roles": {role: binding.model_dump() for role, binding in proposal.roles.items()}}


def adopt(raw: Raw, accepted: list[Raw], digest_value: str) -> tuple[Raw, list[str]]:
    """The accepted proposals become adopted functions. No group address, link or device changes."""
    if digest_value != project_digest(raw):
        raise StaleAdoption(_stale())
    if not accepted:
        raise EditError(t("Please choose at least one proposal."))
    proposals = {p.key: p for p in propose_adoptions(ProjectModel(raw))[0]}
    result = copy.deepcopy(raw)
    units = result.setdefault("function_units", {})
    spaces = space_index(raw)
    names = []
    for pick in accepted:
        proposal = proposals.get(pick.get("key"))
        if proposal is None:
            raise StaleAdoption(_stale())
        unit = _unit(proposal, pick, spaces)
        if unit["id"] not in units:
            units[unit["id"]] = unit
            names.append(unit["name"])
    ProjectModel(result)
    return result, [t_plural("{count} function adopted: {names}", "{count} functions adopted: {names}", len(names), names=", ".join(names))]
