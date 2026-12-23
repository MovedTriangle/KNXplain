"""System B additions of the configuration reading: the state check and the capture of the group object table."""
import asyncio

import pytest

from configuration.conftest import refused
from devices.mask_master import Device, isolated_masks, resource_xml  # noqa: F401
from devices.system_b_data import system_b_profile, table_resource
from downloads.ids import safe_id
from knxplain.devices.masks.errors import UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.system_b import configuration
from knxplain.devices.masks.system_b.configuration import accepts_state, acknowledge_property, capture_group_objects


def run(coroutine):
    return asyncio.run(coroutine)


def acknowledge(*, space='SystemProperty', start=0, reference=6, pid=52, namespace=False, **options):
    return resource_xml('GroupAcknowledgeTable', space, start=start, ref=reference, pid=pid, namespace=namespace,
                        **options)


class Capture:
    """Stands in for the fixed property capture of the reading. Records every call."""

    def __init__(self, answers=None):
        self.answers, self.calls = answers or {}, []

    async def __call__(self, index, pid):
        self.calls.append((index, pid))
        return self.answers.get((index, pid), {'data_hex': 'ee'})


def capture(device, profile, record=None, capture_property=None):
    record = {'tables': {}} if record is None else record
    capture_property = capture_property or Capture()
    run(capture_group_objects(device, record, profile, capture_property=capture_property))
    return record, capture_property


class TestConstants:
    def test_the_family_names_its_procedures(self):
        assert configuration.STATE_RESOURCE == 'ApplicationLoadStatus'
        assert configuration.ACKNOWLEDGE_RESOURCE == 'GroupAcknowledgeTable'
        assert configuration.MANAGEMENT_STYLE is None
        assert configuration.OBJECT_RESOLUTION == 'io_list'
        assert configuration.PARAMETER_KINDS == frozenset({'absolute', 'relative', 'property'})


class TestAcceptsState:
    def test_only_the_loaded_state_is_accepted(self):
        assert accepts_state(b'\x01') is True

    @pytest.mark.parametrize('raw', [b'', b'\x00', b'\x02', b'\x01\x01', b'\x00\x01', b'1'], ids=safe_id)
    def test_every_other_answer_is_refused(self, raw):
        assert accepts_state(raw) is False


class TestAcknowledgeProperty:
    def test_a_mask_without_the_resource_has_no_acknowledge_table(self):
        assert acknowledge_property(system_b_profile()) is None

    def test_the_resource_names_the_object_and_the_property(self):
        assert acknowledge_property(system_b_profile(acknowledge(reference=6, pid=52))) == (6, 52)

    def test_a_namespaced_mask_is_read_through_the_local_name(self):
        assert acknowledge_property(system_b_profile(acknowledge(reference=8, pid=9, namespace=True))) == (8, 9)

    def test_the_numbers_are_integers(self):
        index, pid = acknowledge_property(system_b_profile(acknowledge(reference=0, pid=0)))

        assert (index, pid) == (0, 0)
        assert isinstance(index, int) and isinstance(pid, int)

    @pytest.mark.parametrize('options', [{'space': 'RelativeMemory'}, {'space': 'Property'}, {'start': 1}], ids=safe_id)
    def test_a_location_other_than_the_system_property_at_offset_0_is_refused(self, options):
        with refused(UnsupportedMask) as caught:
            acknowledge_property(system_b_profile(acknowledge(**options)))

        assert caught.value.args[0].source == 'Unsupported table resource {name}.'
        assert caught.value.args[0].values == {'name': 'GroupAcknowledgeTable'}

    @pytest.mark.parametrize('attribute', ['AddressSpace', 'StartAddress'])
    def test_a_location_that_lacks_an_attribute_is_refused(self, attribute):
        location = {'AddressSpace': 'SystemProperty', 'StartAddress': '0', 'InterfaceObjectRef': '6',
                    'PropertyID': '52'}
        del location[attribute]
        text = ' '.join(f'{k}="{v}"' for k, v in location.items())

        with refused(UnsupportedMask):
            acknowledge_property(system_b_profile(
                f'<Resource Name="GroupAcknowledgeTable" Access="remote"><Location {text}/></Resource>'))

    def test_a_resource_without_a_location_is_refused(self):
        resource = '<Resource Name="GroupAcknowledgeTable" Access="remote"><ResourceType Length="1"/></Resource>'

        with refused(UnsupportedMask):
            acknowledge_property(system_b_profile(resource))

    def test_the_location_is_found_behind_other_children(self):
        assert acknowledge_property(system_b_profile(acknowledge(rights='Read'))) == (6, 52)

    def test_another_resource_name_is_no_acknowledge_table(self):
        resource = resource_xml('GroupAcknowledgeTables', 'SystemProperty', start=0, ref=6, pid=52)

        assert acknowledge_property(system_b_profile(resource)) is None


