"""The disk contract of a project: encoding, decoding with the device profiles, and the checks."""
import copy
import json

import pytest


from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.devices.facts import FACT_KEYS
from knxplain.devices.keys import ID
from knxplain.projects.format import (
    FORMAT, META_KEY, SCHEMA_VERSION, ProjectFormatError, _pack, _ranges_from_disk, _ranges_to_disk, _spaces_from_disk,
    _spaces_to_disk, _unpack, _validate_shape, decode_project, encode_project, json_schema, read_project,
    validate_device_identities, validate_references)
from knxplain.projects.function_groups import default_function_groups
from projects.storage_data import (
    ACTOR, ACTOR_STATUS, ACTOR_SWITCH, BUTTON, BUTTON_SEND, FUNCTION, GROUND, HOUSE, KITCHEN, LONELY, create,
    fresh_caches, house, meta, space, with_meta)  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')

DEVICE_MAP = {'id': 'device_id', 'address': 'individual_address'}
TEMPLATE, CASE = 'e' * 32, 'c' * 32


def room_template():
    return {'id': TEMPLATE, 'name': 'Standard room', 'version': 1, 'retired': [], 'applications': {},
            'functions': [{'id': 'd' * 32, 'template_id': 'switch', 'name': 'Light', 'trade': None,
                           'dpts': {'switch': '1.001'}}]}


def logic_case():
    return {'id': CASE, 'name': 'Rocker', 'stimulus': {'sender_object_id': BUTTON_SEND, 'value': '1'},
            'expect': [{'object_id': ACTOR_SWITCH, 'value': '1'}]}


def rich():
    """The house with every optional field that the format keeps: extensions on every level and the small flags."""
    raw = house(lonely=True)
    raw['info'].update(future='kept', nested={'a': [1]})
    raw['topology'] = {'lines': [1, 2]}
    raw['function_groups'] = default_function_groups()
    raw['room_templates'] = {TEMPLATE: room_template()}
    raw['test_cases'] = {CASE: logic_case()}
    raw['devices'][ACTOR].update(work_excluded=True, future_device={'x': [1]},
                                 address_changes=[{'previous_address': '1.1.9', 'address': '1.1.1'}])
    raw['group_addresses']['1/1/10']['data_secure'] = True
    raw['group_addresses']['2/2/2'] = {'name': 'Spare', 'dpt': None, 'reservation_override': 'some-owner',
                                       'communication_object_ids': [], 'future_group': 1}
    raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['colour'] = 'blue'
    raw['group_ranges']['1']['note'] = 'main'
    raw['group_ranges']['1']['group_ranges']['1/1']['note'] = 'middle'
    return {**raw, META_KEY: meta(custom_metadata={'a': 1}, settings={'communication': {'type': 'ip', 'host': 'h'}})}


def canonical(raw):
    result = copy.deepcopy(raw)
    for group in result['group_addresses'].values():
        group['communication_object_ids'].sort()
    return result


def broken(change, raw=None):
    """The native document of the house, changed by `change`."""
    document = encode_project(with_meta(raw))
    change(document)
    return document


class TestPack:
    MAPPING = {'name': 'name', 'secure': 'data_secure'}

    def test_the_known_fields_are_renamed_and_the_rest_becomes_extensions(self):
        packed = _pack({'name': 'x', 'data_secure': True, 'other': [1]}, self.MAPPING)

        assert packed == {'name': 'x', 'secure': True, 'extensions': {'other': [1]}}

    def test_a_field_that_is_missing_is_not_written(self):
        assert _pack({'name': 'x'}, self.MAPPING) == {'name': 'x'}

    def test_without_unknown_fields_there_are_no_extensions(self):
        assert 'extensions' not in _pack({'name': 'x', 'data_secure': False}, self.MAPPING)

    def test_the_omitted_fields_are_neither_renamed_nor_extensions(self):
        packed = _pack({'name': 'x', 'derived': [1], 'other': 2}, self.MAPPING, {'derived'})

        assert packed == {'name': 'x', 'extensions': {'other': 2}}

    def test_a_value_that_is_none_is_kept(self):
        assert _pack({'name': None}, self.MAPPING) == {'name': None}

    def test_the_values_are_copies(self):
        raw = {'name': {'a': ['a']}, 'other': {'b': ['b']}}

        packed = _pack(raw, {'name': 'name'})
        packed['name']['a'].append('x')
        packed['extensions']['other']['b'].append('x')

        assert raw == {'name': {'a': ['a']}, 'other': {'b': ['b']}}


class TestUnpack:
    def test_the_native_fields_get_their_old_names_and_the_extensions_come_back(self):
        record = {'id': 'a', 'address': '1.1.1', 'extensions': {'future': [1]}}

        assert _unpack(record, DEVICE_MAP) == {'future': [1], 'device_id': 'a', 'individual_address': '1.1.1'}

    def test_a_record_without_extensions_and_a_missing_field_is_fine(self):
        assert _unpack({'id': 'a'}, DEVICE_MAP) == {'device_id': 'a'}

    @pytest.mark.parametrize('name', ['device_id', 'individual_address', 'derived'], ids=safe_id)
    def test_an_extension_may_not_use_the_name_of_a_defined_field(self, name):
        with refused(ProjectFormatError) as caught:
            _unpack({'id': 'a', 'extensions': {name: 1}}, DEVICE_MAP, {'derived'})

        assert caught.value.args[0].source.startswith('Extensions must not override')

    def test_a_reserved_name_is_only_refused_when_it_is_given_as_reserved(self):
        assert _unpack({'id': 'a', 'extensions': {'derived': 1}}, DEVICE_MAP)['derived'] == 1

    def test_the_values_are_copies(self):
        record = {'id': {'a': ['a']}, 'extensions': {'future': {'b': ['b']}}}

        unpacked = _unpack(record, {'id': 'device_id'})
        unpacked['device_id']['a'].append('x')
        unpacked['future']['b'].append('x')

        assert record == {'id': {'a': ['a']}, 'extensions': {'future': {'b': ['b']}}}


