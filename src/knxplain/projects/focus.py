"""Focus graph of the planning board "Fokus": one function unit with its direct neighbours, senders left, receivers right.

The function is a project function unit (`function_units`, ids of `GET /api/functions`). Its neighbours are the communication
objects that sit on one of the group addresses of its roles. They are read from the links of the project model, not from
the stored role bindings, so an object linked later through the connection preview shows up too.

`focus_graph` answers `{center, senders, receivers, hidden, depth, candidates, candidates_total}`:

- `center`: `id`, `name`, `sub` (template and room), `kind` ("function"), `addresses` (`[{address, label, direction}]`, one per
  role, `direction` is the role direction of the template: "command" or "status" = the feedback address).
- node of `senders` / `receivers`: `id` (object id), `name` (device), `sub` (object), `address` (its address(es) in the
  function), `role` (their role labels), `kind` ("sensor" or "actuator", like `object_list`), `also`.
- `also`: at depth 2 the other addresses of the object, `[{address, name, function_id, function_name, neighbours, others}]`.
  `function_id`/`function_name` name the function unit that owns the address ("" if none). `neighbours` are the neighbours of
  the neighbour on that address, `[{id, name, sub}]`: other objects only (not the node itself, not an object that is a node of
  this graph), without duplicates, sorted like the matrix axes, at most `MAX_NEIGHBOURS` per address and `MAX_NEIGHBOUR_TOTAL`
  per answer. `others` counts the objects on that address that are left out of `neighbours` (the "und N weitere" of the view).
  At depth 1 `also` is always `[]`.
- `hidden`: links (object, group address) of the whole project that the view does not show: the unit links of the nodes, at
  depth 2 also the links of the other addresses and of the listed neighbours count as shown.
- `candidates`: free objects (no address yet) that can be added, `senders` and `receivers` like the columns of the matrix
  (`id`, `name`, `sub`, `room`, `tag`), at most `MAX_CANDIDATES` each, taken AFTER the text filter `q`. `candidates_total` has
  the counts of all candidates that pass the filter. `q` is a case-insensitive, umlaut-folding substring filter over device
  name, object text and room path (at most `MAX_FILTER` characters, else `ValueError`). A candidate is linked with
  `partner_of_senders` (a receiver of the function) or `partner_of_receivers` (a sender) by the connection preview, which makes
  it join the FIRST address of that partner, so the partner must have an address of the function as its first address. The
  partner is the first (sorted) neighbour with a COMMAND address first; only if none has, a neighbour with the status address
  first (the view finds its direction in `center.addresses` and warns). Both are `None` if no neighbour on that side qualifies. For a function with several roles only the address of that partner is
  reachable; the other roles are linked in the matrix.

A neighbour stands on the side of its flags. An object that both sends and receives goes by its role: a status role makes it
a sender, otherwise an object of an actuator device is a receiver and every other one a sender (the matrix splits by device).
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

from knxplain.i18n import t
from knxplain.projects.addressing import space_index
from knxplain.projects.function_groups import defined_trades
from knxplain.projects.function_templates import templates, trades
# Private helpers of the sibling modules on purpose, like matrix.py does: making them public is a later cleanup.
from knxplain.projects.matrix import POSSIBLE, _cell, _col, _sorted
from knxplain.projects.model import ObjectInfo, ProjectModel

MAX_CANDIDATES = 50
MAX_FILTER = 80
MAX_NEIGHBOURS = 5
MAX_NEIGHBOUR_TOTAL = 50
Roles = dict[str, tuple[str, str]]  # address -> (role label, role direction)


@dataclass(frozen=True)
class _Scope:
    """What the node builders share: the model, the unit's addresses, who sits on them, the owners and the depth-2 name budget."""
    model: ProjectModel
    members: dict[str, list[str]]
    roles: Roles
    owners: dict[str, dict]
    depth: int
    budget: list[int]


