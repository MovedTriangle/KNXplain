"""Editable functional main groups and reusable name/DPT definitions, without consumers."""
from __future__ import annotations

import copy
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from knxplain.projects.custom_addresses import checked_dpt, digest
from knxplain.projects.editing import EditError, NotFound, _clean_name
from knxplain.i18n import t, t_plural
from knxplain.i18n.validation import error_text
from knxplain.projects.function_templates import trades


class FunctionEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=120)
    dpt: str

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return _clean_name(value)

    @field_validator("dpt")
    @classmethod
    def valid_dpt(cls, value: str) -> str:
        return checked_dpt(value)


class FunctionGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=120)
    main_group: int = Field(ge=0, le=31)
    entries: list[FunctionEntry] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return _clean_name(value)


# These are definitions of the functional address part, not allocated addresses.
# Repeated DPTs deliberately retain separate semantic entries (e.g. command/status).
def _presets() -> dict[int, tuple[tuple[str, str, str], ...]]:
    """The entries of each main group in the current language: (key, name, data type)."""
    return {
        0: (("central", t("Central command"), "1.001"), ("central_status", t("Central status"), "1.001")),
        1: (("switch", t("Switching"), "1.001"), ("switch_status", t("Switch status"), "1.001"),
            ("dim_relative", t("Dim relative"), "3.007"), ("brightness", t("Dimming value / brightness"), "5.001"),
            ("brightness_status", t("Brightness feedback"), "5.001")),
        2: (("move", t("Up/Down"), "1.008"), ("stop", t("Stop / slat step"), "1.007"),
            ("position", t("Position"), "5.001"), ("position_status", t("Position feedback"), "5.001"),
            ("slat", t("Slat setting"), "5.001"), ("slat_status", t("Slat feedback"), "5.001"),
            ("wind_alarm", t("Wind alarm"), "1.005"), ("lock", t("Lock"), "1.003")),
        3: (("setpoint", t("Setpoint temperature"), "9.001"), ("temperature", t("Actual temperature"), "9.001"),
            ("mode", t("Operating mode"), "20.102"), ("mode_status", t("Operating mode feedback"), "20.102"),
            ("control", t("Control value"), "5.001"), ("control_status", t("Control value feedback"), "5.001"),
            ("humidity", t("Relative humidity"), "9.007"), ("humidity_limit", t("Humidity limit exceeded"), "1.002"),
            ("frost_alarm", t("Frost alarm"), "1.005")),
        4: (("switch", t("Switch socket"), "1.001"), ("switch_status", t("Switch status"), "1.001"),
            ("power", t("Power (W)"), "14.056"), ("current", t("Current (A)"), "14.019"),
            ("energy", t("Energy consumption (Wh)"), "13.010")),
        5: (("window_open", t("Window open"), "1.019"), ("window_tilted", t("Window tilted"), "1.002"),
            ("door_open", t("Door open"), "1.019"), ("door_locked", t("Door locked"), "1.002"),
            ("presence", t("Presence / motion"), "1.018"), ("brightness", t("Brightness (lx)"), "9.004"),
            ("switch_output", t("Switching output of the detector"), "1.001")),
        6: (("wind", t("Wind speed (m/s)"), "9.005"), ("rain", t("Rain detected"), "1.002"),
            ("outdoor_brightness", t("Outdoor brightness (lx)"), "9.004"), ("outdoor_temperature", t("Outdoor temperature"), "9.001")),
        7: (("power", t("Power (W)"), "14.056"), ("energy", t("Energy consumption (Wh)"), "13.010"),
            ("current", t("Current (A)"), "14.019"), ("voltage", t("Voltage (V)"), "14.027")),
        8: (("scene", t("Recall / save scene"), "18.001"), ("scene_status", t("Current scene"), "17.001")),
        9: (("switch", t("Ventilation on/off"), "1.001"), ("switch_status", t("Operating status"), "1.001"),
            ("speed", t("Fan power (%)"), "5.001"), ("speed_status", t("Fan power feedback"), "5.001"),
            ("stage", t("Fan stage"), "5.010"), ("stage_status", t("Fan stage feedback"), "5.010"),
            ("mode", t("Fan operating mode"), "20.111"), ("mode_status", t("Operating mode feedback"), "20.111")),
        10: (("co2", t("CO₂ concentration (ppm)"), "9.008"), ("air_quality", t("Air quality (%)"), "5.001"),
             ("co2_limit", t("CO₂ limit exceeded"), "1.002"), ("air_quality_limit", t("Air quality limit exceeded"), "1.002")),
        11: (("alarm", t("Fault / alarm message"), "1.005"), ("status", t("Signal status"), "1.011"),
             ("acknowledge", t("Acknowledgement"), "1.016")),
    }


