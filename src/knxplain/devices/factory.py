"""Factory-new devices found by the bus search: no application is loaded, so the user chooses the product. Read-only on
the bus."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xknx.management import Management
from xknx.telegram import IndividualAddress

from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.devices.acquisition import EMPTY_APPLICATION
from knxplain.devices.reader import read_device_mask, resolve_live_profile
from knxplain.i18n import t
from knxplain.products.candidates import Candidate, factory_candidates

NOT_LOADED = "not_loaded"


def is_factory_new(observation: dict[str, Any]) -> bool:
    """The bus search found the device, but no application is loaded in it."""
    program = observation.get("program")
    if isinstance(program, dict):
        return (program.get("number"), program.get("version")) == EMPTY_APPLICATION
    return observation.get("reason") == NOT_LOADED


def _mask(observation: dict[str, Any]) -> int | None:
    try:
        return int(observation.get("mask") or "", 16)
    except ValueError:
        return None


def candidates_for(observation: dict[str, Any], files: list[Path]) -> list[Candidate]:
    return factory_candidates(files, observation.get("serial_number"), _mask(observation))


async def read_factory_identity(management: Management, address: str, *, catalog=None) -> tuple[int, str | None]:
    """Mask and serial number at the address, read again before the adoption."""
    from knxplain.devices.discovery import read_serial_number
    async with management.connection(IndividualAddress(address)) as connection:
        conn = ReadOnlyConnection(connection)
        mask = await read_device_mask(conn)
        return mask, await read_serial_number(conn, await resolve_live_profile(conn, mask, catalog))


def check_same_device(observation: dict[str, Any], mask: int, serial: str | None) -> None:
    if mask != _mask(observation) or serial is None or serial != observation.get("serial_number"):
        raise ValueError(t("The device at {address} is no longer the one the bus search found. Search again.",
                           address=observation.get("address")))
