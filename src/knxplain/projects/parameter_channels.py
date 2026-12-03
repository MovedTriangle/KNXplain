"""Intents from the product file and the channel copy of the board "Geräteparameter". Proposals only: nothing is saved, nothing
reaches the bus. A proposal goes to `PUT /api/devices/{address}/configuration` (the configuration draft) when the user takes it.

Channel: the path ids of a tree node of the search (`parameter_search.row_path`, the ids of channel and blocks in the product
file, never their texts). Its parameters are the visible rows whose path ids start with these ids.

Intent: the `.knxprod` has no named presets. The intent of a channel is its driver parameter: the parameter of the innermost
`choose` of the manufacturer's Dynamic section that encloses every other visible parameter of the channel, if that parameter is a
visible, editable enumeration and no choose on it encloses a visible parameter outside the channel (else an option would change
other groups too; candidates are taken in sorted order, the innermost wins). Its options (value and manufacturer text) are the
intents. Placement is evaluated with the
manufacturer logic `describe_parameters` itself uses (`_manufacturer_logic`). No such choose, or one on something other than an
enumeration: no intent (`[]`), nothing is guessed. Applying an intent sets the driver, takes the manufacturer default of every
newly visible editable parameter whose value equals its default (`defaults_applied`) and keeps every visible parameter of the
channel whose value differs from its default (draft or device reading; `kept`, never overwritten).

Copy: a source parameter matches a target parameter of the same definition: the parameter name without a trailing channel index
(`OnDelay_0` ~ `OnDelay_1`; module instances share the name of their definition), exactly one in the target channel, same kind,
same option values, same range. Only values that differ from the target's device value and current value are proposed.
Labels (text parameters) are never copied. "Verzögerungen" are time parameters: kind "duration" (TypeTime of the product file) or a
label containing "Verzögerung", "Zeit", "delay" or "time"; `include_delays=False` leaves them out (listed in `skipped`).

Every proposal is checked with `validate_parameters` together with the saved draft; a refused value is dropped and listed with the
validator's text.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from functools import partial
from typing import Any
from xml.etree.ElementTree import Element

from knxplain.i18n import t, t_plural
from knxplain.products.application import Application
from knxplain.products.parameters import describe_parameters, validate_parameters
from knxplain.projects.parameter_search import changed, checked_group, device_rows, row_label, row_labels, row_path, shown_value

Row = dict[str, Any]
Intent = dict[str, str]
MAX_TARGETS = 64  # target channels of one copy; more than any product in the fixtures has (24)
DELAY_WORDS = re.compile(r"verzögerung|verzoegerung|zeit|delay|time", re.IGNORECASE)  # i18n-ok: matches manufacturer texts
CHANNEL_INDEX = re.compile(r"_\d+$")


def dependent_later_note() -> str:
    return t("Dependent parameters can be copied only after saving and another “Calculate proposal”.")


def _missing_reason() -> str:
    return t("The target channel has no parameter of the same definition.")


def _hidden_reason() -> str:
    return t("is removed from the draft, because the parameter is then hidden.")


def _manufacturer_logic(app: Application) -> tuple[Callable, Callable]:
    """`Application._select` and `Application._assign`: the Choose/When evaluation `describe_parameters` uses (products/parameters.py).
    Private there, and the products package must not change: this is the one place that reaches them, a rename breaks here."""
    return app._select, app._assign


# --- placement: which chooses enclose a parameter -------------------------------------------------------------------

def _tag(node: Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _child(node: Element | None, name: str) -> Element | None:
    return next((child for child in (node if node is not None else []) if _tag(child) == name), None)


def _module_definitions(app: Application) -> dict[str, Element]:
    definitions = _child(app.program, "ModuleDefs")
    return {d.get("Id", ""): d for d in (definitions if definitions is not None else []) if _tag(d) == "ModuleDef"}


def _module_values(definition: Element, transform: Callable[[str], str], values: dict[str, str]) -> dict[str, str]:
    """The values of a module instance at definition level, as `describe_parameters` walks a module (from the rows)."""
    refs = _child(_child(definition, "Static"), "ParameterRefs")
    keys = [ref.get("Id", "") for ref in (refs if refs is not None else [])]
    return {key: values[transform(key)] for key in keys if transform(key) in values}


def _placements(app: Application, rows: list[Row]) -> dict[str, tuple]:
    """For every placed parameter the chooses that enclose it under the values of the rows, outermost first: (parameter id, node).
    Same control flow as the walk of `describe_parameters` (Access None, choose, Assign, ParameterRefRef, Module); groups come
    from the rows, so the titles are not repeated here. The last placement wins, as there."""
    select, assign = _manufacturer_logic(app)
    values = {row["id"]: row["value"] for row in rows if row.get("value") is not None}
    definitions, found = _module_definitions(app), {}

    def walk(node: Element | None, current: dict[str, str], instance: Callable[[str], str], stack: tuple) -> None:
        for child in node if node is not None else []:
            name = _tag(child)
            if child.get("Access") == "None":
                continue
            if name == "choose":
                key = (instance(child.get("ParamRefId", "")), id(child), instance(""))
                walk(select(child, current), current, instance, stack + (key,))
            elif name == "Assign":
                assign(child, current)
            elif name == "ParameterRefRef":
                found[instance(child.get("RefId", ""))] = stack
            elif name == "Module" and child.get("RefId") in definitions:
                definition = definitions[child.get("RefId")]
                transform = partial(app.instance_id, definition.get("Id", ""), child.get("Id", ""))
                walk(_child(definition, "Dynamic"), _module_values(definition, transform, values), transform, stack)
            else:
                walk(child, current, instance, stack)

    walk(_child(app.program, "Dynamic"), {**app.defaults, **values}, lambda key: key, ())
    return found


# --- intents --------------------------------------------------------------------------------------------------------

def _parts(channel: Any) -> list[str]:
    """The path ids of a channel: a list of ids, or one id as text."""
    raw = [channel] if isinstance(channel, str) else channel if isinstance(channel, (list, tuple)) else []
    return [part.strip() for part in raw if isinstance(part, str) and part.strip()]


def _members(rows: list[Row], channel: list[str]) -> list[Row]:
    return [row for row in rows if row.get("visible") is True and row_path(row)[:len(channel)] == channel] if channel else []


def _enclosing(members: list[Row], stacks: dict[str, tuple]) -> str | None:
    """The parameter of the innermost choose that encloses every other visible parameter of the channel, or None."""
    best, depth = None, -1
    for key in sorted({entry[0] for row in members for entry in stacks.get(row["id"], ())}):
        others = [stacks.get(row["id"], ()) for row in members if row["id"] != key]
        if not others or not all(any(entry[0] == key for entry in stack) for stack in others):
            continue
        level = min(next(index for index, entry in enumerate(stack) if entry[0] == key) for stack in others)
        if level > depth:
            best, depth = key, level
    return best


def _offers(row: Row | None) -> bool:
    options = row.get("options") if row is not None else None
    return (row is not None and row.get("kind") == "enum" and row.get("visible") is True and row.get("editable") is True
            and isinstance(options, list) and len(options) > 1)


def _reaches_outside(found: str, rows: list[Row], channel: list[str], stacks: dict[str, tuple]) -> bool:
    """True if a choose on the parameter also encloses a visible parameter outside the channel: then an option would change
    other groups too, and it is no intent of this channel."""
    return any(row.get("visible") is True and row.get("id") != found and row_path(row)[:len(channel)] != channel
               and any(entry[0] == found for entry in stacks.get(row.get("id"), ())) for row in rows)


def _driver(app: Application, rows: list[Row], channel: list[str]) -> Row | None:
    stacks = _placements(app, rows)
    found = _enclosing(_members(rows, channel), stacks)
    if found is None or _reaches_outside(found, rows, channel, stacks):
        return None
    row = next((row for row in rows if row.get("id") == found), None)
    return row if _offers(row) else None


def _options_of(driver: Row) -> list[Intent]:
    return [{"parameter_id": driver["id"], "value": option["value"], "label": str(option.get("text") or option["value"]).strip()}
            for option in driver["options"] if isinstance(option, dict) and isinstance(option.get("value"), str)]


def intent_options(app: Application, channel: Any, rows: list[Row] | None = None) -> list[Intent]:
    """The intents of a channel (path ids, or one id as text) under the values of `rows` (default: the manufacturer defaults)."""
    rows = describe_parameters(app, {}) if rows is None else rows
    driver = _driver(app, rows, _parts(channel))
    return [] if driver is None else _options_of(driver)


def _offered(driver: Row | None, intent: Any) -> str:
    if driver is None:
        raise ValueError(t("The product file offers no intent for this channel."))
    wanted = intent if isinstance(intent, dict) else {}
    if wanted.get("parameter_id") != driver["id"] or wanted.get("value") not in {o["value"] for o in _options_of(driver)}:
        raise ValueError(t("The product file does not offer this choice for the channel."))
    return wanted["value"]


def _draft_values(rows: list[Row]) -> dict[str, str]:
    return {row["id"]: row["value"] for row in rows if row.get("proposed") and row.get("value") is not None}


def _validated(app: Application, draft: dict[str, str], proposal: dict[str, str], baseline: dict[str, str]) -> tuple[dict, dict]:
    """(accepted, refused {id: text}) of a proposal merged with the draft. On a refusal the values are tried one by one in
    their order (a driver before the parameters it shows), then the rest is checked as a whole once more."""
    try:
        validate_parameters(app, {**draft, **proposal}, baseline=baseline)
        return dict(proposal), {}
    except ValueError:
        pass
    accepted, refused = {}, {}
    for key, value in proposal.items():
        try:
            validate_parameters(app, {**draft, **accepted, key: value}, baseline=baseline)
            accepted[key] = value
        except ValueError as error:
            refused[key] = str(error)
    try:
        validate_parameters(app, {**draft, **accepted}, baseline=baseline)
    except ValueError as error:
        return {}, {**refused, **{key: str(error) for key in accepted}}
    return accepted, refused


def _settled(app: Application, draft: dict[str, str], proposal: dict[str, str], baseline: dict[str, str]) -> tuple[dict, list[str]]:
    """(draft, removed): the saved draft without the values the proposal hides. They would no longer be editable and the merged
    draft could not be saved (`validate_parameters` refuses a hidden parameter)."""
    after = {row["id"]: row for row in describe_parameters(app, {**draft, **proposal}, baseline=baseline)}
    usable = lambda key: after.get(key, {}).get("visible") is True and after.get(key, {}).get("editable") is True
    removed = [key for key in draft if key not in proposal and not usable(key)]
    return {key: value for key, value in draft.items() if key not in removed}, removed


def _entry(rows: list[Row], key: str, reason: str) -> Row:
    row = next((row for row in rows if row.get("id") == key), {"id": key})
    return {"id": key, "label": row_label(row), "reason": reason}


def apply_intent(app: Application, rows: list[Row], channel: Any, intent: Intent, baseline: dict[str, str]) -> Row:
    """{set, defaults_applied, kept, rejected, removed, hidden}: the driver value and the defaults of the newly visible parameters
    (validated), the changed parameters that stay as they are, refused values with the validator's text, the draft values the
    intent hides (they leave the draft) and the channel parameters it hides. ValueError if the product file does not offer it."""
    parts = _parts(channel)
    driver = _driver(app, rows, parts)
    value = _offered(driver, intent)
    label = next(option["label"] for option in _options_of(driver) if option["value"] == value)
    if driver.get("value") == value:
        kept = [row["id"] for row in _members(rows, parts) if changed(row) and row is not driver]
        return {"set": {}, "defaults_applied": [], "kept": kept, "rejected": [], "removed": [], "hidden": [], "label": label}
    draft, removed = _settled(app, _draft_values(rows), {driver["id"]: value}, baseline)
    after = describe_parameters(app, {**draft, driver["id"]: value}, baseline=baseline)
    before = {row["id"] for row in rows if row.get("visible")}
    shown = {row["id"] for row in after if row.get("visible")}
    hidden = [row["id"] for row in _members(rows, parts) if row["id"] not in shown and row is not driver]
    newly = [row for row in after if row.get("visible") and row["id"] not in before]
    defaults = {row["id"]: row["default"] for row in newly if row.get("editable") and row.get("default") is not None and not changed(row)}
    accepted, refused = _validated(app, draft, {driver["id"]: value, **defaults}, baseline)
    scope = {row["id"] for row in _members(rows, parts)} | {row["id"] for row in newly}
    kept = [row["id"] for row in after if row["id"] in scope and row.get("visible") and changed(row) and row["id"] not in accepted]
    return {"set": accepted, "defaults_applied": [key for key in defaults if key in accepted], "kept": kept,
            "rejected": [_entry(after, key, reason) for key, reason in refused.items()], "removed": removed, "hidden": hidden, "label": label}


# --- channel copy ---------------------------------------------------------------------------------------------------

def _definition_key(row: Row) -> str | None:
    name = row.get("name")
    return CHANNEL_INDEX.sub("", name.strip()) or None if isinstance(name, str) and name.strip() else None


def _same_definition(first: Row, second: Row) -> bool:
    options = lambda row: [o.get("value") for o in row.get("options") or [] if isinstance(o, dict)]
    return (first.get("kind"), options(first), first.get("min"), first.get("max")) == (second.get("kind"), options(second), second.get("min"), second.get("max"))


def _not_copied(row: Row, include_delays: bool) -> str | None:
    if row.get("kind") == "text":
        return t("Label of the channel: is not copied.")
    if not include_delays and (row.get("kind") == "duration" or DELAY_WORDS.search(row_label(row))):
        return t("Delay: not taken over, because “Also adopt delays” is off.")
    return None


def _channel_labels(rows: list[Row], channel: list[str]) -> list[str]:
    """The texts of a channel's path, read from one of its parameters; the ids when it has none."""
    member = next((row for row in rows if row_path(row)[:len(channel)] == channel), None)
    return row_labels(member)[:len(channel)] if member is not None else list(channel)


