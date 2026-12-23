"""The read-only queries of a factory-new device: 15.15.255 before the write and the target address after it."""
import asyncio
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionRefused
from xknx.telegram import apci

from devices.bus_fakes import (SERIAL, SERIAL_HEX, BusManagement, Hanging, isolated_masters,  # noqa: F401
                               run, serial_device, serial_reply, system2_device, with_object_index)
from knxplain.commissioning import new_devices
from knxplain.commissioning.device_jobs import DeviceJobsMixin
from knxplain.commissioning.new_devices import (NewDeviceJobsMixin, query_factory_address,
                                                read_new_device_identity)
from knxplain.i18n import catalog

FACTORY, TARGET = '15.15.255', '1.1.20'
PROGRAM = {'manufacturer': 0x83, 'number': 5, 'version': 2}
OTHER_SERIAL = bytes.fromhex('00fa00000a0c')

pytestmark = pytest.mark.usefixtures('isolated_masters')


def program_device():
    device = with_object_index(system2_device())
    device.set_property(0, 11, SERIAL, type_=22)
    return device


def serial_read(payload):
    return (type(payload) is apci.PropertyValueRead and payload.property_id == 11 and payload.start_index == 1)


def unstable(device):
    """The second reading of the serial number gives another one."""
    device.change_on(serial_read, 2, lambda: device.set_property(0, 11, OTHER_SERIAL, type_=22))
    return device


def query(device=None, replies=()):
    bus = BusManagement({} if device is None else {FACTORY: device}, replies)
    return bus, run(query_factory_address(bus))


def translated(reason):
    return reason.source in catalog('de')


class TestFactoryQuery:
    def test_one_device_is_named_with_mask_program_and_serial_number(self):
        bus, result = query(program_device(), [serial_reply(FACTORY)])

        assert result == {'state': 'single', 'mask': '0x0020', 'program': PROGRAM, 'serial_number': SERIAL_HEX,
                          'responders': [FACTORY], 'reason': None}
        assert bus.opened == [FACTORY] and bus.open_now == 0
        request, _ = bus.broadcast.calls[0]
        assert type(request) is apci.IndividualAddressSerialRead and request.serial == SERIAL

    def test_a_mask_without_a_program_identity_is_named_without_a_program(self):
        _, result = query(serial_device(), [serial_reply(FACTORY)])

        assert (result['state'], result['mask'], result['program']) == ('single', '0x0912', None)

    def test_an_unknown_mask_is_still_named(self):
        _, result = query(serial_device(mask=0x0FFF), [serial_reply(FACTORY)])

        assert (result['state'], result['mask'], result['program']) == ('single', '0x0FFF', None)

    def test_a_device_without_a_loaded_program_is_named_without_a_program(self, monkeypatch):
        async def no_program(connection, profile):
            return None
        monkeypatch.setattr(new_devices, 'read_program_version', no_program)

        _, result = query(program_device(), [serial_reply(FACTORY)])

        assert (result['state'], result['mask'], result['program']) == ('single', '0x0020', None)

    def test_silence_means_that_no_device_is_there(self):
        bus, result = query()

        assert result == {'state': 'none', 'mask': None, 'program': None, 'serial_number': None, 'responders': [],
                          'reason': None}
        assert bus.broadcast.calls == []

    def test_a_device_that_stops_answering_is_no_result(self, monkeypatch):
        async def silent(management, raw):
            raise TimeoutError
        monkeypatch.setattr(new_devices, 'read_serial_responders', silent)

        _, result = query(serial_device())

        assert (result['state'], result['mask'], result['serial_number']) == ('ambiguous', '0x0912', None)
        assert translated(result['reason'])

    def test_the_query_ends_after_its_time_limit(self, monkeypatch):
        monkeypatch.setattr(new_devices, 'QUERY_TIMEOUT_SECONDS', .01)

        assert query(Hanging())[1]['state'] == 'none'

    def test_two_serial_numbers_at_the_factory_address_are_ambiguous(self):
        bus, result = query(unstable(serial_device()), [serial_reply(FACTORY)])

        assert (result['state'], result['mask'], result['serial_number']) == ('ambiguous', '0x0912', None)
        assert FACTORY in result['reason'] and bus.broadcast.calls == []

    def test_a_refused_connection_is_ambiguous(self):
        _, result = query(ManagementConnectionRefused('refused'))

        assert (result['state'], result['mask'], result['reason']) == ('ambiguous', None, 'refused')

    @pytest.mark.parametrize('replies, responders', [
        ([], []),
        ([(FACTORY, SERIAL), (FACTORY, OTHER_SERIAL)], [FACTORY, FACTORY]),
        ([(FACTORY, SERIAL), (TARGET, SERIAL)], [FACTORY, TARGET]),
    ], ids=['no reply', 'another serial number', 'another address'])
    def test_other_replies_to_the_serial_number_are_ambiguous(self, replies, responders):
        _, result = query(serial_device(), [serial_reply(source, serial) for source, serial in replies])

        assert (result['state'], result['responders'], result['mask']) == ('ambiguous', responders, '0x0912')
        assert translated(result['reason'])


