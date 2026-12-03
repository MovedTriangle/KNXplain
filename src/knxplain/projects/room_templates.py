"""Room templates: one set of function definitions, applied to many rooms as reviewable draft plans.

The function units stay the truth about what exists. `applications` is only an index from a function unit to the room
and the template function it came from. Entries of vanished units are ignored on read and pruned on the next write.
Deviations are derived from the live unit (never from its objects); `overrides` keeps only explicit marks.

Templates carry no objects. A preview suggests free objects of each room; the commit links only the objects it is
sent. Conflicting room x function entries are left out, the others can still be applied. See
docs/developer/projects/project-format.md.
"""
from __future__ import annotations

import copy
import hmac
import uuid
from typing import TYPE_CHECKING, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from knxplain.i18n import t, t_plural
from knxplain.projects.addressing import dpt_matches, space_index
from knxplain.projects.changes import RemoveFunctionUnit, apply_change
from knxplain.projects.custom_addresses import checked_dpt, digest
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.function_groups import GroupConflict
from knxplain.projects.function_templates import Role, templates

if TYPE_CHECKING:  # functions -> model -> format imports this module, so planning is imported where it is used
    from knxplain.projects.functions import FunctionPlan
    from knxplain.projects.model import ObjectInfo, ProjectModel

HEX = r"^[0-9a-f]{32}$"
FIELDS = ("name", "room", "dpts", "addresses")
# Measured: about 32 ms per planned function in a project with 40 devices and 1000 objects (each plan validates
# the whole project), so 60 plans keep one preview or commit near 2 s; 600 plans took about 40 s.
MAX_NAME, MAX_FUNCTIONS, MAX_ROOMS, MAX_PLANS = 60, 30, 200, 60
ROOM_TYPES = {"Room", "Corridor", "Stairway"}  # the consumer rooms of addressing.consumer_area

Bindings = dict[str, dict[str, dict[str, list[str]]]]  # room -> template function -> role -> objects


def suggested_note() -> str:
    return t("Objects are suggested to the rooms and linked only with “Apply”.")


def duplicate_note() -> str:
    return t("The duplicate takes over function template, name, trade and data types, but no linked objects.")


class StalePreview(EditError):
    """The project or the request changed since the preview."""


class TooManyFunctions(EditError):
    """More than MAX_PLANS entries at once. `code` lets the interface tell this refusal apart without reading its text."""

    code = "too_many_functions"

    def __init__(self) -> None:
        super().__init__(t("Too many functions at once (at most {count}). Apply rooms in smaller groups.", count=MAX_PLANS))


class ApplyConflict(EditError):
    """Nothing can be applied; `preview` lists the conflicts.

    `errors` repeats the conflicts, so that the existing error form of a refused plan (`ok`, `errors`) shows them."""

    def __init__(self, preview: dict) -> None:
        super().__init__("; ".join(preview["conflicts"]))
        self.preview = {**preview, "errors": list(preview["conflicts"])}


class TemplateConflict(GroupConflict):
    """The room template changed after the editor was opened."""


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TemplateFunction(_Record):
    id: str = Field(pattern=HEX)
    template_id: str
    name: str = Field(min_length=1, max_length=120)
    trade: int | None = None
    dpts: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def cleaned(cls, value: str) -> str:
        if not value.split():
            raise ValueError(t("Please give every template function a name."))
        return " ".join(value.split())

    @model_validator(mode="after")
    def fits_template(self):
        template = templates().get(self.template_id)
        if template is None:
            raise ValueError(t("Unknown function template."))
        if set(self.dpts) - {role.id for role in template.roles}:
            raise ValueError(t("Unknown role in the template function."))
        if self.trade is not None and not 0 <= self.trade <= 31:
            raise ValueError(t("The trade must have a number from 0 to 31."))
        self.dpts = {role: checked_dpt(dpt) for role, dpt in self.dpts.items()}
        return self


class Application(_Record):
    room_id: str = Field(min_length=1)
    template_function_id: str = Field(pattern=HEX)
    overrides: list[Literal[FIELDS]] = Field(default_factory=list)