def _skip(rows: list[Row], row: Row, channel: list[str], reason: str) -> Row:
    return {"id": row["id"], "label": row_label(row), "channel": _channel_labels(rows, channel), "channel_ids": channel, "reason": reason}


def _targets(targets: Any, source: list[str]) -> list[list[str]]:
    raw = [targets] if isinstance(targets, str) else targets if isinstance(targets, (list, tuple)) else []
    found = []
    for parts in map(_parts, raw):
        if parts and parts != source and parts not in found:
            found.append(parts)
    return found


def _copy_into(rows: list[Row], sources: list[Row], target: list[str], result: Row) -> None:
    index: dict[str, list[Row]] = {}
    for row in _members(rows, target):
        index.setdefault(_definition_key(row), []).append(row)
    for row in sources:
        matches = index.get(_definition_key(row), []) if _definition_key(row) else []
        reason = _missing_reason() if not matches else t("Several parameters fit in the target channel, none is guessed.") if len(matches) > 1 else None
        reason = reason or (None if _same_definition(row, matches[0]) else t("In the target channel the parameter has another value range."))
        if reason:
            result["skipped"].append(_skip(rows, row, target, reason))
        elif row["value"] not in (matches[0].get("value"), matches[0].get("device_value")):
            result["values"][matches[0]["id"]] = row["value"]
        elif row["value"] != matches[0].get("value") and matches[0].get("proposed"):
            result["reset"].append(matches[0]["id"])  # the device already holds the source value: the target's draft value goes


