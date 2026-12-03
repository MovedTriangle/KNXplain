"""Project-derived switch controls; actuator feedback is independent of commands."""
from __future__ import annotations

import base64
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from knxplain.i18n import language, t
from knxplain.transport.monitor import BusEvent, BusMonitor
from knxplain.projects.model import ObjectInfo, ProjectModel, clean_text

FEEDBACK_TIMEOUT = 3.0
STATE_MAX_AGE = 300.0
_SWITCH_FUNCTIONS = {
    "switch",
    "switch on/off",
    "switching",
    "schalten", "ein/aus",  # i18n-ok: manufacturer function texts
    "on/off",
}
_STATUS_FUNCTIONS = {
    "state",
    "status",
    "switch status",
    "schaltstatus",  # i18n-ok: manufacturer function text
    "status on/off",
    "status ein/aus",  # i18n-ok: manufacturer function text
}
_CHANNEL = re.compile(r"^(?:channel|kanal)\s+\w+\b", re.IGNORECASE)
_CENTRAL = re.compile(r"central|zentral", re.IGNORECASE)
Raw = dict[str, Any]


def control_id(object_id: str) -> str:
    return "switch-" + base64.urlsafe_b64encode(object_id.encode()).decode().rstrip("=")


class ControlUnavailable(ValueError):
    """The object or its target cannot currently be controlled."""


class ControlNotFound(ControlUnavailable):
    pass


def bus_not_connected() -> str:
    return t("The bus is not connected.")


@dataclass(frozen=True)
class SwitchBinding:
    id: str
    object_id: str
    device: str
    number: int
    command_address: str | None
    feedback_object: str | None
    feedback_address: str | None
    reason: str | None
    feedback_reason: str | None
    central: bool = False
    shared_receivers: tuple[str, ...] = ()


def _is_switch(model: ProjectModel, obj: ObjectInfo) -> bool:
    return (model.is_actuator(obj.device) and obj.receives and "1.001" in obj.dpts
            and clean_text(obj.function).casefold() in _SWITCH_FUNCTIONS
            and model._raw["communication_objects"][obj.id]["flags"].get("communication", True))


def _address(model: ProjectModel, obj: ObjectInfo, *, feedback: bool = False) -> tuple[str | None, str | None]:
    if not obj.group_addresses:
        return None, t("No group address is linked.")
    if len(obj.group_addresses) != 1:
        return None, t("Several group addresses are linked; the target is not clear.")
    address = obj.group_addresses[0]
    group = model.group_addresses.get(address)
    allowed = (None, "1", "1.001", "1.011") if feedback else (None, "1", "1.001")
    if group is None or group.dpt not in allowed:
        return None, t("The group address has no matching data type.")
    if model._raw["group_addresses"][address].get("data_secure"):
        return None, t("KNX Data Secure is not yet supported for control.")
    return address, None


def _feedback(model: ProjectModel, obj: ObjectInfo, central: bool) -> tuple[ObjectInfo | None, str | None]:
    if central:
        return None, t("Central function: no clear feedback for all switched outputs.")
    if _CHANNEL.match(clean_text(obj.text)):
        peers = [
            peer
            for peer in model.objects.values()
            if peer.device == obj.device and clean_text(peer.text) == clean_text(obj.text)
        ]
        if sum(_is_switch(model, peer) for peer in peers) != 1:
            return None, t("Several switch objects have the same channel name; the feedback is not clear.")
    else:
        return None, t("There is no clear channel assignment for a status feedback.")
    candidates = [p for p in peers if p.id != obj.id and p.device == obj.device and p.sends
                  and set(p.dpts) & {"1.011", "1.001"}
                  and clean_text(p.function).casefold() in _STATUS_FUNCTIONS
                  and model._raw["communication_objects"][p.id]["flags"].get("communication", True)]
    if len(candidates) != 1:
        return None, t("There is no clear status feedback in the same channel.")
    return candidates[0], None


def discover_switches(model: ProjectModel) -> dict[str, SwitchBinding]:
    bindings = {}
    for obj in model.objects.values():
        if not _is_switch(model, obj):
            continue
        central = bool(_CENTRAL.search(obj.text + " " + obj.function))
        address, reason = _address(model, obj)
        feedback, feedback_reason = _feedback(model, obj, central)
        feedback_address = None
        if feedback:
            feedback_address, feedback_reason = _address(model, feedback, feedback=True)
            if feedback_address == address:
                feedback_address = None
                feedback_reason = t("Switch address and status address are the same; there is no independent feedback.")
        others = (
            tuple(
                t(
                    "{device} – {object} (object {number})",
                    device=p.device_name,
                    object=clean_text(p.object_text),
                    number=p.object_number,
                )
                for p in model.group_addresses[address].receivers
                if p.object_id != obj.id
            )
            if address
            else ()
        )
        binding = SwitchBinding(control_id(obj.id), obj.id, obj.device, obj.number, address,
                                feedback.id if feedback else None, feedback_address, reason, feedback_reason,
                                central, others)
        bindings[binding.id] = binding
    # A shared status address inside one device cannot identify which channel reported it.
    counts = Counter((b.device, b.feedback_address) for b in bindings.values() if b.feedback_address)
    for key, binding in list(bindings.items()):
        if binding.feedback_address and counts[binding.device, binding.feedback_address] > 1:
            bindings[key] = replace(binding, feedback_address=None,
                                    feedback_reason=t("Several channels of this device use the status address."))
    return bindings