class TestSpaces:
    LOCATIONS = {'House': {'identifier': 'b', 'type': 'Building', 'devices': ['d1'], 'colour': 'blue', 'spaces': {
        'Ground': {'identifier': 'f', 'type': 'Floor', 'devices': [], 'spaces': {
            'Kitchen': {'type': 'Room', 'devices': [], 'spaces': {}}}}}}}

    def test_a_space_tree_becomes_a_list_with_children(self):
        disk = _spaces_to_disk(copy.deepcopy(self.LOCATIONS))

        assert disk == [{'name': 'House', 'id': 'b', 'type': 'Building', 'devices': ['d1'], 'children': [
            {'name': 'Ground', 'id': 'f', 'type': 'Floor', 'devices': [], 'children': [
                {'name': 'Kitchen', 'type': 'Room', 'devices': [], 'children': []}]}],
            'extensions': {'colour': 'blue'}}]

    def test_a_list_becomes_a_tree_again_with_the_old_field_names(self):
        tree = _spaces_from_disk(_spaces_to_disk(copy.deepcopy(self.LOCATIONS)))

        assert tree == self.LOCATIONS

    def test_siblings_keep_their_order(self):
        tree = {'B': space('1', 'Room'), 'A': space('2', 'Room')}

        assert [s['name'] for s in _spaces_to_disk(tree)] == ['B', 'A']
        assert list(_spaces_from_disk(_spaces_to_disk(tree))) == ['B', 'A']

    def test_two_siblings_with_one_name_are_refused(self):
        disk = [{'name': 'A', 'type': 'Room', 'devices': [], 'children': []},
                {'name': 'A', 'type': 'Room', 'devices': [], 'children': []}]

        with refused(ProjectFormatError) as caught:
            _spaces_from_disk(disk)

        assert caught.value.args[0].values == {'name': 'A'}

    def test_the_same_name_in_different_places_is_fine(self):
        disk = [{'name': 'A', 'type': 'Room', 'devices': [], 'children': [
            {'name': 'A', 'type': 'Room', 'devices': [], 'children': []}]}]

        assert _spaces_from_disk(disk)['A']['spaces'] == {'A': {'type': 'Room', 'devices': [], 'spaces': {}}}

    def test_a_child_with_a_repeated_name_is_refused_too(self):
        disk = [{'name': 'P', 'type': 'Room', 'devices': [], 'children': [
            {'name': 'A', 'type': 'Room', 'devices': [], 'children': []},
            {'name': 'A', 'type': 'Room', 'devices': [], 'children': []}]}]

        with refused(ProjectFormatError):
            _spaces_from_disk(disk)

    @pytest.mark.parametrize('name', ['identifier', 'type', 'devices', 'spaces'], ids=safe_id)
    def test_an_extension_may_not_use_a_field_name_of_a_space(self, name):
        disk = [{'name': 'A', 'type': 'Room', 'devices': [], 'children': [], 'extensions': {name: 1}}]

        with refused(ProjectFormatError):
            _spaces_from_disk(disk)

    def test_the_values_are_copies(self):
        locations = copy.deepcopy(self.LOCATIONS)

        disk = _spaces_to_disk(locations)
        disk[0]['devices'].append('x')
        disk[0]['children'][0]['devices'].append('x')

        assert locations == self.LOCATIONS


class TestRanges:
    RANGES = {'1': {'name': 'Lighting', 'note': 1, 'group_ranges': {
        '1/1': {'name': 'Ground', 'group_ranges': {}}}}, '2': {'name': 'Shading'}}

    def test_the_ranges_get_children_and_extensions(self):
        disk = _ranges_to_disk(copy.deepcopy(self.RANGES))

        assert disk == {'1': {'name': 'Lighting', 'extensions': {'note': 1},
                              'children': {'1/1': {'name': 'Ground', 'children': {}}}},
                        '2': {'name': 'Shading', 'children': {}}}

    def test_they_come_back_with_their_old_field_names(self):
        tree = _ranges_from_disk(_ranges_to_disk(copy.deepcopy(self.RANGES)))

        assert tree['1'] == {'name': 'Lighting', 'note': 1, 'group_ranges': {
            '1/1': {'name': 'Ground', 'group_ranges': {}}}}
        assert tree['2'] == {'name': 'Shading', 'group_ranges': {}}

    def test_an_extension_may_not_use_the_name_of_a_defined_field(self):
        for name in ('name', 'group_ranges'):
            disk = {'1': {'name': 'x', 'children': {}, 'extensions': {name: 1}}}
            with refused(ProjectFormatError):
                _ranges_from_disk(disk)

    def test_the_order_of_the_ranges_is_kept(self):
        disk = _ranges_to_disk({'2': {'name': 'b'}, '1': {'name': 'a'}})

        assert list(disk) == ['2', '1'] and list(_ranges_from_disk(disk)) == ['2', '1']

    def test_the_values_are_copies(self):
        ranges = copy.deepcopy(self.RANGES)

        disk = _ranges_to_disk(ranges)
        disk['1']['extensions']['note'] = 2
        disk['1']['children']['1/1']['name'] = 'x'

        assert ranges == self.RANGES


class TestValidateShape:
    def document(self):
        return encode_project(with_meta())

    def test_a_current_document_is_accepted(self):
        assert _validate_shape(self.document()) is None

    @pytest.mark.parametrize('value', [None, 'other', 5, ''], ids=safe_id)
    def test_another_format_is_refused_with_the_value_that_was_found(self, value):
        document = self.document()
        document['format'] = value

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert caught.value.args[0].source.startswith('Unknown project format')
        assert caught.value.args[0].values == {'format': repr(value)}

    def test_a_missing_format_is_refused(self):
        document = self.document()
        del document['format']

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert caught.value.args[0].values == {'format': 'None'}

    @pytest.mark.parametrize('version', ['6', 6.0, None, True, False, [6]], ids=safe_id)
    def test_a_version_that_is_no_whole_number_is_refused_with_the_supported_one(self, version):
        document = self.document()
        document['schema_version'] = copy.deepcopy(version)

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert caught.value.args[0].source.startswith('Unknown project schema')
        assert caught.value.args[0].values == {'version': repr(version), 'supported': SCHEMA_VERSION}

    @pytest.mark.parametrize('version', [5, 0, 1, -1], ids=safe_id)
    def test_an_older_version_is_refused_as_older(self, version):
        document = self.document()
        document['schema_version'] = version

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert caught.value.args[0].source.startswith('The project comes from an older version')
        assert caught.value.args[0].values == {'version': version, 'supported': SCHEMA_VERSION}

    @pytest.mark.parametrize('version', [7, 100], ids=safe_id)
    def test_a_newer_version_is_refused_as_newer(self, version):
        document = self.document()
        document['schema_version'] = version

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert caught.value.args[0].source.startswith('The project comes from a newer version')
        assert caught.value.args[0].values == {'version': version, 'supported': SCHEMA_VERSION}

    def test_the_format_is_checked_before_the_version(self):
        document = self.document()
        document.update(format='x', schema_version=1)

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert caught.value.args[0].source.startswith('Unknown project format')

    def test_the_current_version_is_six(self):
        assert SCHEMA_VERSION == 6 and FORMAT == 'knxplain-project' and META_KEY == 'knxplain'

    @pytest.mark.parametrize('change', [
        lambda d: d.update(surprise=1),
        lambda d: d['devices'][ACTOR].update(name=5),
        lambda d: d['devices'][ACTOR].pop('name'),
        lambda d: d['devices'][ACTOR].update(surprise=1),
        lambda d: d['devices'][ACTOR].update(work_excluded='yes'),
        lambda d: d['group_addresses']['1/1/10'].update(secure='yes'),
        lambda d: d['group_addresses']['1/1/10']['dpt'].update(main=-1),
        lambda d: d['group_addresses']['1/1/10']['dpt'].update(sub=-1),
        lambda d: d['spaces'][0].pop('children'),
        lambda d: d['spaces'][0].update(devices='x'),
        lambda d: d['metadata'].update(sources='x'),
        lambda d: d['metadata']['history'].append({'at': 'x', 'action': 'y'}),
        lambda d: d['ranges']['1'].pop('children'),
        lambda d: d.update(info=[]),
        lambda d: d['devices'][ACTOR].update(links={'O-1': 'x'}),
    ], ids=['extra_top', 'name_number', 'name_missing', 'extra_device', 'excluded_text', 'secure_text', 'main_negative',
            'sub_negative', 'children_missing', 'space_devices', 'sources', 'history', 'range_children', 'info',
            'links'])
    def test_a_structure_that_does_not_fit_is_refused(self, change):
        document = self.document()
        change(document)

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert caught.value.args[0].source.startswith('Invalid project structure')
        assert caught.value.args[0].values['details']
        assert isinstance(caught.value.__cause__, Exception)

    def test_the_details_name_the_field_that_does_not_fit(self):
        document = self.document()
        document['devices'][ACTOR]['name'] = 5

        with refused(ProjectFormatError) as caught:
            _validate_shape(document)

        assert 'name' in caught.value.args[0].values['details']

    def test_the_nested_optional_parts_are_checked_too(self):
        document = self.document()
        document['function_groups'] = {'x': {}}

        with refused(ProjectFormatError):
            _validate_shape(document)


