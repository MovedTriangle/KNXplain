"""Sender x receiver matrix of the planning board "Verknüpfungs-Matrix".

Rows are the communication objects of sensor devices (switches, sensors), columns those of actuator devices, split by
`ProjectModel.is_actuator` like `object_list` does. A cell is `linked` (both objects share a group address),
`possible` (one click can link them) or `incompatible` (with a reason). The checks run in the order of `plan_link`
(direction, shared address, datapoint type), so a `possible` cell is never one that `plan_link` refuses for these
reasons. It is an upper bound: the link preview stays the authority, e.g. when joining the address of a function
would break that function.

Paging: `offset`/`limit` page the rows, `col_offset`/`limit` page the columns, both after the filters. Rows and columns
are sorted by room, device name, object number and id, a stable total order. Only the cells of the page are computed
(at most limit x limit, limit at most 60). `only_unlinked` hides the rows without an open (`possible`) cell, columns
stay. `total_rows`/`total_cols` count after the filters, before paging. The room filter applies to the rows only and
includes the rooms below the chosen floor or area: actuators sit in the cabinet, so every actuator stays a column. The trade filter (`trade`, a number from 0 to 31) keeps the objects that function
units of that trade bind. The answer also lists `trades` (the trades that have function units, for the sidebar) and `links`
(address and owning function of every linked cell of the page).
"""
from __future__ import annotations

from typing import Any
from weakref import WeakKeyDictionary

from knxplain.i18n import t
from knxplain.projects.addressing import space_index
from knxplain.projects.function_groups import defined_trades
from knxplain.projects.function_templates import trades
# Private helpers on purpose: making them public is a later cleanup, to be agreed with the user.
from knxplain.projects.linking import _check_objects, _common_dpt
from knxplain.projects.model import ObjectInfo, ProjectModel

MAX_LIMIT = 60
LINKED, POSSIBLE, INCOMPATIBLE = "linked", "possible", "incompatible"
Cell = tuple[str, str]
_UNITS: WeakKeyDictionary[Any, dict[str, Any]] = WeakKeyDictionary()


def _main_type(label: str) -> str:
    return label.partition(".")[0]


def _devices_in(model: ProjectModel, space_id: str) -> set[str]:
    spaces = space_index(model.project_data())
    if space_id not in spaces:
        raise ValueError(t("Unknown room or area."))
    return {summary["id"] for summary in model.device_summaries()
            if (own := summary["space_id"]) and (own == space_id or space_id in spaces[own]["ancestors"])}


def _units(model: ProjectModel) -> dict[str, Any]:
    """Per model, once: the objects of every trade, the trades that exist and the function unit that owns each address."""
    found = _UNITS.get(model)
    if found is None:
        by_trade: dict[int, set[str]] = {}
        counts: dict[int, int] = {}
        owner: dict[str, str] = {}
        for unit in model.project_data().get("function_units", {}).values():
            counts[unit["trade"]] = counts.get(unit["trade"], 0) + 1
            by_trade.setdefault(unit["trade"], set()).update(oid for binding in unit["roles"].values() for oid in binding.get("objects", []))
            for binding in unit["roles"].values():
                owner.setdefault(binding["address"], unit["id"])
        found = _UNITS[model] = {"objects": by_trade, "owner": owner, "counts": counts}
    return found


def _trades(model: ProjectModel) -> list[dict[str, Any]]:
    """Every Gewerk of the project (the function groups) and every trade a function uses, with the number of functions in it."""
    names = defined_trades(model.project_data())
    counts = _units(model)["counts"]
    return [{"id": trade, "name": names.get(trade) or trades().get(trade) or t("Trade {number}", number=trade), "functions": counts.get(trade, 0)} for trade in sorted({*names, *counts})]


def _sorted(objects: list[ObjectInfo]) -> list[ObjectInfo]:
    return sorted(objects, key=lambda o: (o.location, o.device_name, o.number, o.id))


def _axes(model: ProjectModel, space_id: str | None, trade: int | None = None) -> tuple[list[ObjectInfo], list[ObjectInfo]]:
    """(sender rows, receiver columns), sorted and cut to the trade. The room cuts only the rows: actuators sit in the
    cabinet, not in the room they switch."""
    allowed = None if space_id is None else _devices_in(model, space_id)
    of_trade = None if trade is None else _units(model)["objects"].get(trade, set())
    kinds: dict[str, bool] = {}
    rows, cols = [], []
    for obj in model.objects.values():
        if of_trade is not None and obj.id not in of_trade:
            continue
        if obj.device not in kinds:
            kinds[obj.device] = model.is_actuator(obj.device)
        if kinds[obj.device]:
            cols.append(obj)
        elif allowed is None or obj.device in allowed:
            rows.append(obj)
    return _sorted(rows), _sorted(cols)