def copy_channel(rows: Any, source_channel: Any, target_channels: Any, include_delays: bool) -> Row:
    """{values: {target parameter id: value}, skipped: [{id, label, channel, channel_ids, reason}], reset: [target parameter id]} for copying a
    channel's settings. `reset`: targets whose device value equals the source value but whose draft holds another one; their
    draft value must go. Pure, total: odd rows and input never raise. Not validated here, see `copy_proposal`."""
    rows = [row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)] if isinstance(rows, (list, tuple)) else []
    source = _parts(source_channel)
    result: Row = {"values": {}, "skipped": [], "reset": []}
    sources = []
    for row in _members(rows, source):
        if row.get("editable") is not True or row.get("value") is None:
            continue
        reason = _not_copied(row, include_delays)
        result["skipped"].append(_skip(rows, row, source, reason)) if reason else sources.append(row)
    for target in _targets(target_channels, source):
        _copy_into(rows, sources, target, result)
    return result


# --- proposals of the routes ----------------------------------------------------------------------------------------

def _proposal(app: Application, rows: list[Row], baseline: dict[str, str], values: dict[str, str], removed: dict[str, str], **extra: Any) -> Row:
    """The answer of the routes: values for the draft, readable changes (from -> to, as the view shows values), the draft values
    that leave the draft ({id, label, reason}) plus `extra`. The new draft is: saved draft without `removed`, then `values`."""
    draft = {key: value for key, value in _draft_values(rows).items() if key not in removed}
    after = {row["id"]: row for row in describe_parameters(app, {**draft, **values}, baseline=baseline)}
    before = {row["id"]: row for row in rows}
    changes = [{"id": key, "label": row_label(after.get(key, {"id": key})), "path": row_labels(after.get(key, {})), "path_ids": row_path(after.get(key, {})),
                "from": shown_value(before.get(key, {}), before.get(key, {}).get("value")), "to": shown_value(after.get(key, {}), value)}
               for key, value in values.items()]
    gone = [{"id": key, "label": row_label(before.get(key, {"id": key})), "reason": reason} for key, reason in removed.items()]
    return {"values": values, "changes": changes, "removed": gone, "kept": [], "skipped": [], "defaults_applied": [], "notes": [], **extra}


