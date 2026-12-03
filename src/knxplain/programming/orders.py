"""Jobs per device: what is open, running, done or failed, derived from the drafts and the programming reports. No I/O.

A job is not stored. The configuration drafts (also devices with link changes only), the link plans and the reports of
the
programming service are the only sources, so a saved change is a job at once and a finished job needs no clean-up."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from knxplain.i18n import t

RUNNING = frozenset({"queued", "reading_before", "programming", "reading_after", "resolving"})
RECOVERABLE = frozenset(
    {"interrupted", "delivery_unknown", "local_pending", "device_verified"}
)  # the same four states as jobs.js
REAL_SUCCESS = "completed"
SIMULATION_SUCCESS = "simulation_completed"
STATUS_ORDER = ("running", "failed", "created", "done")
NO_ADDRESS = "–"


@dataclass(frozen=True, slots=True)
class Change:
    kind: Literal["parameter", "link"]
    label: str
    before: str
    after: str
    plan_id: str | None
    note: str | None = None  # where a link change comes from: the function or the text of its plan
    written: bool = True  # False: a field without device memory, saved in the project and skipped by every job


@dataclass(frozen=True, slots=True)
class Order:
    device: str
    name: str
    space_id: str | None
    status: Literal["created", "running", "done", "failed"]
    updated_at: str | None
    changes: tuple[Change, ...]
    job: dict[str, Any] | None


def _addresses(obj, names: dict[str, str]) -> str:
    if obj is None or not obj.group_addresses:
        return NO_ADDRESS
    return ", ".join(
        f"{address} {names[address]}" if names.get(address) else address for address in obj.group_addresses
    )


def _plan_of(object_id: str, plans: list[dict]) -> dict | None:
    return next((plan for plan in plans if any(isinstance(change, dict) and change.get("object_id") == object_id
                                               for change in plan.get("changes") or [])), None)


def _note(plan: dict | None) -> str | None:
    if not plan:
        return None
    function = plan.get("function") if isinstance(plan.get("function"), dict) else {}
    if function.get("name"):
        return t("Function “{name}”", name=function["name"])
    texts = [text for text in plan.get("descriptions") or [] if isinstance(text, str) and text.strip()]
    return texts[0].strip() if texts else None


def link_changes(
    before: dict, after: dict, device: str, plans: list[dict], names: dict[str, str] | None = None
) -> list[Change]:
    """One change per object of the device whose group addresses differ between the project and the link draft. `names`
    are the
    names of the group addresses (also new ones of the draft), each address is shown with its name."""
    names = names or {}
    result = []
    for key, obj in after.items():
        old = before.get(key)
        if obj.device != device or (old is not None and old.group_addresses == obj.group_addresses):
            continue
        plan = _plan_of(obj.id, plans)
        result.append(
            Change(
                "link",
                obj.label,
                _addresses(old, names),
                _addresses(obj, names),
                plan["id"] if plan else None,
                _note(plan),
            )
        )
    return result


def link_times(device_changes: list[Change], plans: list[dict]) -> list[str]:
    ids = {change.plan_id for change in device_changes if change.plan_id}
    return [plan["created"] for plan in plans if plan.get("id") in ids and plan.get("created")]


def _parameter_changes(config: dict) -> list[Change]:
    """The parameter edits of a draft without the local texts. A field without device memory stays, marked written
    False."""
    edits = [edit for edit in (config.get("plan") or {}).get("edits") or [] if edit.get("local") is not True]
    return [
        Change(
            "parameter",
            edit.get("label") or edit.get("id") or "",
            str(edit["device_value"] if edit.get("device_value") is not None else edit.get("default") or NO_ADDRESS),
            str(edit.get("requested")),
            None,
            None,
            edit.get("written") is not False,
        )
        for edit in edits
    ]


def stale_note() -> str:
    return t("the new start: old link in the device")  # the view reads "from <note>"


def _stale_changes(config: dict) -> list[Change]:
    """Links the device still holds after a new start with new links (configuration draft stale_links): the job removes
    them."""
    by_object: dict[int, list[str]] = {}
    for number, address in config.get("stale_links") or []:
        by_object.setdefault(number, []).append(address)
    return [
        Change("link", t("Object {number}", number=number), ", ".join(addresses), NO_ADDRESS, None, stale_note())
        for number, addresses in sorted(by_object.items())
    ]


def _programmable(config: dict, links: list[Change]) -> bool:
    """A draft is a job when something of it reaches the device: a written field, a link (also a stale one) or a
    flag."""
    return bool(
        any(change.written for change in _parameter_changes(config))
        or links
        or config.get("stale_links")
        or config.get("flag_changes")
    )


def _newest(reports: list[dict], *, simulated: bool | None = None) -> dict | None:
    chosen = [r for r in reports if simulated is None or bool(r.get("simulated")) == simulated]
    return max(chosen, key=lambda r: r.get("updated_at") or "", default=None)


def _later(value: str | None, than: str | None) -> bool:
    return bool(value) and (not than or value > than)


def _status(has_draft: bool, saved_at: str | None, reports: list[dict]) -> str | None:
    newest, real = _newest(reports), _newest(reports, simulated=False)
    if newest is not None and newest.get("status") in RUNNING:
        return "running"
    real_failed = real is not None and real.get("status") != REAL_SUCCESS
    if has_draft:
        return "failed" if real_failed and _later(real.get("updated_at"), saved_at) else "created"
    if real is None:
        return None
    return "failed" if real_failed else "done"


def _job(reports: list[dict], saved_at: str | None) -> dict | None:
    newest = _newest(reports)
    if newest is None:
        return None
    simulation = _newest(reports, simulated=True)
    checked = (
        simulation is not None
        and simulation.get("status") == SIMULATION_SUCCESS
        and _later(simulation.get("updated_at"), saved_at)
    )
    return {"id": newest.get("job_id"), "detail": newest.get("error"), "checked": checked,
            "recover": newest.get("status") in RECOVERABLE and not newest.get("simulated")}


def _order(device: str, name: str, config: dict | None, links: list[Change], times: list[str], reports: list[dict],
           spaces: dict[str, str | None]) -> Order | None:
    # The last change of the draft: the saved parameters or a newer link plan (a device with links only has no
    # saved_at).
    changed_at = max([stamp for stamp in [config.get("saved_at"), *times] if stamp], default=None) if config else None
    status = _status(config is not None, changed_at, reports)
    if status is None:
        return None
    newest = _newest(reports)
    stamps = [stamp for stamp in [changed_at, newest.get("updated_at") if newest else None] if stamp]
    changes = tuple(_parameter_changes(config) + links + _stale_changes(config)) if config else ()
    return Order(
        device, name, spaces.get(device), status, max(stamps, default=None), changes, _job(reports, changed_at)
    )


def derive_orders(
    configs: list[dict],
    link_changes_by_device: dict[str, list[Change]],
    reports: list[dict],
    spaces: dict[str, str | None],
    plans: list[dict] = (),
    names: dict[str, str] | None = None,
) -> list[Order]:
    """One job per device with a draft or a real programming report, sorted by status and then newest first. `names` are
    the device
    names of the project: a device with a report but without a draft has no other source of its name."""
    by_config = {c["device"]: c for c in configs if isinstance(c, dict) and c.get("device")
                 and _programmable(c, link_changes_by_device.get(c["device"], []))}
    by_reports: dict[str, list[dict]] = {}
    for r in reports:
        if isinstance(r, dict) and r.get("device_id"):
            by_reports.setdefault(r["device_id"], []).append(r)
    names = {**(names or {}), **{device: config["name"] for device, config in by_config.items() if config.get("name")}}
    orders = []
    for device in sorted(set(by_config) | set(by_reports)):
        links = link_changes_by_device.get(device, [])
        order = _order(device, names.get(device, device), by_config.get(device), links, link_times(links, list(plans)),
                       by_reports.get(device, []), spaces)
        if order is not None:
            orders.append(order)
    orders.sort(key=lambda o: o.updated_at or "", reverse=True)
    orders.sort(key=lambda o: STATUS_ORDER.index(o.status))
    return orders