def default_function_groups() -> dict[str, dict]:
    groups, presets = {}, _presets()
    for main, name in trades().items():
        group_id = uuid.uuid5(uuid.NAMESPACE_URL, f"knxplain:function-group:{main}").hex
        entries = [FunctionEntry(id=uuid.uuid5(uuid.NAMESPACE_URL, f"knxplain:function-entry:{main}:{key}").hex,
                                 name=label, dpt=dpt) for key, label, dpt in presets[main]]
        groups[group_id] = FunctionGroup(id=group_id, name=name, main_group=main, entries=entries).model_dump()
    return groups


def _groups(raw: dict) -> dict[str, dict]:
    configured = raw.get("function_groups")
    return default_function_groups() if configured is None else copy.deepcopy(configured)


def validate_function_groups(raw: dict) -> None:
    configured = raw.get("function_groups")
    if configured is None:
        return
    if not isinstance(configured, dict):
        raise ValueError(t("Function groups must be saved as separate project definitions."))
    main_groups, entry_ids = set(), set()
    for key, value in configured.items():
        group = FunctionGroup.model_validate(value)
        if key != group.id or group.main_group in main_groups:
            raise ValueError(t("Function groups need unique ids and main group numbers."))
        main_groups.add(group.main_group)
        for entry in group.entries:
            if entry.id in entry_ids:
                raise ValueError(t("Function entries need unique ids."))
            entry_ids.add(entry.id)


def group_catalog(raw: dict) -> list[dict]:
    validate_function_groups(raw)
    return [{**group, "fingerprint": digest(group)} for group in sorted(_groups(raw).values(), key=lambda g: g["main_group"])]


def defined_trades(raw: dict) -> dict[int, str]:
    """The Gewerke of the project (number 0 to 31 -> name): the function groups, or the defaults of a project without its own catalog."""
    return {group["main_group"]: group["name"] for group in group_catalog(raw)}


class GroupConflict(EditError):
    """A definition changed after the editor was opened."""


def _build(group_id: str, name: str, main_group: int, entries: list[dict]) -> dict:
    try:
        values = [{"id": entry.get("id") or uuid.uuid4().hex, "name": entry["name"], "dpt": entry["dpt"]} for entry in entries]
        return FunctionGroup(id=group_id, name=name, main_group=main_group, entries=values).model_dump()
    except (ValueError, KeyError, TypeError) as invalid:
        raise EditError(error_text(invalid)) from invalid


def _save_definitions(raw: dict, groups: dict[str, dict], group: dict | None = None) -> dict:
    result = copy.deepcopy(raw)
    result["function_groups"] = groups
    try:
        validate_function_groups(result)
    except ValueError as invalid:
        raise EditError(str(invalid)) from invalid
    if group is not None:
        main = result.setdefault("group_ranges", {}).setdefault(str(group["main_group"]), {"group_ranges": {}})
        main["name"] = group["name"]
    return result


def create_group(raw: dict, *, name: str, main_group: int, entries: list[dict]) -> tuple[dict, list[str], dict]:
    groups = _groups(raw)
    group = _build(uuid.uuid4().hex, name, main_group, entries)
    groups[group["id"]] = group
    result = _save_definitions(raw, groups, group)
    return result, [t_plural("Function group “{name}” with {count} entry created", "Function group “{name}” with {count} entries created",
                             len(group['entries']), name=group['name'])], group


def _expected_group(raw: dict, group_id: str, expected: str) -> tuple[dict[str, dict], dict]:
    groups = _groups(raw)
    group = groups.get(group_id)
    if group is None:
        raise NotFound(t("This function group no longer exists."))
    if digest(group) != expected:
        raise GroupConflict(t("The function group changed in the meantime. Please reload and check the changes again."))
    return groups, group


def update_group(raw: dict, group_id: str, *, name: str, main_group: int, entries: list[dict], expected: str) -> tuple[dict, list[str], dict]:
    groups, _ = _expected_group(raw, group_id, expected)
    group = _build(group_id, name, main_group, entries)
    groups[group_id] = group
    result = _save_definitions(raw, groups, group)
    return result, [t_plural("Function group “{name}” with {count} entry saved", "Function group “{name}” with {count} entries saved",
                             len(group['entries']), name=group['name'])], group


def delete_group(raw: dict, group_id: str, *, expected: str) -> tuple[dict, list[str]]:
    groups, group = _expected_group(raw, group_id, expected)
    del groups[group_id]
    result = _save_definitions(raw, groups)
    return result, [t("Definition of the function group “{name}” removed. Existing group addresses and links stay.", name=group['name'])]