def _fold(text: str) -> str:
    """Lower case without accents: "Küche" -> "kuche", "Straße" -> "strasse" (the idea of foldText in palette.js)."""
    plain = unicodedata.normalize("NFD", text.replace("ß", "ss").replace("ẞ", "SS"))  # i18n-ok: folding rule
    return "".join(char for char in plain if not unicodedata.combining(char)).lower()


def _checked_filter(q: str) -> str:
    needle = " ".join(q.split()) if isinstance(q, str) else ""
    if len(needle) > MAX_FILTER:
        raise ValueError(t("The filter may be at most {count} characters long.", count=MAX_FILTER))
    return _fold(needle)


def _roles(unit: dict) -> Roles:
    template = templates().get(unit["template_id"])
    defined = {role.id: role for role in template.roles} if template else {}
    found: Roles = {}
    for role_id, binding in unit["roles"].items():
        role = defined.get(role_id)
        found[binding["address"]] = (role.label if role else role_id, role.direction if role else "command")
    return found


def _members(model: ProjectModel, roles: Roles) -> dict[str, list[str]]:
    """Object id -> the addresses of the function it sits on, in the order of the roles."""
    found: dict[str, list[str]] = {}
    for address in roles:
        group = model.group_addresses.get(address)
        for participant in group.participants if group else ():
            found.setdefault(participant.object_id, []).append(address)
    return found


def _is_sender(model: ProjectModel, obj: ObjectInfo, directions: set[str]) -> bool:
    if obj.sends != obj.receives:
        return obj.sends
    return "status" in directions or not model.is_actuator(obj.device)


def _split(model: ProjectModel, members: dict[str, list[str]], roles: Roles) -> tuple[list[ObjectInfo], list[ObjectInfo]]:
    senders, receivers = [], []
    for object_id, addresses in members.items():
        obj = model.objects[object_id]
        (senders if _is_sender(model, obj, {roles[a][1] for a in addresses}) else receivers).append(obj)
    return _sorted(senders), _sorted(receivers)


def _others_on(scope: _Scope, obj: ObjectInfo, address: str) -> tuple[list[dict[str, str]], int]:
    """The neighbours of `obj` on `address` within the name budget, and how many more there are."""
    ids = dict.fromkeys(p.object_id for p in scope.model.group_addresses[address].participants)
    rest = _sorted([scope.model.objects[i] for i in ids if i != obj.id and i not in scope.members])
    take = rest[:max(0, min(MAX_NEIGHBOURS, scope.budget[0]))]
    scope.budget[0] -= len(take)
    return [{"id": o.id, "name": o.device_name, "sub": o.label} for o in take], len(rest) - len(take)


def _also(scope: _Scope, obj: ObjectInfo) -> list[dict[str, Any]]:
    found = []
    for address in obj.group_addresses:
        if address in scope.members[obj.id]:
            continue
        owner = scope.owners.get(address, {})
        names, left = _others_on(scope, obj, address)
        found.append({"address": address, "name": scope.model.group_addresses[address].name, "function_id": owner.get("id", ""),
                      "function_name": owner.get("name", ""), "neighbours": names, "others": left})
    return found


def _node(scope: _Scope, obj: ObjectInfo) -> dict[str, Any]:
    mine, roles = scope.members[obj.id], scope.roles
    return {"id": obj.id, "name": obj.device_name, "sub": obj.label, "address": ", ".join(mine),
            "role": ", ".join(dict.fromkeys(roles[a][0] for a in mine)),
            "kind": "actuator" if scope.model.is_actuator(obj.device) else "sensor",
            "also": _also(scope, obj) if scope.depth == 2 else []}


def _center(raw: dict, unit: dict, roles: Roles) -> dict[str, Any]:
    template = templates().get(unit["template_id"])
    room = space_index(raw).get(unit["room_id"] or "")
    where = " › ".join(room["path"]) if room else t("Cross-area")
    return {"id": unit["id"], "name": unit["name"], "sub": f"{template.name if template else unit['template_id']} · {where}",
            "room": " › ".join(room["path"]) if room else "", "trade": defined_trades(raw).get(unit.get("trade")) or trades().get(unit.get("trade"), ""), "kind": "function", "addresses": [{"address": address, "label": label, "direction": direction}
                                              for address, (label, direction) in roles.items()]}