def _shows_more(app: Application, rows: list[Row], draft: dict[str, str], values: dict[str, str], baseline: dict[str, str],
                targets: list[list[str]]) -> bool:
    """True if the values make parameters of a target channel visible that were not there: they can be copied only afterwards."""
    before = {row["id"] for row in rows if row.get("visible")}
    after = describe_parameters(app, {**draft, **values}, baseline=baseline)
    return any(row["id"] not in before and _members([row], target) for row in after for target in targets)


def copy_proposal(app: Application, rows: list[Row], baseline: dict[str, str], source: Any, targets: Any, include_delays: bool) -> Row:
    """The validated copy proposal: values the validator refuses move to `skipped` with its text; draft values the copy
    hides or resets are listed in `removed`. A note says when dependent parameters can only be copied after saving."""
    copied = copy_channel(rows, source, targets, include_delays)
    resets = {key: t("is reset to the device value.") for key in copied["reset"]}
    start = {key: value for key, value in _draft_values(rows).items() if key not in resets}
    draft, hidden = _settled(app, start, copied["values"], baseline)
    accepted, refused = _validated(app, draft, copied["values"], baseline)
    skipped = copied["skipped"] + [_entry(rows, key, reason) for key, reason in refused.items()]
    missing = any(entry["reason"] == _missing_reason() for entry in copied["skipped"])
    later = missing and accepted and _shows_more(app, rows, draft, accepted, baseline, _targets(targets, _parts(source)))
    return _proposal(app, rows, baseline, accepted, {**resets, **{key: _hidden_reason() for key in hidden}}, skipped=skipped,
                     notes=[dependent_later_note()] if later else [])


