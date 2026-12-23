"""The socket-free model adapter of the individual-address commissioning."""
from xknx.telegram import IndividualAddress, apci

from knxplain.i18n import t


class VirtualAddressAdapter:
    """Socket-free model exercising the actual xknx address-write codec.

    The virtual device has programming mode disabled. It implements this one
    service; success does not establish hardware support.
    """
    simulated = True

    def __init__(self, plan, *, occupied_addresses=()):
        self.plan = plan
        self.address = plan.current_address
        self.occupied_addresses = set(occupied_addresses)
        self.writes = []
        self.programming_mode = False

    async def identity(self, address):
        if address != self.address:
            raise TimeoutError(t("No virtual device at this address."))
        p = self.plan
        kind = {'identity_kind': 'serial_only'} if getattr(p, 'plan_kind', 'device') == 'coupler' else {}
        return {**kind, 'address': address, 'complete': True, 'read_only': True, 'written': False,
                'mask': f'0x{p.mask:04X}', 'program': getattr(p, 'program', None),
                'serial_number': p.serial_number, 'serial_repeat_hex': p.serial_number,
                'serial_after_probe_hex': p.serial_number,
                'serial_address_read': {'status': 'confirmed_at_expected_address',
                    'request_serial': p.serial_number, 'addresses': [address],
                    'responses': [{'source_address': address, 'serial_number': p.serial_number}]}}

    async def occupied(self, address):
        return address == self.address or address in self.occupied_addresses

    async def write(self):
        raw = bytes(apci.IndividualAddressSerialWrite(serial=bytes.fromhex(self.plan.serial_number),
                    address=IndividualAddress(self.plan.target_address)).to_knx())
        request = apci.IndividualAddressSerialWrite.from_knx(raw)
        self.writes.append(raw.hex())
        if request.serial != bytes.fromhex(self.plan.serial_number):
            raise ValueError(t("The virtual serial number does not match."))
        self.address = str(request.address)


SIMULATED_SERIAL = '00fa00000001'


class VirtualNewDeviceAdapter:
    """Socket-free factory-new device at the plan's current address; it shows the flow, not hardware support.

    In the button path the device starts in programming mode and leaves it on restart.
    """
    simulated = True

    def __init__(self, plan):
        self.plan, self.address = plan, plan.current_address
        self.serial = plan.serial_number or SIMULATED_SERIAL
        self.programming = plan.method == 'button'
        self.writes = []

    async def serial_responders(self):
        return [{'source_address': self.address, 'serial_number': self.serial}]

    async def programming_mode(self):
        return [self.address] if self.programming else []

    async def occupied(self, address):
        return address == self.address

    async def write(self):
        target = IndividualAddress(self.plan.target_address)
        if self.plan.method == 'button':
            raw = bytes(apci.IndividualAddressWrite(address=target).to_knx())
            request = apci.IndividualAddressWrite.from_knx(raw)
        else:
            raw = bytes(apci.IndividualAddressSerialWrite(serial=bytes.fromhex(self.serial), address=target).to_knx())
            request = apci.IndividualAddressSerialWrite.from_knx(raw)
        self.writes.append(raw.hex())
        self.address = str(request.address)

    async def restart(self, address):
        if address == self.address:
            self.programming = False

    async def identity(self, address):
        if address != self.address:
            raise TimeoutError(t("No virtual device at this address."))
        serial = self.serial
        return {'address': address, 'complete': True, 'read_only': True, 'written': False,
                'mask': '0x0705', 'program': None, 'serial_number': serial, 'serial_repeat_hex': serial,
                'serial_address_read': {'request_serial': serial, 'addresses': [address],
                                        'responses': [{'source_address': address, 'serial_number': serial}]}}


class VirtualGatewayAdapter(VirtualAddressAdapter):
    """Socket-free model of the own gateway for the simulation: writes move the model, the reconnect starts a new epoch.

    It shows the flow and the journal states only; it proves nothing about a real gateway.
    """

    def __init__(self, plan, *, project_groups=('0/0/1',), occupied_addresses=()):
        super().__init__(plan, occupied_addresses=occupied_addresses)
        self.epoch, self.steps, self.project_groups = 'virtual-epoch-1', [], tuple(project_groups)
        self.router, self.tunnel_address = plan.current_address, plan.tunnel_address
        self.additional = [old for old, _ in plan.tunnel_targets] or [plan.tunnel_address]

    def write_steps(self):
        return self.plan.write_steps()

    async def write_step(self, name):
        self.steps.append(name)
        if name == 'tunnel_addresses':
            renamed = dict(self.plan.tunnel_targets)
            self.additional = [renamed[a] for a in self.additional]
            self.tunnel_address = renamed.get(self.tunnel_address, self.tunnel_address)
        else:
            self.router = self.address = self.plan.target_address
        return {'step': name, 'confirmed': True, 'detail': t("simulated")}

    async def reconnect(self, restart_ms, old_epoch):
        self.epoch = 'virtual-epoch-2'
        return self.epoch

    async def collect(self):
        return {
            'epoch': self.epoch,
            'tunnel_address': self.tunnel_address,
            'description': {'individual_address': self.router, 'serial_number': self.plan.serial_number},
            'local_identity': {
                'serial_number': self.plan.serial_number,
                'router_address_device_object': self.router,
                'router_address_parameter_object': self.router,
                'additional_addresses': self.additional,
            },
        }

    async def observe(self, duration_s):
        groups = sorted(self.project_groups)
        return {'transport': 'tunnel', 'group_addresses': {g: 1 for g in groups}, 'project_groups': groups,
                'project_groups_seen': groups, 'sources_on_line': [], 'duration_s': duration_s,
                'started': None, 'finished': None}