class TestDeviceIdentities:
    @staticmethod
    def device(number=1, **fields):
        identifier = f'{number:032x}'
        return identifier, {'device_id': identifier, 'individual_address': f'1.1.{number}',
                            'profile_name': f'acme_a_{identifier}', **fields}

    @classmethod
    def devices(cls, *numbers):
        return dict(cls.device(number) for number in numbers)

    def test_valid_devices_are_accepted_and_nothing_is_returned(self):
        assert validate_device_identities(self.devices(1, 2, 3)) is None
        assert validate_device_identities({}) is None

    @pytest.mark.parametrize('key', ['1' * 31, '1' * 33, 'A' * 32, 'g' * 32, '1.1.1', '', '1' * 32 + '\n'], ids=safe_id)
    def test_a_key_that_is_no_permanent_identifier_is_refused(self, key):
        _, device = self.device(1)
        device['device_id'] = key

        with refused(ProjectFormatError) as caught:
            validate_device_identities({key: device})

        assert caught.value.args[0].source.startswith('Devices must be referenced')

    def test_a_device_that_names_another_identifier_is_refused(self):
        identifier, device = self.device(1)
        device['device_id'] = f'{2:032x}'

        with refused(ProjectFormatError) as caught:
            validate_device_identities({identifier: device})

        assert caught.value.args[0].source.startswith('Devices must be referenced')

    def test_a_device_without_an_identifier_is_refused(self):
        identifier, device = self.device(1)
        del device['device_id']

        with refused(ProjectFormatError):
            validate_device_identities({identifier: device})

    @pytest.mark.parametrize('address', ['01.1.1', '1.01.1', '1.1.01', None, 5, ('1.1.1',)], ids=safe_id)
    def test_an_address_that_is_not_canonical_is_refused(self, address):
        identifier, device = self.device(1, individual_address=address)

        with refused(ProjectFormatError) as caught:
            validate_device_identities({identifier: device})

        assert caught.value.args[0].source.startswith('Individual addresses')

    @pytest.mark.parametrize('address', ['1.1', '1.1.256', '16.1.1', '1.16.1', '1.1.1 ', '1/1/1', 'a.b.c', '', '-1.1.1',
                                         '1.1.-1', '001.1.1'], ids=safe_id)
    def test_an_address_that_xknx_cannot_read_is_refused_as_a_format_error(self, address):
        identifier, device = self.device(1, individual_address=address)

        with refused(ProjectFormatError) as caught:
            validate_device_identities({identifier: device})

        assert caught.value.args[0].source.startswith('Individual addresses')

    @pytest.mark.parametrize('address', ['0.0.0', '0.0.1', '15.15.255', '1.1.1', '0.15.0'])
    def test_the_whole_range_of_addresses_is_accepted(self, address):
        identifier, device = self.device(1, individual_address=address)

        assert validate_device_identities({identifier: device}) is None

    def test_a_missing_address_is_refused(self):
        identifier, device = self.device(1)
        del device['individual_address']

        with refused(ProjectFormatError):
            validate_device_identities({identifier: device})

    def test_two_devices_with_one_address_are_refused(self):
        devices = self.devices(1, 2)
        devices[f'{2:032x}']['individual_address'] = '1.1.1'

        with refused(ProjectFormatError) as caught:
            validate_device_identities(devices)

        assert caught.value.args[0].source.startswith('Individual addresses')

    @pytest.mark.parametrize('name', ['', 'wrong', 'UPPER_' + '1' * 32, '_' + '1' * 32, 'acme_' + '2' * 32,
                                      'acme ' + '1' * 32, 'acme_' + '1' * 32 + '_x', 'a' * 101 + '_' + '1' * 32,
                                      'ä_' + '1' * 32], ids=safe_id)
    def test_a_profile_name_that_is_not_stable_is_refused(self, name):
        identifier, device = self.device(1, profile_name=name)

        with refused(ProjectFormatError) as caught:
            validate_device_identities({identifier: device})

        assert caught.value.args[0].source.startswith('Invalid stable profile name')

    def test_a_missing_profile_name_is_refused(self):
        identifier, device = self.device(1)
        del device['profile_name']

        with refused(ProjectFormatError) as caught:
            validate_device_identities({identifier: device})

        assert caught.value.args[0].source.startswith('Invalid stable profile name')

    @pytest.mark.parametrize('base', ['a', 'acme_a', 'a' * 100, '0_9_z'])
    def test_a_profile_name_of_one_to_a_hundred_characters_and_the_identifier_is_accepted(self, base):
        identifier, device = self.device(1, profile_name=f'{base}_{1:032x}')

        assert validate_device_identities({identifier: device}) is None

    def test_the_identifier_is_checked_before_the_address_and_the_address_before_the_name(self):
        identifier, device = self.device(1, individual_address='01.1.1', profile_name='x')
        with refused(ProjectFormatError) as caught:
            validate_device_identities({identifier: device})
        assert caught.value.args[0].source.startswith('Individual addresses')

        device['device_id'] = 'other'
        with refused(ProjectFormatError) as caught:
            validate_device_identities({identifier: device})
        assert caught.value.args[0].source.startswith('Devices must be referenced')

    def test_the_second_device_is_checked_too(self):
        devices = self.devices(1, 2)
        devices[f'{2:032x}']['profile_name'] = 'bad'

        with refused(ProjectFormatError):
            validate_device_identities(devices)


