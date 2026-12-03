"""Take over a device into the project from what the device itself reports, described by its product database.

This is the building block for working: the device gives its application and its links,
the .knxprod gives names. Only the local project data is changed, never the device.
"""
from __future__ import annotations

import copy
import uuid
from knxplain.devices.keys import profile_name
from typing import Any

from knxplain.i18n import t
from knxplain.projects.changes import placeholder_group_name
from knxplain.projects.format import META_KEY
from knxplain.products.application import Application, ObjectRef, ProductInfo
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.tables import DeviceTables
from knxplain.devices.objects import active_refs, dpt_dict, fallback_refs, local_key, object_entry

Raw = dict[str, Any]


def _remove_device_objects(raw: Raw, address: str) -> bool:
    """Remove the objects of a device. True if flag changes pending for them had to go with them."""
    old = raw["devices"].get(address)
    if old is None:
        return False
    settings = raw.get(META_KEY, {}).get("settings", {})
    bases = settings.get("communication_flag_changes", {})
    dropped = bool(set(bases) & set(old["communication_object_ids"]))
    for object_id in old["communication_object_ids"]:
        bases.pop(object_id, None)
        raw["communication_objects"].pop(object_id, None)
        for group in raw["group_addresses"].values():
            if object_id in group["communication_object_ids"]:
                group["communication_object_ids"].remove(object_id)
    if not bases:
        settings.pop("communication_flag_changes", None)
    return dropped


def _new_group_address(raw: Raw, address: str, ref: ObjectRef) -> None:
    raw["group_addresses"][address] = {
        "name": placeholder_group_name(address),
        "dpt": dpt_dict(ref.datapoint_types[0]) if ref.datapoint_types else None,
        "data_secure": False,
        "communication_object_ids": [],
    }


def _unknown_object_note(number: int, group: str) -> str:
    return t("Object {number} ({group}) is unknown to the application and was skipped", number=number, group=group)


def _new_group_note(group: str) -> str:
    return t(
        "Group address {group} was unknown in the project and was created as “{name}”",
        group=group,
        name=placeholder_group_name(group),
    )


def _replaced_note(old: Raw) -> str:
    return t(
        "Previous entry replaced: {name} ({manufacturer}, {hardware})",
        name=old["name"],
        manufacturer=old["manufacturer_name"],
        hardware=old["hardware_name"],
    )


def _device_links(raw: Raw, identifier: str) -> set[tuple[int, str]]:
    objects = raw["communication_objects"]
    return {
        (objects[object_id]["number"], group)
        for object_id in raw["devices"][identifier]["communication_object_ids"]
        for group in objects[object_id]["group_address_links"]
    }


def _unlink(raw: Raw, identifier: str, number: int, group: str) -> None:
    for object_id in raw["devices"][identifier]["communication_object_ids"]:
        entry = raw["communication_objects"][object_id]
        if entry["number"] == number and group in entry["group_address_links"]:
            entry["group_address_links"].remove(group)
            raw["group_addresses"][group]["communication_object_ids"].remove(object_id)


def sync_links_from_device(raw: Raw, identifier: str, app: Application, values: dict[str, str] | None,
                           links: set[tuple[int, str]]) -> tuple[Raw, list[str]]:
    """Make the project links of a known device equal to the links the device reports. The device wins.

    Objects that carry a device link but are missing in the profile are created, unknown group addresses get a
    placeholder.
    """
    current = _device_links(raw, identifier)
    if current == links:
        return raw, []
    new = copy.deepcopy(raw)
    device = new["devices"][identifier]
    messages: list[str] = []
    for number, group in sorted(current - links):
        _unlink(new, identifier, number, group)
    wanted, fallback = active_refs(app, values, {number for number, _ in links}), fallback_refs(app)
    by_number = {new["communication_objects"][oid]["number"]: oid for oid in device["communication_object_ids"]}
    for number, group in sorted(links - current):
        object_id = by_number.get(number)
        if object_id is None:
            ref = wanted.get(number) or fallback.get(number)
            if ref is None:
                messages.append(_unknown_object_note(number, group))
                continue
            object_id = by_number[number] =f"{identifier}/{local_key(app, ref)}"
            new["communication_objects"][object_id] = object_entry(identifier, ref)
            device["communication_object_ids"].append(object_id)
        if group not in new["group_addresses"]:
            _new_group_address(new, group, fallback.get(number) or wanted[number])
            messages.append(_new_group_note(group))
        new["communication_objects"][object_id]["group_address_links"].append(group)
        new["group_addresses"][group]["communication_object_ids"].append(object_id)
    messages.append(
        t(
            "Links taken over from the device, the device wins: {added} new, {removed} removed",
            added=len(links - current),
            removed=len(current - links),
        )
    )
    return new, messages


def application_prefix(program: ProgramVersion) -> str:
    """The part of an application id that the device itself reports. The hash suffix is known only from the product
    data."""
    return f"M-{program.manufacturer:04X}_A-{program.number:04X}-{program.version:02X}-"


