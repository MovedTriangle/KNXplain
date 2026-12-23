"""Finding the devices on a line by asking every address, then reading what each device reports. Read-only."""
import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.management import management as xknx_management

from configuration.conftest import refused, translated
from devices.bus_fakes import (SERIAL, SERIAL_HEX, Answering, BusManagement, FakeDevice, FakeModel, Hanging, Occupied,
                               Silent, cases, device_key, isolated_masters, run, system1_device, with_object_index)
from downloads.ids import safe_id
from knxplain.devices import discovery
from knxplain.devices.discovery import (DiscoveryService, address_key, ack_timeout, classify, inspect_device,
                                        probe_address, probe_range, project_device_at, quiet_management,
                                        read_serial_number)
from knxplain.devices.keys import UnsupportedArtifact
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.errors import UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.model import MaskProfile
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.scan import failure_text
from knxplain.devices.tables import DeviceTables

pytestmark = pytest.mark.usefixtures('isolated_masters')

KEY = device_key(0xb1)
OTHER = device_key(0xb2)
THIRD = device_key(0xb3)
DUMMY = device_key(0xb4)
GA1, GA2 = '1/0/1', '1/0/2'


def bcu1():
    return with_object_index(system1_device())


def model(**options):
    """A project: KEY at 1.1.2, OTHER at 1.1.3, THIRD at 1.1.4 and a dummy device at 1.1.5."""
    devices = {KEY: '1.1.2', OTHER: '1.1.3', THIRD: '1.1.4', DUMMY: '1.1.5'}
    return FakeModel(devices, dummies={DUMMY}, names={KEY: 'Dimmer', OTHER: 'Switch', THIRD: 'Sensor'}, **options)


def profile_of(mask=0x0020, *capabilities):
    return MaskProfile(mask, 'Bcu2', 'system2', capabilities=frozenset(capabilities))


async def settled(service):
    while service.running:
        await asyncio.sleep(0)


def searched(service, management, **options):
    async def main():
        service.start(management, **options)
        await settled(service)
    run(main())


class TestAddressKey:
    def test_an_address_is_ordered_by_its_numbers(self):
        assert address_key('1.2.10') == (1, 2, 10)

    def test_the_numbers_sort_as_numbers_not_as_text(self):
        addresses = ['1.1.10', '1.1.9', '1.1.100', '1.1.2']

        assert sorted(addresses, key=address_key) == ['1.1.2', '1.1.9', '1.1.10', '1.1.100']

    def test_the_area_and_the_line_come_before_the_device_number(self):
        assert sorted(['2.1.1', '1.10.1', '1.2.200'], key=address_key) == ['1.2.200', '1.10.1', '2.1.1']


class TestAckTimeout:
    def test_the_wait_of_the_management_is_shortened_inside_the_block_and_restored_after_it(self, monkeypatch):
        monkeypatch.setattr(xknx_management, 'MANAGEMENT_ACK_TIMEOUT', 3)

        with ack_timeout(0.7):
            inside = xknx_management.MANAGEMENT_ACK_TIMEOUT

        assert (inside, xknx_management.MANAGEMENT_ACK_TIMEOUT) == (0.7, 3)

    def test_the_wait_is_restored_after_an_error_too(self, monkeypatch):
        monkeypatch.setattr(xknx_management, 'MANAGEMENT_ACK_TIMEOUT', 3)

        with pytest.raises(RuntimeError):
            with ack_timeout(0.7):
                raise RuntimeError

        assert xknx_management.MANAGEMENT_ACK_TIMEOUT == 3

    def test_nested_blocks_restore_each_previous_value(self, monkeypatch):
        monkeypatch.setattr(xknx_management, 'MANAGEMENT_ACK_TIMEOUT', 3)

        with ack_timeout(1):
            with ack_timeout(2):
                pass
            middle = xknx_management.MANAGEMENT_ACK_TIMEOUT

        assert middle == 1


class TestQuietManagement:
    @pytest.fixture
    def logger(self):
        logger = logging.getLogger('xknx.management')
        previous = logger.level
        logger.setLevel(logging.DEBUG)
        yield logger
        logger.setLevel(previous)

    def test_only_warnings_and_errors_stay_visible_inside_the_block(self, logger):
        with quiet_management():
            inside = logger.level

        assert inside == logging.WARNING

    def test_the_level_is_restored_after_the_block(self, logger):
        with quiet_management():
            pass

        assert logger.level == logging.DEBUG

    def test_the_level_is_restored_after_an_error_too(self, logger):
        with pytest.raises(RuntimeError):
            with quiet_management():
                raise RuntimeError

        assert logger.level == logging.DEBUG


class TestProbeAddress:
    def test_a_device_that_answers_exists(self):
        assert run(probe_address(BusManagement({'1.1.5': Answering()}), '1.1.5')) is True

    def test_an_address_without_a_device_does_not_exist(self):
        assert run(probe_address(BusManagement({'1.1.5': Silent()}), '1.1.5')) is False

    def test_a_device_that_refuses_the_connection_exists(self):
        assert run(probe_address(BusManagement({'1.1.5': Occupied()}), '1.1.5')) is True

    def test_a_refusal_when_the_connection_is_opened_means_that_a_device_exists(self):
        from xknx.exceptions import ManagementConnectionRefused
        management = BusManagement({'1.1.5': ManagementConnectionRefused('busy')})

        assert run(probe_address(management, '1.1.5')) is True

    def test_another_error_is_not_swallowed(self):
        management = BusManagement({'1.1.5': RuntimeError('broken')})

        with pytest.raises(RuntimeError):
            run(probe_address(management, '1.1.5'))

    def test_the_connection_goes_to_the_asked_address_and_asks_for_the_device_descriptor(self):
        device = Answering()
        management = BusManagement({'1.1.5': device})

        run(probe_address(management, '1.1.5'))

        assert management.opened == ['1.1.5']
        assert [p.descriptor for p in device.requests] == [0]


class TestProbeRange:
    def present(self, numbers, **options):
        management = BusManagement({f'1.1.{n}': Answering() for n in numbers})
        first, last = options.pop('first', 1), options.pop('last', 20)
        return run(probe_range(management, '1.1', first, last, **options)), management

    def test_the_addresses_with_a_device_are_returned_in_numeric_order(self):
        result, _ = self.present([10, 2, 9])

        assert result == ['1.1.2', '1.1.9', '1.1.10']

    def test_every_address_of_the_range_is_asked_once_including_both_ends(self):
        _, management = self.present([], first=3, last=7)

        assert sorted(management.opened, key=address_key) == [f'1.1.{n}' for n in range(3, 8)]

    def test_a_range_of_one_address_asks_that_address(self):
        result, management = self.present([4], first=4, last=4)

        assert (result, management.opened) == (['1.1.4'], ['1.1.4'])

    def test_no_device_gives_an_empty_list(self):
        assert self.present([], first=1, last=5)[0] == []

    def test_the_number_of_open_connections_stays_within_the_concurrency(self):
        _, management = self.present([], first=1, last=20, concurrency=3)

        assert management.peak == 3

    def test_a_concurrency_of_one_asks_one_address_at_a_time(self):
        _, management = self.present([], first=1, last=6, concurrency=1)

        assert management.peak == 1

    def test_without_a_concurrency_sixteen_addresses_are_asked_at_once(self):
        _, management = self.present([], first=1, last=30)

        assert management.peak == discovery.DEFAULT_CONCURRENCY == 16

    def test_a_range_smaller_than_the_concurrency_is_asked_at_once(self):
        _, management = self.present([], first=1, last=4, concurrency=10)

        assert management.peak == 4

    def test_the_progress_counts_the_addresses_that_are_done(self):
        steps = []

        self.present([], first=5, last=9, on_progress=lambda done, total, address: steps.append((done, total, address)))

        assert [(done, total) for done, total, _ in steps] == [(n, 5) for n in range(1, 6)]
        assert sorted(a for *_, a in steps) == [f'1.1.{n}' for n in range(5, 10)]

    def test_the_progress_reports_the_address_that_has_just_been_asked(self):
        steps = []

        self.present([], first=1, last=1, on_progress=lambda *step: steps.append(step))

        assert steps == [(1, 1, '1.1.1')]

    def test_an_address_that_fails_does_not_stop_the_search_and_counts_as_empty(self, caplog):
        management = BusManagement({'1.1.2': RuntimeError('odd'), '1.1.3': Answering()})
        steps = []

        result = run(probe_range(management, '1.1', 1, 4, on_progress=lambda *step: steps.append(step)))

        assert result == ['1.1.3']
        assert len(steps) == 4
        assert any('1.1.2' in record.getMessage() and record.exc_info for record in caplog.records)

    def test_an_address_with_a_refusing_device_counts_as_present(self):
        management = BusManagement({'1.1.2': Occupied()})

        assert run(probe_range(management, '1.1', 1, 3)) == ['1.1.2']


