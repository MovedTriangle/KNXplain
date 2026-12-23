"""System 300 additions of the configuration reading: object resolution, the live check and the table capture."""
import asyncio
import dataclasses
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest

from configuration.conftest import refused
from devices.mask_master import Device, isolated_masks, mask_xml, profile as mask_profile, resource_xml  # noqa: F401
from devices.system_b_data import real_profile
from downloads.ids import safe_id
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.system300 import configuration
from knxplain.devices.masks.system300.configuration import (accepts_state, capture_group_objects, object_resolution,
                                                            verify_live)

PROPERTY_FORMAT = bytes.fromhex('01000001000000000000')
MEMORY_FORMAT = bytes.fromhex('01000000000000000000')
IO_TYPES = (0, 2, 1, 9)


def run(coroutine):
    return asyncio.run(coroutine)


def app_of(*, objects=(), configs=1, legacy=None):
    return SimpleNamespace(mask_definition=E.fromstring(mask_xml('MV-0300', objects=objects, configs=configs,
                                                                 legacy=legacy)))


def io_list_device(types=IO_TYPES):
    """A device with PID_IO_LIST: the count at element 0, the object types from element 1."""
    def answer(count, start):
        if start == 0:
            return len(types).to_bytes(2, 'big')
        return b''.join(kind.to_bytes(2, 'big') for kind in types[start - 1:start - 1 + count])

    return Device({(0, 71): answer})


class Capture:
    def __init__(self):
        self.calls = []

    async def __call__(self, index, pid):
        self.calls.append((index, pid))
        return {'data_hex': 'cc'}


class TestConstants:
    def test_the_family_names_its_procedures(self):
        assert configuration.STATE_RESOURCE == 'ApplicationLoadStatus'
        assert configuration.MANAGEMENT_STYLE is None
        assert configuration.PARAMETER_KINDS == frozenset({'absolute', 'property'})
        assert configuration.TABLE_RESOURCES == ('GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable')


class TestAcceptsState:
    def test_only_the_loaded_state_is_accepted(self):
        assert accepts_state(b'\x01') is True

    @pytest.mark.parametrize('raw', [b'', b'\x00', b'\x02', b'\x01\x01', b'\x00\x01', b'1'], ids=safe_id)
    def test_every_other_answer_is_refused(self, raw):
        assert accepts_state(raw) is False


class TestObjectResolution:
    def test_a_mask_with_an_object_without_an_index_resolves_by_the_io_list(self):
        assert object_resolution(app_of(objects=((None, 1), (None, 9)))) == 'io_list'

    def test_a_single_object_without_an_index_is_enough(self):
        assert object_resolution(app_of(objects=((1, 1), (None, 9), (3, 3)))) == 'io_list'

    def test_the_first_object_without_an_index_is_enough(self):
        assert object_resolution(app_of(objects=((None, 9), (1, 1)))) == 'io_list'

    def test_a_mask_whose_objects_all_have_an_index_has_fixed_positions(self):
        assert object_resolution(app_of(objects=((1, 1), (2, 2)))) == 'fixed'

    def test_an_index_of_zero_is_an_index(self):
        assert object_resolution(app_of(objects=((0, 0),))) == 'fixed'

    def test_a_mask_without_interface_objects_has_fixed_positions(self):
        assert object_resolution(app_of()) == 'fixed'

    def test_a_mask_without_a_current_configuration_has_fixed_positions(self):
        app = SimpleNamespace(mask_definition=E.fromstring(f'<MaskVersion xmlns="urn:x"/>'))

        assert object_resolution(app) == 'fixed'

    def test_two_current_configurations_are_no_configuration(self):
        assert object_resolution(app_of(objects=((None, 1),), configs=2)) == 'fixed'

    def test_a_legacy_configuration_does_not_count(self):
        app = SimpleNamespace(mask_definition=E.fromstring(
            '<MaskVersion xmlns="urn:x"><HawkConfigurationData LegacyVersion="1"><InterfaceObjects>'
            '<InterfaceObject ObjectType="1"/></InterfaceObjects></HawkConfigurationData></MaskVersion>'))

        assert object_resolution(app) == 'fixed'

    def test_a_legacy_configuration_next_to_the_current_one_is_ignored(self):
        assert object_resolution(app_of(objects=((1, 1),), legacy=1)) == 'fixed'

    @pytest.mark.parametrize('descriptor, expected', [(PROPERTY_FORMAT, 'io_list'), (MEMORY_FORMAT, 'fixed')],
                             ids=safe_id)
    def test_the_bundled_descriptor_variants_resolve_as_designed(self, descriptor, expected):
        from knxplain.devices.masks import registry
        identifier = 'MV-0300-' + descriptor.hex().upper()
        app = SimpleNamespace(mask_definition=E.fromstring(registry.definitions()[identifier].DEFINITION_XML))

        assert object_resolution(app) == expected


