"""Changes a person makes to the project by hand: rename, move to a room, remove. Pure functions on project data.

Each function returns a changed copy and messages for the user, and raises EditError with a text to show
if the change makes no sense. Nothing here touches a device or a file.
"""
from __future__ import annotations

import copy
from typing import Any

from knxplain.i18n import t, t_plural

Raw = dict[str, Any]
MAX_NAME_LENGTH = 120


class EditError(ValueError):
    """The change is not valid. The message is meant for the user."""


class NotFound(EditError):
    """The thing to change does not exist in the project."""


def _clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise EditError(t("The name must not be empty."))
    if len(cleaned) > MAX_NAME_LENGTH:
        raise EditError(t("The name may be at most {count} characters long.", count=MAX_NAME_LENGTH))
    return cleaned


def _require_device(raw: Raw, address: str) -> Raw:
    device = raw["devices"].get(address)
    if device is None:
        raise NotFound(t("The device {address} does not exist in the project.", address=address))
    return device


def rename_device(raw: Raw, address: str, name: str) -> tuple[Raw, list[str]]:
    new = copy.deepcopy(raw)
    device = _require_device(new, address)
    cleaned = _clean_name(name)
    old, device["name"] = device["name"], cleaned
    return new, [t("{address}: name changed from “{old}” to “{new}”", address=device['individual_address'], old=old, new=cleaned)]


def rename_group_address(raw: Raw, address: str, name: str) -> tuple[Raw, list[str]]:
    new = copy.deepcopy(raw)
    group = new["group_addresses"].get(address)
    if group is None:
        raise NotFound(t("The group address {address} does not exist in the project.", address=address))
    cleaned = _clean_name(name)
    old, group["name"] = group["name"], cleaned
    return new, [t("{address}: name changed from “{old}” to “{new}”", address=address, old=old, new=cleaned)]


def _find_space(spaces: Raw, identifier: str, path: tuple[str, ...] = ()) -> tuple[Raw, tuple[str, ...]] | None:
    for name, space in spaces.items():
        here = (*path, name)
        if space.get("identifier") == identifier:
            return space, here
        found = _find_space(space["spaces"], identifier, here)
        if found is not None:
            return found
    return None


def _unassign(spaces: Raw, address: str) -> None:
    for space in spaces.values():
        if address in space["devices"]:
            space["devices"].remove(address)
        _unassign(space["spaces"], address)


def move_device(raw: Raw, address: str, space_id: str | None) -> tuple[Raw, list[str]]:
    """Assign a device to a room or other space of the building, or to none (space_id None)."""
    new = copy.deepcopy(raw)
    device = _require_device(new, address)
    target = None
    if space_id is not None:
        target = _find_space(new["locations"], space_id)
        if target is None:
            raise NotFound(t("This room does not exist in the project."))
    _unassign(new["locations"], address)
    if target is None:
        return new, [t("{address}: no longer assigned to a room", address=device['individual_address'])]
    space, path = target
    space["devices"].append(address)
    return new, [t("{address}: assigned to the room {room}", address=device['individual_address'], room=" › ".join(path[1:] or path))]


def remove_device(raw: Raw, address: str) -> tuple[Raw, list[str]]:
    """Remove a device with its objects and links. Group addresses stay, even if nobody uses them afterwards."""
    new = copy.deepcopy(raw)
    device = _require_device(new, address)
    removed = set(device["communication_object_ids"])
    dependent = [unit["name"] for unit in new.get("function_units", {}).values()
                 if any(removed.intersection(binding["objects"]) for binding in unit["roles"].values())]
    if dependent:
        raise EditError(t("The device belongs to these functions: {names}. Remove them first in the Functions view.",
                          names=", ".join(dependent)))
    affected: list[str] = []
    for group_address, group in new["group_addresses"].items():
        if removed & set(group["communication_object_ids"]):
            group["communication_object_ids"] = [o for o in group["communication_object_ids"] if o not in removed]
            affected.append(group_address)
    for object_id in removed:
        new["communication_objects"].pop(object_id, None)
    _unassign(new["locations"], address)
    del new["devices"][address]
    messages = [t_plural("{address}: “{name}” with {count} object removed from the project",
                         "{address}: “{name}” with {count} objects removed from the project", len(removed),
                         address=device['individual_address'], name=device['name'])]
    unused = [a for a in affected if not new["group_addresses"][a]["communication_object_ids"]]
    if unused:
        messages.append(t_plural("{count} group address has no participant any more: {addresses}",
                                 "{count} group addresses have no participant any more: {addresses}", len(unused),
                                 addresses=", ".join(sorted(unused))))
    return new, messages
