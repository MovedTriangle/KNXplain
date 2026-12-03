"""Changes to the building tree: add, rename and remove floors, rooms and what sits inside a room.

Pure functions on project data, like edit.py. A space is a dict entry of its parent, keyed by its name.
Moving a device into a space is `edit.move_device`.
"""
from __future__ import annotations

import copy
from typing import Any

from knxplain.i18n import t, t_plural
from knxplain.projects.editing import EditError, NotFound, _clean_name

Raw = dict[str, Any]
TOP_LEVEL_TYPES = ("Building",)
CHILD_TYPES = {
    "Building": ("BuildingPart", "Floor"),
    "BuildingPart": ("BuildingPart", "Floor", "Stairway"),
    "Floor": ("Room", "Corridor", "Stairway", "DistributionBoard"),
    "Room": ("DistributionBoard",),
    "Corridor": ("DistributionBoard",),
    "Stairway": ("DistributionBoard",),
    "DistributionBoard": (),
}


def space_labels() -> dict[str, str]:
    """The name of each space type in the current language."""
    return {
        "Building": t("Building"), "BuildingPart": t("Building part"), "Floor": t("Floor"), "Room": t("Room"),
        "Corridor": t("Corridor"), "Stairway": t("Stairway"), "DistributionBoard": t("Distribution board"),
    }


def _label(kind: str) -> str:
    return space_labels().get(kind, t("Entry"))


def space_types() -> Raw:
    """What a space may contain, for the UI: the rule lives here only."""
    return {"labels": space_labels(), "top_level": list(TOP_LEVEL_TYPES), "children": {k: list(v) for k, v in CHILD_TYPES.items()}}


def _identifiers(spaces: Raw) -> set[str]:
    found: set[str] = set()
    for space in spaces.values():
        if space.get("identifier"):
            found.add(space["identifier"])
        found |= _identifiers(space["spaces"])
    return found


def _locate(spaces: Raw, identifier: str) -> tuple[Raw, str] | None:
    """The dict that holds the space and the name it is keyed by."""
    for name, space in spaces.items():
        if space.get("identifier") == identifier:
            return spaces, name
        found = _locate(space["spaces"], identifier)
        if found is not None:
            return found
    return None


def _require(spaces: Raw, identifier: str) -> tuple[Raw, str]:
    found = _locate(spaces, identifier)
    if found is None:
        raise NotFound(t("This entry does not exist in the building."))
    return found


def _new_identifier(spaces: Raw) -> str:
    taken, number = _identifiers(spaces), 1
    while f"S-{number}" in taken:
        number += 1
    return f"S-{number}"


def add_space(raw: Raw, parent_id: str | None, name: str, kind: str) -> tuple[Raw, list[str], str]:
    """Add a space below the parent (None: top level). Returns the changed project, messages and the new identifier."""
    new = copy.deepcopy(raw)
    cleaned = _clean_name(name)
    if parent_id is None:
        siblings, allowed, where = new["locations"], TOP_LEVEL_TYPES, t("the top level")
    else:
        holder, key = _require(new["locations"], parent_id)
        parent = holder[key]
        siblings, allowed, where = parent["spaces"], CHILD_TYPES.get(parent["type"], ()), t("“{name}”", name=key)
    if kind not in allowed:
        raise EditError(t("A {kind} cannot lie in {where}.", kind=_label(kind), where=where) if kind in CHILD_TYPES
                        else t("This kind of entry does not exist."))
    if cleaned in siblings:
        raise EditError(t("There already is an entry “{name}” here.", name=cleaned))
    identifier = _new_identifier(new["locations"])
    siblings[cleaned] = {"identifier": identifier, "type": kind, "devices": [], "spaces": {}}
    return new, [t("{kind} “{name}” created", kind=_label(kind), name=cleaned)], identifier


def rename_space(raw: Raw, identifier: str, name: str) -> tuple[Raw, list[str]]:
    new = copy.deepcopy(raw)
    siblings, old = _require(new["locations"], identifier)
    cleaned = _clean_name(name)
    if cleaned == old:
        raise EditError(t("There is nothing to change."))
    if cleaned in siblings:
        raise EditError(t("There already is an entry “{name}” here.", name=cleaned))
    entries = list(siblings.items())
    siblings.clear()
    siblings.update({(cleaned if key == old else key): value for key, value in entries})
    return new, [t("{kind} “{old}” renamed to “{new}”", kind=_label(siblings[cleaned]["type"]), old=old, new=cleaned)]


def move_space(raw: Raw, identifier: str, parent_id: str) -> tuple[Raw, list[str]]:
    """Move a space with its devices and inner spaces below another one (spec Stufe 4). Never into itself or below itself, only
    where its type fits (CHILD_TYPES), never next to a sibling of the same name."""
    new = copy.deepcopy(raw)
    siblings, name = _require(new["locations"], identifier)
    space = siblings[name]
    if parent_id == identifier or parent_id in _identifiers(space["spaces"]):
        raise EditError(t("An entry cannot be moved into itself or into one of its own sub-areas."))
    holder, target_name = _require(new["locations"], parent_id)
    target = holder[target_name]
    if target["spaces"] is siblings:
        raise EditError(t("There is nothing to change."))
    if space["type"] not in CHILD_TYPES.get(target["type"], ()):
        raise EditError(t("A {kind} cannot lie in “{target}”.", kind=_label(space["type"]), target=target_name))
    if name in target["spaces"]:
        raise EditError(t("There already is an entry “{name}” in “{target}”.", name=name, target=target_name))
    target["spaces"][name] = siblings.pop(name)
    return new, [t("{kind} “{name}” moved to “{target}”", kind=_label(space["type"]), name=name, target=target_name)]


def remove_space(raw: Raw, identifier: str) -> tuple[Raw, list[str]]:
    """Remove an empty space. One with devices or inner spaces stays until those are moved or removed."""
    new = copy.deepcopy(raw)
    dependent = [unit["name"] for unit in new.get("function_units", {}).values()
                 if identifier in {unit["room_id"], unit["area_id"]}]
    if dependent:
        raise EditError(t("These functions use this room or area: {names}. Remove them first in the Functions view.",
                          names=", ".join(dependent)))
    if identifier in new.get("addressing", {}).get("areas", {}):
        del new["addressing"]["areas"][identifier]
    siblings, name = _require(new["locations"], identifier)
    space = siblings[name]
    contents = [text for key, text in (("devices", t_plural("{count} device", "{count} devices", len(space["devices"]))),
                                       ("spaces", t_plural("{count} sub-entry", "{count} sub-entries", len(space["spaces"]))))
                if space[key]]
    if contents:
        raise EditError(t("“{name}” is not empty ({contents}). Move the devices and remove the sub-entries first.",
                          name=name, contents=", ".join(contents)))
    del siblings[name]
    return new, [t("{kind} “{name}” removed", kind=_label(space["type"]), name=name)]
