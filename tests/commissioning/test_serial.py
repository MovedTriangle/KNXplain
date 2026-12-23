import asyncio
from dataclasses import replace

import pytest
from xknx.telegram import apci

from commissioning.conftest import DEVICE, MASK, PROGRAM, SERIAL, identity, refused
from knxplain.commissioning.serial import AddressJob, AddressPlan, _check_identity, device_address

PLAN = AddressPlan('1.1.4', '1.1.9', SERIAL, MASK, PROGRAM['manufacturer'], PROGRAM['number'], PROGRAM['version'],
                   '10.10.1.61', '1.1.250', device_id=DEVICE)


def reading(address, /, **changes):
    return identity(address, SERIAL, MASK, PROGRAM, **changes)


class Device:
    """A scripted bus adapter: identity readings per address, occupied targets, and a log of every call."""
    simulated = False

    def __init__(self, *, at='1.1.4', occupied=(), write_error=None, moves=True):
        self.at, self.occupied_addresses, self.write_error, self.moves = at, set(occupied), write_error, moves
        self.calls = []

    async def identity(self, address):
        self.calls.append(('identity', address))
        if address != self.at:
            raise TimeoutError('no answer')
        return reading(address)

    async def occupied(self, address):
        self.calls.append(('occupied', address))
        return address in self.occupied_addresses

    async def write(self):
        self.calls.append(('write',))
        if self.write_error:
            raise self.write_error
        if self.moves:
            self.at = PLAN.target_address


class TestDeviceAddress:
    @pytest.mark.parametrize('value', ['1.1.4', '15.15.255', '0.0.1'])
    def test_canonical_device_addresses_pass(self, value):
        assert device_address(value) == value

    @pytest.mark.parametrize('value', ['1.1.0', '01.1.4', '1.1.256', '1/1/4', 'x', 0x1104, None])
    def test_couplers_non_canonical_and_foreign_values_are_refused(self, value):
        with refused():
            device_address(value)


class TestAddressPlan:
    @pytest.mark.parametrize('change', [
        dict(target_address='1.2.9'),            # other line
        dict(local_address='1.1.9'),             # tunnel equals target
        dict(local_address='1.1.4'),             # tunnel equals current
        dict(serial_number='0083A1B2C3D4'),      # not canonical
        dict(serial_number='000000000000'),
        dict(serial_number='0083a1b2'),
        dict(mask=65536), dict(manufacturer=-1), dict(program_number=1.0), dict(program_version=256),
        dict(manufacturer=65536), dict(program_number=65536),
        dict(device_id='1.1.4'),
        dict(target_address='1.1.0'),
    ])
    def test_inconsistent_plans_are_refused(self, change):
        with refused():
            replace(PLAN, **change)

    @pytest.mark.parametrize('gateway', ['gateway.local', '10.10.1', '::1', '', None, 168427837])
    def test_gateway_must_be_an_ipv4_address(self, gateway):
        with refused():
            replace(PLAN, gateway=gateway)

    def test_widest_mask_and_application_values_are_valid(self):
        edge = replace(PLAN, mask=0, manufacturer=65535, program_number=65535, program_version=255)
        assert edge.program == {'manufacturer': 65535, 'number': 65535, 'version': 255}
        assert replace(PLAN, mask=65535, program_version=0).mask == 65535

    def test_digest_binds_every_field(self):
        variants = [replace(PLAN, target_address='1.1.10'), replace(PLAN, local_address='1.1.251'),
                    replace(PLAN, program_version=0x33), replace(PLAN, gateway='10.10.1.62')]
        assert len({PLAN.digest, *(v.digest for v in variants)}) == 5
        assert PLAN.digest == replace(PLAN).digest

    def test_preview_shows_the_serial_write_that_xknx_understands(self):
        preview = PLAN.preview()
        payload = apci.IndividualAddressSerialWrite.from_knx(bytes.fromhex(preview['apdu_hex']))
        assert (payload.serial.hex(), str(payload.address)) == (SERIAL, '1.1.9')
        assert preview['approval_digest'] == PLAN.digest and preview['address_change'] is True
        assert preview['device_support_verified'] is False
        assert preview['service'] == 'IndividualAddressSerialWrite'
        assert preview['programming_button_required_by_workflow'] is False
        assert replace(PLAN, target_address='1.1.4', local_address='1.1.250').preview()['address_change'] is False