def _checked_channel(channel: Any) -> list[str]:
    parts = checked_group(channel)
    if not parts:
        raise ValueError(t("Please choose a channel."))
    return parts


def _checked_targets(targets: Any) -> list[list[str]]:
    if not isinstance(targets, list) or not targets:
        raise ValueError(t("Please choose at least one target channel."))
    if len(targets) > MAX_TARGETS:
        raise ValueError(t("At most {count} target channels at once.", count=MAX_TARGETS))
    return [_checked_channel(target) for target in targets]


def device_intent_options(configuration: Any, device_id: str, channel: Any) -> Row:
    """{parameter: {id, label} | None, current, options, notes} of a channel of a device (stored reading, draft, product data)."""
    parts = _checked_channel(channel)
    device = device_rows(configuration, device_id)
    driver = _driver(device.app, device.rows, parts)
    if driver is None:
        return {"parameter": None, "current": None, "options": [], "notes": device.notes}
    return {"parameter": {"id": driver["id"], "label": row_label(driver)}, "current": driver.get("value"),
            "options": _options_of(driver), "notes": device.notes}


def _basis(configuration: Any, device_id: str) -> Row:
    """{fingerprint, draft: {parameters, download_options}} as `GET .../configuration` shows them now: the state a proposal is
    computed on. The view saves a proposal only under this fingerprint and only while the saved draft is still this one.
    A saved draft that no longer fits is refused here (ValueError, a 422 text), as `describe` refuses it."""
    described = configuration.describe(device_id)
    return {"fingerprint": described["fingerprint"],
            "draft": {"parameters": dict(described.get("proposals") or {}), "download_options": dict(described.get("download_options") or {})}}