class TestCaptureGroupObjects:
    def test_a_group_object_table_object_is_captured_by_the_default_index_3(self):
        device = Device({(3, 1): b'\x00\x09'})

        record, taken = capture(device, system_b_profile())

        assert taken.calls == [(3, 23)]
        assert record['group_object_table'] == {'data_hex': 'ee'}
        assert device.calls == [('property', 3, 1, 1, 1)]

    def test_the_object_index_comes_from_the_mask_resource(self):
        device = Device({(5, 1): b'\x00\x09'})
        profile = system_b_profile(table_resource('GroupObjectTable', 5))

        record, taken = capture(device, profile)

        assert taken.calls == [(5, 23)]
        assert device.calls == [('property', 5, 1, 1, 1)]

    def test_the_type_is_read_as_a_big_endian_number(self):
        # 0x0900 would be 2304 little endian: only the type 9 selects the capture
        record, taken = capture(Device({(3, 1): b'\x09\x00'}), system_b_profile())

        assert taken.calls == []
        assert 'group_object_table' not in record

    @pytest.mark.parametrize('kind', [0, 8, 10, 6])
    def test_another_object_type_captures_no_group_object_table(self, kind):
        record, taken = capture(Device({(3, 1): kind.to_bytes(2, 'big')}), system_b_profile())

        assert taken.calls == []
        assert record == {'tables': {}}

    def test_the_declared_type_is_accepted_when_the_device_reports_it(self):
        profile = system_b_profile(objects={3: 9})

        record, taken = capture(Device({(3, 1): b'\x00\x09'}), profile)

        assert taken.calls == [(3, 23)]

    def test_a_device_that_reports_another_type_than_the_mask_declares_is_refused(self):
        profile = system_b_profile(objects={3: 9})

        with refused(UnsupportedLayout) as caught:
            capture(Device({(3, 1): b'\x00\x08'}), profile)

        assert caught.value.args[0].source == 'Object {index} reports type {kind}, the mask requires type {expected}.'
        assert caught.value.args[0].values == {'index': 3, 'kind': 8, 'expected': 9}

    def test_an_undeclared_object_is_not_compared(self):
        record, taken = capture(Device({(3, 1): b'\x00\x08'}), system_b_profile(objects={4: 9}))

        assert record == {'tables': {}}

    def test_the_declaration_of_another_index_does_not_apply(self):
        profile = system_b_profile(table_resource('GroupObjectTable', 5), objects={3: 1, 5: 9})

        record, taken = capture(Device({(5, 1): b'\x00\x09'}), profile)

        assert taken.calls == [(5, 23)]

    def test_the_acknowledge_table_is_captured_into_the_tables_of_the_record(self):
        profile = system_b_profile(acknowledge(reference=6, pid=52))
        answers = {(6, 52): {'data_hex': 'abcd'}}

        record, taken = capture(Device({(3, 1): b'\x00\x09'}), profile, capture_property=Capture(answers))

        assert taken.calls == [(3, 23), (6, 52)]
        assert record['tables'] == {'acknowledge_hex': 'abcd'}

    def test_the_acknowledge_table_is_captured_without_a_group_object_table_of_type_9(self):
        profile = system_b_profile(acknowledge(reference=6, pid=52))

        record, taken = capture(Device({(3, 1): b'\x00\x06'}), profile)

        assert taken.calls == [(6, 52)]
        assert 'group_object_table' not in record
        assert record['tables'] == {'acknowledge_hex': 'ee'}

    def test_a_mask_without_an_acknowledge_table_adds_nothing_to_the_tables(self):
        record, taken = capture(Device({(3, 1): b'\x00\x09'}), system_b_profile())

        assert record['tables'] == {}

    def test_an_unsupported_acknowledge_resource_is_refused_after_the_group_object_table(self):
        profile = system_b_profile(acknowledge(space='Property'))
        record = {'tables': {}}

        with refused(UnsupportedMask):
            capture(Device({(3, 1): b'\x00\x09'}), profile, record)

        assert 'group_object_table' in record
