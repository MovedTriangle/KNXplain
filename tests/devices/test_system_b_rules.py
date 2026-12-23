"""Interpretation rules of System B: table object lookup, the observed counter byte order and the identity objects."""
from xml.etree import ElementTree as E

import pytest

from configuration.conftest import refused
from devices.mask_master import isolated_masks, resource_xml  # noqa: F401
from devices.system_b_data import system_b_profile, table_resource
from downloads.ids import safe_id
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.devices.masks.system_b.rules import identity_object_type, property_count, table_object

UNSUPPORTED = 'Unsupported table resource {name}.'
INVALID = 'Invalid object reference for {name}.'


def table(**options):
    return system_b_profile(table_resource('GroupAddressTable', options.pop('reference', 1), **options))


class TestTableObject:
    def test_a_mask_without_the_resource_uses_the_fallback(self):
        assert table_object(system_b_profile(), 'GroupAddressTable', 7) == 7

    def test_the_resource_names_the_interface_object(self):
        assert table_object(table(reference=5), 'GroupAddressTable', 1) == 5

    def test_a_resource_of_another_name_does_not_count(self):
        assert table_object(table(reference=5), 'GroupObjectTable', 3) == 3

    def test_the_location_is_found_by_its_local_name_in_a_namespaced_mask(self):
        assert table_object(table(reference=6, namespace=True), 'GroupAddressTable', 1) == 6

    @pytest.mark.parametrize('reference', [0, 255])
    def test_the_bounds_of_the_object_index_are_valid(self, reference):
        assert table_object(table(reference=reference), 'GroupAddressTable', 1) == reference

    @pytest.mark.parametrize('reference', [-1, 256, 1000])
    def test_an_object_index_outside_the_byte_range_is_refused(self, reference):
        with refused(UnsupportedMask) as caught:
            table_object(table(reference=reference), 'GroupAddressTable', 1)

        assert caught.value.args[0].source == INVALID
        assert caught.value.args[0].values == {'name': 'GroupAddressTable'}

    @pytest.mark.parametrize('reference', ['x', '', '1.5'])
    def test_an_object_reference_that_is_no_number_is_refused_with_its_cause(self, reference):
        with refused(UnsupportedMask) as caught:
            table_object(table(reference=reference), 'GroupAddressTable', 1)

        assert caught.value.args[0].source == INVALID
        assert caught.value.args[0].values == {'name': 'GroupAddressTable'}
        assert isinstance(caught.value.__cause__, ValueError)

    def test_a_missing_object_reference_is_refused_with_its_cause(self):
        resource = ('<Resource Name="GroupAddressTable" Access="remote"><Location AddressSpace="RelativeMemory" '
                    'PropertyID="7" StartAddress="0"/></Resource>')
        with refused(UnsupportedMask) as caught:
            table_object(system_b_profile(resource), 'GroupAddressTable', 1)

        assert caught.value.args[0].source == INVALID
        assert caught.value.args[0].values == {'name': 'GroupAddressTable'}
        assert isinstance(caught.value.__cause__, TypeError)

    @pytest.mark.parametrize('options', [{'space': 'SystemProperty'}, {'space': 'Property'}, {'pid': 8}, {'pid': 23},
                                         {'start': 1}, {'start': 2}], ids=safe_id)
    def test_a_location_other_than_the_relative_property_7_is_refused(self, options):
        with refused(UnsupportedMask) as caught:
            table_object(table(**options), 'GroupAddressTable', 1)

        assert caught.value.args[0].source == UNSUPPORTED
        assert caught.value.args[0].values == {'name': 'GroupAddressTable'}

    @pytest.mark.parametrize('attribute', ['PropertyID', 'StartAddress', 'AddressSpace'])
    def test_a_location_that_lacks_an_attribute_is_refused(self, attribute):
        location = {'AddressSpace': 'RelativeMemory', 'PropertyID': '7', 'StartAddress': '0',
                    'InterfaceObjectRef': '1'}
        del location[attribute]
        text = ' '.join(f'{k}="{v}"' for k, v in location.items())
        resource = f'<Resource Name="GroupAddressTable" Access="remote"><Location {text}/></Resource>'

        with refused(UnsupportedMask) as caught:
            table_object(system_b_profile(resource), 'GroupAddressTable', 1)

        assert caught.value.args[0].source == UNSUPPORTED

    def test_a_resource_without_a_location_is_refused(self):
        resource = '<Resource Name="GroupAddressTable" Access="remote"><ResourceType Length="2"/></Resource>'

        with refused(UnsupportedMask) as caught:
            table_object(system_b_profile(resource), 'GroupAddressTable', 1)

        assert caught.value.args[0].source == UNSUPPORTED

    def test_the_first_location_child_decides_when_other_children_come_first(self):
        resource = resource_xml('GroupAddressTable', 'RelativeMemory', start=0, pid=7, ref=4, rights='Read')

        assert table_object(system_b_profile(resource), 'GroupAddressTable', 1) == 4
        assert E.fromstring(resource)[0].tag == 'AccessRights'

    def test_a_resource_without_remote_access_is_refused_by_the_profile(self):
        with pytest.raises(UnsupportedMask):
            table_object(table(access='local'), 'GroupAddressTable', 1)


