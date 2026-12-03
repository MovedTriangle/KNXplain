"""Logic simulation of a project: what happens in the installation when one object sends a value.

Pure and offline: it reads the project model (objects with their flags, group addresses and who sits on them, the
function units) and
never touches a bus. The module imports neither a transport nor an adapter nor xknx; the project model is only a type
here (duck typing),
so the import stays light.

Rules (the same as the bus follows):

- An object sends on its first group address and only with the flag Senden (transmit). The value is passed on as text,
nothing is converted.
- Every other object on that address reacts when it has the flag Schreiben (write). One without it is named in the steps
and does not react.
- Feedback: when the address is the command role of a function unit that has the matching status role ("switch" and
"switch_status"),
  the objects of the reacting devices that sit on the status address and have the flag Senden report the same value
  there, and
  the other objects on the status address react to that. Without a function unit nothing reports back (the model does
  not know which
  object belongs to which channel). Reading (flag Lesen) is not simulated: the model holds no current values.
"""
from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from knxplain.i18n import t
from knxplain.projects.addressing import space_index
from knxplain.projects.function_templates import templates

if TYPE_CHECKING:
    from knxplain.projects.model import ProjectModel

Row = dict[str, Any]
STATUS_SUFFIX = "_status"
MAX_SENDERS = 30
MAX_QUERY = 80
_PLACEHOLDER = re.compile(r"\{\{.*?\}\}")
_FEEDBACK: WeakKeyDictionary[Any, dict[str, list[str]]] = WeakKeyDictionary()


def not_assigned() -> str:
    return t("Object not assigned to a rocker")


def _clean(text: Any) -> str:
    return re.sub(r"[:\s]+$", "", _PLACEHOLDER.sub("", text if isinstance(text, str) else "")).strip()


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFD", text.replace("ß", "ss"))  # i18n-ok: the character the search folds
    return "".join(char for char in plain if not unicodedata.combining(char)).lower()


def _label(device_name: str, object_text: str) -> str:
    name, text = _clean(device_name), _clean(object_text)
    return f"{name}, {text}" if name and text else name or text or t("Object")


def _object_label(model: ProjectModel, object_id: str) -> str:
    found = model.objects.get(object_id)
    return _label(found.device_name, found.text) if found else t("Unknown object")


def _feedback_index(model: ProjectModel) -> dict[str, list[str]]:
    """Command address -> the status addresses of the same function unit ("switch" pairs with "switch_status")."""
    found = _FEEDBACK.get(model)
    if found is not None:
        return found
    pairs: dict[str, list[str]] = {}
    for unit in model.project_data().get("function_units", {}).values():
        template = templates().get(unit.get("template_id"))
        roles = unit.get("roles", {})
        for role in (template.roles if template else ()):
            status = roles.get(f"{role.id}{STATUS_SUFFIX}")
            if role.direction == "command" and role.id in roles and status:
                pairs.setdefault(roles[role.id]["address"], []).append(status["address"])
    _FEEDBACK[model] = pairs
    return pairs


# --- the stimulus -----------------------------------------------------------------------------------------------------


def _sender(model: ProjectModel, stimulus: Any):
    if not isinstance(stimulus, dict) or not isinstance(stimulus.get("sender_object_id"), str):
        raise ValueError(t("Please choose an object that sends."))
    sender = model.objects.get(stimulus["sender_object_id"])
    if sender is None:
        raise ValueError(t("Object not found."))
    if not sender.sends:
        raise ValueError(t("{label} cannot send (flag Transmit is missing).", label=_object_label(model, sender.id)))
    if not sender.group_addresses:
        raise ValueError(t("{label} is linked to no group address.", label=_object_label(model, sender.id)))
    return sender


def _value(stimulus: dict) -> str:
    value = stimulus.get("value")
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text:
        raise ValueError(t("Please enter a value."))
    return text


def _step(when: int, text: str, ga: str) -> Row:
    return {"t": when, "text": text, "ga": ga}


def _spread(model: ProjectModel, address: str, value: str, when: int, skip: set[str], result: Row) -> list:
    """The objects on `address` react (flag Schreiben) or are named as ignoring the value. Returns the participants that
    reacted."""
    group = model.group_addresses.get(address)
    reacted = []
    for participant in sorted(group.participants if group else (), key=lambda p: p.object_id):
        if participant.object_id in skip:
            continue
        label = _label(participant.device_name, participant.object_text)
        if participant.receives:
            reacted.append(participant)
            result["steps"].append(_step(when, t('{label} receives "{value}"', label=label, value=value), address))
            result["reactions"].append(
                {"object_id": participant.object_id, "value": value, "label": label, "ga": address}
            )
        else:
            result["steps"].append(
                _step(when, t("{label} ignores the value (flag Write is missing)", label=label), address)
            )
    return reacted


def _report_back(model: ProjectModel, status: str, value: str, devices: set[str], result: Row) -> None:
    group = model.group_addresses.get(status)
    reporters = [
        p
        for p in sorted(group.participants if group else (), key=lambda p: p.object_id)
        if p.device in devices and p.sends
    ]
    for reporter in reporters:
        label = _label(reporter.device_name, reporter.object_text)
        result["steps"].append(
            _step(2, t('{label} reports "{value}" back on {address}', label=label, value=value, address=status), status)
        )
        _spread(model, status, value, 3, {reporter.object_id}, result)