class RoomTemplate(_Record):
    id: str = Field(pattern=HEX)
    name: str = Field(min_length=1, max_length=MAX_NAME)
    version: int = Field(ge=1)
    functions: list[TemplateFunction] = Field(default_factory=list, max_length=MAX_FUNCTIONS)
    retired: list[TemplateFunction] = Field(default_factory=list)
    applications: dict[str, Application] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_keys(self):
        ids = [function.id for function in (*self.functions, *self.retired)]
        if len(ids) != len(set(ids)):
            raise ValueError(t("Template functions need unique ids."))
        if any(len(key) != 32 or key.strip("0123456789abcdef") for key in self.applications):
            raise ValueError(t("Applications are saved under the id of their function."))
        return self


def validate_room_templates(raw: dict) -> None:
    configured = raw.get("room_templates")
    if configured is None:
        return
    if not isinstance(configured, dict):
        raise ValueError(t("Room templates must be saved as separate project definitions."))
    for key, value in configured.items():
        if RoomTemplate.model_validate(value).id != key:
            raise ValueError(t("Room templates are saved under their id."))


# --- definitions (project writes) -----------------------------------------------------------------------------------

def _invalid_field(invalid: ValidationError) -> str:
    error = invalid.errors()[0]
    reason = error.get("ctx", {}).get("error")
    return str(reason) if reason else t("Invalid value in the room template ({field}).", field=".".join(map(str, error["loc"])))


def _build(template_id: str, name: str, functions: list[dict], version: int, retired: list, applications: dict) -> dict:
    cleaned = " ".join(str(name).split())
    if not 1 <= len(cleaned) <= MAX_NAME:
        raise EditError(t("Please give a template name of 1 to {count} characters.", count=MAX_NAME))
    if len(functions) > MAX_FUNCTIONS:
        raise EditError(t("A room template holds at most {count} functions.", count=MAX_FUNCTIONS))
    values = [{**function, "id": function.get("id") or uuid.uuid4().hex} for function in functions]
    try:
        return RoomTemplate.model_validate({"id": template_id, "name": cleaned, "version": version, "functions": values,
                                            "retired": retired, "applications": applications}).model_dump()
    except ValidationError as invalid:
        raise EditError(_invalid_field(invalid)) from invalid


def _pruned(template: dict, live: set[str]) -> dict:
    applications = {uid: entry for uid, entry in template["applications"].items() if uid in live}
    used = {entry["template_function_id"] for entry in applications.values()}
    return {**template, "applications": applications, "retired": [f for f in template["retired"] if f["id"] in used]}


def _all_pruned(raw: dict, live: set[str]) -> dict[str, dict]:
    return {key: _pruned(copy.deepcopy(template), live) for key, template in (raw.get("room_templates") or {}).items()}


def _saved(raw: dict, templates: dict[str, dict]) -> dict:
    result = copy.deepcopy(raw)
    result["room_templates"] = templates
    try:
        validate_room_templates(result)
    except ValueError as invalid:
        raise EditError(str(invalid)) from invalid
    return result


def _expected(templates: dict[str, dict], template_id: str, version: int) -> dict:
    template = templates.get(template_id)
    if template is None:
        raise NotFound(t("This room template no longer exists."))
    if template["version"] != version:
        raise TemplateConflict(t("The room template changed in the meantime. Please reload and check the changes again."))
    return template


def create_template(raw: dict, *, name: str, functions: list[dict], live: set[str]) -> tuple[dict, list[str], dict]:
    templates = _all_pruned(raw, live)
    template = _build(uuid.uuid4().hex, name, functions, 1, [], {})
    templates[template["id"]] = template
    return _saved(raw, templates), [t_plural("Room template “{name}” with {count} function created",
                                             "Room template “{name}” with {count} functions created",
                                             len(template['functions']), name=template['name'])], template


def update_template(raw: dict, template_id: str, *, name: str, functions: list[dict], version: int,
                    live: set[str]) -> tuple[dict, list[str], dict]:
    """Removed functions stay as `retired` while units refer to them, so their deviations remain derivable."""
    templates = _all_pruned(raw, live)
    old = _expected(templates, template_id, version)
    kept = {function.get("id") for function in functions}
    retired = [f for f in [*old["retired"], *old["functions"]] if f["id"] not in kept]
    template = _pruned(_build(template_id, name, functions, version + 1, retired, old["applications"]), live)
    templates[template_id] = template
    return _saved(raw, templates), [t("Room template “{name}” saved (version {version})", name=template['name'], version=template['version'])], template