class ProductFakes:
    """The product database functions that `_describe` calls, with prepared answers."""

    def __init__(self, monkeypatch, products=(), names=None):
        self.products, self.names, self.product_calls, self.name_calls = list(products), names or {}, [], []
        monkeypatch.setattr(discovery, 'read_products', self.read_products)
        monkeypatch.setattr(discovery, 'read_manufacturer_name', self.read_name)

    def read_products(self, file, application_id):
        self.product_calls.append((file, application_id))
        return list(self.products)

    def read_name(self, file, manufacturer_id):
        self.name_calls.append((file, manufacturer_id))
        return self.names.get(manufacturer_id)


def entry(name='Dimmer app', file='products.knxprod', identifier='M-0083_A-0005-02-ABCD'):
    return {'id': identifier, 'name': name, 'file': Path('/products') / file}


def product(text='Dimmer 4-fold', hardware='HW', order='ORD-1'):
    return SimpleNamespace(product_text=text, hardware_name=hardware, order_number=order)


def found_row(manufacturer=0x83, number=5, version=2, order_info=''):
    return {'program': {'manufacturer': manufacturer, 'number': number, 'version': version}, 'application': None,
            'product': None, 'product_candidates': [], 'order_info': order_info, 'manufacturer_name': None}


class TestDescribe:
    def test_a_device_without_a_known_application_stays_as_it_is(self, monkeypatch):
        fakes = ProductFakes(monkeypatch)
        row, names = found_row(), {}

        discovery._describe(row, {(0x83, 6, 2): entry()}, names)

        assert row == found_row() and names == {}
        assert fakes.product_calls == [] and fakes.name_calls == []

    def test_an_application_of_the_exact_version_is_marked_exact(self, monkeypatch):
        ProductFakes(monkeypatch, [product()], {'M-0083': 'Acme'})
        row = found_row()

        discovery._describe(row, {(0x83, 5, 2): entry()}, {})

        assert row['application'] == {'id': 'M-0083_A-0005-02-ABCD', 'name': 'Dimmer app',
                                      'file': 'products.knxprod', 'version': 2, 'exact': True}

    def test_the_nearest_version_is_used_and_not_marked_exact(self, monkeypatch):
        ProductFakes(monkeypatch)
        row = found_row(version=4)

        discovery._describe(row, {(0x83, 5, 2): entry(), (0x83, 5, 9): entry(name='other')}, {})

        assert (row['application']['version'], row['application']['exact']) == (2, False)

    def test_only_the_file_name_of_the_product_file_is_kept(self, monkeypatch):
        ProductFakes(monkeypatch)
        row = found_row()

        discovery._describe(row, {(0x83, 5, 2): entry(file='deep/inner.knxprod')}, {})

        assert row['application']['file'] == 'inner.knxprod'

    def test_the_products_of_the_application_are_read_from_its_file(self, monkeypatch):
        fakes = ProductFakes(monkeypatch)

        discovery._describe(found_row(), {(0x83, 5, 2): entry()}, {})

        assert fakes.product_calls == [(Path('/products/products.knxprod'), 'M-0083_A-0005-02-ABCD')]

    def test_a_single_product_is_the_product_of_the_device(self, monkeypatch):
        ProductFakes(monkeypatch, [product(text='Dimmer 4-fold', hardware='HW4', order='ORD-4')])
        row = found_row()

        discovery._describe(row, {(0x83, 5, 2): entry()}, {})

        assert row['product'] == {'name': 'Dimmer 4-fold', 'hardware': 'HW4', 'order_number': 'ORD-4'}
        assert row['product_candidates'] == []

    def test_a_product_without_text_is_named_by_its_hardware(self, monkeypatch):
        ProductFakes(monkeypatch, [product(text='', hardware='HW4')])
        row = found_row()

        discovery._describe(row, {(0x83, 5, 2): entry()}, {})

        assert row['product']['name'] == 'HW4'

    def test_the_order_info_picks_one_of_several_products(self, monkeypatch):
        ProductFakes(monkeypatch, [product('A', 'HA', 'ABC-12345'), product('B', 'HB', 'XYZ-99999')])
        row = found_row(order_info='ABC-12345')

        discovery._describe(row, {(0x83, 5, 2): entry()}, {})

        assert row['product']['name'] == 'A'
        assert row['product_candidates'] == []

    def test_products_that_the_order_info_cannot_tell_apart_are_listed_as_candidates(self, monkeypatch):
        ProductFakes(monkeypatch, [product('A', 'HA', 'ABC-12345'), product('', 'HB', 'XYZ-99999')])
        row = found_row(order_info='')

        discovery._describe(row, {(0x83, 5, 2): entry()}, {})

        assert row['product'] is None
        assert row['product_candidates'] == ['A', 'HB']

    def test_an_application_without_products_has_neither_product_nor_candidates(self, monkeypatch):
        ProductFakes(monkeypatch, [])
        row = found_row()

        discovery._describe(row, {(0x83, 5, 2): entry()}, {})

        assert (row['product'], row['product_candidates']) == (None, [])
        assert row['application'] is not None

    @pytest.mark.parametrize('manufacturer, identifier', [(0x83, 'M-0083'), (0x0A, 'M-000A'), (0xABCD, 'M-ABCD')])
    def test_the_manufacturer_is_named_by_its_four_digit_hex_id(self, monkeypatch, manufacturer, identifier):
        fakes = ProductFakes(monkeypatch, [], {identifier: 'Acme'})
        row = found_row(manufacturer=manufacturer)

        discovery._describe(row, {(manufacturer, 5, 2): entry()}, {})

        assert row['manufacturer_name'] == 'Acme'
        assert fakes.name_calls == [(Path('/products/products.knxprod'), identifier)]

    def test_a_manufacturer_name_that_is_known_is_not_read_again(self, monkeypatch):
        fakes = ProductFakes(monkeypatch, [], {'M-0083': 'Acme'})
        names = {}

        discovery._describe(found_row(), {(0x83, 5, 2): entry()}, names)
        discovery._describe(found_row(), {(0x83, 5, 2): entry()}, names)

        assert len(fakes.name_calls) == 1
        assert names == {'M-0083': 'Acme'}

    def test_a_missing_manufacturer_name_is_remembered_too(self, monkeypatch):
        fakes = ProductFakes(monkeypatch, [], {})
        names, row = {}, found_row()

        discovery._describe(row, {(0x83, 5, 2): entry()}, names)
        discovery._describe(found_row(), {(0x83, 5, 2): entry()}, names)

        assert len(fakes.name_calls) == 1
        assert row['manufacturer_name'] is None and names == {'M-0083': None}

    def test_a_name_that_is_already_known_is_used_without_reading(self, monkeypatch):
        fakes = ProductFakes(monkeypatch, [], {'M-0083': 'From file'})
        row = found_row()

        discovery._describe(row, {(0x83, 5, 2): entry()}, {'M-0083': 'Cached'})

        assert row['manufacturer_name'] == 'Cached' and fakes.name_calls == []


NS = 'http://knx.org/xml/project/20'


def serial_resource(*, space='SystemProperty', body=None):
    """The DeviceSerialNumber resource of a mask file: a resource type followed by the location."""
    body = body if body is not None else (f'<ResourceType Length="6"/><Location AddressSpace="{space}" '
                                          f'InterfaceObjectRef="0" PropertyID="11" StartAddress="0"/>')
    return ElementTree.fromstring(f'<Resource xmlns="{NS}" Name="DeviceSerialNumber">{body}</Resource>')


class ResourceProfile:
    def __init__(self, resource):
        self._resource = resource

    def resource(self, name):
        assert name == 'DeviceSerialNumber'
        return self._resource


def serial_property_device(index=0, pid=11, serial=SERIAL):
    device = FakeDevice()
    device.set_property(index, pid, serial, type_=22)
    return device


