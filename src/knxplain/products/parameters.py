"""Typed manufacturer parameter descriptions and visibility for a hypothetical configuration.

Values come from the product database and explicit overrides, never from the bus.
Unsupported parameter types remain visible but cannot be edited.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.etree.ElementTree import Element

from knxplain.i18n import t
from knxplain.products.application import Application, _child, _children, _fill, _local_name

Row = dict[str, Any]
MAX_TEXT_BITS = 1048575  # upper SizeInBit limit of TypeText in KNXSchema.xsd


def _type_info(node: Element | None) -> Row:
    if node is None or len(node) != 1:
        return {"kind": "unsupported"}
    definition = node[0]
    name = _local_name(definition.tag)
    if name == "TypeRestriction" and definition.get("Base") == "Value":
        options = [{"value": e.get("Value", ""), "text": e.get("Text", e.get("Value", ""))}
                   for e in _children(definition, "Enumeration")]
        return {"kind": "enum", "options": options} if options else {"kind": "unsupported"}
    if name == "TypeNumber" and definition.get("Type") in {"unsignedInt", "signedInt"}:
        try:
            bits = int(definition.get("SizeInBit", "0"))
            if not 1 <= bits <= 64:
                return {"kind": "unsupported"}
            signed = definition.get("Type") == "signedInt"
            low = -(1 << (bits - 1)) if signed else 0
            high = (1 << (bits - (1 if signed else 0))) - 1
            low = max(low, int(definition.get("minInclusive", str(low))))
            high = min(high, int(definition.get("maxInclusive", str(high))))
        except ValueError:
            return {"kind": "unsupported"}
        return {"kind": "integer", "min": str(low), "max": str(high)}
    if name == "TypeFloat" and definition.get("Encoding") in {"DPT 9", "IEEE-754 Single"}:
        try:
            low = Decimal(
                definition.get(
                    "minInclusive", "-671088.64" if definition.get("Encoding") == "DPT 9" else "-3.4028234663852886e38"
                )
            )
            high = Decimal(
                definition.get(
                    "maxInclusive", "670433.28" if definition.get("Encoding") == "DPT 9" else "3.4028234663852886e38"
                )
            )
            if not low.is_finite() or not high.is_finite() or low > high:
                return {"kind": "unsupported"}
        except InvalidOperation:
            return {"kind": "unsupported"}
        return {"kind": "float", "encoding": definition.get("Encoding"), "min": str(low), "max": str(high)}
    if name == "TypeTime" and definition.get("Unit") == "Seconds":
        try:
            bits = int(definition.get("SizeInBit", "0"))
            low, high = (
                int(definition.get("minInclusive", "0")),
                int(definition.get("maxInclusive", str((1 << min(bits, 64)) - 1))),
            )
            if not 1 <= bits <= 64 or not 0 <= low <= high < (1 << bits):
                return {"kind": "unsupported"}
        except ValueError:
            return {"kind": "unsupported"}
        return {"kind": "duration", "unit": "s", "min": str(low), "max": str(high)}
    if name == "TypeText":
        try:
            bits = int(definition.get("SizeInBit", "0"))
        except ValueError:
            return {"kind": "unsupported"}
        if not 8 <= bits <= MAX_TEXT_BITS or bits % 8:
            return {"kind": "unsupported"}
        return {"kind": "text", "max_bytes": bits // 8, "pattern": definition.get("Pattern")}
    # Other memory layouts need separate handling before editing.
    return {"kind": "unsupported"}


def _stored_parameter_ids(parameters: Element | None) -> set[str]:
    """Ids of the parameters with device memory: their own Memory or Property, or that of their Union."""
    stored: set[str] = set()
    for node in parameters.iter() if parameters is not None else []:
        tag = _local_name(node.tag)
        if tag not in {"Parameter", "Union"} or (_child(node, "Memory") is None and _child(node, "Property") is None):
            continue
        stored.update(e.get("Id", "") for e in node.iter() if _local_name(e.tag) == "Parameter")
    return stored


STEERING_ATTRIBUTES = ("ParamRefId", "SourceParamRefRef", "TargetParamRefRef")


def _steering_ref_ids(program: Element) -> set[str]:
    """ParameterRef ids that choose, assign or feed a calculation: their value acts beyond their own field."""
    steering = {node.get(name, "") for node in program.iter() for name in STEERING_ATTRIBUTES if node.get(name)}
    for side in (n for n in program.iter() if _local_name(n.tag) in {"LParameters", "RParameters"}):
        steering.update(e.get("RefId", "") for e in side.iter() if e.get("RefId"))
    return steering


def _calculation_inputs(program: Element) -> set[str]:
    """ParameterRef ids that feed a calculation: without memory of their own they still reach the device through derived
    values."""
    inputs: set[str] = set()
    for side in (n for n in program.iter() if _local_name(n.tag) in {"LParameters", "RParameters"}):
        inputs.update(e.get("RefId", "") for e in side.iter() if e.get("RefId"))
    return inputs


def unwritten_parameter_ids(app: Application) -> set[str]:
    """Ids of the fields whose value never reaches device memory (no memory, no calculation): local texts and memoryless
    choices."""
    return {row["id"] for row in describe_parameters(app) if row["written"] is False}


def local_parameter_ids(app: Application) -> set[str]:
    """Ids of the local fields: never programmed, so never expected in the device."""
    return {row["id"] for row in describe_parameters(app) if row["local"]}


ROOT_ID = "general"


def root_label() -> str:
    """The text of the group `ROOT_ID`. Read once per call: it changes with the language, never inside one call."""
    return t("General")


def node_positions(app: Application) -> dict[int, int]:
    """The position of every element of the program in document order: unique, and the same whatever the parameter
    values are.
    Read once per application (the program never changes after loading)."""
    cached = getattr(app, "_node_positions", None)
    if cached is None:
        cached = {id(element): position for position, element in enumerate(app.program.iter())}
        app._node_positions = cached
    return cached


def node_id(child: Element, parents: tuple[str, ...], positions: dict[int, int], instance: Callable[[str], str]) -> str:
    """The key of a channel, block or module in the tree: its Id in the product file (as instance id inside a module),
    else its
    position in the document below the parent's key. Texts are never keys: they change with the language and with a new
    product version."""
    if child.get("Id"):
        return instance(child.get("Id"))
    return f"pos:{parents[-1] if parents else ROOT_ID}/{positions.get(id(child), -1)}"


def group_title(child: Element, rows: dict[str, Row], instance: Callable[[str], str], arguments: dict[str, str]) -> str:
    """The text a channel or block adds to the path: its Text, a named channel's Name, else the text of its
    parameter."""
    title = child.get("Text") or ""
    if _local_name(child.tag) == "Channel" and not title and child.get("Name") not in {None, "Generic"}:
        title = child.get("Name", "")
    ref = rows.get(instance(child.get("ParamRefId", "")))
    if ref is not None and not title:
        title = ref["text"]
    return re.sub(r"\{\{.*?\}\}", "", _fill(title, arguments)).strip(": ")


def describe_parameters(
    app: Application, overrides: dict[str, str] | None = None, *, baseline: dict[str, str] | None = None
) -> list[Row]:
    """Describe scalar and module parameters with visibility under defaults + overrides."""
    overrides = overrides or {}
    baseline = baseline or {}
    main_static = _child(app.program, "Static")
    global_types = {e.get("Id"): e for e in _children(_child(main_static, "ParameterTypes"), "ParameterType")}
    steering, calculated = _steering_ref_ids(app.program), _calculation_inputs(app.program)
    rows: dict[str, Row] = {}
    root = root_label()

    def add_scope(
        static: Element | None,
        instance=lambda key: key,
        group: str | None = None,
        arguments=None,
        ids: tuple[str, ...] = (),
    ) -> None:
        group = group or root
        arguments = arguments or {}
        types = {
            **global_types,
            **{e.get("Id"): e for e in _children(_child(static, "ParameterTypes"), "ParameterType")},
        }
        parameters = {
            e.get("Id"): e
            for e in (_child(static, "Parameters").iter() if _child(static, "Parameters") is not None else [])
            if _local_name(e.tag) == "Parameter"
        }
        stored = _stored_parameter_ids(_child(static, "Parameters"))
        for ref in _children(_child(static, "ParameterRefs"), "ParameterRef"):
            base = parameters.get(ref.get("RefId"))
            if base is None:
                continue
            key = instance(ref.get("Id", ""))
            access = ref.get("Access", base.get("Access", "ReadWrite"))
            info = _type_info(types.get(base.get("ParameterType")))
            default = ref.get("Value", base.get("Value"))
            stored_here = base.get("Id") in stored
            rows[key] = {
                "id": key,
                "text": _fill(ref.get("Text", base.get("Text", base.get("Name", ""))), arguments),
                "name": base.get("Name", ""),
                "group": group,
                "default": default,
                "group_ids": list(ids) or [ROOT_ID],
                "group_labels": [group] if ids else [root],
                "value": overrides.get(key, baseline.get(key, default)),
                "device_value": baseline.get(key),
                "visible": False,
                "access": access,
                "editable": access == "ReadWrite"
                and info["kind"] in {"integer", "enum", "duration", "float", "text"}
                and default is not None,
                "proposed": key in overrides,
                **info,
                "local": info["kind"] == "text" and not stored_here and ref.get("Id") not in steering,
                "written": stored_here or ref.get("Id") in calculated,
            }

    add_scope(main_static)
    definitions = {e.get("Id"): e for e in _children(_child(app.program, "ModuleDefs"), "ModuleDef")}
    dynamic = _child(app.program, "Dynamic")
    modules = {
        e.get("Id"): e for e in (dynamic.iter() if dynamic is not None else []) if _local_name(e.tag) == "Module"
    }
    for module_id, module in modules.items():
        definition = definitions.get(module.get("RefId"))
        if definition is None:
            continue
        arguments = {e.get("Id"): e.get("Name") for e in _children(_child(definition, "Arguments"), "Argument")}
        values = {
            arguments.get(e.get("RefId")): e.get("Value", "")
            for e in module
            if _local_name(e.tag) in {"TextArg", "NumericArg"}
        }
        add_scope(_child(definition, "Static"),
                  lambda key, d=definition.get("Id"), m=module_id: app.instance_id(d, m, key),
                  t("Module {id}", id=module_id.split("_")[-1]), values, (module_id,))

    positions = node_positions(app)

    def walk(
        node: Element | None,
        values: dict[str, str],
        instance=lambda key: key,
        group: str | None = None,
        arguments=None,
        ids: tuple[str, ...] = (),
        labels: tuple[str, ...] = (),
    ) -> None:
        group = group or root
        arguments = arguments or {}
        for child in node if node is not None else []:
            name = _local_name(child.tag)
            if child.get("Access") == "None":
                continue
            if name == "choose":
                walk(app._select(child, values), values, instance, group, arguments, ids, labels)
            elif name == "Assign":
                app._assign(child, values)
            elif name == "ParameterRefRef":
                row = rows.get(instance(child.get("RefId", "")))
                if row is not None:
                    row["visible"] = row["access"] != "None"
                    row["group"] = group
                    row["group_ids"], row["group_labels"] = list(ids) or [ROOT_ID], list(labels) or [root]
                    if child.get("Access") == "Read":
                        row["editable"] = False
            elif name == "Module":
                module_id = child.get("Id", "")
                definition = definitions.get(child.get("RefId"))
                if definition is not None:
                    def transform(key, definition=definition, module_id=module_id):
                        return app.instance_id(definition.get("Id", ""), module_id, key)
                    defaults = {
                        ref.get("Id"): rows[transform(ref.get("Id"))]["value"]
                        for ref in _children(_child(_child(definition, "Static"), "ParameterRefs"), "ParameterRef")
                        if transform(ref.get("Id")) in rows
                    }
                    argument_names = {
                        e.get("Id"): e.get("Name") for e in _children(_child(definition, "Arguments"), "Argument")
                    }
                    named = {
                        argument_names.get(e.get("RefId")): e.get("Value", "")
                        for e in child
                        if _local_name(e.tag) in {"NumericArg", "TextArg"}
                    }
                    module_name = child.get("Name")
                    steps = (
                        ((node_id(child, ids, positions, instance),), (module_name,)) if module_name else (ids, labels)
                    )
                    walk(_child(definition, "Dynamic"), defaults, transform, module_name or group, named, *steps)
            else:
                title = group_title(child, rows, instance, arguments)
                next_group, next_ids, next_labels = group, ids, labels
                if title and title != group:
                    next_group = title if group == root else f"{group} › {title}"
                    next_ids, next_labels = (*ids, node_id(child, ids, positions, instance)), (*labels, title)
                walk(child, values, instance, next_group, arguments, next_ids, next_labels)

    walk(dynamic, {**app.defaults, **baseline, **overrides})
    return list(rows.values())


def validate_parameters(
    app: Application, values: dict[str, str], *, baseline: dict[str, str] | None = None
) -> list[Row]:
    rows = describe_parameters(app, values, baseline=baseline)
    by_id = {r["id"]: r for r in rows}
    for key, value in values.items():
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError(t("Parameter values must be short strings (at most 64 characters)."))
        row = by_id.get(key)
        if row is None:
            raise ValueError(t("An unknown parameter was chosen."))
        if not row["visible"] or not row["editable"]:
            raise ValueError(
                t("{label}: this parameter cannot be edited in the chosen configuration.", label=row["text"] or key)
            )
        if row["kind"] == "enum" and value not in {o["value"] for o in row["options"]}:
            raise ValueError(t("{label}: invalid choice.", label=row["text"]))
        if row["kind"] in {"integer", "duration"}:
            if not re.fullmatch(r"-?(0|[1-9][0-9]*)", value) or not int(row["min"]) <= int(value) <= int(row["max"]):
                raise ValueError(
                    t(
                        "{label}: a whole number from {low} to {high} is expected.",
                        label=row["text"],
                        low=row["min"],
                        high=row["max"],
                    )
                )
        if row['kind'] == 'float':
            try:
                number = Decimal(value)
                valid = number.is_finite() and Decimal(row['min']) <= number <= Decimal(row['max'])
            except InvalidOperation: valid = False
            if not valid: raise ValueError(t("Invalid floating point value or value range."))
        if row['kind'] == 'text':
            if '\0' in value or len(value) > row['max_bytes']:
                raise ValueError(t("The text exceeds the parameter range or contains null characters."))
            if row.get('pattern'):
                try: valid = re.fullmatch(row['pattern'], value) is not None
                except re.error as error: raise ValueError(t("Unsupported parameter text pattern.")) from error
                if not valid: raise ValueError(t("The text does not match the manufacturer pattern."))
    return rows