def delete_template(raw: dict, template_id: str, *, version: int, live: set[str]) -> tuple[dict, list[str]]:
    templates = _all_pruned(raw, live)
    template = _expected(templates, template_id, version)
    del templates[template_id]
    return _saved(raw, templates), [t("Room template “{name}” removed. The created functions stay as separate functions.", name=template['name'])]


def mark_override(raw: dict, function_id: str, field: str) -> None:
    """Pin a deviation explicitly, in place. Derived deviations need no mark."""
    if field not in FIELDS:
        raise EditError(t("Unknown field for a deviation."))
    for template in (raw.get("room_templates") or {}).values():
        entry = template["applications"].get(function_id)
        if entry is not None:
            entry["overrides"] = [f for f in FIELDS if f in {*entry["overrides"], field}]
            return
    raise NotFound(t("This function belongs to no room template."))


# --- instantiation and deviations -----------------------------------------------------------------------------------

def _inputs(function: dict) -> dict:
    """The planning inputs of one template function, without objects."""
    return {"template_id": function["template_id"], "name": function["name"], "trade": function.get("trade"),
            "dpts": dict(function.get("dpts") or {})}


def deviations(function: dict, unit: dict, room_id: str) -> list[str]:
    """Fields in which a live unit differs from what the template function instantiates for its room.
    Objects are no part of a template, so linking or swapping objects is never a deviation."""
    expected = _inputs(function)
    defaults = {role.id: role.dpt for role in templates()[function["template_id"]].roles}
    roles = unit["roles"]
    found = {
        "name": unit["name"] != expected["name"],
        "room": unit["room_id"] != room_id,
        "dpts": any((b.get("dpt") or defaults.get(r)) != (expected["dpts"].get(r) or defaults.get(r)) for r, b in roles.items()),
        "addresses": any(b.get("custom_address") for b in roles.values()),
    }
    return [field for field in FIELDS if found[field]]


def _definition(template: dict, function_id: str) -> dict | None:
    return next((f for f in [*template["functions"], *template["retired"]] if f["id"] == function_id), None)


def _overrides(raw: dict, template: dict, unit_id: str) -> list[str]:
    entry = template["applications"][unit_id]
    definition = _definition(template, entry["template_function_id"])
    derived = deviations(definition, raw["function_units"][unit_id], entry["room_id"]) if definition else []
    return [field for field in FIELDS if field in derived or field in entry["overrides"]]


def _live(raw: dict, template: dict) -> dict[str, dict]:
    units = raw.get("function_units", {})
    return {uid: entry for uid, entry in template["applications"].items() if uid in units}


# --- catalog --------------------------------------------------------------------------------------------------------

def _room_name(spaces: dict, room_id: str) -> str:
    return spaces.get(room_id, {}).get("name", room_id)


def _catalog_entry(raw: dict, spaces: dict, template: dict) -> dict:
    applications = _live(raw, template)
    applied = [{"function_id": uid, "function": raw["function_units"][uid]["name"], "room_id": entry["room_id"],
                "room": _room_name(spaces, entry["room_id"]), "template_function_id": entry["template_function_id"],
                "overrides": _overrides(raw, template, uid)} for uid, entry in applications.items()]
    functions = [{**f, "template_name": templates()[f["template_id"]].name} for f in template["functions"]]
    return {"id": template["id"], "name": template["name"], "version": template["version"], "functions": functions,
            "applications": len(applications), "rooms": sorted({entry["room_id"] for entry in applications.values()}),
            "applied": applied}


def template_catalog(model: ProjectModel) -> list[dict]:
    raw = model.project_data()
    spaces = space_index(raw)
    templates = sorted((raw.get("room_templates") or {}).values(), key=lambda t: (t["name"].casefold(), t["id"]))
    return [_catalog_entry(raw, spaces, template) for template in templates]


# --- object suggestions ---------------------------------------------------------------------------------------------