class TestReadSerialNumber:
    def test_the_serial_number_is_read_from_the_property_that_the_mask_declares(self):
        device = serial_property_device()

        assert run(read_serial_number(device, ResourceProfile(serial_resource()))) == SERIAL_HEX

    def test_the_declared_object_and_property_are_read_not_fixed_ones(self):
        resource = serial_resource(body='<Location AddressSpace="SystemProperty" InterfaceObjectRef="3" '
                                        'PropertyID="12"/>')
        device = serial_property_device(3, 12)

        assert run(read_serial_number(device, ResourceProfile(resource))) == SERIAL_HEX
        assert [(p.object_index, p.property_id, p.start_index) for p in device.requests] == [(3, 12, 1)]

    def test_a_mask_without_the_resource_has_no_serial_number(self):
        device = FakeDevice()

        assert run(read_serial_number(device, ResourceProfile(None))) is None
        assert device.requests == []

    def test_a_resource_without_a_namespace_is_read_too(self):
        resource = ElementTree.fromstring('<Resource Name="DeviceSerialNumber"><Location AddressSpace="SystemProperty" '
                                          'InterfaceObjectRef="0" PropertyID="11"/></Resource>')

        assert run(read_serial_number(serial_property_device(), ResourceProfile(resource))) == SERIAL_HEX

    def test_a_resource_without_a_location_has_no_serial_number(self):
        resource = serial_resource(body='<ResourceType Length="6"/>')

        assert run(read_serial_number(FakeDevice(), ResourceProfile(resource))) is None

    @pytest.mark.parametrize('space', ['StandardMemory', 'Property', 'Constant', ''])
    def test_a_location_in_another_address_space_has_no_serial_number(self, space):
        device = serial_property_device()

        assert run(read_serial_number(device, ResourceProfile(serial_resource(space=space)))) is None
        assert device.requests == []

    def test_the_first_location_is_used(self):
        resource = serial_resource(body='<Location AddressSpace="SystemProperty" InterfaceObjectRef="0" '
                                        'PropertyID="11"/><Location AddressSpace="StandardMemory"/>')

        assert run(read_serial_number(serial_property_device(), ResourceProfile(resource))) == SERIAL_HEX

    def test_a_reserved_serial_number_is_refused(self):
        with refused():
            run(read_serial_number(serial_property_device(serial=bytes(6)), ResourceProfile(serial_resource())))

    def test_a_coupler_mask_of_the_shipped_modules_declares_the_serial_property(self):
        device = serial_property_device()

        assert run(read_serial_number(device, MaskCatalog().resolve(0x091A))) == SERIAL_HEX

    def test_a_serial_resource_without_remote_access_is_refused_by_the_profile(self):
        class Profile:
            def resource(self, name):
                raise UnsupportedMask('no remote access')

        with pytest.raises(UnsupportedMask):
            run(read_serial_number(FakeDevice(), Profile()))


class TestOptionalSerialNumber:
    def read(self, monkeypatch, outcome):
        async def read_serial(conn, profile):
            if isinstance(outcome, BaseException) or (isinstance(outcome, type) and issubclass(outcome, BaseException)):
                raise outcome
            if outcome == 'hang':
                await asyncio.Event().wait()
            return outcome

        monkeypatch.setattr(discovery, 'read_serial_number', read_serial)
        return run(discovery._optional_serial_number(object(), object(), '1.1.5'))

    def test_a_serial_number_is_returned(self, monkeypatch):
        assert self.read(monkeypatch, SERIAL_HEX) == SERIAL_HEX

    def test_a_mask_without_a_serial_number_gives_none(self, monkeypatch):
        assert self.read(monkeypatch, None) is None

    def test_a_refused_serial_number_gives_none_and_a_note_with_the_reason(self, monkeypatch, caplog):
        caplog.set_level(logging.INFO, logger='knxplain')

        assert self.read(monkeypatch, ValueError('reserved')) is None
        assert any('1.1.5' in r.getMessage() and 'reserved' in r.getMessage() for r in caplog.records)

    def test_a_reason_without_text_is_named_by_its_class(self, monkeypatch, caplog):
        caplog.set_level(logging.INFO, logger='knxplain')

        assert self.read(monkeypatch, ValueError()) is None
        assert any('ValueError' in r.getMessage() for r in caplog.records)

    def test_any_other_failure_of_the_read_gives_none_with_the_trace(self, monkeypatch, caplog):
        caplog.set_level(logging.INFO, logger='knxplain')

        assert self.read(monkeypatch, ManagementConnectionError('no answer')) is None
        assert any('1.1.5' in r.getMessage() and r.exc_info for r in caplog.records)

    def test_a_read_that_takes_too_long_gives_none(self, monkeypatch, caplog):
        caplog.set_level(logging.INFO, logger='knxplain')
        original, waits = asyncio.wait_for, []

        async def quick(awaitable, timeout):
            waits.append(timeout)
            return await original(awaitable, 0.01)

        monkeypatch.setattr(asyncio, 'wait_for', quick)

        assert self.read(monkeypatch, 'hang') is None
        assert waits == [20]
        assert any('1.1.5' in r.getMessage() for r in caplog.records)

    def test_a_cancelled_read_is_not_swallowed(self, monkeypatch):
        with pytest.raises(asyncio.CancelledError):
            self.read(monkeypatch, asyncio.CancelledError)


class Reads:
    """The reading functions of `inspect_device` with prepared answers; every call is recorded in `calls`."""

    def __init__(self, monkeypatch, *, profile=None, order='', serial=None, program=None, raw=None, details=None):
        self.calls = []
        self.profile = profile or profile_of(0x0020, 'order_info', 'program_identity', 'tables')
        self.answers = {'resolve': self.profile, 'order': order, 'serial': serial, 'program': program, 'tables': raw,
                        'details': details}
        for attribute, name in (('resolve_live_profile', 'resolve'), ('read_order_info', 'order'),
                                ('read_serial_number', 'serial'), ('read_program_version', 'program'),
                                ('read_raw_tables', 'tables'), ('read_family_details', 'details')):
            monkeypatch.setattr(discovery, attribute, self.recorder(name))

    def recorder(self, name):
        async def call(*arguments, **options):
            self.calls.append((name, arguments, options))
            answer = self.answers[name]
            if isinstance(answer, BaseException):
                raise answer
            return answer
        return call

    def names(self):
        return [name for name, *_ in self.calls]

    def arguments(self, name):
        return next(arguments for called, arguments, _ in self.calls if called == name)


def raw_tables(groups=(GA1,), links=((1, GA1),)):
    tables = DeviceTables(None, tuple(groups), frozenset(links))
    return SimpleNamespace(decode=lambda: tables, layout='bcu2', address=b'\x01\x02', association=b'\xaa')


def inspect(connection=None, *, index=None, names=None, catalog=None, address='1.1.5'):
    management = BusManagement({address: connection or Answering(mask=0x0020)})
    return run(inspect_device(management, address, index or {}, {} if names is None else names, catalog=catalog))


class TestInspectDeviceResult:
    def test_a_device_with_a_program_and_tables_is_described_completely(self, monkeypatch):
        Reads(monkeypatch, order='ORD', serial=SERIAL_HEX, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())

        found = inspect()

        assert found['address'] == '1.1.5'
        assert found['mask'] == '0x0020'
        assert found['order_info'] == 'ORD'
        assert found['serial_number'] == SERIAL_HEX
        assert found['program'] == {'manufacturer': 0x83, 'number': 5, 'version': 2}
        assert found['tables'] == {'group_addresses': [GA1], 'links': [[1, GA1]]}
        assert found['table_reading'] == {'layout': 'bcu2', 'address': '0102', 'association': 'aa'}
        assert found['problem'] is None and 'technical' not in found

    def test_the_description_of_the_mask_profile_is_kept(self, monkeypatch):
        reads = Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())

        assert inspect()['mask_profile'] == reads.profile.describe()

    def test_the_links_are_sorted_by_object_and_group_address(self, monkeypatch):
        Reads(monkeypatch, program=ProgramVersion(1, 2, 3), raw=raw_tables(links=((3, GA1), (1, GA2), (1, GA1))))

        assert inspect()['tables']['links'] == [[1, GA1], [1, GA2], [3, GA1]]

    def test_the_observation_has_its_own_identifier_and_a_time(self, monkeypatch):
        Reads(monkeypatch, program=None, raw=raw_tables())

        first, second = inspect(), inspect()

        assert re.fullmatch(r'[0-9a-f]{32}', first['observation_id'])
        assert first['observation_id'] != second['observation_id']
        assert datetime.fromisoformat(first['inspected_at']).utcoffset() == timedelta(0)

    def test_a_row_starts_without_application_product_or_tables(self, monkeypatch):
        Reads(monkeypatch, program=None, raw=None, profile=profile_of(0x0900, 'filter_table'), details={'x': 1})

        found = inspect()

        assert (found['program'], found['application'], found['product'], found['tables']) == (None,) * 4
        assert (found['product_candidates'], found['order_info'], found['manufacturer_name']) == ([], '', None)

    def test_the_mask_is_written_with_four_hex_digits(self, monkeypatch):
        Reads(monkeypatch, profile=profile_of(0x0001, 'dummy'), details={})

        assert inspect(Answering(mask=0x0001))['mask'] == '0x0001'

    def test_the_known_applications_describe_the_program(self, monkeypatch):
        ProductFakes(monkeypatch, [product()], {'M-0083': 'Acme'})
        Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())

        found = inspect(index={(0x83, 5, 2): entry()}, names={})

        assert found['application']['name'] == 'Dimmer app'
        assert found['product']['name'] == 'Dimmer 4-fold'
        assert found['manufacturer_name'] == 'Acme'

    def test_the_names_of_manufacturers_are_collected_over_several_devices(self, monkeypatch):
        fakes = ProductFakes(monkeypatch, [], {'M-0083': 'Acme'})
        Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())
        names = {}

        inspect(index={(0x83, 5, 2): entry()}, names=names)
        inspect(index={(0x83, 5, 2): entry()}, names=names)

        assert names == {'M-0083': 'Acme'} and len(fakes.name_calls) == 1

    def test_a_program_that_no_application_knows_stays_without_a_description(self, monkeypatch):
        fakes = ProductFakes(monkeypatch)
        Reads(monkeypatch, program=ProgramVersion(0x83, 9, 9), raw=raw_tables())

        found = inspect(index={(0x83, 5, 2): entry()})

        assert found['program']['number'] == 9 and found['application'] is None
        assert fakes.product_calls == []