def _hidden(model: ProjectModel, nodes: list[dict], members: dict[str, list[str]]) -> int:
    """Links of the project minus those on screen. A set of (object, address): a link shown twice counts once."""
    shown = set()
    for node in nodes:
        shown.update((node["id"], address) for address in members[node["id"]])
        for entry in node["also"]:
            shown.add((node["id"], entry["address"]))
            shown.update((other["id"], entry["address"]) for other in entry["neighbours"])
    return max(0, sum(len(o.group_addresses) for o in model.objects.values()) - len(shown))


def _anchor(objects: list[ObjectInfo], roles: Roles) -> ObjectInfo | None:
    """A neighbour whose first address is one of the function: `plan_link` joins a new object to exactly that address.
    Command addresses come first: a new sender drives, a new receiver listens to the command address, neither belongs on the
    feedback (status) address. Only if no neighbour has a command address first, a status one is the fallback (the center marks
    its direction, so the view can warn)."""
    fits = [o for o in objects if o.group_addresses and o.group_addresses[0] in roles]
    return next((o for o in fits if roles[o.group_addresses[0]][1] != "status"), fits[0] if fits else None)


def _matches(obj: ObjectInfo, needle: str) -> bool:
    return needle in _fold(f"{obj.device_name} {obj.label} {' › '.join(obj.location)}")


def _free(model: ProjectModel, actuators: bool, needle: str) -> list[ObjectInfo]:
    """Objects without any address on sensor devices (senders) or actuator devices (receivers), like the matrix axes.
    The text filter runs first: `_cell` only sees the objects that pass it."""
    return _sorted([o for o in model.objects.values() if not o.group_addresses and model.is_actuator(o.device) == actuators
                    and _matches(o, needle)])


def _candidates(model: ProjectModel, senders: list[ObjectInfo], receivers: list[ObjectInfo], roles: Roles, needle: str) -> dict[str, Any]:
    memo: dict = {}
    to_receiver, to_sender = _anchor(receivers, roles), _anchor(senders, roles)
    new_senders = [o for o in _free(model, False, needle) if to_receiver and _cell(model, o, to_receiver, memo)[0] == POSSIBLE]
    new_receivers = [o for o in _free(model, True, needle) if to_sender and _cell(model, to_sender, o, memo)[0] == POSSIBLE]
    return {"candidates": {"senders": [_col(o) for o in new_senders[:MAX_CANDIDATES]],
                           "receivers": [_col(o) for o in new_receivers[:MAX_CANDIDATES]],
                           "partner_of_senders": to_receiver.id if to_receiver else None,
                           "partner_of_receivers": to_sender.id if to_sender else None},
            "candidates_total": {"senders": len(new_senders), "receivers": len(new_receivers)}}


def focus_graph(model: ProjectModel, function_id: str, depth: int, q: str = "") -> dict[str, Any]:
    """Graph of one function unit. `ValueError` for a depth other than 1 or 2 or a filter over `MAX_FILTER` characters,
    `LookupError` for an unknown function."""
    if type(depth) is not int or depth not in (1, 2):
        raise ValueError(t("The depth must be 1 or 2."))
    needle = _checked_filter(q)
    raw = model.project_data()
    unit = raw.get("function_units", {}).get(function_id)
    if unit is None:
        raise LookupError(t("This function does not exist."))
    roles = _roles(unit)
    members = _members(model, roles)
    owners = {binding["address"]: other for other in raw["function_units"].values() for binding in other["roles"].values()}
    scope = _Scope(model, members, roles, owners, depth, [MAX_NEIGHBOUR_TOTAL])
    senders, receivers = _split(model, members, roles)
    left, right = ([_node(scope, o) for o in side] for side in (senders, receivers))
    return {"center": _center(raw, unit, roles), "senders": left, "receivers": right, "depth": depth,
            "hidden": _hidden(model, left + right, members), **_candidates(model, senders, receivers, roles, needle)}