class TestValidateReferences:
    @staticmethod
    def raw():
        return house(lonely=True)

    def test_a_consistent_project_is_accepted(self):
        assert validate_references(self.raw()) is None

    def test_a_project_without_any_part_is_accepted(self):
        assert validate_references({}) is None

    def test_the_devices_are_checked(self):
        raw = self.raw()
        raw['devices'][ACTOR]['individual_address'] = '01.1.1'

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Individual addresses')

    def test_an_object_listed_twice_by_its_device_is_refused(self):
        raw = self.raw()
        raw['devices'][ACTOR]['communication_object_ids'].append(ACTOR_SWITCH)

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Duplicate object reference')
        assert caught.value.args[0].values == {'device': ACTOR}

    def test_an_object_that_does_not_exist_is_refused(self):
        raw = self.raw()
        raw['devices'][ACTOR]['communication_object_ids'].append(f'{ACTOR}/O-9')

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Invalid object reference')
        assert caught.value.args[0].values == {'object_id': f'{ACTOR}/O-9', 'device': ACTOR}

    def test_an_object_of_another_device_is_refused(self):
        raw = self.raw()
        raw['devices'][BUTTON]['communication_object_ids'].append(ACTOR_STATUS)

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Invalid object reference')

    def test_an_object_without_an_owner_is_refused(self):
        raw = self.raw()
        del raw['communication_objects'][ACTOR_SWITCH]['device_id']

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Invalid object reference')

    def test_an_object_that_no_device_lists_is_refused(self):
        raw = self.raw()
        raw['devices'][ACTOR]['communication_object_ids'].remove(ACTOR_STATUS)

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Every object must belong')

    def test_an_old_object_reference_is_refused(self):
        raw = self.raw()
        raw['communication_objects'][ACTOR_SWITCH]['device_address'] = '1.1.1'

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Old object references')

    def test_a_link_listed_twice_is_refused(self):
        raw = self.raw()
        raw['communication_objects'][ACTOR_SWITCH]['group_address_links'] = ['1/1/10', '1/1/10']

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Duplicate link')
        assert caught.value.args[0].values == {'object_id': ACTOR_SWITCH}

    def test_a_link_to_an_unknown_group_address_is_refused(self):
        raw = self.raw()
        raw['communication_objects'][ACTOR_SWITCH]['group_address_links'].append('9/9/9')

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Unknown group address')
        assert caught.value.args[0].values == {'address': '9/9/9', 'object_id': ACTOR_SWITCH}

    def test_a_participant_that_is_missing_in_the_index_of_a_group_is_refused(self):
        raw = self.raw()
        raw['group_addresses']['1/1/10']['communication_object_ids'].remove(BUTTON_SEND)

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Inconsistent participant index')
        assert caught.value.args[0].values == {'address': '1/1/10'}

    def test_an_extra_participant_in_the_index_of_a_group_is_refused(self):
        raw = self.raw()
        raw['group_addresses']['1/1/11']['communication_object_ids'].append(BUTTON_SEND)

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Inconsistent participant index')

    def test_a_participant_listed_twice_in_a_group_is_refused(self):
        raw = self.raw()
        raw['group_addresses']['1/1/10']['communication_object_ids'].append(BUTTON_SEND)

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Inconsistent participant index')

    def test_a_group_without_an_index_must_have_no_participants(self):
        raw = self.raw()
        del raw['group_addresses']['1/1/10']['communication_object_ids']

        with refused(ProjectFormatError):
            validate_references(raw)

    def test_a_group_without_participants_and_without_an_index_is_fine(self):
        raw = self.raw()
        raw['group_addresses']['9/9/9'] = {'name': 'Spare'}

        assert validate_references(raw) is None

    def test_the_order_of_the_participants_does_not_matter(self):
        raw = self.raw()
        raw['group_addresses']['1/1/10']['communication_object_ids'].reverse()

        assert validate_references(raw) is None

    def test_the_same_space_identifier_twice_is_refused(self):
        raw = self.raw()
        raw['locations']['House']['spaces']['Upper'] = space(KITCHEN, 'Floor')

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Duplicate space id')
        assert caught.value.args[0].values == {'identifier': KITCHEN}

    def test_spaces_without_an_identifier_may_repeat(self):
        raw = self.raw()
        raw['locations']['House']['spaces']['A'] = {'type': 'Floor', 'devices': [], 'spaces': {}}
        raw['locations']['House']['spaces']['B'] = {'type': 'Floor', 'devices': [], 'spaces': {}}

        assert validate_references(raw) is None

    def test_a_space_with_an_empty_identifier_counts_as_one_with_an_identifier(self):
        raw = self.raw()
        raw['locations']['House']['spaces']['A'] = space('', 'Floor')
        raw['locations']['House']['spaces']['B'] = space('', 'Floor')

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Duplicate space id')

    def test_a_device_in_an_unknown_room_assignment_is_refused(self):
        raw = self.raw()
        raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['devices'].append('f' * 32)

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Invalid or repeated room assignment')
        assert caught.value.args[0].values == {'device': 'f' * 32}

    def test_a_device_in_two_rooms_is_refused(self):
        raw = self.raw()
        raw['locations']['House']['spaces']['Ground']['spaces']['Bath'] = space('R-9', 'Room', [ACTOR])

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.args[0].source.startswith('Invalid or repeated room assignment')

    def test_a_device_listed_twice_in_one_room_is_refused(self):
        raw = self.raw()
        raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['devices'].append(ACTOR)

        with refused(ProjectFormatError):
            validate_references(raw)

    def test_devices_in_nested_spaces_are_checked_too(self):
        raw = self.raw()
        raw['locations']['House']['devices'] = [ACTOR]

        with refused(ProjectFormatError):
            validate_references(raw)

    def test_a_device_in_the_building_itself_is_fine(self):
        raw = self.raw()
        raw['locations']['House']['devices'] = [LONELY]

        assert validate_references(raw) is None

    def test_a_project_without_locations_is_fine(self):
        raw = house(function=False)
        del raw['locations']

        assert validate_references(raw) is None

    def test_a_function_that_does_not_fit_is_refused_as_a_format_error(self):
        raw = self.raw()
        raw['function_units'][FUNCTION]['roles']['switch']['address'] = '1/1/12'

        with pytest.raises(ProjectFormatError) as caught:
            validate_references(raw)

        assert caught.value.__cause__ is not None and isinstance(caught.value.__cause__, ValueError)

    def test_the_reason_of_a_refused_function_is_the_message_of_the_format_error(self):
        raw = self.raw()
        raw['function_units'][FUNCTION]['roles']['switch']['address'] = '1/1/12'

        with pytest.raises(ProjectFormatError) as caught:
            validate_references(raw)

        assert str(caught.value) == str(caught.value.__cause__) != 'None'
        assert caught.value.args == (str(caught.value.__cause__),)

    def test_a_device_without_a_list_of_objects_has_none(self):
        raw = {'devices': dict([TestDeviceIdentities.device(1)])}

        assert validate_references(raw) is None

    def test_function_groups_that_are_no_dict_are_refused_as_a_format_error(self):
        raw = self.raw()
        raw['function_groups'] = 'nothing'

        with pytest.raises(ProjectFormatError):
            validate_references(raw)

    def test_room_templates_that_do_not_fit_are_refused_as_a_format_error(self):
        raw = self.raw()
        raw['room_templates'] = 'nothing'

        with pytest.raises(ProjectFormatError):
            validate_references(raw)

    def test_test_cases_that_do_not_fit_are_refused_as_a_format_error(self):
        raw = self.raw()
        raw['test_cases'] = 'nothing'

        with pytest.raises(ProjectFormatError):
            validate_references(raw)

    def test_the_input_stays_as_it_was(self):
        raw = self.raw()
        before = copy.deepcopy(raw)

        validate_references(raw)

        assert raw == before

    def test_a_refusal_of_a_check_of_the_functions_keeps_its_translated_text(self):
        raw = self.raw()
        raw['function_units'][FUNCTION]['roles']['switch']['address'] = '1/1/12'

        with refused(ProjectFormatError):
            validate_references(raw)

    def test_a_function_of_the_wrong_shape_is_refused_as_a_translated_structure_error_with_its_details(self):
        raw = self.raw()
        raw['function_units'][FUNCTION]['roles'] = 'no roles'

        with refused(ProjectFormatError) as caught:
            validate_references(raw)

        text = caught.value.args[0]
        assert text.source == "Invalid project structure: {details}"
        assert 'roles' in text.values['details']