class TestInspectDeviceReads:
    def test_the_reads_use_the_connection_and_the_resolved_profile(self, monkeypatch):
        reads = Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())
        connection = Answering(mask=0x0020)

        inspect(connection)

        profile = reads.profile
        assert reads.arguments('resolve')[0] is connection
        assert reads.arguments('resolve')[1:] == (0x0020, None)
        for name in ('order', 'program', 'tables'):
            assert reads.arguments(name) == (connection, profile)
        assert reads.arguments('serial') == (connection, profile)

    def test_the_given_catalog_resolves_the_profile(self, monkeypatch):
        reads = Reads(monkeypatch, program=None, raw=raw_tables())
        catalog = MaskCatalog()

        inspect(catalog=catalog)

        assert reads.arguments('resolve')[2] is catalog

    def test_a_mask_without_order_info_is_not_asked_for_it(self, monkeypatch):
        reads = Reads(monkeypatch, profile=profile_of(0x0010, 'program_identity', 'tables'),
                      program=ProgramVersion(0x83, 5, 2), raw=raw_tables())

        found = inspect()

        assert 'order' not in reads.names() and found['order_info'] == ''

    def test_a_mask_without_program_identity_is_not_asked_for_a_program(self, monkeypatch):
        reads = Reads(monkeypatch, profile=profile_of(0x0900, 'filter_table'), details={'f': 1})

        found = inspect()

        assert 'program' not in reads.names() and found['program'] is None
        assert found['problem'] is None

    def test_a_mask_with_tables_reads_the_tables_and_no_family_details(self, monkeypatch):
        reads = Reads(monkeypatch, program=None, raw=raw_tables(), details={'f': 1})

        found = inspect()

        assert 'details' not in reads.names() and 'family_details' not in found

    def test_a_mask_without_tables_reads_the_family_details_instead(self, monkeypatch):
        reads = Reads(monkeypatch, profile=profile_of(0x0900, 'filter_table'), details={'filter': 'x'})
        connection = Answering(mask=0x0900)

        found = inspect(connection)

        assert found['family_details'] == {'filter': 'x'}
        assert found['tables'] is None and 'table_reading' not in found
        assert 'tables' not in reads.names()
        assert reads.arguments('details')[1] is reads.profile
        assert reads.arguments('details')[0] is connection

    def test_the_serial_number_is_asked_on_every_device(self, monkeypatch):
        reads = Reads(monkeypatch, profile=profile_of(0x0900, 'filter_table'), serial=SERIAL_HEX, details={})

        assert inspect()['serial_number'] == SERIAL_HEX and 'serial' in reads.names()

    def test_the_reads_run_in_the_order_of_the_description(self, monkeypatch):
        reads = Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())

        inspect()

        assert reads.names() == ['resolve', 'order', 'serial', 'program', 'tables']

    def test_every_read_has_a_time_limit(self, monkeypatch):
        Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())
        original, waits = asyncio.wait_for, []

        async def recording(awaitable, timeout):
            waits.append(timeout)
            return await original(awaitable, timeout)

        monkeypatch.setattr(asyncio, 'wait_for', recording)

        inspect()

        assert waits == [20, 20, 20, 30, discovery.INSPECT_TIMEOUT_SECONDS]
        assert discovery.INSPECT_TIMEOUT_SECONDS > 30

    def test_the_family_details_have_the_long_time_limit(self, monkeypatch):
        Reads(monkeypatch, profile=profile_of(0x0900, 'filter_table'), details={})
        original, waits = asyncio.wait_for, []

        async def recording(awaitable, timeout):
            waits.append(timeout)
            return await original(awaitable, timeout)

        monkeypatch.setattr(asyncio, 'wait_for', recording)

        inspect()

        assert waits[-1] == discovery.INSPECT_TIMEOUT_SECONDS


class TestInspectDeviceProblems:
    def test_a_device_that_does_not_answer_gives_a_problem_and_nothing_else(self):
        found = inspect(Silent())

        assert (found['reason'], found['mask'], found['program']) == ('no_response', None, None)
        assert translated(found['problem']) and found['technical'].startswith('ManagementConnectionTimeout: ')

    def test_an_error_row_has_every_field_of_an_observation_and_the_three_problem_fields(self):
        found = inspect(Silent())

        assert set(found) == {'observation_id', 'address', 'mask', 'program', 'application', 'product',
                              'product_candidates', 'order_info', 'serial_number', 'manufacturer_name', 'tables',
                              'problem', 'inspected_at', 'reason', 'technical'}
        assert found['serial_number'] is None and found['manufacturer_name'] is None

    def test_the_problem_text_belongs_to_the_reason(self):
        found = inspect(Silent())

        assert found['problem'].source == failure_text('no_response').source

    def test_a_mask_without_any_capability_is_refused_as_unsupported_but_keeps_its_mask(self, monkeypatch):
        Reads(monkeypatch, profile=profile_of(0x1234))

        found = inspect(Answering(mask=0x1234))

        assert (found['reason'], found['mask']) == ('unsupported', '0x1234')
        assert found['mask_profile']['mask'] == '0x1234' and found['technical'].startswith('UnsupportedMask: ')

    def test_the_reads_after_the_refusal_are_not_made(self, monkeypatch):
        reads = Reads(monkeypatch, profile=profile_of(0x1234))

        inspect(Answering(mask=0x1234))

        assert reads.names() == ['resolve']

    def test_a_mask_with_capabilities_but_no_program_identity_is_no_problem(self, monkeypatch):
        Reads(monkeypatch, profile=profile_of(0x0900, 'filter_table'), details={})

        assert inspect()['problem'] is None

    def test_a_failing_table_read_keeps_the_mask_and_the_application(self, monkeypatch):
        Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=ManagementConnectionError('cut off'))

        found = inspect()

        assert found['mask'] == '0x0020' and found['program']['number'] == 5
        assert (found['reason'], found['tables']) == ('error', None)
        assert found['technical'] == 'ManagementConnectionError: cut off'

    def test_a_table_that_is_not_loaded_is_reported_by_its_reason(self, monkeypatch):
        from knxplain.devices.masks.errors import DeviceNotLoaded
        Reads(monkeypatch, program=None, raw=DeviceNotLoaded('not loaded'))

        assert inspect()['reason'] == 'not_loaded'

    def test_a_failing_family_read_is_a_problem_but_keeps_the_mask(self, monkeypatch):
        Reads(monkeypatch, profile=profile_of(0x0900, 'filter_table'), details=UnsupportedLayout('odd'))

        found = inspect(Answering(mask=0x0900))

        assert (found['reason'], found['mask']) == ('unsupported', '0x0900')

    @pytest.mark.parametrize('failing', ['order', 'program', 'resolve'])
    def test_a_failing_read_before_the_tables_ends_the_inspection(self, monkeypatch, failing):
        reads = Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())
        reads.answers[failing] = ManagementConnectionError('cut off')

        found = inspect()

        assert found['reason'] == 'error' and found['tables'] is None
        assert 'tables' not in reads.names()

    def test_a_failing_serial_number_is_no_problem_and_the_note_names_the_address(self, monkeypatch, caplog):
        caplog.set_level(logging.INFO, logger='knxplain')
        reads = Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())
        reads.answers['serial'] = ManagementConnectionError('none')

        found = inspect()

        assert found['serial_number'] is None and found['problem'] is None
        assert any('1.1.5' in r.getMessage() for r in caplog.records)

    def test_a_timeout_is_a_missing_response(self, monkeypatch):
        reads = Reads(monkeypatch, program=ProgramVersion(0x83, 5, 2), raw=raw_tables())
        reads.answers['program'] = TimeoutError()

        found = inspect()

        assert found['reason'] == 'no_response' and found['technical'] == 'TimeoutError: '

    def test_a_cancelled_inspection_is_not_swallowed(self, monkeypatch):
        Reads(monkeypatch, profile=profile_of(0x0020, 'program_identity'), program=asyncio.CancelledError())

        with pytest.raises(asyncio.CancelledError):
            inspect()


class TestProjectDeviceAt:
    def test_the_device_of_the_project_at_an_address_is_returned(self):
        assert project_device_at(model(), '1.1.3') == OTHER

    def test_an_address_without_a_project_device_gives_none(self):
        assert project_device_at(model(), '1.1.9') is None

    def test_a_dummy_device_holds_its_address_on_paper_only(self):
        assert project_device_at(model(), '1.1.5') is None