def simulate(model: ProjectModel, stimulus: Row) -> Row:
    """`{"steps": [{t, text, ga}], "reactions": [{object_id, value, label, ga}]}` for one value sent by one object.
    ValueError with a
    text when the stimulus cannot happen (unknown object, cannot send, no address, no value)."""
    sender = _sender(model, stimulus)
    value = _value(stimulus)
    address = sender.group_addresses[0]
    result: Row = {
        "steps": [
            _step(
                0,
                t(
                    '{label} sends "{value}" on {address}',
                    label=_object_label(model, sender.id),
                    value=value,
                    address=address,
                ),
                address,
            )
        ],
        "reactions": [],
    }
    reacted = _spread(model, address, value, 1, {sender.id}, result)
    devices = {participant.device for participant in reacted}
    for status in _feedback_index(model).get(address, []):
        _report_back(model, status, value, devices, result)
    if not result["reactions"]:
        result["steps"].append(_step(1, t("Nobody receives the value."), address))
    owners = _function_of_address(model)
    for reaction in result["reactions"]:
        reaction["function_id"] = owners.get(
            reaction["ga"]
        )  # for "Im Fokus öffnen"; None: the address belongs to no function
    return result


def _function_of_address(model: ProjectModel) -> dict[str, str]:
    return {binding["address"]: unit["id"] for unit in model.project_data().get("function_units", {}).values()
            for binding in unit.get("roles", {}).values()}


# --- test cases -------------------------------------------------------------------------------------------------------


def _missing_reason(model: ProjectModel, object_id: str, expected: str) -> str:
    found = model.objects.get(object_id)
    label = _object_label(model, object_id)
    if found is None:
        return t("{label}: object not found", label=label)
    if not found.group_addresses:
        return t("{label}: {reason}", label=label, reason=not_assigned())
    return t('{label}: does not react, expected "{expected}"', label=label, expected=expected)


def _deviations(model: ProjectModel, case: Row, reactions: list[Row]) -> list[str]:
    seen = {reaction["object_id"]: reaction["value"] for reaction in reactions}
    problems = []
    for expectation in case.get("expect", []):
        object_id, expected = expectation.get("object_id"), str(expectation.get("value", "")).strip()
        if object_id not in seen:
            problems.append(_missing_reason(model, str(object_id), expected))
        elif seen[object_id].casefold() != expected.casefold():
            problems.append(
                t(
                    '{label}: expected "{expected}", actual "{actual}"',
                    label=_object_label(model, object_id),
                    expected=expected,
                    actual=seen[object_id],
                )
            )
    return problems


def run_test_case(model: ProjectModel, case: Row) -> Row:
    """`{"status": "passed" | "deviation", "detail": str}`. A case whose stimulus cannot happen is a deviation with the
    reason."""
    try:
        outcome = simulate(model, case.get("stimulus", {}))
    except ValueError as invalid:
        return {"status": "deviation", "detail": str(invalid)}
    problems = _deviations(model, case, outcome["reactions"])
    if problems:
        return {"status": "deviation", "detail": "; ".join(problems)}
    count = len(case.get("expect", []))
    return {
        "status": "passed",
        "detail": t("{count} of {count} expectations met", count=count) if count else t("No expectation given"),
    }


def case_labels(model: ProjectModel, case: Row) -> Row:
    """The case with the names of its objects for the list: `stimulus_label` and a `label` on every expectation (an
    object that is gone is
    "Unbekanntes Objekt"). Every other field stays; the input is not changed. Total for an odd case."""
    stimulus = case.get("stimulus") if isinstance(case, dict) else None
    sender = stimulus.get("sender_object_id") if isinstance(stimulus, dict) else None
    expectations = case.get("expect") if isinstance(case, dict) else None
    labelled = [
        {**item, "label": _object_label(model, str(item.get("object_id", "")))}
        for item in (expectations if isinstance(expectations, list) else [])
        if isinstance(item, dict)
    ]
    return {
        **(case if isinstance(case, dict) else {}),
        "stimulus_label": _object_label(model, sender if isinstance(sender, str) else ""),
        "expect": labelled,
    }


# --- choosing a sender ------------------------------------------------------------------------------------------------


def _devices_in(raw: Row, space_id: str) -> set[str]:
    """The devices placed in a space or in any space below it, by the ids of the location tree (never by a name)."""
    spaces = space_index(raw)
    if space_id not in spaces:
        raise ValueError(t("Room or area not found."))
    found: set[str] = set()

    def visit(nodes: Row) -> None:
        for node in nodes.values():
            own = node.get("identifier")
            if own and (own == space_id or space_id in spaces[own]["ancestors"]):
                found.update(node.get("devices", []))
            visit(node.get("spaces", {}))
    visit(raw.get("locations", {}))
    return found


def senders(model: ProjectModel, query: str = "", limit: int = MAX_SENDERS, space_id: str | None = None) -> Row:
    """Objects that can start a simulation (flag Senden, at least one address), filtered by device, object text and
    room, and with
    `space_id` by the devices of that space. `{"items": [{id, label, address, room}], "total": int}`. ValueError for a
    query that is
    too long or an unknown space."""
    text = " ".join(query.split()) if isinstance(query, str) else ""
    if len(text) > MAX_QUERY:
        raise ValueError(t("The search may be at most {limit} characters long.", limit=MAX_QUERY))
    allowed = _devices_in(model.project_data(), space_id) if space_id is not None else None
    terms = _fold(text).split()
    found = []
    for obj in model.objects.values():
        if not obj.sends or not obj.group_addresses or (allowed is not None and obj.device not in allowed):
            continue
        room = " › ".join(obj.location)
        if all(term in _fold(f"{obj.device_name} {_clean(obj.text)} {room}") for term in terms):
            found.append(
                {
                    "id": obj.id,
                    "label": _label(obj.device_name, obj.text),
                    "address": obj.group_addresses[0],
                    "room": room,
                }
            )
    found.sort(key=lambda row: (_fold(row["label"]), row["id"]))
    return {"items": found[:max(0, limit)], "total": len(found)}