def _free_objects(model: ProjectModel, raw: dict, room_ids: list[str]) -> dict[str, list[ObjectInfo]]:
    """Free objects (no group address, communication on) of the devices in each room or below it, matrix order."""
    spaces, wanted = space_index(raw), set(room_ids)
    homes = {summary["id"]: summary["space_id"] for summary in model.device_summaries() if summary["space_id"] in spaces}
    found: dict[str, list] = {room: [] for room in room_ids}
    for obj in model.objects.values():
        home = homes.get(obj.device)
        if home is None or obj.group_addresses or not raw["communication_objects"][obj.id]["flags"].get("communication"):
            continue
        for room in wanted.intersection([home, *spaces[home]["ancestors"]]):
            found[room].append(obj)
    return {room: sorted(objects, key=lambda o: (o.location, o.device_name, o.number, o.id)) for room, objects in found.items()}


def _fits(obj: ObjectInfo, dpt: str) -> bool:
    return bool(obj.dpts) and any(dpt_matches(declared, dpt) for declared in obj.dpts)


def _pick(pool: list, taken: set[str], test: Callable) -> ObjectInfo | None:
    return next((obj for obj in pool if obj.id not in taken and test(obj)), None)


def _role_objects(pool: list, actuator: dict[str, bool], role: Role, dpt: str, taken: set[str]) -> list[str]:
    """Command: a receiving actuator object plus, if free, a sending push button of the room.
    Status: a sending actuator object (feedback); a required status role may take a sensor (contact, detector)."""
    from knxplain.projects.linking import _check_objects  # private on purpose, like matrix.py and focus.py

    if role.direction == "command":
        receiver = _pick(pool, taken, lambda o: actuator[o.device] and o.receives and _fits(o, dpt))
        if receiver is None:
            return []
        sender = _pick(pool, taken | {receiver.id}, lambda o: not actuator[o.device] and _fits(o, dpt)
                       and not _check_objects(o, receiver))
        return [receiver.id] + ([sender.id] if sender else [])
    sender = _pick(pool, taken, lambda o: actuator[o.device] and o.sends and _fits(o, dpt))
    if sender is None and role.required:
        sender = _pick(pool, taken, lambda o: o.sends and _fits(o, dpt))
    return [sender.id] if sender else []


def _suggest(function: dict, pool: list, actuator: dict[str, bool], taken: set[str]) -> tuple[dict, str | None]:
    """Objects for each role in template order, or the label of the first required role without a free object."""
    bindings, taken = {}, set(taken)
    for role in templates()[function["template_id"]].roles:
        chosen = _role_objects(pool, actuator, role, function["dpts"].get(role.id) or role.dpt, taken)
        if not chosen and role.required:
            return {}, role.label
        if chosen:
            bindings[role.id] = chosen
            taken.update(chosen)
    return bindings, None


def _context(model: ProjectModel, raw: dict, room_ids: list[str], explicit: Bindings | None, suggest: bool) -> dict:
    pool = _free_objects(model, raw, room_ids) if suggest else {}
    devices = {obj.device for objects in pool.values() for obj in objects}
    given = copy.deepcopy(explicit or {})
    reserved = {oid for room in given.values() for roles in room.values() for objects in roles.values() for oid in objects}
    return {"pool": pool, "actuator": {device: model.is_actuator(device) for device in devices}, "explicit": given,
            "reserved": reserved, "used": set(), "suggest": suggest, "objects": model.objects}


def _bindings_for(entry: dict, context: dict) -> tuple[dict, str | None]:
    """Explicit objects win; without them the preview suggests free objects, the commit refuses the entry."""
    room, function = entry["room_id"], entry["definition"]
    given = context["explicit"].get(room, {}).get(function["id"])
    if given is not None:
        clash = next((oid for objects in given.values() for oid in objects if oid in context["used"]), None)
        if clash:
            label = getattr(context["objects"].get(clash), "label", clash)
            return {}, t("{room} · {function}: the object {object} is already assigned in this adoption.",
                         room=entry['room'], function=function['name'], object=label)
        return given, None
    if not context["suggest"]:
        return {}, t("{room}: no objects given for the function “{function}”.", room=entry['room'], function=function['name'])
    bindings, missing = _suggest(function, context["pool"].get(room, []), context["actuator"], context["used"] | context["reserved"])
    if missing:
        return {}, t("{room}: no free objects for the role “{role}” of the function “{function}”",
                     room=entry['room'], role=missing, function=function['name'])
    entry["suggested"] = True
    return bindings, None


