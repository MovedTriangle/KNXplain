"""Versioned logical function sets, independent of manufacturers and address allocation.

Names and role labels are shown on the interface, so they are translated when they are read: `trades()` and `templates()`
build them in the current language (one cached set per language). Ids, offsets and data types never change with the language."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import cache

from knxplain.i18n import language, t


def trades() -> dict[int, str]:
    return {
        0: t("System-wide functions"), 1: t("Lighting"), 2: t("Shading"), 3: t("Heating and climate"),
        4: t("Sockets and switched loads"), 5: t("Contacts and signals"), 6: t("Weather"),
        7: t("Energy"), 8: t("Scenes"), 9: t("Ventilation"), 10: t("Indoor air quality"), 11: t("Fault and alarm message"),
    }


@dataclass(frozen=True)
class Role:
    id: str
    label: str
    offset: int
    dpt: str
    required: bool = False
    direction: str = "command"


@dataclass(frozen=True)
class FunctionTemplate:
    id: str
    name: str
    trade: int
    allowed_trades: tuple[int, ...]
    block_size: int
    roles: tuple[Role, ...]
    version: int = 1
    default_scope: str = "area"

    def __post_init__(self):
        if self.block_size < 10 or self.block_size % 10:
            raise ValueError(t("Reserved blocks must cover at least ten addresses in steps of ten."))
        if (len({r.id for r in self.roles}) != len(self.roles)
                or len({r.offset for r in self.roles}) != len(self.roles)
                or any(not 0 <= r.offset < self.block_size for r in self.roles)):
            raise ValueError(t("Invalid role assignment of the function template."))
        if (self.default_scope not in {"area", "central"} or self.trade not in self.allowed_trades
                or not self.roles or not any(role.required for role in self.roles)
                or any(role.direction not in {"command", "status"} for role in self.roles)):
            raise ValueError(t("Invalid scope, trade or required roles of the function template."))


def _switch_roles() -> tuple[Role, ...]:
    return (
        Role("switch", t("Switching"), 0, "1.001", True),
        Role("switch_status", t("Switch status"), 1, "1.001", direction="status"),
    )


def _light_and_socket() -> tuple[FunctionTemplate, ...]:
    return (
        FunctionTemplate("switch", t("Switch light"), 1, (1, 4), 10, _switch_roles()),
        FunctionTemplate("dimming", t("Dim light"), 1, (1,), 10, _switch_roles() + (
            Role("dim_relative", t("Dim relative"), 2, "3.007"),
            Role("brightness", t("Brightness value"), 3, "5.001"),
            Role("brightness_status", t("Brightness feedback"), 4, "5.001", direction="status"),
        )),
        FunctionTemplate("socket", t("Switch socket"), 4, (4,), 10, _switch_roles() + (
            Role("power", t("Power (W)"), 2, "14.056", direction="status"),
            Role("current", t("Current (A)"), 3, "14.019", direction="status"),
            Role("energy", t("Energy consumption (Wh)"), 4, "13.010", direction="status"),
        )),
    )


def _shading() -> tuple[FunctionTemplate, ...]:
    return (
        FunctionTemplate("roller_shutter", t("Roller shutter"), 2, (2,), 20, (
            Role("move", t("Up/Down"), 0, "1.008", True),
            Role("stop", t("Stop"), 1, "1.007"),
            Role("position", t("Position"), 2, "5.001"),
            Role("position_status", t("Position feedback"), 3, "5.001", direction="status"),
            Role("lock", t("Lock"), 4, "1.003"),
            Role("wind_alarm", t("Wind alarm"), 5, "1.005"),
        )),
        FunctionTemplate("shading", t("Blind / venetian blind"), 2, (2,), 20, (
            Role("move", t("Up/Down"), 0, "1.008", True),
            Role("stop", t("Stop/Step"), 1, "1.007"),
            Role("position", t("Position"), 2, "5.001"),
            Role("position_status", t("Position feedback"), 3, "5.001", direction="status"),
            Role("slat", t("Slat position"), 4, "5.001"),
            Role("slat_status", t("Slat feedback"), 5, "5.001", direction="status"),
            Role("wind_alarm", t("Wind alarm"), 6, "1.005"),
            Role("lock", t("Lock"), 7, "1.003"),
        )),
    )


def _climate() -> tuple[FunctionTemplate, ...]:
    return (
        FunctionTemplate("heating", t("Room heating"), 3, (3,), 20, (
            Role("setpoint", t("Setpoint temperature"), 0, "9.001", True),
            Role("temperature", t("Actual temperature"), 1, "9.001", direction="status"),
            Role("mode", t("Operating mode"), 2, "20.102"),
            Role("mode_status", t("Operating mode feedback"), 3, "20.102", direction="status"),
            Role("control", t("Control value"), 4, "5.001"),
            Role("control_status", t("Control value feedback"), 5, "5.001", direction="status"),
            Role("lock", t("Lock"), 6, "1.003"),
        )),
        FunctionTemplate("temperature", t("Temperature measurement"), 3, (3,), 10, (
            Role("temperature", t("Temperature (°C)"), 0, "9.001", True, "status"),
            Role("frost_alarm", t("Frost alarm"), 1, "1.005", direction="status"),
        )),
        FunctionTemplate("humidity", t("Humidity measurement"), 3, (3,), 10, (
            Role("humidity", t("Relative humidity (%)"), 0, "9.007", True, "status"),
            Role("limit_exceeded", t("Humidity limit exceeded"), 1, "1.002", direction="status"),
        )),
        FunctionTemplate("ventilation", t("Ventilation"), 9, (9,), 20, (
            Role("switch", t("On/Off"), 0, "1.001", True),
            Role("switch_status", t("Operating status"), 1, "1.001", direction="status"),
            Role("speed", t("Fan power (%)"), 2, "5.001"),
            Role("speed_status", t("Fan power feedback (%)"), 3, "5.001", direction="status"),
            Role("stage", t("Fan stage"), 4, "5.010"),
            Role("stage_status", t("Fan stage feedback"), 5, "5.010", direction="status"),
            Role("mode", t("Fan operating mode"), 6, "20.111"),
            Role("mode_status", t("Fan operating mode feedback"), 7, "20.111", direction="status"),
        )),
    )


def _contacts() -> tuple[FunctionTemplate, ...]:
    return (
        FunctionTemplate("window_contact", t("Window contact"), 5, (5,), 10, (
            Role("open", t("Window open"), 0, "1.019", True, "status"),
            Role("tilted", t("Window tilted"), 1, "1.002", direction="status"),
        )),
        FunctionTemplate("door_contact", t("Door contact"), 5, (5,), 10, (
            Role("open", t("Door open"), 0, "1.019", True, "status"),
            Role("locked", t("Door locked"), 1, "1.002", direction="status"),
        )),
        FunctionTemplate("presence", t("Motion / presence"), 5, (5,), 10, (
            Role("presence", t("Presence / motion"), 0, "1.018", True, "status"),
            Role("brightness", t("Brightness (lx)"), 1, "9.004", direction="status"),
            Role("switch_output", t("Switching output of the detector"), 2, "1.001", direction="status"),
        )),
    )


def _general() -> tuple[FunctionTemplate, ...]:
    return (
        FunctionTemplate("scene", t("Scene"), 8, (8,), 10, (
            Role("scene", t("Recall / save scene"), 0, "18.001", True),
            Role("scene_status", t("Current scene"), 1, "17.001", direction="status"),
        )),
        FunctionTemplate("central", t("Central function"), 0, (0, 1, 2, 3, 4, 9), 10, (
            Role("command", t("Central command"), 0, "1.001", True),
            Role("status", t("Feedback"), 1, "1.001", direction="status"),
        ), default_scope="central"),
        # Spec Stufe 4, "Dummy-Empfänger nur auslesen": any value a device sends gets its own address, no receiver needed. The role has
        # no fixed data type (""): it takes the one of the chosen sending object (functions._plan_function). Not used for adoption.
        FunctionTemplate("measurement", t("Read measured value"), 3, (0, 1, 2, 3, 4, 5, 9), 10, (
            Role("value", t("Measured value"), 0, "", True, "status"),
        )),
    )


@cache
def _templates(_language: str) -> dict[str, FunctionTemplate]:
    heating, *measurements = _climate()  # the order decides ties in the adoption
    found = (*_light_and_socket(), *_shading(), heating, *_contacts(), *measurements, *_general())
    return {template.id: template for template in found}


def templates() -> dict[str, FunctionTemplate]:
    """Every template by id, with names and labels in the current language. Same order in every language."""
    return _templates(language())


FREE_DPT = ""  # a role without a fixed data type takes the one of its sending object


def template_catalog() -> list[dict]:
    return [{**asdict(template), "allowed_trades": list(template.allowed_trades),
             "roles": [asdict(role) for role in template.roles]} for template in templates().values()]
