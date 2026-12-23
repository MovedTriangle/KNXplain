"""Serial-bound individual-address commissioning, separate from parameter download.

No socket or write on import/plan creation. A job needs an explicit plan digest,
fresh identity and vacancy checks, and a durable journal before its single send.
The first profile supports ordinary devices within their existing KNX line.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
import hashlib
import ipaddress
import json

from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import IndividualAddress, apci

from knxplain.devices.identity import serial_hex
from knxplain.i18n import t


class WriteNotSent(ValueError):
    """A guard refused the write before anything was sent. The job ends as rejected, not as delivery_unknown."""


def gateway_address(value):
    """The IPv4 address of the KNXnet/IP gateway, with a translated refusal for anything else."""
    try:
        if type(value) is not str:
            raise TypeError(value)  # IPv4Address also takes integers; a gateway is written as text
        ipaddress.IPv4Address(value)
    except (TypeError, ValueError):
        raise ValueError(t('The gateway needs an IPv4 address.')) from None
    return value


def device_address(value):
    if type(value) is not str:
        raise ValueError(t('A canonical physical address is required.'))
    try:
        address = IndividualAddress(value)
    except CouldNotParseAddress as error:
        raise ValueError(t('Invalid physical address.')) from error
    if str(address) != value or address.raw & 255 == 0:
        raise ValueError(t('This profile supports only device addresses, no coupler address.'))
    return value


@dataclass(frozen=True)
class AddressPlan:
    current_address: str
    target_address: str
    serial_number: str
    mask: int
    manufacturer: int
    program_number: int
    program_version: int
    gateway: str
    local_address: str
    device_id: str | None = None

    plan_kind = 'device'

    def __post_init__(self):
        if self.device_id is not None:
            from knxplain.devices.keys import require_device_id
            require_device_id(self.device_id)
        device_address(self.current_address)
        device_address(self.target_address)
        device_address(self.local_address)
        if self.current_address.rsplit('.', 1)[0] != self.target_address.rsplit('.', 1)[0]:
            raise ValueError(t('This profile does not allow a change of the KNX line.'))
        if self.local_address in {self.current_address, self.target_address}:
            raise ValueError(t('The device address and the tunnel interface must not be the same.'))
        if type(self.serial_number) is not str or serial_hex(bytes.fromhex(self.serial_number)) != self.serial_number:
            raise ValueError(t('The serial number must be in canonical form as twelve hex characters.'))
        gateway_address(self.gateway)
        for value, maximum in [(self.mask, 65535), (self.manufacturer, 65535),
                               (self.program_number, 65535), (self.program_version, 255)]:
            if type(value) is not int or not 0 <= value <= maximum:
                raise ValueError(t('Invalid mask or application identifier.'))

    @property
    def program(self):
        return {'manufacturer': self.manufacturer, 'number': self.program_number, 'version': self.program_version}

    @property
    def digest(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def preview(self):
        payload = apci.IndividualAddressSerialWrite(serial=bytes.fromhex(self.serial_number),
                                                   address=IndividualAddress(self.target_address))
        return {'plan': asdict(self), 'approval_digest': self.digest,
                'service': 'IndividualAddressSerialWrite', 'apdu_hex': bytes(payload.to_knx()).hex(),
                'address_change': self.current_address != self.target_address,
                'programming_button_required_by_workflow': False, 'device_support_verified': False}


async def send_once(write, report, *args):
    """Run the single write. A guard refusal means nothing left the tunnel, so the attempt is withdrawn."""
    try:
        return await write(*args)
    except WriteNotSent:
        report['write_attempted'] = False
        raise


def _check_identity(observation, plan, address):
    probe = observation.get('serial_address_read', {})
    responses = probe.get('responses', [])
    if (observation.get('complete') is not True or observation.get('read_only') is not True
            or observation.get('written') is not False or observation.get('address') != address
            or observation.get('mask') != f'0x{plan.mask:04X}' or observation.get('program') != plan.program
            or observation.get('serial_number') != plan.serial_number
            or observation.get('serial_repeat_hex') != plan.serial_number
            or observation.get('serial_after_probe_hex') != plan.serial_number
            or probe.get('status') != 'confirmed_at_expected_address'
            or probe.get('request_serial') != plan.serial_number or probe.get('addresses') != [address]
            or not responses or any(r.get('source_address') != address
                or r.get('serial_number') != plan.serial_number for r in responses)):
        raise ValueError(t('The fresh device identity or serial number assignment is not unique.'))


class AddressJob:
    """Single-use transaction. journal must persist synchronously (including fsync).

    `delivery_unknown` survives exceptions/cancellation after intent was saved.
    A failed check after send never rolls back or replays a physical write.
    Absence of a reply is observational vacancy, not protection against another
    tool commissioning a device concurrently; use an exclusive commissioning window.
    """

    def __init__(self, plan, adapter, journal):
        self.plan, self.adapter, self.journal = plan, adapter, journal
        self.started = False
        self.report = {'plan': asdict(plan), 'approval_digest': plan.digest,
                       'status': 'prepared', 'write_attempted': False, 'verified': False,
                       'project_address_updated': False, 'simulated': adapter.simulated}

    def check_identity(self, observation, address):
        _check_identity(observation, self.plan, address)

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
            async with asyncio.timeout(120):
                before = await self.adapter.identity(self.plan.current_address)
                self.check_identity(before, self.plan.current_address)
                self.report['identity_before'] = before
                if self.plan.current_address == self.plan.target_address:
                    self.report.update(status='already_at_target', verified=True)
                    self.save()
                    return self.report
                if await self.adapter.occupied(self.plan.target_address):
                    raise ValueError(t('The requested physical address is occupied.'))
                self.check_identity(await self.adapter.identity(self.plan.current_address), self.plan.current_address)
                self.report.update(status='delivery_unknown', write_attempted=True)
                self.save()
                await send_once(self.adapter.write, self.report)
                after = await self.adapter.identity(self.plan.target_address)
                self.check_identity(after, self.plan.target_address)
                self.report.update(status='verified', verified=True, identity_after=after,
                                   project_reconciliation_required=True)
                self.save()
                return self.report
        except BaseException as error:
            self.report['verified'] = False
            self.report['status'] = 'delivery_unknown' if self.report['write_attempted'] else 'rejected'
            self.report['error'] = f'{type(error).__name__}: {error}'
            self.save()
            raise