def _joining_conflict(model: ProjectModel, sender: ObjectInfo, receiver: ObjectInfo) -> str | None:
    """The check of `linking._reuse`: the object that joins an existing address must fit its datapoint type."""
    if sender.group_addresses:
        address, added = sender.group_addresses[0], receiver
    else:
        address, added = receiver.group_addresses[0], sender
    group = model.group_addresses.get(address)
    declared = group.dpt if group else None
    if declared and added.dpts and declared not in added.dpts and _main_type(declared) not in {_main_type(d) for d in added.dpts}:
        return t("Data type: {address} has {declared}, the object {own}.", address=address, declared=declared, own=added.dpts[0])
    return None


def _type_conflict(model: ProjectModel, sender: ObjectInfo, receiver: ObjectInfo, memo: dict) -> str | None:
    if sender.group_addresses or receiver.group_addresses:
        return _joining_conflict(model, sender, receiver)
    if (sender.dpts, receiver.dpts) not in memo:
        memo[sender.dpts, receiver.dpts] = next(iter(_common_dpt(sender, receiver)[2]), None)
    return memo[sender.dpts, receiver.dpts]


def _cell(model: ProjectModel, sender: ObjectInfo, receiver: ObjectInfo, memo: dict) -> Cell:
    errors = _check_objects(sender, receiver)
    if errors:
        return INCOMPATIBLE, t("Direction: {errors}", errors=" ".join(errors))
    shared = next((a for a in sender.group_addresses if a in receiver.group_addresses), None)
    if shared:
        return LINKED, t("Connected via {address} “{name}”.", address=shared, name=model.group_addresses[shared].name)
    conflict = _type_conflict(model, sender, receiver, memo)
    return (INCOMPATIBLE, conflict) if conflict else (POSSIBLE, "")


def _links(model: ProjectModel, rows: list[ObjectInfo], cols: list[ObjectInfo], cells: dict[str, str]) -> dict[str, dict[str, str]]:
    """The shared address and the id of the function unit that owns it ("" if none) for every linked cell of the page."""
    owner = _units(model)["owner"]
    found = {}
    for sender in rows:
        for receiver in cols:
            if cells.get(f"{sender.id}|{receiver.id}") == LINKED:
                address = next(a for a in sender.group_addresses if a in receiver.group_addresses)
                found[f"{sender.id}|{receiver.id}"] = {"address": address, "function_id": owner.get(address, "")}
    return found


def _has_open_cell(model: ProjectModel, sender: ObjectInfo, receivers: list[ObjectInfo], memo: dict) -> bool:
    return sender.sends and any(_cell(model, sender, r, memo)[0] == POSSIBLE for r in receivers)


def _checked_paging(offset: int, limit: int, col_offset: int) -> None:
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(t("The limit must lie between 1 and {maximum}.", maximum=MAX_LIMIT))
    if offset < 0 or col_offset < 0:
        raise ValueError(t("The offset must be at least 0."))


def _room(obj: ObjectInfo) -> str:
    return " › ".join(obj.location)


def _row(obj: ObjectInfo) -> dict[str, str]:
    return {"id": obj.id, "name": obj.device_name, "sub": obj.label, "room": _room(obj)}


def _col(obj: ObjectInfo) -> dict[str, str]:
    return {**_row(obj), "tag": ", ".join(obj.dpts)}


def build_matrix(model: ProjectModel, space_id: str | None, only_unlinked: bool, offset: int, limit: int,
                 *, col_offset: int = 0, trade: int | None = None) -> dict[str, Any]:
    _checked_paging(offset, limit, col_offset)
    if trade is not None and not 0 <= trade <= 31:
        raise ValueError(t("Unknown trade."))
    rows, cols = _axes(model, space_id, trade)
    memo: dict = {}
    if only_unlinked:
        receiving = [c for c in cols if c.receives]
        rows = [r for r in rows if _has_open_cell(model, r, receiving, memo)]
    page_rows, page_cols = rows[offset:offset + limit], cols[col_offset:col_offset + limit]
    cells: dict[str, str] = {}
    reasons: dict[str, str] = {}
    for sender in page_rows:
        for receiver in page_cols:
            state, reason = _cell(model, sender, receiver, memo)
            cells[f"{sender.id}|{receiver.id}"] = state
            if reason:
                reasons[f"{sender.id}|{receiver.id}"] = reason
    return {"rows": [_row(r) for r in page_rows], "cols": [_col(c) for c in page_cols], "cells": cells,
            "reasons": reasons, "total_rows": len(rows), "total_cols": len(cols), "trades": _trades(model),
            "links": _links(model, page_rows, page_cols, cells)}
