"""Read-only comparison of device tables with the project. Runs on demand, results are saved as JSON."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from xknx.exceptions import ManagementConnectionTimeout
from xknx.management import Management
from xknx.telegram import IndividualAddress

from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout, UnsupportedMask
from knxplain.devices.reader import read_device_mask, read_tables
from knxplain.devices.tables import compare_tables
from knxplain.i18n import t
from knxplain.projects.model import ProjectModel

log = logging.getLogger("knxplain")
MASK_TIMEOUT_SECONDS = 20
TABLE_TIMEOUT_SECONDS = 180

Row = dict[str, Any]


class ScanBusy(Exception):
    """A scan is already running."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def failure_text(reason: str) -> str:
    """The text for a reason code of `failure_reason`."""
    if reason == "no_response":
        return t("The device does not answer.")
    if reason == "not_loaded":
        return t("The application in the device is not loaded.")
    if reason == "unsupported":
        return t("The table format of this device is not supported yet.")
    return t("The device could not be read.")


def failure_reason(error: Exception) -> str:
    if isinstance(error, ManagementConnectionTimeout | TimeoutError):
        return "no_response"
    if isinstance(error, DeviceNotLoaded):
        return "not_loaded"
    if isinstance(error, UnsupportedMask | UnsupportedLayout):
        return "unsupported"
    return "error"


async def scan_device(management: Management, model: ProjectModel, address: str) -> Row:
    """Read one device and compare it with the project. Never raises, failures become a row with status 'error'."""
    started = time.monotonic()
    row: Row = {
        "device_id": address,
        "address": model.individual_address(address),
        "name": model.device_name(address),
        "mask": None,
        "scanned_at": _now(),
    }
    try:
        async with management.connection(IndividualAddress(model.individual_address(address))) as conn:
            mask = await asyncio.wait_for(read_device_mask(conn), MASK_TIMEOUT_SECONDS)
            row["mask"] = f"{mask:#06x}"
            actual = await asyncio.wait_for(read_tables(conn, mask), TABLE_TIMEOUT_SECONDS)
        diff = compare_tables(actual, model.expected_tables(address))
        row.update(
            status="match" if diff.matches else "differs",
            device_group_addresses=len(actual.group_addresses),
            device_links=len(actual.links),
            missing_in_device=[list(x) for x in diff.missing_in_device],
            extra_in_device=[list(x) for x in diff.extra_in_device],
        )
    except Exception as err:  # one failing device must not stop the scan
        row.update(status="error", reason=failure_reason(err), error=f"{type(err).__name__}: {err}")
    row["seconds"] = round(time.monotonic() - started, 1)
    return row


def findings(model: ProjectModel, row: Row) -> list[Row]:
    """Differences of one row in a form the UI can show without knowing about tables."""
    result = []
    for kind, key in (("missing", "missing_in_device"), ("extra", "extra_in_device")):
        for number, address in row.get(key, []):
            obj = model.object_by_number(row["device_id"], number)
            ga = model.group_addresses.get(address)
            result.append(
                {
                    "kind": kind,
                    "address": address,
                    "address_name": ga.name if ga else None,
                    "object_number": number,
                    "object_label": obj.label if obj else t("Object {number}", number=number),
                    "object_in_project": obj is not None,
                }
            )
    return result


class ScanService:
    def __init__(self, model: ProjectModel, path: Path | None = None) -> None:
        self._model = model
        self._path = path
        self._rows: dict[str, Row] = {}
        self._task: asyncio.Task[None] | None = None
        self._progress: Row = {"done": 0, "total": 0, "current": None}
        self._finished: str | None = None
        self._load()

    def rebind(self, model: ProjectModel) -> None:
        """Compare against a changed project from now on."""
        self._model = model

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, management: Management, devices: list[str] | None = None) -> None:
        """Start a background scan. Must be called inside the running event loop."""
        if self.running:
            raise ScanBusy
        wanted = devices or self._model.scannable_devices()
        unknown = [d for d in wanted if d not in set(self._model.scannable_devices())]
        if unknown:
            raise ValueError(t("Unknown devices: {devices}", devices=", ".join(unknown)))
        self._progress = {"done": 0, "total": len(wanted), "current": None}
        self._task = asyncio.create_task(self._run(management, wanted))

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()

    async def _run(self, management: Management, devices: list[str]) -> None:
        try:
            for address in devices:
                self._progress["current"] = address
                self._rows[address] = await scan_device(management, self._model, address)
                self._progress["done"] += 1
                self._save()
        except Exception:
            log.exception("Scan aborted")
        finally:
            self._progress["current"] = None
            self._finished = _now()
            self._save()

    def snapshot(self) -> Row:
        order = {address: i for i, address in enumerate(self._model.scannable_devices())}
        rows = sorted(self._rows.values(), key=lambda r: order.get(r["device_id"], len(order)))
        return {
            "state": "running" if self.running else "idle",
            "progress": dict(self._progress),
            "finished": self._finished,
            "rows": [{**row, "findings": findings(self._model, row)} for row in rows],
        }

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "format": "knxplain-scan",
                    "version": 2,
                    "finished": self._finished,
                    "rows": list(self._rows.values()),
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        os.replace(tmp, self._path)

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text())
            if not isinstance(data, dict) or data.get('format') != 'knxplain-scan' or data.get('version') != 2:
                raise ValueError(t("This scan format is not supported."))
            self._finished = data.get('finished')
            self._rows = {row['device_id']: row for row in data['rows']}
            from knxplain.devices.keys import require_device_id
            for key in self._rows:
                require_device_id(key)
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(t("The scan format is not supported or is damaged.")) from error
