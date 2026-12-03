"""State of the guided setup of a project (spec Benutzerführung, Stufe 3). No I/O.

The state lives in `meta.settings.setup` (additive, project format 6 stays): new (never asked), running (with the current step),
declined (the user said no, never asked again) or done. A missing or broken entry reads as new, so an old project is asked once."""
from __future__ import annotations

from typing import Any

from knxplain.i18n import t
from knxplain.projects.editing import EditError

Raw = dict[str, Any]
STEPS = ("gateway", "products", "search", "adopt", "start_mode", "building", "assign", "functions")
START_MODES = ("adopt", "fresh", "relink")
NEW_LINK_STARTS = frozenset({"fresh", "relink"})  # start modes that drop the links: a link only the device holds is stale afterwards
STATES = ("new", "running", "declined", "done")
# new -> running|declined, running -> running|done|declined, declined|done -> running (only on purpose, from the settings)
ALLOWED = {"new": {"running", "declined"}, "running": {"running", "done", "declined"}, "declined": {"running"}, "done": {"running"}}


def setup_state(meta: Raw) -> Raw:
    """{state, step, start_mode} of the project; a missing or broken entry is new."""
    stored = (meta.get("settings") or {}).get("setup") if isinstance(meta, dict) else None
    if not isinstance(stored, dict) or stored.get("state") not in STATES:
        return {"state": "new", "step": None, "start_mode": None}
    step = stored.get("step") if stored.get("step") in STEPS else None
    mode = stored.get("start_mode") if stored.get("start_mode") in START_MODES else None
    return {"state": stored["state"], "step": step if stored["state"] == "running" else None, "start_mode": mode}


def change_setup(meta: Raw, wanted: Raw, start_mode: str | None = None) -> Raw:
    """The new `settings` of the project with the wanted state (and step); every other setting stays. Raises EditError in the language of KNXplain."""
    current = setup_state(meta)
    state, step = wanted.get("state"), wanted.get("step")
    if state not in STATES or state not in ALLOWED[current["state"]]:
        raise EditError(t("Unknown setup state or forbidden change: {current} → {wanted}.", current=current['state'], wanted=state))
    if step is not None and step not in STEPS:
        raise EditError(t("Unknown setup step: {step}.", step=step))
    entry: Raw = {"state": state}
    if state == "running":
        entry["step"] = step or current["step"] or STEPS[0]
    mode = start_mode or current["start_mode"]
    if mode is not None:
        entry["start_mode"] = mode
    return {**(meta.get("settings") or {}), "setup": entry}