# --- preview and apply ----------------------------------------------------------------------------------------------

def _check_rooms(spaces: dict, room_ids: list[str], bindings: Bindings | None) -> None:
    if not 1 <= len(room_ids) <= MAX_ROOMS:
        raise EditError(t("Please choose 1 to {count} rooms.", count=MAX_ROOMS))
    if len(set(room_ids)) != len(room_ids):
        raise EditError(t("Every room may be chosen only once."))
    for room in room_ids:
        space = spaces.get(room)
        if space is None:
            raise EditError(t("Unknown room: {room}", room=room))
        if space["type"] not in ROOM_TYPES:
            raise EditError(t("“{name}” is not a room.", name=space['name']))
    stray = sorted(set(bindings or {}) - set(room_ids))
    if stray:
        raise EditError(t("Objects for rooms that are not chosen: {rooms}", rooms=", ".join(stray)))


def _template(raw: dict, template_id: str) -> dict:
    template = (raw.get("room_templates") or {}).get(template_id)
    if template is None:
        raise NotFound(t("This room template no longer exists."))
    return template


def _leaving(raw: dict, template: dict, spaces: dict, room: str, unit_id: str) -> tuple[dict | None, str | None]:
    """A unit of a removed template function: a removal entry, or a note when it deviates."""
    entry = template["applications"][unit_id]
    unit = raw["function_units"][unit_id]
    overrides = _overrides(raw, template, unit_id)
    definition = _definition(template, entry["template_function_id"])
    if overrides or definition is None:
        why = ", ".join(overrides) or t("template function unknown")
        return None, t("{room} · {function} stays because of a deviation ({why}).", room=_room_name(spaces, room), function=unit['name'], why=why)
    return {"action": "remove", "room_id": room, "room": _room_name(spaces, room), "definition": definition, "unit": unit}, None


def _room_entries(raw: dict, template: dict, spaces: dict, room: str, applications: dict) -> tuple[list, list, list, int]:
    here = {entry["template_function_id"]: uid for uid, entry in applications.items() if entry["room_id"] == room}
    active = {function["id"] for function in template["functions"]}
    adds = [{"action": "add", "room_id": room, "room": _room_name(spaces, room), "definition": f}
            for f in template["functions"] if f["id"] not in here]
    removes, notes = [], []
    for function_id, unit_id in here.items():
        if function_id not in active:
            removal, note = _leaving(raw, template, spaces, room, unit_id)
            removes += [removal] if removal else []
            notes += [note] if note else []
    return removes, adds, notes, len(active & set(here))


def _entries(raw: dict, template: dict, room_ids: list[str]) -> tuple[list[dict], list[str]]:
    """Removals first (they free address blocks), then additions, each in the order of the rooms."""
    spaces, applications = space_index(raw), _live(raw, template)
    removes, adds, notes, present = [], [], [], 0
    for room in room_ids:
        room_removes, room_adds, room_notes, room_present = _room_entries(raw, template, spaces, room, applications)
        removes, adds, notes, present = removes + room_removes, adds + room_adds, notes + room_notes, present + room_present
    if present:
        notes = [t_plural("{count} function of the template is already created in the chosen rooms.",
                          "{count} functions of the template are already created in the chosen rooms.", present),
                 t("Changed fields of existing template functions (name, trade, data types) are not carried over to functions that already exist."),
                 *notes]
    return removes + adds, notes


def _removal(entry: dict) -> FunctionPlan:
    from knxplain.projects.functions import FunctionPlan

    unit = entry["unit"]
    return FunctionPlan(function=copy.deepcopy(unit), changes=(RemoveFunctionUnit(unit["id"]),),
                        descriptions=(t("Remove function “{name}”: no longer part of the room template", name=unit['name']),))


def _plan_entry(model: ProjectModel, entry: dict, context: dict) -> tuple[FunctionPlan | None, str | None]:
    from knxplain.projects.functions import plan_function

    if entry["action"] == "remove":
        return _removal(entry), None
    bindings, problem = _bindings_for(entry, context)
    if problem:
        return None, problem
    entry["bindings"] = bindings
    plan = plan_function(model, **_inputs(entry["definition"]), bindings=bindings, room_id=entry["room_id"])
    if not plan.ok:
        return None, f"{entry['room']} · {entry['definition']['name']}: {'; '.join(plan.errors)}"
    return plan, None


