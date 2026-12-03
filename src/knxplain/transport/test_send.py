"""The guarded group value test telegram: one GroupValueWrite on an explicitly chosen group address, nothing else.

Released by the user only for gateways inside `NETWORK_GUARD` that answer at the time of the send. Reachability is
probed at runtime, never read from configuration or old reports. The module only calls the existing connection
(`BusMonitor.write_switch`): it writes no configuration, memory or table data and adds no write path of its own.
"""
from __future__ import annotations

import asyncio
import logging
import re
import socket
from collections.abc import Callable
from datetime import datetime
from ipaddress import ip_address, ip_network
from typing import TYPE_CHECKING, Any, Protocol

from knxplain.i18n import t

if TYPE_CHECKING:
    from knxplain.projects.model import ProjectModel

NETWORK_GUARD = ip_network("10.10.0.0/16")
KNXNETIP_PORT = 3671
PROBE_TIMEOUT = 1.5
# KNXnet/IP DESCRIPTION_REQUEST (header 06 10, service 0203, length 14) with an empty HPAI (route back): the gateway
# answers about itself. It is a question to the gateway, no telegram reaches the KNX line.
DESCRIPTION_REQUEST = bytes.fromhex("0610020300" "0e" "0801" "00000000" "0000")
DESCRIPTION_RESPONSE_HEAD = bytes.fromhex("06100204")

log = logging.getLogger("knxplain.bus_test")


def refusal_text(reason: str) -> str:
    """The text of a refusal reason in the language of KNXplain; an unknown reason is returned as it is."""
    texts = {
        "outside_allowed_network": t("The gateway is not in the approved network {network}.", network=NETWORK_GUARD),
        "gateway_unreachable": t("The gateway is not reachable."),
        "gateway_not_selected": t("No gateway is chosen."),
        "address_not_confirmed": t("The repeated group address does not match the target address."),
        "invalid_group_address": t(
            "The group address is not valid. Expected format is main/middle/sub, for example 1/1/3."
        ),
        "unknown_group_address": t("The group address does not belong to the project."),
        "data_secure_unsupported": t("KNX Data Secure is not yet supported for the test."),
        "invalid_value": t("The value does not fit the datapoint type. Allowed are On and Off."),
        "dpt_not_supported": t(
            "The test is not released for this datapoint type. Only 1.001 (Switching), 1.002 (Boolean) and 1.003 "
            "(Enable) are released."
        ),
        "send_failed": t(
            "There is no reliable send confirmation. The telegram might have arrived. Check the state. It is not sent "
            "again automatically."
        ),
    }
    return texts.get(reason, reason)


_GROUP_ADDRESS = re.compile(
    r"(0|[1-9]|[12][0-9]|3[01])/([0-7])/(0|[1-9][0-9]?|1[0-9]{2}|2[0-4][0-9]|25[0-5])"
)  # 0-31/0-7/0-255
# Whitelist, exactly as `ProjectModel` writes the label (dpt_label: "1.001"). The user released only plain switching,
# not smoke
# detector actions: 1.005 Alarm, 1.008 Auf/Ab, 1.009 Öffnen/Schließen, 1.010 Start/Stopp and every other type stay
# refused (fail closed).
RELEASED_DPTS = ("1.001", "1.002", "1.003")
_ON = {"ein", "an", "on", "1", "true"}  # i18n-ok: accepted input words of the user, not a shown text
_OFF = {"aus", "off", "0", "false"}  # i18n-ok: accepted input words of the user, not a shown text


class BusTestRefused(Exception):
    """The test telegram is refused before anything was sent. `reason` is one of the keys of `refusal_text`."""

    def __init__(self, reason: str, message: str | None = None) -> None:
        self.reason = reason
        super().__init__(message or refusal_text(reason))


class BusTestSendFailed(Exception):
    """The write itself failed or timed out: the telegram might have reached the bus. Raised only around
    `write_group`."""


class GroupWriter(Protocol):
    """The only thing a test send may do: write one group value. No memory, configuration or table access."""

    async def write_group(self, ga: str, value: str) -> None: ...


class MonitorGroupWriter:
    """A GroupWriter over the connected bus: a one-bit GroupValueWrite that waits for the transport confirmation."""

    def __init__(self, monitor: Any) -> None:
        self._write = (
            monitor.write_switch
        )  # only this bound function, never the monitor with its management or other writes

    async def write_group(self, ga: str, value: str) -> None:
        await self._write(ga, parse_one_bit(value))


