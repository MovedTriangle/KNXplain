"""Find the devices on a line by asking every address, then read what each device reports. Read-only.

The existence check is the method of the line scan (NM_IndividualAddress_Check): open a connection, ask for
the device descriptor, no answer means there is no device. To keep a whole line fast the wait for a
reply is shortened for the first pass and many addresses are asked at once. Devices the project already knows
but that stayed silent are asked again with the full wait from the specification before they count as missing.
Everything a device reports (mask, application, links) is described with the product databases (.knxprod).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from xknx.exceptions import ManagementConnectionRefused
from xknx.management import Management
from xknx.management import management as xknx_management
from xknx.management.procedures import dmp_interface_object_read_r, nm_individual_address_check_conn
from xknx.telegram import IndividualAddress

from knxplain.products.application import (
    closest_application,
    index_applications,
    pick_product,
    read_manufacturer_name,
    read_products,
)
from knxplain.devices.reader import read_device_mask, read_order_info, read_program_version, read_raw_tables
from knxplain.devices.reader import resolve_live_profile, read_family_details
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.tables import DeviceTables, compare_tables
from knxplain.devices.identity import serial_hex
from knxplain.devices.keys import UnsupportedArtifact, reject_unsupported_artifact
from knxplain.projects.model import ProjectModel
from knxplain.products.database import product_files
from knxplain.devices.scan import failure_reason, failure_text
from knxplain.i18n import t

log = logging.getLogger("knxplain")
Row = dict[str, Any]

QUICK_ACK_TIMEOUT = 0.7  # seconds a probe waits for an answer in the first pass, the specification uses 3
CONFIRM_CONCURRENCY = 8
DEFAULT_CONCURRENCY = 16
INSPECT_TIMEOUT_SECONDS = 120
FIRST_ADDRESS, LAST_ADDRESS = 1, 254  # 255 is the address of our own tunnel
EMPTY_APPLICATION = (0xFFFF, 0xFF)  # what a device reports when no application is loaded
_LINE = re.compile(r"(\d|1[0-5])\.(\d|1[0-5])")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def address_key(address: str) -> tuple[int, ...]:
    return tuple(int(part) for part in address.split("."))


@contextmanager
def ack_timeout(seconds: float) -> Iterator[None]:
    """Shorten the wait for an acknowledgement of the shared management code. Nothing else may use it meanwhile."""
    previous = xknx_management.MANAGEMENT_ACK_TIMEOUT
    xknx_management.MANAGEMENT_ACK_TIMEOUT = seconds
    try:
        yield
    finally:
        xknx_management.MANAGEMENT_ACK_TIMEOUT = previous


@contextmanager
def quiet_management() -> Iterator[None]:
    """Hide the resend notes of xknx while empty addresses are asked. Warnings and errors stay visible."""
    logger = logging.getLogger("xknx.management")
    previous = logger.level
    logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        logger.setLevel(previous)


async def probe_address(management: Management, address: str) -> bool:
    """True if a device answers at this individual address (or refuses the connection, which also means it exists)."""
    try:
        async with management.connection(IndividualAddress(address)) as conn:
            return await nm_individual_address_check_conn(conn)
    except ManagementConnectionRefused:
        return True


async def probe_range(
    management: Management, prefix: str, first: int, last: int, *, concurrency: int = DEFAULT_CONCURRENCY,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> list[str]:
    """Ask the addresses prefix.first to prefix.last, many at once, and return those with a device."""
    semaphore = asyncio.Semaphore(concurrency)
    present: list[str] = []
    done = 0
    total = last - first + 1

    async def ask(number: int) -> None:
        nonlocal done
        address = f"{prefix}.{number}"
        async with semaphore:
            try:
                found = await probe_address(management, address)
            except Exception:  # one odd address must not stop the search
                log.exception("Probing %s failed", address)
                found = False
        done += 1
        if found:
            present.append(address)
        if on_progress:
            on_progress(done, total, address)

    await asyncio.gather(*(ask(number) for number in range(first, last + 1)))
    return sorted(present, key=address_key)


def _describe(found: Row, index: dict, manufacturer_names: dict[str, str | None]) -> None:
    """Add application, product and manufacturer names from the product databases, if one is known."""
    program = found["program"]
    match = closest_application(index, program["manufacturer"], program["number"], program["version"])
    if match is None:
        return
    entry, file_version = match
    found["application"] = {
        "id": entry["id"],
        "name": entry["name"],
        "file": entry["file"].name,
        "version": file_version,
        "exact": file_version == program["version"],
    }
    products = read_products(entry["file"], entry["id"])
    product = pick_product(products, found["order_info"])
    if product is not None:
        found["product"] = {
            "name": product.product_text or product.hardware_name,
            "hardware": product.hardware_name,
            "order_number": product.order_number,
        }
    elif products:
        found["product_candidates"] = [p.product_text or p.hardware_name for p in products]
    manufacturer_id = f"M-{program['manufacturer']:04X}"
    if manufacturer_id not in manufacturer_names:
        manufacturer_names[manufacturer_id] = read_manufacturer_name(entry["file"], manufacturer_id)
    found["manufacturer_name"] = manufacturer_names[manufacturer_id]


async def read_serial_number(conn, profile) -> str | None:
    """The KNX serial number at the place the mask declares (resource DeviceSerialNumber), as hex. None if the mask has
    none."""
    resource = profile.resource("DeviceSerialNumber")
    location = None if resource is None else next((c for c in resource if c.tag.rsplit("}", 1)[-1] == "Location"), None)
    if location is None or location.get("AddressSpace") != "SystemProperty":
        return None
    raw = await dmp_interface_object_read_r(
        conn, int(location.get("InterfaceObjectRef")), int(location.get("PropertyID")), 1, 1
    )
    return serial_hex(raw)


async def _optional_serial_number(conn, profile, address: str) -> str | None:
    """The serial number only helps to tell devices apart; a device that does not give it is still a found device."""
    try:
        return await asyncio.wait_for(read_serial_number(conn, profile), 20)
    except (ValueError, TimeoutError) as reason:
        log.info("No serial number from %s: %s", address, str(reason) or type(reason).__name__)
        return None
    except Exception:
        log.info("No serial number from %s", address, exc_info=True)
        return None


async def inspect_device(
    management: Management, address: str, index: dict, manufacturer_names: dict[str, str | None], *, catalog=None
) -> Row:
    """Read mask, application and links of one device and describe them. Failures become a `problem` text."""
    found: Row = {
        "observation_id": uuid.uuid4().hex,
        "address": address,
        "mask": None,
        "program": None,
        "application": None,
        "product": None,
        "product_candidates": [],
        "order_info": "",
        "serial_number": None,
        "manufacturer_name": None,
        "tables": None,
        "problem": None,
        "inspected_at": _now(),
    }
    try:
        async with management.connection(IndividualAddress(address)) as conn:
            mask = await asyncio.wait_for(read_device_mask(conn), 20)
            found["mask"] = f"{mask:#06x}"
            profile = await resolve_live_profile(conn, mask, catalog)
            found['mask_profile'] = profile.describe()
            if not profile.capabilities:
                profile.require('program_identity')
            if profile.supports('order_info'):
                found["order_info"] = await asyncio.wait_for(read_order_info(conn, profile), 20)
            found["serial_number"] = await _optional_serial_number(conn, profile, address)
            program = (await asyncio.wait_for(read_program_version(conn, profile), 30)
                       if profile.supports('program_identity') else None)
            if program is not None:
                found["program"] = {
                    "manufacturer": program.manufacturer,
                    "number": program.number,
                    "version": program.version,
                }
                _describe(found, index, manufacturer_names)
            try:
                if profile.supports('tables'):
                    raw_tables = await asyncio.wait_for(read_raw_tables(conn, profile), INSPECT_TIMEOUT_SECONDS)
                    tables = raw_tables.decode()
                    found["tables"] = {
                        "group_addresses": list(tables.group_addresses),
                        "links": sorted([n, g] for n, g in tables.links),
                    }
                    found['table_reading'] = {'layout': raw_tables.layout, 'address': raw_tables.address.hex(),
                                              'association': raw_tables.association.hex()}
                else:
                    found['family_details'] = await asyncio.wait_for(
                        read_family_details(conn, profile), INSPECT_TIMEOUT_SECONDS
                    )
            except Exception as err:  # the tables are optional, mask and application are still useful
                _record_problem(found, err)
    except Exception as err:
        _record_problem(found, err)
    return found


def _record_problem(found: Row, err: Exception) -> None:
    """The text for the user, the reason code for the screen (for example `not_loaded`) and the technical error."""
    found["reason"] = failure_reason(err)
    found["problem"] = failure_text(found["reason"])
    found["technical"] = f"{type(err).__name__}: {err}"


def project_device_at(model: ProjectModel, address: str) -> str | None:
    """The real project device at a bus address. A dummy device holds its address on paper only."""
    device_id = model.device_id_at_address(address)
    return None if device_id is not None and model.is_dummy(device_id) else device_id


def classify(model: ProjectModel, found: Row) -> Row:
    """How a found device relates to the project: new, known, other application or unreadable."""
    address = project_device_at(model, found["address"])
    program = found["program"]
    if not model.has_device(address):
        return {"status": "new", "differences": None}
    if program is None:
        return {"status": "unreadable", "differences": None}
    if (program["number"], program["version"]) == EMPTY_APPLICATION:
        return {"status": "no_application", "differences": None}
    if model.project_application_version(address) != (program["number"], program["version"]):
        return {"status": "other_application", "differences": None}
    if found["tables"] is None:
        return {"status": "known", "differences": None}
    actual = DeviceTables(
        None, tuple(found["tables"]["group_addresses"]), frozenset((n, g) for n, g in found["tables"]["links"])
    )
    diff = compare_tables(actual, model.expected_tables(address))
    return {"status": "known", "differences": len(diff.missing_in_device) + len(diff.extra_in_device)}


class DiscoveryService:
    def __init__(self, model: ProjectModel, products: list[Path] | None = None, path: Path | None = None) -> None:
        self._model = model
        self._products = products or []
        self._path = path
        self._task: asyncio.Task[None] | None = None
        self._progress: Row = {"phase": None, "done": 0, "total": 0, "current": None}
        self._result: Row = {}
        self._load()

    def observation(self, observation_id: str) -> Row:
        from knxplain.devices.keys import require_device_id
        require_device_id(observation_id)
        for row in self._result.get('devices', []):
            if row.get('observation_id') == observation_id:
                return dict(row)
        raise KeyError(t("Bus observation not found; search again."))

    def rebind(self, model: ProjectModel) -> None:
        """Classify against a changed project from now on."""
        self._model = model

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(
        self, management: Management, line: str = "1.1", first: int = FIRST_ADDRESS, last: int = LAST_ADDRESS
    ) -> None:
        """Start a search in the background. Must be called inside the running event loop."""
        if self.running:
            raise RuntimeError("A search is already running")  # i18n-ok: technical
        if not _LINE.fullmatch(line):
            raise ValueError(t("Invalid line '{line}'. Expected area.line, for example 1.1.", line=line))
        if not FIRST_ADDRESS <= first <= last <= LAST_ADDRESS:
            raise ValueError(
                t("The address range must lie within {first} to {last}.", first=FIRST_ADDRESS, last=LAST_ADDRESS)
            )
        self._progress = {"phase": "search", "done": 0, "total": last - first + 1, "current": None}
        self._task = asyncio.create_task(self._run(management, line, first, last))

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()

    def _set_progress(self, phase: str, done: int, total: int, current: str | None) -> None:
        self._progress = {"phase": phase, "done": done, "total": total, "current": current}

    async def _run(self, management: Management, line: str, first: int, last: int) -> None:
        try:
            with quiet_management():
                with ack_timeout(QUICK_ACK_TIMEOUT):
                    present = await probe_range(
                        management, line, first, last,
                        on_progress=lambda d, t, a: self._set_progress("search", d, t, a),
                    )
                present, absent = await self._confirm_known(management, line, first, last, present)
            devices = await self._inspect(management, present)
            self._result = {
                "format": "knxplain-discovery",
                "version": 2,
                "line": line,
                "first": first,
                "last": last,
                "finished": _now(),
                "present": present,
                "confirmed_absent": absent,
                "devices": devices,
            }
            self._save()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Bus search aborted")
        finally:
            self._progress = {"phase": None, "done": 0, "total": 0, "current": None}

    async def _confirm_known(
        self, management: Management, line: str, first: int, last: int, present: list[str]
    ) -> tuple[list[str], list[str]]:
        """Ask project devices that stayed silent once more with the full wait of the specification."""
        silent = [
            a
            for key in self._model.real_devices()
            for a in [self._model.individual_address(key)]
            if a.rsplit(".", 1)[0] == line and first <= int(a.rsplit(".", 1)[1]) <= last and a not in present
        ]
        found, absent = list(present), []
        semaphore = asyncio.Semaphore(CONFIRM_CONCURRENCY)

        async def again(address: str) -> None:
            async with semaphore:
                try:
                    exists = await probe_address(management, address)
                except Exception:
                    exists = False
            (found if exists else absent).append(address)
            self._set_progress("confirm", len(found) + len(absent) - len(present), len(silent), address)

        self._set_progress("confirm", 0, len(silent), None)
        await asyncio.gather(*(again(a) for a in silent))
        return sorted(found, key=address_key), sorted(absent, key=address_key)

    async def _inspect(self, management: Management, present: list[str]) -> list[Row]:
        paths = product_files(self._products)
        index = await asyncio.to_thread(index_applications, paths)
        try:
            catalog = await asyncio.to_thread(MaskCatalog.from_products, paths)
        except Exception as error:
            # Keep descriptor-only observations even if local mask data is broken.
            catalog = MaskCatalog()
            catalog.error = t("The local mask data cannot be used: {error}", error=error)
        names: dict[str, str | None] = {}
        devices = []
        for number, address in enumerate(present):
            self._set_progress("read", number, len(present), address)
            observation = await inspect_device(management, address, index, names, catalog=catalog)
            observation['device_id'] = project_device_at(self._model, address)
            devices.append(observation)
        return devices

    def snapshot(self) -> Row:
        result = self._result
        # The file keeps the reason code; the problem text follows the language of now.
        devices = [
            {
                **d,
                "device_id": d.get("device_id"),
                **({"problem": failure_text(d["reason"])} if d.get("reason") else {}),
                **classify(self._model, d),
            }
            for d in result.get("devices", [])
        ]
        known = {d["address"] for d in result.get("devices", [])}
        return {
            "state": "running" if self.running else "idle",
            "progress": dict(self._progress),
            "line": result.get("line"),
            "finished": result.get("finished"),
            "devices": devices,
            "not_found": [
                {
                    "device_id": project_device_at(self._model, a),
                    "address": a,
                    "name": self._model.device_name(project_device_at(self._model, a)),
                }
                for a in result.get("confirmed_absent", [])
                if a not in known
            ],
            "products": [str(p) for p in self._products],
        }

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._result, ensure_ascii=False, indent=1))
        os.replace(tmp, self._path)

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text())
            reject_unsupported_artifact(data, 'knxplain-discovery', 'devices')
            if not isinstance(data, dict) or data.get('format') != 'knxplain-discovery' or data.get('version') != 2:
                raise ValueError(t("This search format is not supported."))
            self._result = data
        except UnsupportedArtifact:
            raise
        except ValueError:
            log.exception("Ignoring unreadable discovery file %s", self._path)
