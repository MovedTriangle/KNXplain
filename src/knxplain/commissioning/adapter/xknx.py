"""The real bus adapter of the individual-address commissioning, over an existing xknx tunnel."""
import asyncio

from xknx.exceptions import ManagementConnectionError, ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.management.procedures import dm_restart_r_co
from xknx.telegram import IndividualAddress, apci

from knxplain.commissioning.new_device_button import read_programming_mode
from knxplain.commissioning.new_devices import read_new_device_identity
from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.devices.identity import read_serial_identity, read_serial_responders
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.router_state import read_router_state
from knxplain.devices.reader import access_for
from knxplain.i18n import t
from knxplain.transport.group_observation import observe_groups
from knxplain.transport.knxnetip_description import read_gateway_description
from knxplain.transport.local_identity import LocalAddressWriter, LocalIdentityReader, read_local_identity


class XknxAddressAdapter:
    """Existing, exclusively owned tunnel; construction creates no connection."""

    def __init__(self, xknx, plan):
        self.xknx, self.plan = xknx, plan
        self.connection_manager = getattr(xknx, 'connection_manager', None)
        self.connection_epoch = getattr(self.connection_manager, 'connected_since', None)

    simulated = False

    @property
    def local_address(self):
        return self.plan.local_address

    def check_binding(self):
        if str(self.xknx.current_address) != self.local_address:
            raise ValueError(t("The assigned tunnel address contradicts the approved job."))
        if self.connection_manager is not None and (
                self.connection_epoch is None or self.connection_manager.connected_since != self.connection_epoch):
            raise ValueError(t("The tunnel connection was interrupted or set up again. Check the job again."))

    async def identity(self, address):
        self.check_binding()
        return await read_serial_identity(self.xknx.management, address,
            expected_mask=self.plan.mask, expected_program=self.plan.program)

    async def occupied(self, address):
        self.check_binding()
        try:
            async with self.xknx.management.connection(IndividualAddress(address)) as conn:
                await conn.request(apci.DeviceDescriptorRead(descriptor=0))
            return True
        except ManagementConnectionRefused:
            return True
        except ManagementConnectionTimeout:
            return False

    async def write(self):
        self.check_binding()
        await self.xknx.management.broadcast.send(apci.IndividualAddressSerialWrite(
            serial=bytes.fromhex(self.plan.serial_number), address=IndividualAddress(self.plan.target_address)))


class XknxCouplerAdapter(XknxAddressAdapter):
    """Coupler without program identity: mask and serial number only, same exclusive tunnel and serial write."""

    @property
    def local_address(self):
        return self.plan.tunnel_address

    async def identity(self, address):
        self.check_binding()
        return await read_serial_identity(self.xknx.management, address,
            expected_mask=self.plan.mask, expected_program=None)


class XknxNewDeviceAdapter(XknxAddressAdapter):
    """A factory-new device: identified before the write only by the serial read (correction C1)."""

    async def serial_responders(self):
        self.check_binding()
        return await read_serial_responders(self.xknx.management, bytes.fromhex(self.plan.serial_number))

    async def identity(self, address):
        self.check_binding()
        return await read_new_device_identity(self.xknx.management, address)

    async def programming_mode(self):
        self.check_binding()
        return await read_programming_mode(self.xknx.management)

    async def write(self):
        if self.plan.method != 'button':
            return await super().write()
        self.check_binding()
        await self.xknx.management.broadcast.send(
            apci.IndividualAddressWrite(address=IndividualAddress(self.plan.target_address)))

    async def restart(self, address):
        """Basic restart, button path only, after a verified write (user decision 2026-12-11)."""
        self.check_binding()
        async with self.xknx.management.connection(IndividualAddress(address)) as connection:
            await dm_restart_r_co(connection)


