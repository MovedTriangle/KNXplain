"""Factory-new devices at 15.15.255: read-only query and address assignment by serial number."""
import asyncio
from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json

from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.management.procedures import dmp_interface_object_read_r
from xknx.telegram import IndividualAddress, apci

from knxplain.commissioning.serial import device_address, gateway_address, send_once
from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.devices.identity import read_serial_responders, serial_hex
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.reader import read_device_mask, read_program_version
from knxplain.i18n import t

FACTORY_ADDRESS = '15.15.255'
QUERY_TIMEOUT_SECONDS = 45
JOB_TIMEOUT_SECONDS = 120


def _result(state, reason=None, **found):
    result = {'state': state, 'mask': None, 'program': None, 'serial_number': None, 'responders': [], 'reason': reason}
    result.update(found)
    return result


async def query_factory_address(management):
    """Read mask, program and serial number at 15.15.255. Sends only read requests."""
    found = {}
    try:
        async with asyncio.timeout(QUERY_TIMEOUT_SECONDS):
            raw = await _read_unicast(management, FACTORY_ADDRESS, found)
            responders = await read_serial_responders(management, raw)
    except (ManagementConnectionTimeout, TimeoutError):
        if not found:
            return _result('none')
        return _result('ambiguous', t("The device at 15.15.255 stopped answering during the query."), **found)
    except (ManagementConnectionError, ValueError) as error:
        return _result('ambiguous', str(error), **found)
    return _judge(found, raw.hex(), responders)


def _profile(mask):
    try:
        return MaskCatalog().resolve(mask)
    except ValueError:
        return None


async def _read_unicast(management, address, found):
    async with management.connection(IndividualAddress(address)) as connection:
        conn = ReadOnlyConnection(connection)
        mask = await read_device_mask(conn)
        found['mask'] = f'0x{mask:04X}'
        profile = _profile(mask)
        if profile is not None and profile.supports('program_identity'):
            program = await read_program_version(conn, profile)
            found['program'] = program.as_dict() if program is not None else None
        raw = serial_hex(await dmp_interface_object_read_r(conn, 0, 11, 1, 1))
        if serial_hex(await dmp_interface_object_read_r(conn, 0, 11, 1, 1)) != raw:
            raise ValueError(t("Two read replies at {address} report different serial numbers.", address=address))
        return bytes.fromhex(raw)


def _judge(found, serial, responses):
    responders = [r['source_address'] for r in responses]
    if not responses:
        reason = t("No device answered the query by serial number.")
    elif any(r['serial_number'] != serial for r in responses):
        reason = t("More than one device answered at 15.15.255.")
    elif set(responders) != {FACTORY_ADDRESS}:
        reason = t("The serial number answered from another address.")
    else:
        return _result('single', serial_number=serial, responders=responders, **found)
    return _result('ambiguous', reason, responders=responders, **found)


async def read_new_device_identity(management, address):
    """Read-only identity at the target after the write: mask, program, serial twice and the serial responders."""
    found = {'address': address, 'read_only': True, 'written': False, 'program': None}
    raw = await _read_unicast(management, address, found)
    responses = await read_serial_responders(management, raw)
    found.update(serial_number=raw.hex(), serial_repeat_hex=raw.hex(), complete=True, serial_address_read={
        'request_serial': raw.hex(), 'responses': responses,
        'addresses': sorted({r['source_address'] for r in responses})})
    return found


def _line(address):
    return address.rsplit('.', 1)[0]


