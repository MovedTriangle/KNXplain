"""Local communication-object flag edits; never writes a device or a load image."""
from __future__ import annotations

import copy

from knxplain.i18n import t
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.format import META_KEY

FLAG_KEYS = frozenset({'communication', 'read', 'write', 'transmit', 'update', 'read_on_init'})
_CHANGES = 'communication_flag_changes'


def _flag_names() -> dict[str, str]:
    return {'communication': t("Communication"), 'read': t("Read"), 'write': t("Write"), 'transmit': t("Transmit"),
            'update': t("Update"), 'read_on_init': t("Read on init")}


class FlagConflict(EditError):
    """The displayed flags no longer match the stored project."""


def pending_flag_changes(raw, device_id):
    objects = raw['devices'][device_id]['communication_object_ids']
    bases = raw.get(META_KEY, {}).get('settings', {}).get(_CHANGES, {})
    return {key: {'before': copy.deepcopy(bases[key]),
                  'requested': copy.deepcopy(raw['communication_objects'][key]['flags'])}
            for key in objects if key in bases and bases[key] != raw['communication_objects'][key]['flags']}


def settings_update(raw, current):
    """The `meta_update` for ProjectStore.save: the `current` project settings with only the flag changes of `raw`.

    A plain save keeps the stored settings, and a copy of all settings taken earlier could undo a setting changed
    meanwhile, so everything except the flag changes comes from `current` (call under the edit lock)."""
    settings = {key: copy.deepcopy(value) for key, value in current.items() if key != _CHANGES}
    changes = raw.get(META_KEY, {}).get('settings', {}).get(_CHANGES)
    if changes:
        settings[_CHANGES] = copy.deepcopy(changes)
    return {'settings': settings} if settings or current else {}


def _device_view(captured, current, fixed, linked, reset_unlinked):
    """The flags the device reports, as far as the mask stores them; fixed flags keep the project value.

    A mask that resets unlinked objects clears their communication flag. That is no setting of the
    user, so an unlinked object keeps the project value of it. Without that rule a device False is real."""
    if type(captured) is not dict or set(captured) != FLAG_KEYS:
        return None
    kept = set(fixed) | ({'communication'} if reset_unlinked and not linked else set())
    return {key: current[key] if key in kept else captured[key] for key in FLAG_KEYS}


def _follow_device(bases, object_id, entry, device):
    """Update one object; returns the German note, or None when nothing the user must know changed."""
    pending = object_id in bases and bases[object_id] != entry['flags']
    if pending and device != entry['flags']:
        moved = bases[object_id] != device
        bases[object_id] = device
        return t("Object {number}: the device state is the new base of the flag change.", number=entry['number']) if moved else None
    bases.pop(object_id, None)
    if device == entry['flags']:
        return t("Object {number}: the flag change arrived in the device.", number=entry['number']) if pending else None
    entry['flags'] = device
    return t("Object {number}: flags taken over from the device.", number=entry['number'])


def reconcile_flag_changes(raw, device_id, captured, fixed=frozenset(), reset_unlinked=True):
    """Make the project flags of a device follow a new reading. Returns the project and German notes.

    `captured` maps object numbers to the flags of the reading's object table. The device wins: an object without a
    pending change takes its flags. A pending change gets the device flags as its new base and vanishes when the
    project flags already equal them (the draft is fulfilled). Objects the reading does not hold stay as they are.
    """
    new = copy.deepcopy(raw)
    bases = copy.deepcopy(raw.get(META_KEY, {}).get('settings', {}).get(_CHANGES, {}))
    notes = []
    for object_id in new['devices'][device_id]['communication_object_ids']:
        entry = new['communication_objects'][object_id]
        device = _device_view(captured.get(entry['number']), entry['flags'], fixed, entry['group_address_links'], reset_unlinked)
        note = None if device is None else _follow_device(bases, object_id, entry, device)
        notes += [note] if note else []
    if new == raw and bases == raw.get(META_KEY, {}).get('settings', {}).get(_CHANGES, {}):
        return raw, notes
    settings = new.setdefault(META_KEY, {}).setdefault('settings', {})
    settings.pop(_CHANGES, None)
    if bases:
        settings[_CHANGES] = bases
    return new, notes


def set_object_flags(raw, device_id, object_id, flags, expected, fixed=frozenset()):
    """`fixed` names flags the device's mask does not take from the project (table_formats.fixed_flags)."""
    device = raw['devices'].get(device_id)
    if device is None or object_id not in device['communication_object_ids']:
        raise NotFound(t("This communication object does not belong to the chosen device."))
    for values in (flags, expected):
        if set(values) != FLAG_KEYS or any(type(value) is not bool for value in values.values()):
            raise EditError(t("All six communication flags must be given as true or false."))
    current = raw['communication_objects'][object_id]['flags']
    if current != expected:
        raise FlagConflict(t("The flags changed in the meantime. Reload the object list and check again."))
    locked = sorted(_flag_names()[key] for key in fixed if flags[key] != current[key])
    if locked:
        raise EditError(t("The mask of this device does not store {flags}; the device value stays.", flags=", ".join(locked)))
    new = copy.deepcopy(raw)
    settings = new.setdefault(META_KEY, {}).setdefault('settings', {})
    bases = settings.setdefault(_CHANGES, {})
    for removed in set(bases) - new['communication_objects'].keys():
        bases.pop(removed)
    if flags != current:
        bases.setdefault(object_id, copy.deepcopy(current))
    new['communication_objects'][object_id]['flags'] = copy.deepcopy(flags)
    if bases.get(object_id) == flags:
        bases.pop(object_id)
    if not bases:
        settings.pop(_CHANGES, None)
    return new, [t("Object {number}: communication flags saved in the project; no transfer to the device.",
                   number=raw['communication_objects'][object_id]['number'])]
