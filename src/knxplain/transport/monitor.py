"""KNX bus connection: incoming events, scans and bounded group communication."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Any

from xknx import XKNX
from xknx.core import XknxConnectionState
from xknx.dpt import DPTBinary
from xknx.io import ConnectionConfig, ConnectionType, TCPDeviceManagementConnection, UDPDeviceManagementConnection
from xknx.management import Management
from xknx.telegram import GroupAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from knxplain.i18n import t


@dataclass(frozen=True, slots=True)
class BusEvent:
    timestamp: datetime
    source: str
    destination: str
    service: str
    raw: str
    value: str | None
    unit: str | None


def _raw_hex(telegram: Telegram) -> str:
    value = getattr(telegram.payload, "value", None)
    if value is None:
        return ""
    inner = value.value
    return f"{inner:#04x}" if isinstance(inner, int) else bytes(inner).hex()


def _to_event(telegram: Telegram) -> BusEvent:
    decoded = telegram.decoded_data
    return BusEvent(
        timestamp=datetime.now().astimezone(),
        source=str(telegram.source_address),
        destination=str(telegram.destination_address),
        service=type(telegram.payload).__name__,
        raw=_raw_hex(telegram),
        value=None if decoded is None else str(decoded.value),
        unit=None if decoded is None else getattr(decoded.transcoder, "unit", None),
    )


class BusMonitor:
    """Async context manager that streams BusEvent objects from a KNX/IP gateway."""

    def __init__(
        self,
        gateway_ip: str,
        gateway_port: int = 3671,
        *,
        tcp: bool = False,
        group_address_dpts: Mapping[str, Any] | None = None,
    ) -> None:
        self._queue: asyncio.Queue[BusEvent] = asyncio.Queue()
        config = ConnectionConfig(
            connection_type=ConnectionType.TUNNELING_TCP if tcp else ConnectionType.TUNNELING,
            gateway_ip=gateway_ip,
            gateway_port=gateway_port,
            route_back=not tcp,
            auto_reconnect=True,
        )
        self._xknx = XKNX(connection_config=config, telegram_received_cb=self._on_telegram)
        if group_address_dpts:
            self._xknx.group_address_dpt.set(group_address_dpts)

    def _on_telegram(self, telegram: Telegram) -> None:
        if isinstance(telegram.destination_address, GroupAddress):
            self._queue.put_nowait(_to_event(telegram))

    @property
    def management(self) -> Management:
        """Point-to-point management of the shared connection, used for read-only device scans."""
        return self._xknx.management

    @property
    def gateway_endpoint(self) -> dict:
        config = self._xknx.knxip_interface.connection_config
        return {'host': config.gateway_ip, 'port': config.gateway_port,
                'transport': config.connection_type.name}

    @property
    def tunnel_address(self) -> str:
        """Sender of the tunnel frames (CRD of CONNECT_RESPONSE). Not the gateway's router address.

        The router address comes only from local device management (`transport.local_identity`).
        """
        return str(self._xknx.current_address)

    @property
    def individual_address(self):
        """Same value as `tunnel_address`; commissioning code uses it as the bus sender."""
        return self.tunnel_address

    def address_adapter(self, plan):
        from knxplain.commissioning.adapter.xknx import XknxAddressAdapter
        return XknxAddressAdapter(self._xknx, plan)

    def coupler_adapter(self, plan):
        from knxplain.commissioning.adapter.xknx import XknxCouplerAdapter
        return XknxCouplerAdapter(self._xknx, plan)

    def new_device_adapter(self, plan):
        from knxplain.commissioning.adapter.xknx import XknxNewDeviceAdapter
        return XknxNewDeviceAdapter(self._xknx, plan)

    async def coupler_inputs(self, address, mask, serial):
        from knxplain.commissioning.adapter.xknx import read_coupler_inputs
        return await read_coupler_inputs(self, address, mask, serial)

    def gateway_adapter(self, plan, project_groups):
        from knxplain.commissioning.adapter.xknx import XknxGatewayAdapter
        return XknxGatewayAdapter(self._xknx, plan, self, project_groups)

    def programming_backend(self, context):
        from knxplain.programming.backend import ProgrammingBackend
        if self.gateway_endpoint['transport'] != 'TUNNELING' or self.gateway_endpoint['port'] != 3671:
            raise ValueError(t("Programming needs the checked UDP tunnel."))
        return ProgrammingBackend(self._xknx, self.gateway_endpoint['host'])

    def local_management(self):
        """A separate, unopened local management context at our configured server.

        Capacity inspection uses only cEMI property reads. This never substitutes
        the tunnelling client's assigned individual address for the server IA.
        """
        config = self._xknx.knxip_interface.connection_config
        if config.connection_type == ConnectionType.TUNNELING_TCP:
            return TCPDeviceManagementConnection(config.gateway_ip, config.gateway_port)
        if config.connection_type == ConnectionType.TUNNELING:
            return UDPDeviceManagementConnection(config.gateway_ip, config.gateway_port,
                                                  local_ip='0.0.0.0', route_back=True)
        raise ValueError(t("Local capacity context is only available for configured UDP/TCP tunnelling"))

    def set_group_address_dpts(self, mapping: Mapping[str, Any]) -> None:
        """Teach the monitor the datapoint types of group addresses, for example after the project changed."""
        self._xknx.group_address_dpt.set(mapping)

    @property
    def connected(self) -> bool:
        return self._xknx.connection_manager.state == XknxConnectionState.CONNECTED

    @property
    def connection_epoch(self) -> datetime | None:
        """Changes on reconnect so controls discard states from the old connection."""
        return self._xknx.connection_manager.connected_since

    async def wait_for_new_epoch(self, old_epoch, *, delay_s: float = 0.0, timeout: float = 120.0):
        """Read-only wait until the tunnel is connected again under another epoch. Raises `TimeoutError` otherwise."""
        await asyncio.sleep(delay_s)
        async with asyncio.timeout(timeout):
            while not (self.connected and self.connection_epoch not in (None, old_epoch)):
                await asyncio.sleep(0.25)
        return self.connection_epoch

    def discard_pending_events(self) -> None:
        """Forget queued group events so that an observation counts only telegrams from its own window."""
        while not self._queue.empty():
            self._queue.get_nowait()

    async def write_switch(self, address: str, value: bool) -> None:
        """Return after bus transport confirmation; actuator feedback is separate. Never retry a write."""
        if type(value) is not bool:
            raise ValueError(t("A switch value must be a boolean"))
        telegram = Telegram(destination_address=GroupAddress(address), payload=GroupValueWrite(DPTBinary(int(value))))
        await asyncio.wait_for(self._xknx.cemi_handler.send_telegram(telegram), timeout=5)

    async def read_group(self, address: str) -> None:
        telegram = Telegram(destination_address=GroupAddress(address), payload=GroupValueRead())
        await asyncio.wait_for(self._xknx.cemi_handler.send_telegram(telegram), timeout=5)

    async def __aenter__(self) -> BusMonitor:
        await self._xknx.start()
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self._xknx.stop()

    async def events(self) -> AsyncIterator[BusEvent]:
        while True:
            yield await self._queue.get()