class TestClassify:
    def known(self, **changes):
        row = {'address': '1.1.2', 'program': {'manufacturer': 0x83, 'number': 5, 'version': 2}, 'tables': None}
        return row | changes

    def project(self, **options):
        return model(versions={KEY: (5, 2)}, **options)

    def test_a_device_at_an_address_of_no_project_device_is_new(self):
        assert classify(self.project(), self.known(address='1.1.9')) == {'status': 'new', 'differences': None}

    def test_a_device_at_the_address_of_a_dummy_device_is_new(self):
        assert classify(self.project(), self.known(address='1.1.5'))['status'] == 'new'

    def test_a_new_device_needs_no_program_to_be_new(self):
        assert classify(self.project(), self.known(address='1.1.9', program=None))['status'] == 'new'

    def test_a_device_without_a_readable_program_is_unreadable(self):
        assert classify(self.project(), self.known(program=None)) == {'status': 'unreadable', 'differences': None}

    @pytest.mark.parametrize('program', cases({'manufacturer': 1, 'number': 0xFFFF, 'version': 0xFF}), ids=safe_id)
    def test_a_device_with_the_empty_application_has_no_application(self, program):
        assert classify(self.project(), self.known(program=program.value)) == {
            'status': 'no_application', 'differences': None}

    @pytest.mark.parametrize('number, version', [(0xFFFF, 0xFE), (0xFFFE, 0xFF), (0, 0)])
    def test_only_both_values_of_the_empty_application_count(self, number, version):
        program = {'manufacturer': 1, 'number': number, 'version': version}

        assert classify(self.project(), self.known(program=program))['status'] == 'other_application'

    @pytest.mark.parametrize('number, version', [(6, 2), (5, 3), (0, 0)])
    def test_another_number_or_version_than_the_project_is_another_application(self, number, version):
        program = {'manufacturer': 0x83, 'number': number, 'version': version}

        assert classify(self.project(), self.known(program=program)) == {
            'status': 'other_application', 'differences': None}

    def test_a_project_device_without_an_application_is_another_application(self):
        assert classify(model(), self.known())['status'] == 'other_application'

    def test_a_device_with_the_application_of_the_project_is_known(self):
        assert classify(self.project(), self.known()) == {'status': 'known', 'differences': None}

    def test_the_differences_are_the_missing_and_the_extra_links(self):
        project = self.project(tables={KEY: ((GA1, GA2), [(1, GA1), (2, GA2), (3, GA2)])})
        tables = {'group_addresses': [GA1], 'links': [[1, GA1], [4, GA1], [5, GA1]]}

        assert classify(project, self.known(tables=tables)) == {'status': 'known', 'differences': 4}

    def test_a_device_that_holds_the_expected_links_has_zero_differences(self):
        project = self.project(tables={KEY: ((GA1,), [(1, GA1)])})
        tables = {'group_addresses': [GA1], 'links': [[1, GA1]]}

        assert classify(project, self.known(tables=tables)) == {'status': 'known', 'differences': 0}

    def test_one_missing_link_is_one_difference(self):
        project = self.project(tables={KEY: ((GA1,), [(1, GA1), (2, GA1)])})
        tables = {'group_addresses': [GA1], 'links': [[1, GA1]]}

        assert classify(project, self.known(tables=tables))['differences'] == 1

    def test_one_extra_link_is_one_difference(self):
        project = self.project(tables={KEY: ((GA1,), [(1, GA1)])})
        tables = {'group_addresses': [GA1], 'links': [[1, GA1], [2, GA1]]}

        assert classify(project, self.known(tables=tables))['differences'] == 1


class RecordingManagement(BusManagement):
    """Records the wait of the management and the log level of xknx at each opening of a connection."""

    def __init__(self, devices=None):
        super().__init__(devices)
        self.conditions = []

    def connection(self, address):
        self.conditions.append((str(address), xknx_management.MANAGEMENT_ACK_TIMEOUT,
                                logging.getLogger('xknx.management').level))
        return super().connection(address)


def scenario(**devices):
    """KEY at 1.1.2 answers (a BCU1), OTHER at 1.1.3 and THIRD at 1.1.4 stay silent, the dummy at 1.1.5 is not asked."""
    return BusManagement({'1.1.2': bcu1(), **devices})


class TestServiceStart:
    def test_a_new_service_is_idle_and_empty(self):
        assert DiscoveryService(model()).snapshot() == {
            'state': 'idle', 'progress': {'phase': None, 'done': 0, 'total': 0, 'current': None}, 'line': None,
            'finished': None, 'devices': [], 'not_found': [], 'products': []}

    @pytest.mark.parametrize('line', ['1.1', '0.0', '15.15', '9.10', '12.3', '1.15'])
    def test_a_line_of_area_and_line_is_accepted(self, line):
        async def main():
            service = DiscoveryService(model())
            service.start(BusManagement(), line, 1, 2)
            await settled(service)

        run(main())

    @pytest.mark.parametrize('line', ['16.1', '1.16', '1', '1.1.1', '01.1', '1.01', '-1.1', 'a.b', '', ' 1.1', '1.1 ',
                                      '1,1', '1.', '.1', '115.1'], ids=safe_id)
    def test_anything_else_is_refused_before_a_search_starts(self, line):
        service = DiscoveryService(model())

        async def main():
            with refused() as caught:
                service.start(BusManagement(), line)
            return caught.value.args[0], service.running

        message, running = run(main())

        assert message.values == {'line': line} and running is False

    def test_a_line_with_a_trailing_newline_is_refused(self):
        async def main():
            service = DiscoveryService(model())
            with pytest.raises(ValueError):
                service.start(BusManagement(), '1.1\n', 1, 2)
            service.cancel()

        run(main())

    @pytest.mark.parametrize('first, last', [(0, 5), (1, 255), (5, 4), (0, 0), (255, 255), (-1, 3), (1, 300),
                                             (200, 100)])
    def test_a_range_outside_1_to_254_or_backwards_is_refused(self, first, last):
        async def main():
            service = DiscoveryService(model())
            with refused() as caught:
                service.start(BusManagement(), '1.1', first, last)
            return caught.value.args[0].source, service.running

        source, running = run(main())

        assert 'address range' in source and running is False

    @pytest.mark.parametrize('first, last', [(1, 1), (254, 254), (1, 254), (7, 8)])
    def test_the_limits_of_the_range_are_valid(self, first, last):
        async def main():
            service = DiscoveryService(model())
            service.start(BusManagement(), '1.1', first, last)
            await settled(service)

        run(main())

    def test_the_range_message_names_the_limits(self):
        async def main():
            with refused() as caught:
                DiscoveryService(model()).start(BusManagement(), '1.1', 0, 5)
            return caught.value.args[0].values

        assert run(main()) == {'first': 1, 'last': 254}

    def test_the_line_is_checked_before_the_range(self):
        async def main():
            with refused() as caught:
                DiscoveryService(model()).start(BusManagement(), 'x', 0, 999)
            return caught.value.args[0].source

        assert 'Invalid line' in run(main())

    def test_the_defaults_search_line_1_1_from_1_to_254(self):
        service = DiscoveryService(model())
        management = BusManagement()

        async def main():
            service.start(management)
            progress = service.snapshot()['progress']
            await settled(service)
            return progress

        progress = run(main())

        assert progress == {'phase': 'search', 'done': 0, 'total': 254, 'current': None}
        assert {a for a in management.opened} >= {'1.1.1', '1.1.254'}
        assert not any(a.endswith('.0') or a.endswith('.255') for a in management.opened)

    def test_the_progress_starts_with_the_size_of_the_range(self):
        service = DiscoveryService(model())

        async def main():
            service.start(BusManagement({f'1.1.{n}': Hanging() for n in range(10, 16)}), '1.1', 10, 15)
            progress = service.snapshot()['progress']
            service.cancel()
            await settled(service)
            return progress

        assert run(main()) == {'phase': 'search', 'done': 0, 'total': 6, 'current': None}

    def test_a_second_start_while_a_search_runs_is_refused(self):
        service = DiscoveryService(model())

        async def main():
            service.start(BusManagement({'1.1.1': Hanging()}), '1.1', 1, 1)
            with pytest.raises(RuntimeError):
                service.start(BusManagement(), '1.1', 1, 1)
            running = service.running
            service.cancel()
            await settled(service)
            return running

        assert run(main()) is True

    def test_a_new_search_can_start_when_the_last_one_ended(self):
        service = DiscoveryService(model())
        management = BusManagement()

        searched(service, management, line='1.1', first=1, last=2)
        searched(service, management, line='1.2', first=1, last=1)

        assert management.opened.count('1.2.1') == 1