@dataclass
class SwitchState:
    value: bool | None = None
    updated: datetime | None = None
    observed: float = 0.0
    command: Raw | None = None
    requested: float = 0.0


class SwitchControls:
    def __init__(self, model: Callable[[], ProjectModel], bus: Callable[[], BusMonitor | None]) -> None:
        self._model = model
        self._bus = bus
        self._epoch: datetime | None = None
        self._cached_model: ProjectModel | None = None
        self._cached_language: str | None = None  # the bindings hold translated reasons
        self._bindings: dict[str, SwitchBinding] = {}
        self._states: dict[str, SwitchState] = {}

    def reset(self) -> None:
        self._states.clear()
        self._cached_model = None

    def _sync(self) -> BusMonitor | None:
        bus = self._bus()
        epoch = bus.connection_epoch if bus and bus.connected else None
        if epoch != self._epoch:
            self._states.clear()
            self._epoch = epoch
        model = self._model()
        if model is not self._cached_model or language() != self._cached_language:
            self._bindings = discover_switches(model)
            self._states.clear()
            self._cached_model = model
            self._cached_language = language()
        return bus if epoch is not None else None

    def require_binding(self, key: str) -> SwitchBinding:
        self._sync()
        if key not in self._bindings:
            raise ControlNotFound(t("This object offers no switch control or is no longer in the project."))
        return self._bindings[key]

    def observe(self, event: BusEvent) -> None:
        if self._sync() is None:
            return
        if (event.service not in ("GroupValueWrite", "GroupValueResponse")
                or event.raw not in ("0x00", "0x01") or event.timestamp < self._epoch):
            return
        for key, binding in self._bindings.items():
            if (
                self._model().device_id_at_address(event.source) != binding.device
                or event.destination != binding.feedback_address
            ):
                continue
            state = self._states.setdefault(key, SwitchState())
            state.value, state.updated, state.observed = event.raw == "0x01", event.timestamp, time.monotonic()
            if (state.command and state.command["state"] != "error"
                    and state.command["value"] == state.value
                    and event.timestamp >= datetime.fromisoformat(state.command["requested_at"])):
                state.command["confirmed_at"] = event.timestamp.isoformat()

    def snapshot(self, key: str) -> Raw:
        bus = self._sync()
        binding = self.require_binding(key)
        model = self._model()
        state = self._states.get(key, SwitchState())
        actual = (
            state.value
            if (bus and binding.feedback_address and time.monotonic() - state.observed <= STATE_MAX_AGE)
            else None
        )
        command = dict(state.command) if state.command else None
        if command and command["state"] == "sent":
            if not binding.feedback_address:
                command["state"] = "sent_no_feedback"
            elif command.get("confirmed_at"):
                command["state"] = "confirmed"
            elif time.monotonic() - state.requested >= FEEDBACK_TIMEOUT:
                command["state"] = "unconfirmed"
        group = model.group_addresses.get(binding.command_address)
        obj = model.objects[binding.object_id]
        return {
            "id": key,
            "object_id": binding.object_id,
            "device": binding.device,
            "object_number": binding.number,
            "device_name": model.device_name(binding.device),
            "label": group.name if group else clean_text(obj.text) + " – " + obj.function,
            "command_address": binding.command_address,
            "feedback_address": binding.feedback_address,
            "enabled": binding.reason is None and bus is not None,
            "read_enabled": binding.feedback_address is not None and bus is not None,
            "reason": binding.reason or (None if bus else bus_not_connected()),
            "feedback_reason": binding.feedback_reason,
            "central": binding.central,
            "shared_receivers": list(binding.shared_receivers),
            "value": actual,
            "updated_at": state.updated.isoformat() if actual is not None and state.updated else None,
            "last_command": command,
        }

    def snapshots(self) -> list[Raw]:
        self._sync()
        return [self.snapshot(key) for key in self._bindings]

    async def switch(self, key: str, value: bool) -> Raw:
        if type(value) is not bool:
            raise ControlUnavailable(t("A switch value must be on or off."))
        binding = self.require_binding(key)
        if binding.reason:
            raise ControlUnavailable(binding.reason)
        bus = self._sync()
        if bus is None:
            raise ControlUnavailable(bus_not_connected())
        state = self._states.setdefault(key, SwitchState())
        state.requested = time.monotonic()
        command = {"value": value, "requested_at": datetime.now().astimezone().isoformat(),
                   "state": "sending", "confirmed_at": None}
        state.command = command
        try:
            await bus.write_switch(binding.command_address, value)
        except Exception:
            command["state"] = "error"
            raise
        command["state"] = "sent"
        return self.snapshot(key)

    async def read(self, key: str) -> Raw:
        binding = self.require_binding(key)
        if not binding.feedback_address:
            raise ControlUnavailable(binding.feedback_reason or t("There is no clear status address."))
        bus = self._sync()
        if bus is None:
            raise ControlUnavailable(bus_not_connected())
        await bus.read_group(binding.feedback_address)
        return self.snapshot(key)
