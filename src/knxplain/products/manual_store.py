"""The manuals of a project on disk: `manuals/<sha256>.pdf` and `manuals/<sha256>.json` ({name, sha256, pages,
application_ids}).

The same file twice is one manual. The application ids are the products the user confirmed for a manual; a manual
without one helps
no device yet. Every write goes through a temporary file and a rename, so a broken write never leaves half a manual."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from knxplain.i18n import t
from knxplain.products.manuals import ManualError, index_manual

Raw = dict[str, Any]
MANUAL_ID = re.compile(r"^[0-9a-f]{64}$")


def missing_manual() -> str:
    return t("This manual does not exist.")


class ManualStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _write(self, path: Path, data: bytes) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(data)
        os.replace(temporary, path)

    def _path(self, manual_id: str, suffix: str) -> Path:
        if not MANUAL_ID.match(manual_id or ""):
            raise ManualError(missing_manual())
        return self.folder / f"{manual_id}{suffix}"

    def add(self, data: bytes, filename: str) -> tuple[Raw, bool]:
        """Read and keep a manual. Returns the entry and whether it is new (the same file again keeps its confirmed
        products)."""
        manual = index_manual(data, filename)
        known = self.get(manual["sha256"]) if self._path(manual["sha256"], ".json").exists() else None
        if known is not None:
            return known, False
        entry = {**manual, "application_ids": []}
        self._write(self._path(manual["sha256"], ".pdf"), data)
        self._write(self._path(manual["sha256"], ".json"), json.dumps(entry, ensure_ascii=False).encode())
        return entry, True

    def get(self, manual_id: str) -> Raw:
        path = self._path(manual_id, ".json")
        if not path.exists():
            raise ManualError(missing_manual())
        return json.loads(path.read_text(encoding="utf-8"))

    def all(self) -> list[Raw]:
        if not self.folder.exists():
            return []
        return sorted(
            (json.loads(p.read_text(encoding="utf-8")) for p in self.folder.glob("*.json")),
            key=lambda m: m["name"].casefold(),
        )

    def assign(self, manual_id: str, application_ids: list[str]) -> Raw:
        """The products the user confirmed for a manual (an empty list: it helps no device)."""
        entry = {**self.get(manual_id), "application_ids": sorted(set(application_ids))}
        self._write(self._path(manual_id, ".json"), json.dumps(entry, ensure_ascii=False).encode())
        return entry

    def file(self, manual_id: str) -> Path:
        path = self._path(manual_id, ".pdf")
        if not path.exists():
            raise ManualError(missing_manual())
        return path

    def remove(self, manual_id: str) -> None:
        """Delete a manual: its text index first, so a broken delete never leaves an entry without its PDF."""
        index = self._path(manual_id, ".json")
        if not index.exists():
            raise ManualError(missing_manual())
        index.unlink()
        self._path(manual_id, ".pdf").unlink(missing_ok=True)

    def for_application(self, application_id: str) -> list[Raw]:
        return [manual for manual in self.all() if application_id in manual.get("application_ids", [])]