class TestSearchRun:
    def run_scenario(self, tmp_path=None, **options):
        service = DiscoveryService(model(), path=None if tmp_path is None else tmp_path / 'discovery.json')
        management = scenario()
        searched(service, management, line='1.1', first=1, last=6, **options)
        return service, management

    def test_the_present_devices_are_inspected_and_the_silent_project_devices_confirmed_absent(self):
        service, _ = self.run_scenario()

        result = service._result
        assert result['present'] == ['1.1.2']
        assert result['confirmed_absent'] == ['1.1.3', '1.1.4']
        assert [d['address'] for d in result['devices']] == ['1.1.2']

    def test_the_result_names_the_search_and_its_end(self):
        service, _ = self.run_scenario()

        result = service._result
        assert (result['format'], result['version'], result['line'], result['first'], result['last']) == (
            'knxplain-discovery', 2, '1.1', 1, 6)
        assert datetime.fromisoformat(result['finished']).utcoffset() == timedelta(0)

    def test_an_inspected_device_knows_its_project_device(self):
        service, _ = self.run_scenario()

        [row] = service._result['devices']
        assert row['device_id'] == KEY and row['mask'] == '0x0010'
        assert row['program'] == {'manufacturer': 0x83, 'number': 5, 'version': 2}

    def test_a_device_without_a_project_device_has_no_device_id(self):
        service = DiscoveryService(FakeModel({}))

        searched(service, BusManagement({'1.1.2': bcu1()}), line='1.1', first=1, last=3)

        assert service._result['devices'][0]['device_id'] is None

    def test_a_dummy_device_is_never_asked_again_nor_reported_absent(self):
        service, management = self.run_scenario()

        assert '1.1.5' not in service._result['confirmed_absent']
        assert management.opened.count('1.1.5') == 1

    def test_project_devices_outside_the_range_or_the_line_are_not_confirmed(self):
        project = FakeModel({KEY: '1.1.2', OTHER: '1.1.8', THIRD: '1.2.3'})
        service = DiscoveryService(project)

        searched(service, BusManagement(), line='1.1', first=1, last=5)

        assert service._result['confirmed_absent'] == ['1.1.2']
        assert service._result['present'] == []

    def test_a_search_is_shown_as_finished_with_its_line(self):
        service, _ = self.run_scenario()

        snapshot = service.snapshot()

        assert (snapshot['state'], snapshot['line']) == ('idle', '1.1')
        assert snapshot['finished'] == service._result['finished']
        assert snapshot['progress'] == {'phase': None, 'done': 0, 'total': 0, 'current': None}

    def test_the_first_pass_is_quick_and_quiet_the_second_waits_in_full_and_stays_quiet_the_third_is_loud(self):
        service = DiscoveryService(model())
        management = RecordingManagement({'1.1.2': bcu1()})
        before = xknx_management.MANAGEMENT_ACK_TIMEOUT

        searched(service, management, line='1.1', first=1, last=3)

        probes, confirms, reads = management.conditions[:3], management.conditions[3:4], management.conditions[4:]
        assert [c[0] for c in probes] == ['1.1.1', '1.1.2', '1.1.3']
        assert {(c[1], c[2]) for c in probes} == {(discovery.QUICK_ACK_TIMEOUT, logging.WARNING)}
        assert [(c[0], c[1], c[2]) for c in confirms] == [('1.1.3', before, logging.WARNING)]
        assert [c[0] for c in reads] == ['1.1.2'] and reads[0][1] == before
        assert reads[0][2] != logging.WARNING
        assert xknx_management.MANAGEMENT_ACK_TIMEOUT == before

    def test_a_cancelled_search_is_cancelled_and_resets_the_progress(self):
        service = DiscoveryService(model())

        async def main():
            service.start(BusManagement({f'1.1.{n}': Hanging() for n in range(1, 4)}), '1.1', 1, 3)
            await asyncio.sleep(0)
            service.cancel()
            await settled(service)
            return service._task.cancelled()

        assert run(main()) is True
        assert service.snapshot()['progress'] == {'phase': None, 'done': 0, 'total': 0, 'current': None}
        assert service.snapshot()['finished'] is None

    def test_cancelling_without_a_search_does_nothing(self):
        service = DiscoveryService(model())

        service.cancel()

        assert service.snapshot()['state'] == 'idle'

    def test_an_unexpected_failure_is_logged_and_keeps_the_last_result(self, monkeypatch, caplog):
        service, _ = self.run_scenario()
        before = dict(service._result)

        def broken(paths):
            raise RuntimeError('index broken')

        monkeypatch.setattr(discovery, 'index_applications', broken)
        searched(service, scenario(), line='1.1', first=1, last=6)

        assert service._result == before
        assert service.snapshot()['state'] == 'idle'
        assert any(r.exc_info and r.exc_info[0] is RuntimeError for r in caplog.records)
        assert service.snapshot()['progress']['phase'] is None

    def test_the_progress_follows_the_three_phases(self, monkeypatch):
        service = DiscoveryService(model())
        seen = []
        original = service._set_progress

        def recording(phase, done, total, current):
            seen.append((phase, done, total, current))
            original(phase, done, total, current)

        monkeypatch.setattr(service, '_set_progress', recording)

        searched(service, scenario(), line='1.1', first=1, last=3)

        phases = [step[0] for step in seen]
        assert phases == ['search'] * 3 + ['confirm'] * 2 + ['read']
        assert [step[1] for step in seen if step[0] == 'search'] == [1, 2, 3]
        assert seen[-1] == ('read', 0, 1, '1.1.2')


class Watcher(Silent):
    """A silent address that looks at the progress of the service after the other probes have moved on."""

    def __init__(self, service):
        super().__init__()
        self.service, self.seen = service, []

    async def request(self, payload, **kwargs):
        for _ in range(6):
            await asyncio.sleep(0)
        self.seen.append(self.service.snapshot()['progress'])
        return await super().request(payload, **kwargs)


class TestProgressWhileRunning:
    def test_the_search_shows_how_many_addresses_are_done(self):
        service = DiscoveryService(FakeModel({}))
        watcher = Watcher(service)

        searched(service, BusManagement({'1.1.3': watcher}), line='1.1', first=1, last=3)

        first = watcher.seen[0]
        assert (first['phase'], first['done'], first['total']) == ('search', 2, 3)
        assert first['current'] in {'1.1.1', '1.1.2'}

    def test_the_confirmation_shows_the_devices_that_are_confirmed_so_far(self):
        service = DiscoveryService(model())
        watcher = Watcher(service)

        searched(service, BusManagement({'1.1.3': watcher}), line='1.1', first=1, last=3)

        assert watcher.seen[1] == {'phase': 'confirm', 'done': 1, 'total': 2, 'current': '1.1.2'}

    def test_the_inspection_shows_the_device_that_is_read(self):
        service = DiscoveryService(model())
        seen = []
        device = bcu1()
        original = device.request

        async def watching(payload, **kwargs):
            seen.append(service.snapshot()['progress'])
            return await original(payload, **kwargs)

        device.request = watching

        searched(service, BusManagement({'1.1.2': device}), line='1.1', first=1, last=2)

        assert seen[-1] == {'phase': 'read', 'done': 0, 'total': 1, 'current': '1.1.2'}


class TestConfirmKnown:
    def confirm(self, management, present=(), line='1.1', first=1, last=254, project=None):
        service = DiscoveryService(project or model())
        steps = []
        original = service._set_progress
        service._set_progress = lambda *step: (steps.append(step), original(*step))[1]
        result = run(service._confirm_known(management, line, first, last, list(present)))
        return result, steps

    def test_silent_project_devices_are_asked_again_and_sorted_into_found_and_absent(self):
        management = BusManagement({'1.1.3': Answering(), '1.1.4': Silent()})

        result, _ = self.confirm(management, present=['1.1.2'])

        assert result == (['1.1.2', '1.1.3'], ['1.1.4'])

    def test_the_present_devices_are_not_asked_again(self):
        management = BusManagement({'1.1.3': Silent()})

        self.confirm(management, present=['1.1.2', '1.1.4'])

        assert management.opened == ['1.1.3']

    def test_the_results_are_sorted_by_number(self):
        devices = {f'1.1.{n}': Answering() for n in (10, 9)}
        project = FakeModel({KEY: '1.1.10', OTHER: '1.1.9', THIRD: '1.1.100'})

        result, _ = self.confirm(BusManagement(devices), project=project)

        assert result == (['1.1.9', '1.1.10'], ['1.1.100'])

    def test_the_absent_devices_are_sorted_by_number_too(self):
        project = FakeModel({KEY: '1.1.100', OTHER: '1.1.9', THIRD: '1.1.10'})

        result, _ = self.confirm(BusManagement(), project=project)

        assert result == ([], ['1.1.9', '1.1.10', '1.1.100'])

    @pytest.mark.parametrize('first, last, asked', [
        (3, 3, ('1.1.3',)), (4, 9, ('1.1.4',)), (1, 2, ('1.1.2',)), (2, 3, ('1.1.2', '1.1.3')),
        (3, 4, ('1.1.3', '1.1.4')), (6, 9, ())], ids=safe_id)
    def test_only_project_devices_inside_the_range_are_asked(self, first, last, asked):
        management = BusManagement()

        self.confirm(management, first=first, last=last)

        assert sorted(management.opened) == list(asked)

    def test_only_project_devices_of_the_line_are_asked(self):
        project = FakeModel({KEY: '1.1.2', OTHER: '1.2.2', THIRD: '2.1.2', DUMMY: '11.1.2'})
        management = BusManagement()

        self.confirm(management, project=project)

        assert management.opened == ['1.1.2']

    def test_a_probe_that_fails_counts_as_absent(self):
        management = BusManagement({'1.1.2': Answering(), '1.1.3': RuntimeError('odd'), '1.1.4': Answering()})

        result, _ = self.confirm(management)

        assert result == (['1.1.2', '1.1.4'], ['1.1.3'])

    def test_no_silent_project_device_changes_nothing(self):
        result, steps = self.confirm(BusManagement(), present=['1.1.2', '1.1.3', '1.1.4'])

        assert result == (['1.1.2', '1.1.3', '1.1.4'], [])
        assert steps == [('confirm', 0, 0, None)]

    def test_the_progress_counts_the_confirmed_devices(self):
        management = BusManagement({'1.1.3': Answering()})

        _, steps = self.confirm(management, present=['1.1.2'])

        assert steps[0] == ('confirm', 0, 2, None)
        assert sorted(step[1] for step in steps[1:]) == [1, 2]
        assert {step[3] for step in steps[1:]} == {'1.1.3', '1.1.4'}
        assert all(step[0] == 'confirm' and step[2] == 2 for step in steps)

    def test_at_most_eight_devices_are_asked_at_once(self):
        project = FakeModel({device_key(n): f'1.1.{n}' for n in range(1, 21)})
        management = BusManagement()

        self.confirm(management, project=project)

        assert management.peak == discovery.CONFIRM_CONCURRENCY == 8

    def test_the_given_list_of_present_devices_is_not_changed(self):
        present = ['1.1.2']

        self.confirm(BusManagement({'1.1.3': Answering()}), present=present)

        assert present == ['1.1.2']