def parse_one_bit(value: object) -> bool:
    word = value.strip().casefold() if isinstance(value, str) else ""
    if word in _ON:
        return True
    if word in _OFF:
        return False
    raise ValueError(t("An On/Off value must be On or Off."))


def _inside_guard(gateway_ip: str) -> bool:
    try:
        address = ip_address(gateway_ip)
    except ValueError:
        return False
    return address.version == NETWORK_GUARD.version and address in NETWORK_GUARD


def _check_network(gateway_ip: str | None) -> None:
    if not isinstance(gateway_ip, str) or not gateway_ip.strip():
        raise BusTestRefused("gateway_not_selected")
    if not _inside_guard(gateway_ip):
        raise BusTestRefused("outside_allowed_network")


def check_test_target(gateway_ip: str | None, reachable: Callable[[str], bool]) -> None:
    """Refuse unless the gateway was chosen, lies in NETWORK_GUARD and answers right now (`reachable` is asked last)."""
    _check_network(gateway_ip)
    try:
        answers = bool(reachable(gateway_ip))
    except Exception:
        answers = False
    if not answers:
        raise BusTestRefused("gateway_unreachable")


def _check_input(group_address: str, confirmed_address: str, value: str, dpt: str | None) -> str:
    """The canonical value text ("Ein" or "Aus"), or a refusal."""
    if not isinstance(group_address, str) or not _GROUP_ADDRESS.fullmatch(group_address):
        raise BusTestRefused("invalid_group_address")
    if confirmed_address != group_address:
        raise BusTestRefused("address_not_confirmed")
    if not isinstance(dpt, str) or dpt not in RELEASED_DPTS:
        raise BusTestRefused("dpt_not_supported")
    try:
        return "Ein" if parse_one_bit(value) else "Aus"  # i18n-ok: canonical value that the interface shows translated
    except ValueError as invalid:
        raise BusTestRefused("invalid_value") from invalid


async def send_test_value(
    transport: GroupWriter, gateway_ip: str, group_address: str, value: str, confirmed_address: str,
    reachable: Callable[[str], bool], *, dpt: str | None,
) -> dict[str, Any]:
    """Check the network, the input and the gateway (probe last), then send exactly one telegram and write one log line.

    `dpt` is the datapoint type of the group address in the project (only RELEASED_DPTS pass). A failing write is raised
    as BusTestSendFailed and never retried: the telegram might have arrived. Every other error happens before the write.
    """
    _check_network(gateway_ip)
    shown = _check_input(group_address, confirmed_address, value, dpt)  # wrong input never costs probe time
    await asyncio.to_thread(check_test_target, gateway_ip, reachable)
    log.info(
        "Bus-Test-Telegramm: gateway=%s ga=%s value=%s time=%s",
        gateway_ip,
        group_address,
        shown,
        datetime.now().astimezone().isoformat(),
    )
    try:
        await transport.write_group(group_address, shown)
    except Exception as failed:
        raise BusTestSendFailed(refusal_text("send_failed")) from failed
    return {"sent": True, "ga": group_address, "value": shown}


def resolve_dpt(model: ProjectModel, group_address: str) -> str | None:
    """The datapoint type of a group address of the project; refuses unknown addresses and Data Secure ones."""
    known = model.group_addresses.get(group_address)
    if known is None:
        raise BusTestRefused("unknown_group_address")
    if model._raw["group_addresses"][group_address].get("data_secure"):
        raise BusTestRefused("data_secure_unsupported")
    return known.dpt


def _udp_answers(host: str, port: int, timeout: float) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.settimeout(timeout)
        probe.sendto(DESCRIPTION_REQUEST, (host, port))
        data, peer = probe.recvfrom(512)
    return peer[0] == host and data[:4] == DESCRIPTION_RESPONSE_HEAD


def _tcp_opens(host: str, port: int, timeout: float) -> bool:
    socket.create_connection((host, port), timeout).close()
    return True


def gateway_reachable(address: str, port: int = KNXNETIP_PORT, timeout: float = PROBE_TIMEOUT) -> bool:
    """Probe the gateway now: a UDP description request it must answer, else a TCP connect (gateways that tunnel over
    TCP).

    Blocking, call it in a thread. Never raises; an address that is no IPv4 address is not probed (no name lookup).
    """
    try:
        if ip_address(address).version != 4:
            return False
    except ValueError:
        return False
    for probe in (_udp_answers, _tcp_opens):
        try:
            if probe(address, port, timeout):
                return True
        except OSError:
            continue
    return False