class TestIdentityAtTheTarget:
    def identity(self, device, replies):
        bus = BusManagement({TARGET: device}, replies)
        return bus, run(read_new_device_identity(bus, TARGET))

    def test_the_reading_holds_everything_that_the_job_checks(self):
        replies = [serial_reply(TARGET), serial_reply('1.1.9'), serial_reply(TARGET)]

        bus, result = self.identity(program_device(), replies)

        probe = result.pop('serial_address_read')
        assert result == {'address': TARGET, 'read_only': True, 'written': False, 'program': PROGRAM,
                          'mask': '0x0020', 'serial_number': SERIAL_HEX, 'serial_repeat_hex': SERIAL_HEX,
                          'complete': True}
        assert (probe['request_serial'], probe['addresses']) == (SERIAL_HEX, ['1.1.20', '1.1.9'])
        assert [row['source_address'] for row in probe['responses']] == [TARGET, '1.1.9', TARGET]
        assert bus.opened == [TARGET] and bus.open_now == 0
        assert bus.broadcast.calls[0][0].serial == SERIAL

    def test_a_coupler_has_no_program(self):
        assert self.identity(serial_device(), [])[1]['program'] is None

    def test_an_unstable_serial_number_is_no_identity(self):
        with pytest.raises(ValueError) as caught:
            self.identity(unstable(serial_device()), [serial_reply(TARGET)])

        assert translated(caught.value.args[0])


class TestServiceQueries:
    @pytest.mark.parametrize('method, module, function', [
        ('query_factory', 'new_devices', 'query_factory_address'),
        ('detect_programming', 'new_device_button', 'detect_programming_mode'),
    ])
    def test_a_query_runs_on_the_management_of_the_checked_tunnel(self, monkeypatch, method, module, function):
        seen = []

        async def read(management):
            seen.append(management)
            return 'answer'
        monkeypatch.setattr(f'knxplain.commissioning.{module}.{function}', read)
        service = SimpleNamespace(_real_bus=lambda: SimpleNamespace(management='management'))

        assert asyncio.run(getattr(NewDeviceJobsMixin, method)(service)) == 'answer'
        assert seen == ['management']

    @pytest.mark.parametrize('row, expected', [
        ({'product_source': 'identity'}, True), ({'product_source': 'device'}, False), (None, False),
    ], ids=['identity only', 'with product', 'unknown'])
    def test_a_device_with_identity_data_only_is_a_coupler(self, monkeypatch, row, expected):
        monkeypatch.setattr('knxplain.commissioning.device_jobs.is_identity_only',
                            lambda device: device['product_source'] == 'identity')
        store = SimpleNamespace(data={'devices': {'a': row} if row else {}})

        assert DeviceJobsMixin.is_coupler(SimpleNamespace(ctx=SimpleNamespace(store=store)), 'a') is expected