def _device_entry(
    old: Raw | None,
    address: str,
    app: Application | None,
    program: ProgramVersion,
    mask: int,
    manufacturer: str | None,
    product: ProductInfo | None,
    order_info: str,
) -> Raw:
    """Without product data (`app` is None) the entry holds only what the device reports. `product_source` tells
    which."""
    unknown = order_info or t("Unknown product")
    named_by_user = old is not None and old["name"] not in ("", old["hardware_name"])
    product_name = product.product_text if product and product.product_text else (app.name if app else unknown)
    # without a clear product the entry keeps what the project says about the same application
    keep_hardware = old is not None and product is None and app is not None and old.get("application") == app.id
    return {
        "name": old["name"] if named_by_user else product_name,
        "hardware_name": old["hardware_name"]
        if keep_hardware
        else ((product.hardware_name or product.product_text) if product else (app.name if app else unknown)),
        "order_number": old.get("order_number", "") if keep_hardware else (product.order_number if product else ""),
        "manufacturer_name": manufacturer or f"M-{program.manufacturer:04X}",
        "individual_address": address,
        "application": app.id if app else application_prefix(program),
        "product_source": "product" if app else "device",
        "communication_object_ids": [],
        **(
            {"table_capacity": {"address_max": app.address_table_max, "association_max": app.association_table_max}}
            if app
            else {}
        ),
        "adopted_from_device": {
            "mask": f"{mask:#06x}",
            "application_number": program.number,
            "application_version": program.version,
            "order_info": order_info,
        },
    }


def _target(new: Raw, address: str, device_id: str | None) -> tuple[str, Raw | None]:
    """The identifier of the device to describe and its old entry; a new device gets a fresh identifier."""
    from knxplain.devices.keys import require_device_id
    if device_id is not None:
        identifier = require_device_id(device_id)
        old = new['devices'][identifier]
        if old['individual_address'] != address:
            raise ValueError(t("The bus address does not match the chosen device identifier."))
        return identifier, old
    if any(row['individual_address'] == address for row in new['devices'].values()):
        raise ValueError(t("The address is already in use; choose the existing device explicitly by its identifier."))
    return uuid.uuid4().hex, None


def adopt_identity_device(raw: Raw, address: str, *, manufacturer_name: str, hardware_name: str,
                          device_id: str | None = None) -> tuple[Raw, list[str]]:
    """Describe a device without program identity: no application, no objects. Serial and identity are attached by the
    caller."""
    new = copy.deepcopy(raw)
    identifier, old = _target(new, address, device_id)
    messages = []
    if old is not None:
        messages.append(_replaced_note(old))
        _remove_device_objects(new, identifier)
    named_by_user = old is not None and old['name'] not in ('', old['hardware_name'])
    device = {
        'name': old['name'] if named_by_user else hardware_name,
        'hardware_name': hardware_name,
        'order_number': '',
        'manufacturer_name': manufacturer_name,
        'individual_address': address,
        'product_source': 'identity',
        'communication_object_ids': [],
        'device_id': identifier,
    }
    device['profile_name'] = old['profile_name'] if old else profile_name(device, identifier)
    new['devices'][identifier] = device
    return new, messages


def adopt_device(
    raw: Raw,
    address: str,
    *,
    mask: int,
    program: ProgramVersion,
    tables: DeviceTables,
    app: Application | None,
    product: ProductInfo | None = None,
    manufacturer_name: str | None = None,
    order_info: str = "",
    device_id: str | None = None,
    values: dict[str, str] | None = None,
) -> tuple[Raw, list[str]]:
    """Return a copy of the project in which the device is described by what it reports, plus messages for the user."""
    new = copy.deepcopy(raw)
    identifier, old = _target(new, address, device_id)
    messages = []
    if old is not None:
        messages.append(_replaced_note(old))
        if _remove_device_objects(new, identifier):
            messages.append(
                t("Open flag changes of the device were discarded: the objects were taken over from the device again.")
            )
    device = _device_entry(old, address, app, program, mask, manufacturer_name, product, order_info)
    device['device_id'] = identifier
    device['profile_name'] = old['profile_name'] if old else profile_name(device, identifier)
    new['devices'][identifier] = device
    if app is None:
        messages.append(
            t(
                "{name} ({manufacturer}): taken over without manufacturer data, there are no objects and links yet",
                name=device["name"],
                manufacturer=device["manufacturer_name"],
            )
        )
        return new, messages
    # All objects that the parameter values activate (the defaults of the product without values), then the linked ones.
    wanted, fallback = active_refs(app, values, {number for number, _ in tables.links}), fallback_refs(app)
    for number in sorted(wanted):
        object_id = f"{identifier}/{local_key(app, wanted[number])}"
        new["communication_objects"][object_id] = object_entry(identifier, wanted[number])
        device["communication_object_ids"].append(object_id)
    for number, group in sorted(tables.links):
        ref = wanted.get(number) or fallback.get(number)
        if ref is None:
            messages.append(_unknown_object_note(number, group))
            continue
        object_id = f"{identifier}/{local_key(app, ref)}"
        if object_id not in new["communication_objects"]:
            new["communication_objects"][object_id] = object_entry(identifier, ref)
            device["communication_object_ids"].append(object_id)
        if group not in new["group_addresses"]:
            _new_group_address(new, group, ref)
            messages.append(_new_group_note(group))
        new["communication_objects"][object_id]["group_address_links"].append(group)
        new["group_addresses"][group]["communication_object_ids"].append(object_id)
    messages.append(
        t(
            "{name} ({manufacturer}): taken over, objects: {objects}, links: {links}",
            name=device["name"],
            manufacturer=device["manufacturer_name"],
            objects=len(device["communication_object_ids"]),
            links=len(tables.links),
        )
    )
    return new, messages
