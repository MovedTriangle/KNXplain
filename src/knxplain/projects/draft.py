"""Draft of planned changes. Persisted as JSON, applied on top of the imported project, never sent to the bus."""
from __future__ import annotations

import json
import copy
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from knxplain.i18n import t, t_plural
from knxplain.projects.changes import Change, RemoveFunctionUnit, change_from_dict, change_to_dict, is_device_placeholder
from knxplain.devices.keys import UnsupportedArtifact, reject_unsupported_artifact
from knxplain.projects.model import ProjectModel
from knxplain.projects.linking import LinkPlan
from knxplain.projects.functions import FunctionPlan

log = logging.getLogger("knxplain")


class DraftConflict(Exception):
    """A plan cannot be removed because later plans depend on it."""


class DraftStore:
    def __init__(self, base: ProjectModel, path: Path | None = None) -> None:
        self._base = base
        self._path = path
        self._lock = threading.Lock()
        self._plans: list[dict[str, Any]] = []
        self._model = base
        self.notes: list[str] = []
        self._load()

    @property
    def model(self) -> ProjectModel:
        """The imported project with all planned changes applied."""
        return self._model

    def plans(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._plans)

    def reload(self, base: ProjectModel) -> None:
        """Rebuild a validated link draft after a committed project transaction."""
        with self._lock:
            self._base = base
            self._plans, self._model = [], base
            self._load()

    def add(self, plan: LinkPlan | FunctionPlan) -> dict[str, Any]:
        record = self._record(plan)
        with self._lock:
            self._set([*self._plans, record])
        return copy.deepcopy(record)

    def add_many(self, plans: list[LinkPlan | FunctionPlan]) -> list[dict[str, Any]]:
        """Publish a reviewed set in one validated, atomic draft write."""
        records = [self._record(plan) for plan in plans]
        with self._lock:
            self._set([*self._plans, *records])
        return copy.deepcopy(records)

    @staticmethod
    def _record(plan: LinkPlan | FunctionPlan) -> dict[str, Any]:
        if not plan.ok:
            raise ValueError(t("Only plans without errors and with changes can be added to the draft."))
        record = {
            "id": uuid.uuid4().hex[:8],
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sender": plan.sender,
            "receiver": plan.receiver,
            "address": plan.address,
            "warnings": list(plan.warnings),
            "descriptions": list(plan.descriptions),
            "changes": [change_to_dict(c) for c in plan.changes],
        }
        if isinstance(plan, FunctionPlan):
            record.update(kind="function", function=copy.deepcopy(plan.function),
                          addresses=copy.deepcopy(list(plan.addresses)), reservation=copy.deepcopy(plan.reservation))
        if plan.reservation_warnings:
            record["reservation_warnings"] = copy.deepcopy(list(plan.reservation_warnings))
        return record

    def replace_function(self, function_id: str, plan: FunctionPlan) -> dict[str, Any]:
        """Replace the initial function proposal without changing dependent plan IDs."""
        record = self._record(plan)
        with self._lock:
            index = next((i for i, p in enumerate(self._plans) if p.get("function", {}).get("id") == function_id), None)
            if index is None:
                raise DraftConflict(t("This function draft no longer exists."))
            original = self._plans[index]
            record.update(id=original["id"], created=original["created"])
            record["changes"] = [change_to_dict(c) for c in plan.changes if not isinstance(c, RemoveFunctionUnit)]
            candidate = [*self._plans[:index], record, *self._plans[index + 1:]]
            try:
                self._set(candidate)
            except (ValueError, KeyError) as invalid:
                raise DraftConflict(t("Later changes need the previous role addresses. Remove them first or keep the addresses.")) from invalid
        return copy.deepcopy(record)

    def remove(self, plan_id: str) -> bool:
        with self._lock:
            index = next((i for i, p in enumerate(self._plans) if p["id"] == plan_id), None)
            if index is None:
                return False
            self._check_removable(index)
            self._set([p for i, p in enumerate(self._plans) if i != index])
        return True

    def clear(self) -> None:
        with self._lock:
            self._set([])

    def rebase(self, base: ProjectModel) -> list[str]:
        """Continue on a changed project, e.g. after a device reading. Returns the ids of plans that no longer fit.

        A plan whose group addresses and links the device holds now is fulfilled and leaves the draft; a plan the
        device holds in part keeps only its open changes (notes via `take_notes`)."""
        with self._lock:
            previous, self._base = self._base, base
            kept: list[dict[str, Any]] = []
            dropped: list[str] = []
            for plan in self._plans:
                try:
                    base.with_changes(self._flatten([*kept, plan]))
                    kept.append(plan)
                except (KeyError, ValueError):
                    open_part = self._open_part(base, kept, plan)
                    if open_part is None:
                        dropped.append(plan["id"])
                        self.notes.append(t("{plan} discarded: no longer fits the state of the devices.", plan=self._plan_label(plan, base, previous)))
                    elif open_part["changes"]:
                        kept.append(open_part)
            self._set(kept)
        return dropped

    def _open_part(self, base: ProjectModel, kept: list[dict[str, Any]], plan: dict[str, Any]) -> dict[str, Any] | None:
        """The plan without the changes the project holds already, or None if the rest does not fit either. A function
        keeps its unit and its open links when one device already holds its part (job dbbf8c1a)."""
        raw = base.with_changes(self._flatten(kept))._raw
        open_changes = [c for c in plan["changes"] if not self._holds(raw, c)]
        if len(open_changes) == len(plan["changes"]):
            return None
        rest = {**copy.deepcopy(plan), "changes": open_changes}
        try:
            base.with_changes(self._flatten([*kept, rest]))
        except (KeyError, ValueError):
            return None
        label = self._plan_label(plan, base, self._base)
        self.notes.append(t("{plan}: arrived in the device, the draft is dropped.", plan=label) if not open_changes else
                          t_plural("{plan}: parts arrived in the device, {count} change stays open.",
                                   "{plan}: parts arrived in the device, {count} changes stay open.", len(open_changes), plan=label))
        return rest

    @staticmethod
    def _plan_label(plan: dict[str, Any], *models: ProjectModel) -> str:
        """The name of a plan: the function, or the two objects by device and object name (never their ids)."""
        if plan.get("kind") == "function":
            return t("Function draft {name}", name=plan['function'].get('name', '')).rstrip()

        def name(object_id: str) -> str:
            for model in models:
                info = model.objects.get(object_id)
                if info is not None:
                    return f"{info.device_name} › {info.label}"
            return t("an object that no longer exists")
        return t("Link draft {sender} → {receiver}", sender=name(plan['sender']), receiver=name(plan['receiver']))

    @staticmethod
    def _holds(raw: dict[str, Any], change: dict[str, Any]) -> bool:
        """Whether the project already holds what a change asks for. A group address that the device only reported
        as a placeholder is not held: the plan still carries the name and type of the user."""
        kind = change["kind"]
        if kind == "create_group_address":
            entry = raw["group_addresses"].get(change["address"])
            return entry is not None and not is_device_placeholder(change["address"], entry)
        if kind == "link_object":
            return change["address"] in raw["communication_objects"].get(change["object_id"], {}).get("group_address_links", [])
        return False

    def take_notes(self) -> list[str]:
        """The notes of the last rebases, once."""
        with self._lock:
            notes, self.notes = self.notes, []
        return notes

    def _check_removable(self, index: int) -> None:
        created = {c["address"] for c in self._plans[index]["changes"] if c["kind"] == "create_group_address"}
        for later in self._plans[index + 1 :]:
            if any(c.get("address") in created for c in later["changes"]):
                raise DraftConflict(t("Later changes use {addresses}. Remove them first.", addresses=", ".join(sorted(created))))
        try:
            self._base.with_changes(self._flatten([p for i, p in enumerate(self._plans) if i != index]))
        except (ValueError, KeyError) as conflict:
            raise DraftConflict(t("Later changes need this function or its reserved area. Remove them first.")) from conflict

    def _set(self, plans: list[dict[str, Any]]) -> None:
        model = self._base.with_changes(self._flatten(plans))
        self._save(plans)
        self._plans, self._model = plans, model

    @staticmethod
    def _flatten(plans: list[dict[str, Any]]) -> list[Change]:
        return [change_from_dict(c) for plan in plans for c in plan["changes"]]

    def _save(self, plans: list[dict[str, Any]]) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"format": "knxplain-link-draft", "version": 2, "plans": plans}, ensure_ascii=False, indent=1))
        os.replace(tmp, self._path)

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text())
            reject_unsupported_artifact(data, 'knxplain-link-draft', 'plans')
            if not isinstance(data, dict) or data.get('format') != 'knxplain-link-draft' or data.get('version') != 2:
                raise ValueError('Dieses Entwurfsformat wird nicht unterstützt.')  # i18n-ok: caught below, only logged
            self._set(data['plans'])
        except UnsupportedArtifact:
            raise
        except (KeyError, ValueError, TypeError):
            broken = self._path.with_suffix(".broken")
            log.exception("Draft %s does not fit the project, moved to %s", self._path, broken)
            os.replace(self._path, broken)
            self._plans, self._model = [], self._base