class TestVerifyLive:
    def test_a_device_with_the_declared_descriptor_passes(self):
        device = Device({(0, 72): PROPERTY_FORMAT})
        profile = real_profile(0x0300, PROPERTY_FORMAT)

        assert run(verify_live(device, profile)) is None
        assert device.calls == [('property', 0, 72, 1, 1)]

    def test_another_descriptor_is_refused(self):
        profile = real_profile(0x0300, PROPERTY_FORMAT)

        with refused(ConfigurationReadError):
            run(verify_live(Device({(0, 72): MEMORY_FORMAT}), profile))

    def test_a_descriptor_that_differs_in_the_last_byte_is_refused(self):
        profile = real_profile(0x0300, PROPERTY_FORMAT)

        with refused(ConfigurationReadError):
            run(verify_live(Device({(0, 72): PROPERTY_FORMAT[:-1] + b'\x01'}), profile))

    @pytest.mark.parametrize('answer', [b'', PROPERTY_FORMAT[:9], PROPERTY_FORMAT + b'\x00'], ids=safe_id)
    def test_an_answer_that_is_not_ten_bytes_long_is_refused(self, answer):
        with refused(UnsupportedLayout):
            run(verify_live(Device({(0, 72): answer}), real_profile(0x0300, PROPERTY_FORMAT)))

    def test_a_profile_without_a_descriptor_never_matches(self):
        profile = dataclasses.replace(real_profile(0x0300, PROPERTY_FORMAT), management_descriptor=None)

        with refused(ConfigurationReadError):
            run(verify_live(Device({(0, 72): PROPERTY_FORMAT}), profile))


class TestCaptureGroupObjects:
    def test_the_property_format_records_the_three_tables_and_the_group_object_table(self):
        device, taken, record = io_list_device(), Capture(), {}

        run(capture_group_objects(device, record, real_profile(0x0300, PROPERTY_FORMAT), capture_property=taken))

        assert record['table_properties'] == [
            {'resource': 'GroupAddressTable', 'object_type': 1, 'object_index': 2, 'property_id': 23},
            {'resource': 'GroupAssociationTable', 'object_type': 2, 'object_index': 1, 'property_id': 23},
            {'resource': 'GroupObjectTable', 'object_type': 9, 'object_index': 3, 'property_id': 51}]
        assert record['group_object_table'] == {'data_hex': 'cc'}
        assert taken.calls == [(3, 51)]

    def test_the_group_object_table_is_taken_from_the_last_table_entry(self):
        record = {}

        run(capture_group_objects(io_list_device((0, 9, 1, 2)), record, real_profile(0x0300, PROPERTY_FORMAT),
                                  capture_property=(taken := Capture())))

        assert [row['object_index'] for row in record['table_properties']] == [2, 3, 1]
        assert taken.calls == [(1, 51)]

    def test_an_earlier_list_in_the_record_is_replaced(self):
        record = {'table_properties': [{'resource': 'stale'}]}

        run(capture_group_objects(io_list_device(), record, real_profile(0x0300, PROPERTY_FORMAT),
                                  capture_property=Capture()))

        assert [row['resource'] for row in record['table_properties']] == [
            'GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable']

    def test_a_device_without_an_object_of_a_declared_type_is_refused(self):
        with refused(UnsupportedLayout):
            run(capture_group_objects(io_list_device((0, 1, 2)), {}, real_profile(0x0300, PROPERTY_FORMAT),
                                      capture_property=Capture()))

    def test_the_mask_declaration_of_a_fixed_table_object_is_checked(self):
        resources = (resource_xml('GroupObjectTable', 'Property', start=0, ref=9, pid=51),
                     resource_xml('GroupAddressTable', 'SystemProperty', start=0, ref=1, pid=23),
                     resource_xml('GroupAssociationTable', 'SystemProperty', start=0, ref=2, pid=23))
        profile = mask_profile(*resources, objects={1: 9})
        device = Device({**io_list_device().properties, (1, 1): b'\x00\x01'})

        with refused(UnsupportedLayout):
            run(capture_group_objects(device, {}, profile, capture_property=Capture()))

    def test_a_fixed_table_object_of_the_declared_type_is_accepted(self):
        resources = (resource_xml('GroupObjectTable', 'Property', start=0, ref=9, pid=51),
                     resource_xml('GroupAddressTable', 'SystemProperty', start=0, ref=1, pid=23),
                     resource_xml('GroupAssociationTable', 'SystemProperty', start=0, ref=2, pid=23))
        profile = mask_profile(*resources, objects={1: 1, 2: 2})
        device = Device({**io_list_device().properties, (1, 1): b'\x00\x01', (2, 1): b'\x00\x02'})
        record = {}

        run(capture_group_objects(device, record, profile, capture_property=Capture()))

        assert [row['object_index'] for row in record['table_properties']] == [1, 2, 3]

    def test_the_memory_format_captures_nothing(self):
        device, taken, record = Device(), Capture(), {}

        run(capture_group_objects(device, record, real_profile(0x0300, MEMORY_FORMAT), capture_property=taken))

        assert record == {}
        assert taken.calls == [] and device.calls == []