class TestEncode:
    def test_the_document_has_its_envelope_and_the_parts_in_a_fixed_order(self):
        document = encode_project(with_meta())

        assert document['format'] == FORMAT and document['schema_version'] == SCHEMA_VERSION
        assert list(document) == ['format', 'schema_version', 'metadata', 'info', 'devices', 'group_addresses',
                                  'spaces', 'ranges', 'addressing', 'function_units']

    def test_the_document_holds_no_derived_data(self):
        document = encode_project(with_meta())

        assert 'communication_objects' not in document and META_KEY not in document
        assert all('communication_object_ids' not in g for g in document['group_addresses'].values())
        assert all('communication_object_ids' not in d for d in document['devices'].values())

    def test_the_metadata_keep_their_fields_and_leave_out_the_schema_version(self):
        document = encode_project(with_meta())

        assert document['metadata'] == {k: v for k, v in meta().items() if k != 'schema_version'}

    def test_unknown_metadata_become_extensions(self):
        document = encode_project(with_meta(custom_metadata={'a': 1}))

        assert document['metadata']['extensions'] == {'custom_metadata': {'a': 1}}

    def test_a_device_keeps_its_own_fields_and_the_links_of_its_objects_by_local_key(self):
        document = encode_project(with_meta())

        assert document['devices'][ACTOR] == {
            'id': ACTOR, 'address': '1.1.1', 'profile_name': f'acme_a_{ACTOR}', 'name': 'Actor',
            'links': {'O-1_R-1': ['1/1/10'], 'O-2_R-1': ['1/1/11']}}

    def test_the_facts_of_a_device_belong_to_its_profile_and_are_not_written(self):
        document = encode_project(with_meta())

        for device in document['devices'].values():
            assert not set(FACT_KEYS) & set(device) and 'extensions' not in device

    def test_the_profile_problem_of_a_device_is_not_written(self):
        raw = with_meta()
        raw['devices'][ACTOR]['profile_problem'] = {'status': 'missing', 'detail': 'x'}

        assert 'profile_problem' not in json.dumps(encode_project(raw))

    def test_a_device_without_links_has_an_empty_link_table(self):
        document = encode_project(with_meta(house(lonely=True)))

        assert document['devices'][LONELY]['links'] == {}

    def test_an_object_without_a_link_is_not_listed(self):
        raw = house(function=False)
        raw['communication_objects'][ACTOR_STATUS]['group_address_links'] = []
        raw['group_addresses']['1/1/11']['communication_object_ids'] = []

        assert encode_project(with_meta(raw))['devices'][ACTOR]['links'] == {'O-1_R-1': ['1/1/10']}

    def test_the_small_flags_of_a_device_are_kept(self):
        document = encode_project(rich())

        assert document['devices'][ACTOR]['work_excluded'] is True
        assert document['devices'][ACTOR]['address_changes'] == [{'previous_address': '1.1.9', 'address': '1.1.1'}]
        assert 'work_excluded' not in document['devices'][BUTTON]

    def test_unknown_fields_of_a_device_become_extensions(self):
        assert encode_project(rich())['devices'][ACTOR]['extensions'] == {'future_device': {'x': [1]}}

    def test_a_group_address_has_its_name_type_and_flags_under_the_native_names(self):
        document = encode_project(rich())

        assert document['group_addresses']['1/1/10'] == {'name': 'Ceiling light on/off', 'dpt': {'main': 1, 'sub': 1},
                                                         'secure': True}
        assert document['group_addresses']['1/1/11'] == {'name': 'Ceiling light status', 'dpt': {'main': 1, 'sub': 1}}
        assert document['group_addresses']['2/2/2'] == {
            'name': 'Spare', 'dpt': None, 'reservation_override': 'some-owner', 'extensions': {'future_group': 1}}

    def test_the_rooms_and_ranges_are_written_as_lists_and_children(self):
        document = encode_project(rich())

        assert document['spaces'][0]['name'] == 'House' and document['spaces'][0]['id'] == HOUSE
        kitchen = document['spaces'][0]['children'][0]['children'][0]
        assert kitchen['id'] == KITCHEN and kitchen['devices'] == [ACTOR, BUTTON]
        assert kitchen['extensions'] == {'colour': 'blue'}
        assert document['ranges']['1']['extensions'] == {'note': 'main'}
        assert document['ranges']['1']['children']['1/1']['extensions'] == {'note': 'middle'}

    def test_the_addressing_and_the_functions_are_copied(self):
        raw = with_meta()
        document = encode_project(raw)

        assert document['addressing'] == raw['addressing'] and document['function_units'] == raw['function_units']
        document['function_units'][FUNCTION]['name'] = 'Changed'
        assert raw['function_units'][FUNCTION]['name'] == 'Ceiling light'

    def test_a_project_without_addressing_and_functions_gets_the_default_scheme(self):
        raw = with_meta(house(function=False))
        del raw['addressing'], raw['function_units']

        document = encode_project(raw)

        assert document['addressing'] == {'scheme': 'trade-area-function', 'version': 1, 'areas': {}}
        assert document['function_units'] == {}

    def test_the_optional_definitions_are_written_only_when_they_exist(self):
        document = encode_project(with_meta())

        assert not {'function_groups', 'room_templates', 'test_cases'} & set(document)

    def test_an_empty_definition_is_written_as_it_is(self):
        raw = with_meta()
        raw.update(function_groups={}, room_templates={}, test_cases={})

        document = encode_project(raw)

        assert document['function_groups'] == {} and document['room_templates'] == {} and document['test_cases'] == {}

    def test_a_definition_that_is_none_is_not_written(self):
        raw = with_meta()
        raw.update(function_groups=None, room_templates=None, test_cases=None)

        assert not {'function_groups', 'room_templates', 'test_cases'} & set(encode_project(raw))

    def test_the_definitions_are_copied(self):
        from knxplain.projects.function_groups import default_function_groups
        raw = with_meta()
        raw['function_groups'] = default_function_groups()

        document = encode_project(raw)
        next(iter(document['function_groups'].values()))['entries'][0]['name'] = 'Changed'

        assert next(iter(raw['function_groups'].values()))['entries'][0]['name'] != 'Changed'

    def test_every_part_of_the_document_is_a_deep_copy(self):
        raw = rich()
        before = copy.deepcopy(raw)

        document = encode_project(raw)
        document['info']['nested']['a'].append(2)
        document['addressing']['areas'][GROUND]['middle'] = 5
        document['room_templates'][TEMPLATE]['functions'][0]['dpts']['switch'] = 'x'
        document['test_cases'][CASE]['expect'][0]['value'] = 'x'
        document['extensions']['topology']['lines'].append(3)
        document['metadata']['extensions']['custom_metadata']['a'] = 2

        assert raw == before

    def test_a_minimal_project_has_empty_parts(self):
        document = encode_project({META_KEY: meta()})

        assert document['devices'] == {} and document['group_addresses'] == {} and document['spaces'] == []
        assert document['ranges'] == {} and document['info'] == {}

    def test_unknown_top_level_fields_become_extensions(self):
        document = encode_project(rich())

        assert document['extensions'] == {'topology': {'lines': [1, 2]}}

    def test_without_unknown_fields_there_are_no_extensions(self):
        assert 'extensions' not in encode_project(with_meta())

    def test_the_info_is_copied_and_defaults_to_empty(self):
        raw = with_meta()
        raw['info']['name'] = 'Test'
        document = encode_project(raw)
        document['info']['name'] = 'Changed'

        assert raw['info']['name'] == 'Test'
        del raw['info']
        assert encode_project(raw)['info'] == {}

    def test_the_input_is_not_changed(self):
        raw = rich()
        before = copy.deepcopy(raw)

        encode_project(raw)

        assert raw == before

    def test_the_document_can_be_written_as_json(self):
        assert json.loads(json.dumps(encode_project(rich())))['format'] == FORMAT

    def test_the_metadata_are_required(self):
        raw = house()

        with pytest.raises(KeyError):
            encode_project(raw)

    def test_a_project_that_is_not_consistent_is_refused_before_the_document_is_built(self):
        raw = with_meta()
        raw['group_addresses']['1/1/10']['communication_object_ids'] = []

        with refused(ProjectFormatError):
            encode_project(raw)

    def test_a_value_of_the_wrong_kind_is_refused_by_the_shape_check(self):
        raw = with_meta()
        raw[META_KEY]['sources'] = 'home.knxproj'

        with refused(ProjectFormatError) as caught:
            encode_project(raw)

        assert caught.value.args[0].source.startswith('Invalid project structure')