def _hidden_notes(result: Row, members: int, option: str) -> list[str]:
    hidden = len(result["hidden"])
    if not hidden:
        return []
    if hidden >= members:
        return [t_plural("“{option}” hides the whole channel ({count} parameter).", "“{option}” hides the whole channel ({count} parameters).",
                         hidden, option=option)]
    return [t_plural("{count} parameter of the channel is hidden by this.", "{count} parameters of the channel are hidden by this.", hidden)]


def device_intent(configuration: Any, device_id: str, channel: Any, parameter_id: str, value: str) -> Row:
    """The proposal of an intent for the configuration draft of a device, with the basis it was computed on. Computes only."""
    parts = _checked_channel(channel)
    basis = _basis(configuration, device_id)
    device = device_rows(configuration, device_id)
    result = apply_intent(device.app, device.rows, parts, {"parameter_id": parameter_id, "value": value}, device.baseline)
    members = len([row for row in _members(device.rows, parts) if row["id"] != parameter_id])
    already = [t("The channel is already set like this.")] if not result["set"] and not result["rejected"] else []
    notes = device.notes + already + _hidden_notes(result, members, result["label"])
    kept = [{"id": key, "label": row_label(row), "value": shown_value(row, row.get("value"))}
            for key in result["kept"] for row in device.rows if row["id"] == key]
    removed = {key: _hidden_reason() for key in result["removed"]}
    return {**_proposal(device.app, device.rows, device.baseline, result["set"], removed, kept=kept, skipped=result["rejected"],
                        defaults_applied=result["defaults_applied"], notes=notes), **basis}


def device_channel_copy(configuration: Any, device_id: str, source: Any, targets: Any, include_delays: bool) -> Row:
    """The validated copy proposal for the configuration draft of a device, with the basis it was computed on. Computes only."""
    parts, wanted = _checked_channel(source), _checked_targets(targets)
    basis = _basis(configuration, device_id)
    device = device_rows(configuration, device_id)
    proposal = copy_proposal(device.app, device.rows, device.baseline, parts, wanted, include_delays)
    return {**proposal, "notes": device.notes + proposal["notes"], **basis}