def _plan_entries(model: ProjectModel, entries: list[dict], context: dict) -> tuple[list[tuple[dict, FunctionPlan]], list[str]]:
    """Plan against one evolving model, so that the rooms do not reserve the same address block. Conflicting entries
    are left out; their suggested objects stay free for the next entries."""
    from knxplain.projects.model import ProjectModel

    included, conflicts, raw = [], [], model.project_data()
    for entry in entries:
        plan, problem = _plan_entry(model, entry, context)
        if problem:
            conflicts.append(problem)
            continue
        included.append((entry, plan))
        for change in plan.changes:  # one private copy, evolved in place: plan_function validated these changes already
            apply_change(raw, change)
        model = ProjectModel(raw)
        context["used"].update(oid for objects in (entry.get("bindings") or {}).values() for oid in objects)
    return included, conflicts


def _nested(entries: list[dict]) -> Bindings:
    result: Bindings = {}
    for entry in entries:
        result.setdefault(entry["room_id"], {})[entry["definition"]["id"]] = copy.deepcopy(entry["bindings"])
    return result


def _row(entry: dict, plan: FunctionPlan) -> dict:
    removing = entry["action"] == "remove"
    addresses = ([b["address"] for b in entry["unit"]["roles"].values()] if removing
                 else [a["address"] for a in plan.addresses])
    return {"action": entry["action"], "room_id": entry["room_id"], "room": entry["room"],
            "template_function_id": entry["definition"]["id"],
            "function": entry["unit"]["name"] if removing else entry["definition"]["name"],
            "function_id": (plan.function or {}).get("id"), "addresses": addresses, "bindings": entry.get("bindings") or {},
            "ok": plan.ok, "errors": list(plan.errors), "warnings": list(plan.warnings), "descriptions": list(plan.descriptions)}


def _labels(model: ProjectModel, bindings: Bindings) -> dict[str, dict]:
    ids = {oid for room in bindings.values() for roles in room.values() for objects in roles.values() for oid in objects}
    return {oid: {"name": model.objects[oid].label, "device": model.objects[oid].device_name}
            for oid in sorted(ids) if oid in model.objects}


def _preview(model: ProjectModel, raw: dict, subject: dict, room_ids: list[str], planned: tuple, notes: list[str]) -> dict:
    included, conflicts = planned
    adds = [entry for entry, _ in included if entry["action"] == "add"]
    effective = _nested(adds)
    key = [[entry["action"], entry["room_id"], entry["definition"]["id"], entry.get("bindings")] for entry, _ in included]
    return {**subject, "ok": not conflicts, "functions": len(adds), "removals": len(included) - len(adds),
            "addresses": sum(len(plan.addresses) for entry, plan in included if entry["action"] == "add"),
            "conflicts": conflicts, "preview_token": digest({"project": raw, **subject, "rooms": room_ids, "plans": key}),
            "plans": [_row(entry, plan) for entry, plan in included], "bindings": effective,
            "suggested_bindings": _nested([entry for entry in adds if entry.get("suggested")]),
            "objects": _labels(model, effective), "notes": [suggested_note(), *notes]}


def _plan(model: ProjectModel, template: dict | None, room_ids: list[str], subject: dict,
          bindings: Bindings | None, suggest: bool) -> tuple[list, dict]:
    raw = model.project_data()
    template = template or _template(raw, subject["template_id"])
    _check_rooms(space_index(raw), room_ids, bindings)
    entries, notes = _entries(raw, template, room_ids)
    if len(entries) > MAX_PLANS:  # every entry, removals included, rebuilds the model once
        raise TooManyFunctions()
    planned = _plan_entries(model, entries, _context(model, raw, room_ids, bindings, suggest))
    return planned[0], _preview(model, raw, subject, room_ids, planned, notes)