class TestInspectPhase:
    def inspected(self, service, present, management=None):
        return run(service._inspect(management or BusManagement({'1.1.2': bcu1()}), present))

    def test_the_present_devices_are_read_in_order_with_their_project_device(self):
        management = BusManagement({'1.1.2': bcu1(), '1.1.3': bcu1()})

        devices = self.inspected(DiscoveryService(model()), ['1.1.2', '1.1.3', '1.1.9'], management)

        assert [(d['address'], d['device_id']) for d in devices] == [
            ('1.1.2', KEY), ('1.1.3', OTHER), ('1.1.9', None)]

    def test_the_progress_names_the_device_that_is_read(self, monkeypatch):
        service = DiscoveryService(model())
        steps = []
        monkeypatch.setattr(service, '_set_progress', lambda *step: steps.append(step))

        self.inspected(service, ['1.1.2', '1.1.9'], BusManagement({'1.1.2': bcu1()}))

        assert steps == [('read', 0, 2, '1.1.2'), ('read', 1, 2, '1.1.9')]

    def test_the_product_files_of_the_service_are_used_for_the_index_and_the_masks(self, monkeypatch, tmp_path):
        (tmp_path / 'one.knxprod').write_bytes(b'x')
        seen = {}
        monkeypatch.setattr(discovery, 'index_applications', lambda paths: seen.setdefault('index', paths) and {})
        monkeypatch.setattr(MaskCatalog, 'from_products', classmethod(
            lambda cls, paths: seen.setdefault('masks', paths) and MaskCatalog()))

        self.inspected(DiscoveryService(model(), [tmp_path]), [])

        assert seen == {'index': [tmp_path / 'one.knxprod'], 'masks': [tmp_path / 'one.knxprod']}

    def test_the_catalog_of_the_product_files_is_given_to_every_inspection(self, monkeypatch):
        catalog = MaskCatalog()
        monkeypatch.setattr(MaskCatalog, 'from_products', classmethod(lambda cls, paths: catalog))
        given = []

        async def fake_inspect(management, address, index, names, *, catalog=None):
            given.append(catalog)
            return {'address': address}

        monkeypatch.setattr(discovery, 'inspect_device', fake_inspect)

        self.inspected(DiscoveryService(model()), ['1.1.2', '1.1.3'])

        assert given == [catalog, catalog]

    def test_one_index_and_one_name_cache_serve_all_devices(self, monkeypatch):
        seen = []

        async def fake_inspect(management, address, index, names, *, catalog=None):
            seen.append((id(index), id(names), type(index), type(names)))
            return {'address': address}

        monkeypatch.setattr(discovery, 'inspect_device', fake_inspect)

        self.inspected(DiscoveryService(model()), ['1.1.2', '1.1.3'])

        assert len(set(seen)) == 1
        assert seen[0][2:] == (dict, dict)

    def test_the_catalog_error_of_broken_mask_data_is_a_translated_text(self, monkeypatch):
        def broken(cls, paths):
            raise ValueError('bad masks')

        monkeypatch.setattr(MaskCatalog, 'from_products', classmethod(broken))
        given = []

        async def fake_inspect(management, address, index, names, *, catalog=None):
            given.append(catalog)
            return {'address': address}

        monkeypatch.setattr(discovery, 'inspect_device', fake_inspect)

        self.inspected(DiscoveryService(model()), ['1.1.2'])

        assert translated(given[0].error) and given[0].error.values['error'].args == ('bad masks',)

    def test_broken_mask_data_of_the_products_keeps_the_devices_as_problems(self, monkeypatch):
        def broken(cls, paths):
            raise ValueError('bad masks')

        monkeypatch.setattr(MaskCatalog, 'from_products', classmethod(broken))

        [device] = self.inspected(DiscoveryService(model()), ['1.1.2'])

        assert device['reason'] == 'unsupported'
        assert device['address'] == '1.1.2' and device['device_id'] == KEY

    def test_the_catalog_error_names_the_cause(self, monkeypatch):
        def broken(cls, paths):
            raise ValueError('bad masks')

        monkeypatch.setattr(MaskCatalog, 'from_products', classmethod(broken))

        [device] = self.inspected(DiscoveryService(model()), ['1.1.2'])

        assert 'bad masks' in device['technical']

    def test_without_present_devices_nothing_is_read(self):
        assert self.inspected(DiscoveryService(model()), []) == []


def written_row(address='1.1.2', **changes):
    return {'observation_id': device_key(0xc0 + int(address.rsplit('.', 1)[1])), 'address': address, 'mask': '0x0010',
            'program': {'manufacturer': 0x83, 'number': 5, 'version': 2}, 'tables': None, 'device_id': KEY,
            'problem': None} | changes


def stored(path, *rows, absent=(), **changes):
    data = {'format': 'knxplain-discovery', 'version': 2, 'line': '1.1', 'first': 1, 'last': 254,
            'finished': '2026-12-21T10:00:00+00:00', 'present': [r['address'] for r in rows],
            'confirmed_absent': list(absent), 'devices': list(rows)} | changes
    path.write_text(json.dumps(data))
    return DiscoveryService(model(versions={KEY: (5, 2)}), path=path)


class TestObservation:
    def test_an_observation_is_found_by_its_identifier(self, tmp_path):
        row = written_row()
        service = stored(tmp_path / 'd.json', row, written_row('1.1.3'))

        assert service.observation(row['observation_id'])['address'] == '1.1.2'

    def test_the_returned_observation_is_a_copy(self, tmp_path):
        row = written_row()
        service = stored(tmp_path / 'd.json', row)

        service.observation(row['observation_id'])['address'] = 'changed'

        assert service.observation(row['observation_id'])['address'] == '1.1.2'

    def test_an_unknown_observation_is_not_found(self, tmp_path):
        service = stored(tmp_path / 'd.json', written_row())

        with refused(KeyError):
            service.observation(device_key(0xff))

    def test_a_service_without_a_search_finds_nothing(self):
        with refused(KeyError):
            DiscoveryService(model()).observation(device_key(0xff))

    @pytest.mark.parametrize('identifier', ['1.1.2', '', None, device_key(0xc2).upper(), 'abc', 5], ids=safe_id)
    def test_an_identifier_that_is_no_identifier_is_refused(self, tmp_path, identifier):
        service = stored(tmp_path / 'd.json', written_row())

        with refused():
            service.observation(identifier)

    def test_a_row_without_an_identifier_is_never_matched(self, tmp_path):
        row = written_row()
        del row['observation_id']
        service = stored(tmp_path / 'd.json', row)

        with refused(KeyError):
            service.observation(device_key(0xc2))


