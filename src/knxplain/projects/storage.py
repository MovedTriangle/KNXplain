"""The project file the app owns.

A project is a folder: `project.json` (devices, group addresses, links, rooms), plus the draft and the last
device comparison. The app edits `project.json` through this store: every save keeps a backup of the previous
file and adds an entry to the history inside the file. An import never overwrites an existing project.
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from knxplain.projects.format import META_KEY, SCHEMA_VERSION, encode_project, read_project
from knxplain.i18n import english, t
from knxplain.devices.facts import objects_of
from knxplain.devices.keys import with_device_keys

BACKUPS_TO_KEEP = 30

Raw = dict[str, Any]


class ProjectExists(Exception):
    """A project file is already there and must not be overwritten silently."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ProjectStore:
    def __init__(self, path: Path, data: Raw, profiles_folder: Path | None = None, write_profiles: bool = True) -> None:
        self.path = path
        self.data = data
        self._profiles_folder = profiles_folder
        self._write_profiles = write_profiles

    @classmethod
    def create(cls, path: Path, raw: Raw, name: str, source: str = "", force: bool = False) -> ProjectStore:
        """Create a new project file from imported data. Refuses to replace an existing project unless forced."""
        if path.exists() and not force:
            raise ProjectExists(t("{path} already exists. An import would overwrite your corrections.", path=path))
        now = _now()
        meta = {
            "schema_version": SCHEMA_VERSION,
            "name": name,
            "created": now,
            "modified": now,
            "sources": [source] if source else [],
            "history": [{"at": now, "action": "create", "detail": source or "empty project"}],
        }
        identified, _ = with_device_keys(raw)
        store = cls(path, {**identified, META_KEY: meta})
        encode_project(store.data)  # validate before a forced replacement or backup
        store._backup()
        store._write(store.data)
        store.ensure_folders()
        return store

    @classmethod
    def open(cls, path: Path, *, profiles_folder: Path | None = None, write_profiles: bool = True) -> ProjectStore:
        """Open a project. A staging copy can read the profiles of the real project and keep them untouched."""
        return cls(path, read_project(path, profiles_folder=profiles_folder), profiles_folder, write_profiles)

    @property
    def meta(self) -> Raw:
        return self.data[META_KEY]

    @property
    def folder(self) -> Path:
        return self.path.parent

    @property
    def settings(self) -> Raw:
        """Settings that belong to the project, for example where its product databases live."""
        return self.meta.get("settings", {})

    @property
    def product_data_folder(self) -> Path:
        """Original product databases belonging to this project."""
        return self.folder / "product-data"

    @property
    def manuals_folder(self) -> Path:
        """Technical manuals (PDF) of the manufacturers with their text index, belonging to this project."""
        return self.folder / "manuals"

    @property
    def device_profiles_folder(self) -> Path:
        """Device profiles belonging to this project. They hold the facts and the last reading of each device."""
        return self._profiles_folder or self.folder / "device-profiles"

    def product_directories(self) -> list[Path]:
        return [self.product_data_folder]

    def ensure_folders(self) -> None:
        self.product_data_folder.mkdir(parents=True, exist_ok=True)
        self.device_profiles_folder.mkdir(parents=True, exist_ok=True)

    def save(self, action: str, messages: list[str], data: Raw | None = None, meta_update: Raw | None = None) -> None:
        """Replace the project data (keeping the meta block, except for `meta_update`), log the action and keep a backup of the old file.
        The history is English in every interface language: each message goes in through english()."""
        if isinstance(messages, str):
            raise TypeError("messages must be a list of texts, not one text")  # i18n-ok: technical
        detail = "; ".join(english(message) for message in messages)
        candidate = copy.deepcopy(self.data if data is None else {**data, META_KEY: self.meta})
        candidate, _ = with_device_keys(candidate)
        candidate[META_KEY].update(copy.deepcopy(meta_update or {}))
        now = _now()
        candidate[META_KEY]["modified"] = now
        history = candidate[META_KEY]["history"]
        history.append({"at": now, "action": action, "detail": detail})
        encode_project(candidate)  # reject invalid data before touching disk or in-memory state
        self._backup()
        self._write(candidate)
        self.data = candidate

    def _backup(self) -> None:
        if not self.path.exists():
            return
        backups = self.folder / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        (backups / f"project-{stamp}.json").write_bytes(self.path.read_bytes())
        for old in sorted(backups.glob("project-*.json"))[:-BACKUPS_TO_KEEP]:
            old.unlink()

    def _write(self, data: Raw) -> None:
        encode_project(data)
        if self._write_profiles:
            from knxplain.devices.profile_store import DeviceProfileStore
            profiles = DeviceProfileStore(self.device_profiles_folder)
            for identifier, device in data["devices"].items():
                # A device with a profile problem has no facts and is left alone, so its damaged file stays as it is.
                profiles.write_device_state(device, objects_of(data, identifier))  # first: a project file never refers to facts that are not stored yet
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(encode_project(data), ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)