class TestDecode:
    def stored(self, tmp_path, raw=None):
        store = create(tmp_path, raw if raw is not None else rich())
        return store, json.loads(store.path.read_text(encoding='utf-8'))

    def test_a_stored_project_comes_back_as_it_was(self, tmp_path):
        store, document = self.stored(tmp_path)

        decoded = decode_project(document, store.device_profiles_folder)

        assert canonical(decoded) == canonical(store.data)

    def test_the_metadata_get_their_schema_version_and_their_extensions(self, tmp_path):
        store, _ = self.stored(tmp_path)

        decoded = decode_project(encode_project(rich()), store.device_profiles_folder)

        assert decoded[META_KEY]['schema_version'] == SCHEMA_VERSION
        assert decoded[META_KEY]['custom_metadata'] == {'a': 1}
        assert set(decoded[META_KEY]) == {'schema_version', 'name', 'created', 'modified', 'sources', 'history',
                                          'settings', 'custom_metadata'}

    def test_the_facts_and_objects_come_from_the_profiles(self, tmp_path):
        store, document = self.stored(tmp_path)

        decoded = decode_project(document, store.device_profiles_folder)

        actor = decoded['devices'][ACTOR]
        assert actor['manufacturer_name'] == 'Acme' and 'profile_problem' not in actor
        assert decoded['devices'][ACTOR]['communication_object_ids'] == [ACTOR_SWITCH, ACTOR_STATUS]
        assert decoded['communication_objects'][ACTOR_SWITCH]['text'] == 'Channel A'
        assert decoded['communication_objects'][ACTOR_SWITCH]['group_address_links'] == ['1/1/10']

    def test_the_participants_of_a_group_follow_the_objects_in_their_order(self, tmp_path):
        store, document = self.stored(tmp_path)

        decoded = decode_project(document, store.device_profiles_folder)

        assert decoded['group_addresses']['1/1/10']['communication_object_ids'] == [ACTOR_SWITCH, BUTTON_SEND]
        assert decoded['group_addresses']['2/2/2']['communication_object_ids'] == []

    def test_without_profiles_the_devices_have_a_problem_and_show_their_links_as_placeholders(self, tmp_path):
        store, document = self.stored(tmp_path, house(function=False))

        decoded = decode_project(document)

        device = decoded['devices'][ACTOR]
        assert device['profile_problem']['status'] == 'missing'
        assert device['manufacturer_name'] == '' and device['hardware_name'] == '' and device['order_number'] == ''
        placeholder = decoded['communication_objects'][ACTOR_SWITCH]
        assert placeholder['number'] == 1 and placeholder['group_address_links'] == ['1/1/10']
        assert translated(placeholder['text']) and placeholder['flags']['communication'] is False

    def test_extensions_of_every_level_come_back(self, tmp_path):
        store, document = self.stored(tmp_path)

        decoded = decode_project(document, store.device_profiles_folder)

        assert decoded['topology'] == {'lines': [1, 2]}
        assert decoded['info']['future'] == 'kept'
        assert decoded['devices'][ACTOR]['future_device'] == {'x': [1]}
        assert decoded['group_addresses']['2/2/2']['future_group'] == 1
        assert decoded['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['colour'] == 'blue'
        assert decoded['group_ranges']['1']['note'] == 'main'

    def test_the_native_names_are_translated_back(self, tmp_path):
        store, document = self.stored(tmp_path)

        decoded = decode_project(document, store.device_profiles_folder)

        assert decoded['group_addresses']['1/1/10']['data_secure'] is True
        assert decoded['group_addresses']['2/2/2']['reservation_override'] == 'some-owner'
        assert decoded['devices'][ACTOR]['device_id'] == ACTOR
        assert decoded['devices'][ACTOR]['individual_address'] == '1.1.1'
        assert decoded['devices'][ACTOR]['work_excluded'] is True
        assert decoded['locations']['House']['identifier'] == HOUSE

    def test_the_defaults_of_a_document_without_the_optional_parts(self, tmp_path):
        store, document = self.stored(tmp_path, house(function=False))
        for key in ('addressing', 'function_units'):
            del document[key]

        decoded = decode_project(document, store.device_profiles_folder)

        assert decoded['addressing'] == {'scheme': 'trade-area-function', 'version': 1, 'areas': {}}
        assert decoded['function_units'] == {}
        assert not {'function_groups', 'room_templates', 'test_cases'} & set(decoded)

    def test_the_optional_definitions_come_back_when_the_document_has_them(self, tmp_path):
        raw = house()
        raw.update(function_groups={}, room_templates={}, test_cases={})
        store, document = self.stored(tmp_path, raw)

        decoded = decode_project(document, store.device_profiles_folder)

        assert decoded['function_groups'] == {} and decoded['room_templates'] == {} and decoded['test_cases'] == {}

    def test_a_definition_that_is_null_is_left_out(self, tmp_path):
        store, document = self.stored(tmp_path, house())
        document.update(function_groups=None, room_templates=None, test_cases=None)

        decoded = decode_project(document, store.device_profiles_folder)

        assert not {'function_groups', 'room_templates', 'test_cases'} & set(decoded)

    def test_the_decoded_project_shares_nothing_with_the_document(self, tmp_path):
        store, document = self.stored(tmp_path)
        before = copy.deepcopy(document)

        decoded = decode_project(document, store.device_profiles_folder)
        decoded['info']['name'] = 'Changed'
        decoded['info']['nested']['a'].append(2)
        next(iter(decoded['function_groups'].values()))['entries'][0]['name'] = 'Changed'
        decoded['room_templates'][TEMPLATE]['functions'][0]['dpts']['switch'] = 'x'
        decoded['test_cases'][CASE]['expect'][0]['value'] = 'x'
        decoded['function_units'][FUNCTION]['name'] = 'Changed'
        decoded['addressing']['areas'][GROUND]['middle'] = 5
        decoded['locations']['House']['devices'].append('x')
        decoded['group_ranges']['1']['name'] = 'Changed'
        decoded['topology']['lines'].append(3)

        assert document == before

    def test_an_extension_may_not_replace_a_top_level_field(self, tmp_path):
        store, document = self.stored(tmp_path)
        for name in ('devices', 'communication_objects', 'locations', META_KEY, 'info', 'addressing', 'test_cases',
                     'room_templates', 'function_groups', 'function_units', 'group_ranges', 'group_addresses'):
            changed = copy.deepcopy(document)
            changed['extensions'] = {name: 1}

            with refused(ProjectFormatError) as caught:
                decode_project(changed, store.device_profiles_folder)

            assert caught.value.args[0].source.startswith('Top-level extensions'), name

    def test_a_field_of_the_document_that_the_shape_does_not_know_is_refused(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['surprise'] = 1

        with refused(ProjectFormatError):
            decode_project(document, store.device_profiles_folder)

    def test_a_device_extension_may_not_replace_a_defined_field(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['devices'][ACTOR]['extensions'] = {'individual_address': '9.9.9'}

        with refused(ProjectFormatError) as caught:
            decode_project(document, store.device_profiles_folder)

        assert caught.value.args[0].source.startswith('Extensions must not override')

    def test_a_device_extension_may_not_use_the_name_of_the_object_list(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['devices'][ACTOR]['extensions'] = {'communication_object_ids': []}

        with refused(ProjectFormatError):
            decode_project(document, store.device_profiles_folder)

    def test_a_group_extension_may_not_use_the_name_of_the_participant_list(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['group_addresses']['1/1/10']['extensions'] = {'communication_object_ids': []}

        with refused(ProjectFormatError) as caught:
            decode_project(document, store.device_profiles_folder)

        assert caught.value.args[0].source.startswith('Extensions must not override')

    def test_a_group_extension_may_not_replace_a_defined_field(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['group_addresses']['1/1/10']['extensions'] = {'data_secure': True}

        with refused(ProjectFormatError):
            decode_project(document, store.device_profiles_folder)

    def test_a_metadata_extension_may_not_replace_a_defined_field(self, tmp_path):
        store, document = self.stored(tmp_path)
        for name in ('name', 'schema_version'):
            changed = copy.deepcopy(document)
            changed['metadata']['extensions'] = {name: 'x'}

            with refused(ProjectFormatError):
                decode_project(changed, store.device_profiles_folder)

    @pytest.mark.parametrize('local', ['', f'{ACTOR}/O-1_R-1', f'{ACTOR}/'], ids=safe_id)
    def test_a_link_must_use_the_local_object_key(self, tmp_path, local):
        store, document = self.stored(tmp_path, house(function=False))
        document['devices'][ACTOR]['links'][local] = ['1/1/10']

        with refused(ProjectFormatError) as caught:
            decode_project(document, store.device_profiles_folder)

        assert caught.value.args[0].source.startswith('Expected a local object id')
        assert caught.value.args[0].values == {'device': ACTOR}

    def test_the_local_key_may_start_with_the_identifier_of_another_device(self, tmp_path):
        store, document = self.stored(tmp_path, house(function=False))
        document['devices'][ACTOR]['links'][f'{BUTTON}/O-1_R-1'] = ['1/1/10']

        decoded = decode_project(document, store.device_profiles_folder)

        assert f'{ACTOR}/{BUTTON}/O-1_R-1' in decoded['communication_objects']

    def test_a_link_to_an_unknown_group_address_is_refused(self, tmp_path):
        store, document = self.stored(tmp_path, house(function=False))
        document['devices'][ACTOR]['links']['O-1_R-1'] = ['9/9/9']

        with refused(ProjectFormatError) as caught:
            decode_project(document, store.device_profiles_folder)

        assert caught.value.args[0].source.startswith('Unknown group address')
        assert caught.value.args[0].values == {'address': '9/9/9', 'object_id': ACTOR_SWITCH}

    def test_a_device_with_an_invalid_identity_is_refused(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['devices'][ACTOR]['address'] = '01.1.1'

        with refused(ProjectFormatError) as caught:
            decode_project(document, store.device_profiles_folder)

        assert caught.value.args[0].source.startswith('Individual addresses')

    def test_a_project_that_is_not_consistent_is_refused(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['spaces'][0]['children'][0]['children'][0]['devices'].append('f' * 32)

        with refused(ProjectFormatError) as caught:
            decode_project(document, store.device_profiles_folder)

        assert caught.value.args[0].source.startswith('Invalid or repeated room assignment')

    def test_an_older_document_is_refused_and_the_text_says_so(self, tmp_path):
        store, document = self.stored(tmp_path)
        document['schema_version'] = 5

        with refused(ProjectFormatError) as caught:
            decode_project(document, store.device_profiles_folder)

        assert caught.value.args[0].source.startswith('The project comes from an older')

    def test_the_profiles_folder_defaults_to_none_and_every_device_has_a_problem(self, tmp_path):
        store, document = self.stored(tmp_path, house(function=False))

        decoded = decode_project(document)

        assert {d['profile_problem']['status'] for d in decoded['devices'].values()} == {'missing'}

    def test_a_damaged_profile_affects_only_its_device(self, tmp_path):
        store, document = self.stored(tmp_path, house(function=False))
        (store.device_profiles_folder / f'acme_a_{ACTOR}.json').write_text('{broken')

        decoded = decode_project(document, store.device_profiles_folder)

        assert decoded['devices'][ACTOR]['profile_problem']['status'] == 'corrupt'
        assert 'profile_problem' not in decoded['devices'][BUTTON]


class TestRead:
    def test_a_stored_project_is_read_with_the_profiles_next_to_it(self, tmp_path):
        store = create(tmp_path, rich())

        raw = read_project(store.path)

        assert canonical(raw) == canonical(store.data)

    def test_a_given_folder_replaces_the_one_next_to_the_file(self, tmp_path):
        store = create(tmp_path / 'real', rich())
        elsewhere = tmp_path / 'copy' / 'project.json'
        elsewhere.parent.mkdir()
        elsewhere.write_bytes(store.path.read_bytes())

        alone = read_project(elsewhere)
        borrowed = read_project(elsewhere, profiles_folder=store.device_profiles_folder)

        assert alone['devices'][ACTOR]['profile_problem']['status'] == 'missing'
        assert 'profile_problem' not in borrowed['devices'][ACTOR]

    def test_the_folder_can_only_be_given_by_name(self, tmp_path):
        store = create(tmp_path)

        with pytest.raises(TypeError):
            read_project(store.path, store.device_profiles_folder)

    def test_the_file_is_not_changed(self, tmp_path):
        store = create(tmp_path, rich())
        before = store.path.read_bytes()

        read_project(store.path)

        assert store.path.read_bytes() == before

    def test_a_file_that_is_missing_is_an_os_error(self, tmp_path):
        with pytest.raises(OSError):
            read_project(tmp_path / 'project.json')

    def test_a_file_that_is_no_json_is_a_value_error(self, tmp_path):
        (tmp_path / 'project.json').write_text('{broken', encoding='utf-8')

        with pytest.raises(ValueError):
            read_project(tmp_path / 'project.json')

    @pytest.mark.parametrize('text', ['[]', '5', 'null', '"text"', '[{"format": "knxplain-project"}]'], ids=safe_id)
    def test_a_file_that_holds_no_object_is_refused(self, tmp_path, text):
        (tmp_path / 'project.json').write_text(text, encoding='utf-8')

        with refused(ProjectFormatError) as caught:
            read_project(tmp_path / 'project.json')

        assert caught.value.args[0].source.startswith('A project must be a JSON object')

    @pytest.mark.parametrize('text', ['{}', '{"devices": {}}', '{"info": {}, "knxplain": {}}'], ids=safe_id)
    def test_a_file_from_the_old_format_is_refused(self, tmp_path, text):
        (tmp_path / 'project.json').write_text(text, encoding='utf-8')

        with refused(ProjectFormatError) as caught:
            read_project(tmp_path / 'project.json')

        assert caught.value.args[0].source.startswith('Old project format')

    @pytest.mark.parametrize('text', ['{"format": "knxplain-project"}', '{"schema_version": 6}', '{"format": null}'],
                             ids=safe_id)
    def test_a_file_with_only_a_part_of_the_envelope_is_read_as_a_native_one_and_refused_as_such(self, tmp_path, text):
        (tmp_path / 'project.json').write_text(text, encoding='utf-8')

        with refused(ProjectFormatError) as caught:
            read_project(tmp_path / 'project.json')

        assert not caught.value.args[0].source.startswith('Old project format')

    def test_a_file_in_utf_8_with_umlauts_is_read(self, tmp_path):
        raw = house(function=False)
        raw['info']['name'] = 'K\u00fcche'
        store = create(tmp_path, raw, name='K\u00fcche')

        assert read_project(store.path)['info']['name'] == 'K\u00fcche'


class TestJsonSchema:
    def test_the_schema_names_its_draft_and_pins_format_and_version(self):
        schema = json_schema()

        assert schema['$schema'] == 'https://json-schema.org/draft/2020-12/schema'
        assert schema['properties']['format']['const'] == FORMAT
        assert schema['properties']['schema_version']['const'] == SCHEMA_VERSION

    def test_the_device_keys_must_be_permanent_identifiers(self):
        pattern = json_schema()['properties']['devices']['propertyNames']['pattern']

        assert pattern == ID.pattern

    def test_the_schema_describes_the_parts_of_a_project(self):
        schema = json_schema()

        assert set(schema['properties']) >= {'metadata', 'info', 'devices', 'group_addresses', 'spaces', 'ranges',
                                              'addressing', 'function_units', 'function_groups', 'room_templates',
                                              'test_cases', 'extensions'}

    def test_every_call_gives_a_new_schema(self):
        json_schema()['properties']['format']['const'] = 'changed'

        assert json_schema()['properties']['format']['const'] == FORMAT
