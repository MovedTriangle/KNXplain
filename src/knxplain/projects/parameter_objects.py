"""The communication objects of a channel of a device ("Objekte (automatisch)" of the board "Geräteparameter"). Read only: nothing is
saved and nothing reaches the bus.

The product file puts every communication object into the Dynamic section (`ComObjectRefRef`), inside the same channels, blocks and
`choose` branches as the parameters. This module walks Dynamic with the control flow of `products.parameters.describe_parameters`
(the same values, the same path ids), notes the path ids of every object reference and keeps those whose path starts with the
channel's ids. The project then says, per object number, whether the object exists and on which group addresses it sits. The group
addresses are not made here: they come from the links of the project (the planning view creates them).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from xml.etree.ElementTree import Element

from knxplain.products.application import Application
from knxplain.products.parameters import ROOT_ID, group_title, node_id, node_positions, root_label
from knxplain.projects.parameter_search import checked_group, device_rows

Row = dict[str, Any]
Lookup = Callable[[int], "Row | None"]
_PLACEHOLDER = re.compile(r"\{\{.*?\}\}")


def _tag(node: Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _children(node: Element | None, name: str) -> list[Element]:
    return [child for child in (node if node is not None else []) if _tag(child) == name]


def _child(node: Element | None, name: str) -> Element | None:
    return next(iter(_children(node, name)), None)


def _clean(text: Any) -> str:
    return " ".join(_PLACEHOLDER.sub("", text if isinstance(text, str) else "").split()).strip(": ")


def _placements(app: Application, rows: list[Row]) -> dict[str, list[str]]:
    """Object reference id -> path ids (as `group_ids` of describe_parameters) for every `ComObjectRefRef` the Dynamic section shows
    under the values of the rows. The text `group` is followed only to know when the path grows, exactly as there."""
    by_id = {row["id"]: row for row in rows}
    values = {**app.defaults, **{row["id"]: row["value"] for row in rows if row.get("value") is not None}}
    definitions = {e.get("Id"): e for e in _children(_child(app.program, "ModuleDefs"), "ModuleDef")}
    positions = node_positions(app)
    found: dict[str, list[str]] = {}
    root = root_label()

    def walk(node: Element | None, current: dict[str, str], instance: Callable[[str], str], group: str, arguments: dict[str, str],
             ids: tuple[str, ...]) -> None:
        for child in node if node is not None else []:
            name = _tag(child)
            if child.get("Access") == "None":
                continue
            if name == "choose":
                walk(app._select(child, current), current, instance, group, arguments, ids)
            elif name == "Assign":
                app._assign(child, current)
            elif name == "ComObjectRefRef":
                found[instance(child.get("RefId", ""))] = list(ids) or [ROOT_ID]
            elif name == "ParameterRefRef":
                continue
            elif name == "Module":
                module(child, group, ids, instance)
            else:
                title = group_title(child, by_id, instance, arguments)
                grows = bool(title) and title != group
                walk(child, current, instance, (title if group == root else f"{group} › {title}") if grows else group, arguments,
                     (*ids, node_id(child, ids, positions, instance)) if grows else ids)

    def module(child: Element, group: str, ids: tuple[str, ...], outer: Callable[[str], str]) -> None:
        definition = definitions.get(child.get("RefId"))
        if definition is None:
            return
        module_id = child.get("Id", "")
        def transform(key: str) -> str:
            return app.instance_id(definition.get("Id", ""), module_id, key)
        refs = _children(_child(_child(definition, "Static"), "ParameterRefs"), "ParameterRef")
        defaults = {ref.get("Id"): by_id[transform(ref.get("Id"))]["value"] for ref in refs if transform(ref.get("Id")) in by_id}
        argument_names = {e.get("Id"): e.get("Name") for e in _children(_child(definition, "Arguments"), "Argument")}
        named = {argument_names.get(e.get("RefId")): e.get("Value", "") for e in child if _tag(e) in {"NumericArg", "TextArg"}}
        name = child.get("Name")
        walk(_child(definition, "Dynamic"), defaults, transform, name or group, named, (node_id(child, ids, positions, outer),) if name else ids)

    walk(_child(app.program, "Dynamic"), values, lambda key: key, root, {}, ())
    return found


def channel_objects(app: Application, rows: list[Row], channel: Any, lookup: Lookup) -> list[Row]:
    """The objects of the channel (path ids of a tree node) as `[{number, label, function, present, addresses}]`, sorted by number.
    `lookup(number)` gives the project object `{text, addresses: [{address, name}]}` or None when the project has none (`present`
    False; the label is then the text of the product file). An unknown or empty channel has no objects."""
    parts = checked_group(channel)
    if not parts:
        return []
    found: dict[int, Row] = {}
    for ref_id, ids in _placements(app, rows).items():
        if ids[:len(parts)] != parts:
            continue
        ref = app.object_ref(ref_id)
        if ref is None or ref.number is None or ref.number in found:
            continue
        project = lookup(ref.number)
        found[ref.number] = {"number": ref.number, "label": _clean(project["text"]) if project else _clean(ref.text) or f"Objekt {ref.number}",
                             "function": _clean(ref.function_text), "present": project is not None, "addresses": list(project["addresses"]) if project else []}
    return [found[number] for number in sorted(found)]


def device_channel_objects(configuration: Any, device_id: str, channel: Any) -> Row:
    """`{objects, notes}` of a channel of a device: product data and parameter values as the parameter search shows them (stored reading,
    draft), objects and group addresses from the project including the open plans. ValueError for a channel that is too long."""
    parts = checked_group(channel)
    device = device_rows(configuration, device_id)
    model = configuration.effective_model()

    def lookup(number: int) -> Row | None:
        found = model.object_by_number(device_id, number)
        if found is None:
            return None
        return {"text": found.text, "addresses": [{"address": a, "name": model.group_addresses[a].name if a in model.group_addresses else ""} for a in found.group_addresses]}

    return {"objects": channel_objects(device.app, device.rows, parts, lookup), "notes": device.notes}
