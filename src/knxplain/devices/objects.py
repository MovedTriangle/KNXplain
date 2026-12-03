"""The communication objects of a device, derived from its product data and its parameter values.

The product says which objects an application has and which of them a parameter setting activates. Without a
reading the defaults of the product count. With a reading only the objects that its parameter values certainly
activate count. The text, datapoint types and default flags of an object come from the product too. The objects and
their flags are stored in the device profile, the project keeps only their group links.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from knxplain.i18n import t
from knxplain.products.application import Application, ObjectRef

Raw = dict[str, Any]


def dpt_dict(label: str) -> Raw:
    """A datapoint type label such as `1.001` or `5` as main and sub number."""
    main, _, sub = label.partition(".")
    return {"main": int(main), "sub": int(sub) if sub else None}


def object_entry(identifier: str, ref: ObjectRef, links: list[str] | None = None) -> Raw:
    """An object of a device as the project data holds it. The flags are the defaults the product suggests."""
    return {
        "number": ref.number,
        "text": ref.text,
        "function_text": ref.function_text,
        "dpts": [dpt_dict(label) for label in ref.datapoint_types],
        "flags": {
            "read": False,
            "write": ref.receives,
            "communication": True,
            "update": False,
            "read_on_init": False,
            "transmit": ref.sends,
        },
        "device_id": identifier,
        "group_address_links": list(links or []),
    }


def local_key(app: Application, ref: ObjectRef) -> str:
    return ref.ref_id[len(app.id) + 1 :]


def active_refs(app: Application, values: Mapping[str, str] | None = None,
                links: set[int] | None = None) -> dict[int, ObjectRef]:
    """One reference per object number that the parameter values activate. Defaults of the product without values.

    With values the device-first resolution decides (configuration/activation_resolution.py): manufacturer defaults
    fill parameters without memory location, the linked object numbers `links` of a reading narrow undetermined
    selectors. Only numbers with an active reference appear. The read path always passes the captured links."""
    if values is None:
        return _one_per_number(app, app.visible_object_refs())
    from knxplain.configuration.activation_resolution import resolve_activation
    return _one_per_number(app, _true_refs(resolve_activation(app, dict(values), links)))


def _true_refs(resolved) -> set[str]:
    return {ref for ref, state in resolved.refs.items() if state is True}


def _one_per_number(app: Application, active) -> dict[int, ObjectRef]:
    chosen: dict[int, ObjectRef] = {}
    for ref_id in sorted(active):
        ref = app.object_ref(ref_id)
        if ref is not None and ref.number is not None:
            chosen.setdefault(ref.number, ref)
    return chosen


def fallback_refs(app: Application) -> dict[int, ObjectRef]:
    """One reference per object number, active by default first. For a link to an object that is not active."""
    visible = app.visible_object_refs()
    chosen: dict[int, ObjectRef] = {}
    for ref_id, ref in sorted(app.object_refs().items(), key=lambda item: (item[0] not in visible, item[0])):
        if ref.number is not None:
            chosen.setdefault(ref.number, ref)
    return chosen


def reconcile_objects(raw: Raw, identifier: str, app: Application, values: Mapping[str, str],
                      links: set[int] | None = None) -> tuple[Raw, list[str]]:
    """Bring the objects of a device in line with its parameter values. Returns a changed copy and what changed.

    One device-first resolution with the linked numbers `links` decides per object number: an active number keeps
    its object, whichever reference it was created with, and gets no second one. Newly active numbers with exactly
    one active reference are added without links. An open number (active, but no single active reference) gets no
    new object. Objects of numbers that are no longer active are removed, unless they carry links or the user
    changed their flags. Those stay and are reported.
    """
    from knxplain.configuration.activation_resolution import resolve_activation
    resolved = resolve_activation(app, dict(values), links)
    active = {number for number, state in resolved.numbers.items() if state is True}
    device = raw["devices"][identifier]
    existing = {object_id.split("/", 1)[1]: object_id for object_id in device["communication_object_ids"]}
    present = {raw["communication_objects"][object_id]["number"] for object_id in existing.values()}
    new = copy.deepcopy(raw)
    new_device = new["devices"][identifier]
    messages: list[str] = []
    for number, ref in _one_per_number(app, _true_refs(resolved)).items():
        if number not in present:
            object_id = f"{identifier}/{local_key(app, ref)}"
            new["communication_objects"][object_id] = object_entry(identifier, ref)
            new_device["communication_object_ids"].append(object_id)
            messages.append(
                t("Object {number} ({name}) is now active and was created", number=ref.number, name=ref.text)
            )
    for local, object_id in existing.items():
        if raw["communication_objects"][object_id]["number"] in active:
            continue
        obj = raw["communication_objects"][object_id]
        ref = app.object_ref(f"{app.id}_{local}")
        if obj["group_address_links"] or (ref is not None and obj["flags"] != object_entry(identifier, ref)["flags"]):
            messages.append(
                t(
                    "Object {number} is no longer active by its parameters, but stays because of links or changed "
                    "flags",
                    number=obj["number"],
                )
            )
            continue
        del new["communication_objects"][object_id]
        new_device["communication_object_ids"].remove(object_id)
        messages.append(t("Object {number} is no longer active and was removed", number=obj["number"]))
    return new, messages