class TestPropertyCount:
    def test_a_count_is_read_big_endian(self):
        assert property_count(b'\x01\x02', 1000, 4, 23) == (258, 'big')

    @pytest.mark.parametrize('raw', [b'', b'\x07', b'\x00\x00\x00\x09'], ids=safe_id)
    def test_other_lengths_are_read_big_endian(self, raw):
        assert property_count(raw, 1000, 3, 23) == (int.from_bytes(raw, 'big'), 'big')

    def test_the_group_object_table_counter_in_little_endian_is_recognised(self):
        # big endian 0x0A00 = 2560 exceeds the limit, little endian 10 does not
        assert property_count(b'\x0a\x00', 100, 3, 23) == (10, 'little')

    def test_a_little_endian_value_at_the_limit_is_accepted(self):
        assert property_count(b'\x64\x00', 100, 3, 23) == (100, 'little')

    def test_a_little_endian_value_above_the_limit_is_not_accepted(self):
        assert property_count(b'\x65\x00', 100, 3, 23) == (0x6500, 'big')

    def test_a_big_endian_count_at_the_limit_stays_big_endian(self):
        assert property_count(b'\x00\x64', 100, 3, 23) == (100, 'big')

    def test_a_count_at_the_limit_stays_big_endian_even_when_the_little_endian_value_is_smaller(self):
        assert property_count(b'\x01\x00', 256, 3, 23) == (256, 'big')

    def test_a_big_endian_count_above_the_limit_with_a_larger_little_endian_value_stays_big_endian(self):
        assert property_count(b'\x01\x02', 100, 3, 23) == (258, 'big')

    @pytest.mark.parametrize('index, pid', [(2, 23), (4, 23), (3, 22), (3, 24), (23, 3)], ids=safe_id)
    def test_the_exception_is_limited_to_the_group_object_table(self, index, pid):
        assert property_count(b'\x0a\x00', 100, index, pid) == (2560, 'big')

    def test_the_exception_is_limited_to_two_byte_counters(self):
        assert property_count(b'\x0a\x00\x00', 100, 3, 23) == (0x0A0000, 'big')
        assert property_count(b'\x00\x0a\x00\x00', 100, 3, 23) == (0x0A0000, 'big')


class TestIdentityObjectType:
    @pytest.mark.parametrize('index, kind', [(4, 3), (5, 4)])
    def test_the_identity_objects_have_a_fixed_type(self, index, kind):
        assert identity_object_type(index) == kind

    @pytest.mark.parametrize('index', [0, 1, 3, 6, 7, 255])
    def test_other_objects_have_no_identity_type(self, index):
        assert identity_object_type(index) is None