class TestSnapshot:
    def test_a_stored_search_is_shown_with_its_line_and_end(self, tmp_path):
        snapshot = stored(tmp_path / 'd.json', written_row()).snapshot()

        assert (snapshot['line'], snapshot['finished']) == ('1.1', '2026-12-21T10:00:00+00:00')
        assert snapshot['state'] == 'idle'

    def test_every_device_is_classified_against_the_project(self, tmp_path):
        rows = [written_row('1.1.2'), written_row('1.1.9', device_id=None), written_row('1.1.3', program=None)]

        devices = stored(tmp_path / 'd.json', *rows).snapshot()['devices']

        assert [(d['address'], d['status']) for d in devices] == [
            ('1.1.2', 'known'), ('1.1.9', 'new'), ('1.1.3', 'unreadable')]

    def test_a_device_keeps_its_stored_fields(self, tmp_path):
        [device] = stored(tmp_path / 'd.json', written_row(mask='0x0020')).snapshot()['devices']

        assert (device['mask'], device['device_id'], device['differences']) == ('0x0020', KEY, None)

    def test_a_row_without_a_device_id_shows_none(self, tmp_path):
        row = written_row()
        del row['device_id']

        [device] = stored(tmp_path / 'd.json', row).snapshot()['devices']

        assert device['device_id'] is None

    def test_the_problem_text_follows_the_reason_code(self, tmp_path):
        row = written_row(reason='not_loaded', problem='old text from the file')

        [device] = stored(tmp_path / 'd.json', row).snapshot()['devices']

        assert device['problem'].source == failure_text('not_loaded').source

    @pytest.mark.parametrize('reason', [None, ''], ids=safe_id)
    def test_a_row_without_a_reason_keeps_its_stored_problem(self, tmp_path, reason):
        row = written_row(reason=reason, problem='kept')

        [device] = stored(tmp_path / 'd.json', row).snapshot()['devices']

        assert device['problem'] == 'kept'

    def test_a_row_without_a_reason_and_without_a_problem_has_no_problem_key_added(self, tmp_path):
        row = written_row()
        del row['problem']

        [device] = stored(tmp_path / 'd.json', row).snapshot()['devices']

        assert 'problem' not in device

    def test_the_classification_wins_over_stored_status_fields(self, tmp_path):
        row = written_row(status='wrong', differences=99)

        [device] = stored(tmp_path / 'd.json', row).snapshot()['devices']

        assert (device['status'], device['differences']) == ('known', None)

    def test_absent_project_devices_are_listed_with_their_name(self, tmp_path):
        snapshot = stored(tmp_path / 'd.json', absent=['1.1.3', '1.1.4']).snapshot()

        assert snapshot['not_found'] == [
            {'device_id': OTHER, 'address': '1.1.3', 'name': 'Switch'},
            {'device_id': THIRD, 'address': '1.1.4', 'name': 'Sensor'}]

    def test_an_address_that_was_found_after_all_is_not_listed_as_missing(self, tmp_path):
        snapshot = stored(tmp_path / 'd.json', written_row('1.1.3'), absent=['1.1.3', '1.1.4']).snapshot()

        assert [n['address'] for n in snapshot['not_found']] == ['1.1.4']

    def test_an_absent_address_without_a_project_device_has_no_device_id_and_no_name(self, tmp_path):
        [missing] = stored(tmp_path / 'd.json', absent=['1.1.9']).snapshot()['not_found']

        assert missing == {'device_id': None, 'address': '1.1.9', 'name': ''}

    def test_the_progress_of_a_snapshot_is_a_copy(self):
        service = DiscoveryService(model())
        service.snapshot()['progress']['done'] = 5

        assert service.snapshot()['progress']['done'] == 0

    def test_the_products_are_listed_as_text(self):
        service = DiscoveryService(model(), [Path('/a/b'), Path('/c')])

        assert service.snapshot()['products'] == ['/a/b', '/c']

    def test_a_search_in_progress_is_shown_as_running(self):
        service = DiscoveryService(model())

        async def main():
            service.start(BusManagement({'1.1.1': Hanging()}), '1.1', 1, 1)
            state = service.snapshot()['state']
            service.cancel()
            await settled(service)
            return state

        assert run(main()) == 'running'

    def test_a_rebound_project_classifies_the_stored_devices_from_now_on(self, tmp_path):
        service = stored(tmp_path / 'd.json', written_row())
        before = service.snapshot()['devices'][0]['status']

        service.rebind(FakeModel({}))

        assert (before, service.snapshot()['devices'][0]['status']) == ('known', 'new')

    def test_the_stored_rows_are_not_changed_by_a_snapshot(self, tmp_path):
        service = stored(tmp_path / 'd.json', written_row(reason='error'))
        service.snapshot()

        assert 'status' not in service._result['devices'][0]
        assert service._result['devices'][0]['problem'] is None


class TestSavedSearch:
    def test_the_result_is_saved_after_a_search_and_a_new_service_loads_it(self, tmp_path):
        path = tmp_path / 'discovery.json'
        first = DiscoveryService(model(), path=path)
        searched(first, scenario(), line='1.1', first=1, last=4)

        second = DiscoveryService(model(), path=path)

        assert second.snapshot() == first.snapshot()
        assert json.loads(path.read_text())['present'] == ['1.1.2']

    def test_the_folder_of_the_file_is_created_and_no_temporary_file_stays(self, tmp_path):
        path = tmp_path / 'a' / 'b' / 'discovery.json'

        searched(DiscoveryService(model(), path=path), scenario(), line='1.1', first=1, last=3)

        assert [p.name for p in path.parent.iterdir()] == ['discovery.json']

    def test_the_file_is_indented_and_keeps_special_characters(self, tmp_path):
        path = tmp_path / 'discovery.json'
        service = DiscoveryService(model(), path=path)
        service._result = {'format': 'knxplain-discovery', 'version': 2, 'name': 'Küche'}

        service._save()

        assert path.read_text(encoding='utf-8') == '{\n "format": "knxplain-discovery",\n "version": 2,\n' \
                                                   ' "name": "Küche"\n}'

    def test_without_a_path_nothing_is_written(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        searched(DiscoveryService(model()), scenario(), line='1.1', first=1, last=3)

        assert list(tmp_path.iterdir()) == []

    def test_a_path_without_a_file_gives_an_empty_service(self, tmp_path):
        assert DiscoveryService(model(), path=tmp_path / 'none.json').snapshot()['devices'] == []

    def test_a_failed_search_saves_nothing(self, tmp_path, monkeypatch):
        path = tmp_path / 'discovery.json'
        monkeypatch.setattr(discovery, 'index_applications', lambda paths: 1 / 0)

        searched(DiscoveryService(model(), path=path), scenario(), line='1.1', first=1, last=3)

        assert not path.exists()


class TestUnreadableFile:
    @pytest.mark.parametrize('content', cases(
        {'format': 'other', 'version': 2}, {'version': 2},
        {'format': None, 'version': 2}, {},
    ), ids=safe_id)
    def test_a_file_in_another_format_is_ignored_with_a_note(self, tmp_path, caplog, content):
        path = tmp_path / 'd.json'
        path.write_text(json.dumps(content.value))

        service = DiscoveryService(model(), path=path)

        assert service.snapshot()['devices'] == [] and service.snapshot()['line'] is None
        assert any(r.exc_info and str(path) in r.getMessage() for r in caplog.records)
        assert all(translated(r.exc_info[1].args[0]) for r in caplog.records if r.exc_info)

    @pytest.mark.parametrize('text', ['', '{', 'nonsense'])
    def test_a_file_that_is_no_json_is_ignored_with_a_note(self, tmp_path, caplog, text):
        path = tmp_path / 'd.json'
        path.write_text(text)

        service = DiscoveryService(model(), path=path)

        assert service.snapshot()['devices'] == []
        assert any(r.exc_info for r in caplog.records)

    @pytest.mark.parametrize('text', ['[]', '"text"', '5', 'null'], ids=['list', 'text', 'number', 'null'])
    def test_a_file_that_holds_no_object_is_ignored_like_other_damaged_files(self, tmp_path, text):
        path = tmp_path / 'd.json'
        path.write_text(text)

        assert DiscoveryService(model(), path=path).snapshot()['devices'] == []

    @pytest.mark.parametrize('content', cases(
        {'format': 'knxplain-discovery', 'version': 1}, {'format': 'knxplain-discovery', 'version': 3},
        {'format': 'knxplain-discovery', 'version': '2'}, {'format': 'knxplain-discovery', 'version': True},
        {'format': 'knxplain-discovery', 'version': None}, {'format': 'knxplain-discovery'},
        {'devices': []}, {'devices': [{'address': '1.1.2'}], 'present': []},
    ), ids=safe_id)
    def test_a_file_of_an_unsupported_version_or_of_the_old_form_is_never_silently_reset(self, tmp_path, content):
        path = tmp_path / 'd.json'
        path.write_text(json.dumps(content.value))

        with refused(UnsupportedArtifact):
            DiscoveryService(model(), path=path)

    def test_a_valid_file_without_devices_loads(self, tmp_path):
        path = tmp_path / 'd.json'
        path.write_text(json.dumps({'format': 'knxplain-discovery', 'version': 2, 'line': '1.2'}))

        assert DiscoveryService(model(), path=path).snapshot()['line'] == '1.2'