def _reviewed(planned: tuple[list, dict], preview_token: str) -> list:
    included, preview = planned
    if not included and preview["conflicts"]:
        raise ApplyConflict(preview)
    if not included:
        raise EditError(t("There is nothing to apply."))
    if not hmac.compare_digest(preview_token.encode(), preview["preview_token"].encode()):
        raise StalePreview(t("The project state changed. Please create a new preview."))
    return included


def preview_apply(model: ProjectModel, template_id: str, room_ids: list[str], bindings: Bindings | None = None) -> dict:
    """Suggest objects for every room x template function without explicit `bindings` and plan the result."""
    return _plan(model, None, room_ids, {"template_id": template_id}, bindings, True)[1]


def apply_template(model: ProjectModel, template_id: str, room_ids: list[str], preview_token: str,
                   bindings: Bindings | None = None) -> list[FunctionPlan]:
    """Only the sent objects are linked: entries without `bindings` are left out (and change the token)."""
    included = _reviewed(_plan(model, None, room_ids, {"template_id": template_id}, bindings, False), preview_token)
    return [plan for _, plan in included]


def commit_template(model: ProjectModel, raw: dict, template_id: str, room_ids: list[str], preview_token: str,
                    live: set[str], bindings: Bindings | None = None) -> tuple[dict, list[str], list[FunctionPlan]]:
    """The reviewed plans and the project with their index entries. Write the index first, then the draft: a crash
    in between leaves only entries of units that do not exist, which are ignored and pruned (self-healing)."""
    included = _reviewed(_plan(model, None, room_ids, {"template_id": template_id}, bindings, False), preview_token)
    templates = _all_pruned(raw, live)
    template = _template({"room_templates": templates}, template_id)
    added = {}
    for entry, plan in included:
        if entry["action"] == "add":
            added[plan.function["id"]] = {"room_id": entry["room_id"], "template_function_id": entry["definition"]["id"], "overrides": []}
        else:
            template["applications"].pop(entry["unit"]["id"], None)
    template["applications"].update(added)
    templates[template_id] = _pruned(template, live | set(added))
    message = t("Room template “{name}”: {added} functions planned, {removed} planned for removal",
                name=template['name'], added=len(added), removed=len(included) - len(added))
    return _saved(raw, templates), [message], [plan for _, plan in included]


# --- duplicate one function (a one-element ad-hoc template) ---------------------------------------------------------

def _single(model: ProjectModel, function_id: str) -> dict:
    """The structure of a unit (template, name, trade, data types) as a template; its objects are not copied."""
    unit = model.project_data().get("function_units", {}).get(function_id)
    if unit is None:
        raise NotFound(t("This function no longer exists."))
    definition = {"id": function_id, "template_id": unit["template_id"], "name": unit["name"], "trade": unit["trade"],
                  "dpts": {role: b["dpt"] for role, b in unit["roles"].items() if b.get("dpt")}}
    return {"id": function_id, "name": unit["name"], "functions": [definition], "retired": [], "applications": {}}


def _as_template(function_id: str, bindings: dict[str, dict[str, list[str]]] | None) -> Bindings:
    return {room: {function_id: roles} for room, roles in (bindings or {}).items()}


def _as_duplicate(function_id: str, bindings: Bindings) -> dict[str, dict[str, list[str]]]:
    return {room: functions[function_id] for room, functions in bindings.items() if function_id in functions}


def preview_duplicate(model: ProjectModel, function_id: str, room_ids: list[str],
                      bindings: dict[str, dict[str, list[str]]] | None = None) -> dict:
    """Bindings here are room -> role -> objects, without the template function level."""
    preview = _plan(model, _single(model, function_id), room_ids, {"function_id": function_id},
                    _as_template(function_id, bindings), True)[1]
    return {**preview, "bindings": _as_duplicate(function_id, preview["bindings"]),
            "suggested_bindings": _as_duplicate(function_id, preview["suggested_bindings"]), "notes": [*preview["notes"], duplicate_note()]}


def apply_duplicate(model: ProjectModel, function_id: str, room_ids: list[str], preview_token: str,
                    bindings: dict[str, dict[str, list[str]]] | None = None) -> list[FunctionPlan]:
    planned = _plan(model, _single(model, function_id), room_ids, {"function_id": function_id},
                    _as_template(function_id, bindings), False)
    return [plan for _, plan in _reviewed(planned, preview_token)]