class TestIdentityCheck:
    def test_matching_reading_passes(self):
        assert _check_identity(reading('1.1.4'), PLAN, '1.1.4') is None

    @pytest.mark.parametrize('change', [
        dict(complete=False), dict(read_only=None), dict(written=True), dict(address='1.1.5'),
        dict(mask='0x07B1'), dict(program={**PROGRAM, 'version': 0x33}), dict(serial_number='0083a1b2c3d5'),
        dict(serial_repeat_hex='0083a1b2c3d5'), dict(serial_after_probe_hex=None),
        dict(serial_address_read={'status': 'ambiguous', 'request_serial': SERIAL, 'addresses': ['1.1.4'],
                                  'responses': [{'source_address': '1.1.4', 'serial_number': SERIAL}]}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': SERIAL,
                                  'addresses': ['1.1.4', '1.1.5'],
                                  'responses': [{'source_address': '1.1.4', 'serial_number': SERIAL}]}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': SERIAL,
                                  'addresses': ['1.1.4'], 'responses': []}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': SERIAL,
                                  'addresses': ['1.1.4'],
                                  'responses': [{'source_address': '1.1.4', 'serial_number': SERIAL},
                                                {'source_address': '1.1.5', 'serial_number': SERIAL}]}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': '0083a1b2c3d5',
                                  'addresses': ['1.1.4'],
                                  'responses': [{'source_address': '1.1.4', 'serial_number': SERIAL}]}),
    ])
    def test_any_doubt_about_the_identity_is_refused(self, change):
        with refused():
            _check_identity(reading('1.1.4', **change), PLAN, '1.1.4')

    def test_reading_without_probe_is_refused(self):
        bare = reading('1.1.4')
        del bare['serial_address_read']
        with refused():
            _check_identity(bare, PLAN, '1.1.4')


class TestAddressJob:
    def test_verified_change_saves_delivery_unknown_before_the_single_write(self, journal):
        device = Device()
        report = asyncio.run(AddressJob(PLAN, device, journal).run(PLAN.digest))
        assert journal.statuses == ['checking', 'delivery_unknown', 'verified']
        assert [c for c in device.calls if c[0] == 'write'] == [('write',)]
        assert device.calls.index(('occupied', '1.1.9')) < device.calls.index(('write',))
        assert report['verified'] is True and report['project_reconciliation_required'] is True
        assert report['identity_after']['address'] == '1.1.9'
        assert report['identity_before']['address'] == '1.1.4'
        assert report['approval_digest'] == PLAN.digest and report['simulated'] is False
        assert report['project_address_updated'] is False  # publication is a separate step

    def test_device_already_at_the_target_is_verified_without_a_write(self, journal):
        plan = replace(PLAN, target_address='1.1.4')
        device = Device()
        report = asyncio.run(AddressJob(plan, device, journal).run(plan.digest))
        assert report['status'] == 'already_at_target' and report['verified'] is True
        assert ('write',) not in device.calls and report['write_attempted'] is False

    def test_occupied_target_is_rejected_before_any_write(self, journal):
        device = Device(occupied={'1.1.9'})
        with refused():
            asyncio.run(AddressJob(PLAN, device, journal).run(PLAN.digest))
        assert ('write',) not in device.calls
        assert journal[-1]['status'] == 'rejected' and journal[-1]['write_attempted'] is False
        assert journal[-1]['error'].startswith('ValueError: ')

    def test_wrong_device_at_the_old_address_is_rejected(self, journal):
        device = Device(at='1.1.5')
        with pytest.raises(TimeoutError):
            asyncio.run(AddressJob(PLAN, device, journal).run(PLAN.digest))
        assert journal.statuses == ['checking', 'rejected']

    @pytest.mark.parametrize('make', [lambda: Device(write_error=OSError('tunnel lost')), lambda: Device(moves=False)])
    def test_any_failure_after_the_write_stays_delivery_unknown_without_replay(self, journal, make):
        device = make()
        with pytest.raises(Exception):
            asyncio.run(AddressJob(PLAN, device, journal).run(PLAN.digest))
        assert journal[-1]['status'] == 'delivery_unknown' and journal[-1]['verified'] is False
        assert device.calls.count(('write',)) == 1

    @pytest.mark.parametrize('approval', [None, PLAN.digest.upper(), replace(PLAN, target_address='1.1.10').digest])
    def test_wrong_approval_sends_nothing(self, journal, approval):
        device = Device()
        with refused():
            asyncio.run(AddressJob(PLAN, device, journal).run(approval))
        assert device.calls == [] and journal == []

    def test_a_job_runs_only_once(self, journal):
        job = AddressJob(PLAN, Device(), journal)
        asyncio.run(job.run(PLAN.digest))
        with refused():
            asyncio.run(job.run(PLAN.digest))

    def test_cancellation_after_the_write_is_journalled_as_delivery_unknown(self, journal):
        class Hanging(Device):
            async def identity(self, address):
                if address == '1.1.9':
                    raise asyncio.CancelledError()
                return await super().identity(address)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(AddressJob(PLAN, Hanging(), journal).run(PLAN.digest))
        assert journal[-1]['status'] == 'delivery_unknown'

    def test_saved_reports_are_independent_copies(self, journal):
        job = AddressJob(PLAN, Device(), journal)
        asyncio.run(job.run(PLAN.digest))
        assert journal[0]['status'] == 'checking' and journal[0] is not job.report