class XknxGatewayAdapter(XknxCouplerAdapter):
    """The gateway of our own tunnel. One local device-management session writes the planned addresses (device
    management path) or the serial broadcast does (serial path). After the reconnect the tunnel binding of the old
    connection no longer applies; the job then judges each reading by its epoch instead.
    """

    def __init__(self, xknx, plan, monitor, project_groups, *, timeout=5.0):
        super().__init__(xknx, plan)
        self.monitor, self.project_groups, self.timeout = monitor, tuple(project_groups), timeout
        self.reconnected, self._context, self._writer = False, None, None

    @property
    def epoch(self):
        return _epoch_text(self.monitor.connection_epoch)

    def check_binding(self):
        if not self.reconnected:
            super().check_binding()

    def write_steps(self):
        return self.plan.write_steps()

    async def _open_writer(self):
        if self._writer is None:
            self._context = self.monitor.local_management()
            connection = await asyncio.wait_for(self._context.__aenter__(), self.timeout)
            self._writer = LocalAddressWriter(connection, self.timeout, router_address=self.plan.target_address,
                additional_addresses=[new for _, new in self.plan.tunnel_targets])
        return self._writer

    async def write_step(self, name):
        self.check_binding()
        if name == 'serial_write':
            await self.write()
            return {'step': name, 'confirmed': True,
                    'detail': t("Serial number broadcast sent. The bus does not confirm it.")}
        return await (await self._open_writer()).write(name)

    async def _close_writer(self):
        context, self._context, self._writer = self._context, None, None
        if context is not None:
            try:
                await context.__aexit__(None, None, None)
            except Exception:
                pass

    async def reconnect(self, restart_ms, old_epoch):
        await self._close_writer()
        current = self.monitor.connection_epoch
        raw_old = current if _epoch_text(current) == old_epoch else None
        try:
            epoch = await self.monitor.wait_for_new_epoch(raw_old, delay_s=restart_ms / 1000)
        except TimeoutError:
            if self.monitor.connected and raw_old is not None and self.monitor.connection_epoch == raw_old:
                return old_epoch
            raise
        self.reconnected = True
        return _epoch_text(epoch)

    async def collect(self):
        endpoint = self.monitor.gateway_endpoint
        description = await read_gateway_description(endpoint['host'], endpoint['port'], timeout=self.timeout)
        context = self.monitor.local_management()
        connection = await asyncio.wait_for(context.__aenter__(), self.timeout)
        try:
            local = await read_local_identity(LocalIdentityReader(connection, self.timeout))
        finally:
            await context.__aexit__(None, None, None)
        return {'epoch': self.epoch, 'tunnel_address': self.monitor.tunnel_address,
                'description': description, 'local_identity': local}

    async def observe(self, duration_s):
        self.monitor.discard_pending_events()
        return await observe_groups(self.monitor.events(), duration_s=duration_s, project_groups=self.project_groups)


async def _router_state(management, address, mask, timeout):
    """Read-only forwarding and filter state; `None` when the router cannot be reached (the plan then needs
    acceptance)."""
    try:
        async with asyncio.timeout(timeout * 10):
            async with management.connection(IndividualAddress(address)) as connection:
                return await read_router_state(access_for(ReadOnlyConnection(connection)), MaskCatalog().resolve(mask))
    except (ManagementConnectionError, TimeoutError, OSError, ValueError):
        return None


async def read_coupler_inputs(monitor, address, mask, serial, *, timeout=5.0):
    """Readings for a coupler plan over the existing tunnel: description, local device management, router state.

    The local device management is only read when the described gateway carries this serial number. Nothing is written.
    """
    endpoint = monitor.gateway_endpoint
    try:
        description = await read_gateway_description(endpoint['host'], endpoint['port'], timeout=timeout)
    except Exception as error:
        raise ValueError(t("The KNXnet/IP description of the gateway is not readable: {error}", error=error)) from error
    local = None
    if description['serial_number'] == serial.lower():
        context = monitor.local_management()
        connection = await asyncio.wait_for(context.__aenter__(), timeout)
        try:
            local = await read_local_identity(LocalIdentityReader(connection, timeout))
        finally:
            await context.__aexit__(None, None, None)
    return {'description': description, 'local_identity': local, 'tunnel_address': monitor.tunnel_address,
            'router_state': await _router_state(monitor.management, address, mask, timeout)}


def _epoch_text(epoch):
    return None if epoch is None else epoch.isoformat()