@dataclass(frozen=True)
class NewDevicePlan:
    current_address: str
    target_address: str
    serial_number: str | None
    gateway: str
    local_address: str
    method: str

    plan_kind = 'new_device'
    device_id = None

    def __post_init__(self):
        if self.method not in {'serial', 'button'}:
            raise ValueError(t('Unknown method for a new device.'))
        for address in (self.current_address, self.target_address, self.local_address):
            device_address(address)
        if _line(self.target_address) != _line(self.local_address):
            raise ValueError(t('The target address must be in the line of the tunnel address.'))
        if self.target_address in {self.local_address, self.current_address}:
            raise ValueError(t('The target address must differ from the tunnel address and the current address.'))
        if self.method == 'button' and self.serial_number is not None:
            raise ValueError(t('The button path learns the serial number only after the write.'))
        if self.method == 'serial' and (type(self.serial_number) is not str
                                        or serial_hex(bytes.fromhex(self.serial_number)) != self.serial_number):
            raise ValueError(t('The serial number must be in canonical form as twelve hex characters.'))
        gateway_address(self.gateway)

    @property
    def digest(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def preview(self):
        serial = self.method == 'serial'
        return {'plan': asdict(self), 'plan_kind': self.plan_kind, 'approval_digest': self.digest,
                'service': 'IndividualAddressSerialWrite' if serial else 'IndividualAddressWrite',
                'restart_after_write': not serial, 'address_change': True,
                'programming_button_required_by_workflow': not serial, 'device_support_verified': False}


def check_new_identity(observation, plan, address, serial=None):
    """The serial number of the plan, or for the button path the serial number read at the target."""
    probe = observation.get('serial_address_read', {})
    responses = probe.get('responses', [])
    serial = plan.serial_number if serial is None else serial
    if (type(serial) is not str or observation.get('complete') is not True or observation.get('read_only') is not True
            or observation.get('written') is not False or observation.get('address') != address
            or observation.get('serial_number') != serial or observation.get('serial_repeat_hex') != serial
            or probe.get('addresses') != [address] or not responses
            or any(r.get('source_address') != address or r.get('serial_number') != serial for r in responses)):
        raise ValueError(t('The device at the target address does not report the planned serial number.'))


def check_single_responder(responses, plan):
    if (not responses or {r['source_address'] for r in responses} != {plan.current_address}
            or any(r['serial_number'] != plan.serial_number for r in responses)):
        raise ValueError(t('Exactly one device must answer the serial number at the current address.'))


class NewDeviceJob:
    """Single-use transaction. `delivery_unknown` is saved before the single write and survives every error."""

    def __init__(self, plan, adapter, journal):
        self.plan, self.adapter, self.journal = plan, adapter, journal
        self.started = False
        self.report = {'plan': asdict(plan), 'plan_kind': plan.plan_kind, 'approval_digest': plan.digest,
                       'status': 'prepared', 'write_attempted': False, 'verified': False,
                       'project_address_updated': False, 'simulated': adapter.simulated}

    def save(self):
        self.journal(json.loads(json.dumps(self.report)))

    async def run(self, approval_digest):
        if self.started:
            raise ValueError(t('An address job must not be run again.'))
        self.started = True
        if type(approval_digest) is not str or approval_digest != self.plan.digest:
            raise ValueError(t('The concrete approval does not match serial number, target and tunnel.'))
        self.report['status'] = 'checking'
        self.save()
        try:
            async with asyncio.timeout(JOB_TIMEOUT_SECONDS):
                await self._transact()
            return self.report
        except BaseException as error:
            self._fail(error)
            if self.report['verified'] and isinstance(error, Exception):
                return self.report  # the address is verified; only the end of programming mode is open
            raise

    def _fail(self, error):
        self.report['verified'] = False
        self.report['status'] = 'delivery_unknown' if self.report['write_attempted'] else 'rejected'
        self.report['error'] = f'{type(error).__name__}: {error}'
        self.save()


class NewDeviceSerialJob(NewDeviceJob):
    """Before the write only the serial read identifies the device (correction C1)."""

    async def _transact(self):
        check_single_responder(await self.adapter.serial_responders(), self.plan)
        if await self.adapter.occupied(self.plan.target_address):
            raise ValueError(t('The requested physical address is occupied.'))
        self.report.update(status='delivery_unknown', write_attempted=True)
        self.save()
        await send_once(self.adapter.write, self.report)
        after = await self.adapter.identity(self.plan.target_address)
        check_new_identity(after, self.plan, self.plan.target_address)
        self.report.update(status='verified', verified=True, identity_after=after)
        self.save()


async def recover_serial(adapter, plan, report):
    """Read at the target, else ask the serial number at the old address. Never writes."""
    try:
        after = await adapter.identity(plan.target_address)
        check_new_identity(after, plan, plan.target_address)
        report.update(status='verified', verified=True, identity_after=after)
    except Exception:
        responses = await adapter.serial_responders()
        check_single_responder(responses, plan)
        report.update(status='confirmed_at_original_address', verified=False, resolution_responses=responses)
    return report


def _check_against_project(plan, devices):
    """A project device keeps its own address job: it is never the source or the target of a new-device job."""
    devices = list(devices)
    if any(d.get('individual_address') == plan.target_address for d in devices):
        raise ValueError(t('A project device already uses this physical address.'))
    if any(d.get('individual_address') == plan.current_address for d in devices):
        raise ValueError(t('This device is in the project. Change its address in the device view.'))
    serial = (plan.serial_number or '').lower()
    if serial and any(str(d.get('knx_serial_number') or '').lower() == serial for d in devices):
        raise ValueError(t('This serial number belongs to a project device. Change its address in the device view.'))


FIRST_DEVICE, LAST_DEVICE = 1, 254
DEFAULT_LINE = '1.1'
SIMULATED_TUNNEL = 240


def _busiest_line(devices):
    lines = Counter(_line(a) for d in devices
                    if isinstance(a := d.get('individual_address'), str) and a.count('.') == 2)
    return lines.most_common(1)[0][0] if lines else DEFAULT_LINE


def next_free_address(line, taken):
    """The lowest device address of the line that is not in `taken`."""
    for number in range(FIRST_DEVICE, LAST_DEVICE + 1):
        if (address := f'{line}.{number}') not in taken:
            return address
    raise ValueError(t('The line {line} has no free address left.', line=line))


class NewDeviceJobsMixin:
    def _free_target(self, line, local):
        """Project devices and the tunnel are taken. An open job blocks the preview before (_check_mode)."""
        taken = {d.get('individual_address') for d in self.ctx.store.data['devices'].values()}
        return next_free_address(line, taken | {local})

    async def query_factory(self):
        """Read-only query of 15.15.255 over the checked tunnel."""
        return await query_factory_address(self._real_bus().management)

    async def detect_programming(self):
        """Read-only detection of a device in programming mode over the checked tunnel."""
        from knxplain.commissioning.new_device_button import detect_programming_mode
        return await detect_programming_mode(self._real_bus().management)

    def prepare_new_device(self, method, target, mode, *, serial_number=None, detected_address=None):
        """`target` None: the first free address in the line of the tunnel (simulation: the line with most devices)."""
        self._check_mode(mode)
        if target is not None:
            device_address(target)
        if method == 'button' and detected_address is None:
            raise ValueError(t('The button path needs the address detected in programming mode.'))
        bus = self.connected_bus()
        if mode == 'real':
            bus = self._real_bus()
            gateway, local = bus.gateway_endpoint['host'], bus.individual_address
            target = target or self._free_target(_line(local), local)
        else:
            if target is None:
                line = _busiest_line(self.ctx.store.data['devices'].values())
                target = self._free_target(line, f'{line}.{SIMULATED_TUNNEL}')
            tunnel = SIMULATED_TUNNEL + 1 if target.endswith(f'.{SIMULATED_TUNNEL}') else SIMULATED_TUNNEL
            gateway, local = '127.0.0.1', f'{_line(target)}.{tunnel}'
        if method == 'serial' and detected_address not in (None, FACTORY_ADDRESS):
            raise ValueError(t('The serial path starts only at the factory address 15.15.255.'))
        plan = NewDevicePlan(detected_address or FACTORY_ADDRESS, target, serial_number, gateway, local, method)
        _check_against_project(plan, self.ctx.store.data['devices'].values())
        token = self._open_review(plan, mode, bus)
        return {**plan.preview(), 'review_token': token, 'mode': mode, 'expires_in_seconds': 300,
                'project_effects': [t('The project does not change. Adopt the device after the bus search.')]}
