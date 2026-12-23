"""Reading of System 300: the table types of the mask file, the identity and the two table formats."""
import asyncio
import dataclasses
from types import SimpleNamespace

import pytest
from xknx.profile.const import PropertyDataType

from configuration.conftest import refused
from devices.mask_master import Device, isolated_masks  # noqa: F401
from devices.system_b_data import TableDevice, count_of, description, real_profile, system300_definition
from downloads.ids import safe_id
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout
from knxplain.devices.masks.memory_tables import ByteTables
from knxplain.devices.masks.system300 import reader
from knxplain.devices.masks.system300.reader import (_children, _definition, read_order, read_program, read_tables,
                                                     resolve, table_types)
from knxplain.devices.table_data import RawTables

PROPERTY_FORMAT = bytes.fromhex('01000001000000000000')
MEMORY_FORMAT = bytes.fromhex('01000000000000000000')
IO_TYPES = (0, 1, 2, 3, 9)
APPLICATION = b'\x00\x83\x01\x02\x03'
ADDRESS = bytes.fromhex('0a03' '1d2a')
ASSOCIATION = bytes.fromhex('0001' '0005' '0002' '0006')
NO_TABLE = '{name}: no property table in the mask file.'
WIDTH = '{name}: the property data type of the mask file does not match the element width.'


def run(coroutine):
    return asyncio.run(coroutine)


def types_refusal(definition):
    with refused(UnsupportedLayout) as caught:
        table_types(definition)
    return caught.value.args[0]


def io_list(types=IO_TYPES):
    def answer(count, start):
        if start == 0:
            return len(types).to_bytes(2, 'big')
        return b''.join(kind.to_bytes(2, 'big') for kind in types[start - 1:start - 1 + count])

    return {(0, 71): answer}


def property_device(address=ADDRESS, association=ASSOCIATION, *, properties=None, **options):
    """A device of the property format: address table at object 1, association table at object 2 (IO list types)."""
    answers = {
        **io_list(), (1, 5): b'\x01', (2, 5): b'\x01',
        (1, 23, 0): count_of(len(address) // 2), (2, 23, 0): count_of(len(association) // 4),
        (1, 23): lambda count, start: address[:count * 2], (2, 23): lambda count, start: association[:count * 4],
        **(properties or {}),
    }
    device = TableDevice(answers, descriptions={(1, 23): description(23, 18, 20), (2, 23): description(23, 20, 20)},
                         **options)
    return device


def read(device, descriptor=PROPERTY_FORMAT, **changes):
    profile = dataclasses.replace(real_profile(0x0300, descriptor), **changes)
    return run(read_tables(device, profile))


def refusal(device, **changes):
    with refused(UnsupportedLayout) as caught:
        read(device, **changes)
    return caught.value.args[0].source


class TestTableTypes:
    def test_the_bundled_property_format_declares_the_element_types(self):
        from knxplain.devices.masks import registry
        definition = _definition(SimpleNamespace(definition_id='MV-0300-01000001000000000000'))

        assert table_types(definition) == {'GroupAddressTable': (PropertyDataType.PDT_GENERIC_02.value, 2),
                                           'GroupAssociationTable': (PropertyDataType.PDT_GENERIC_04.value, 4),
                                           'GroupObjectTable': (PropertyDataType.PDT_GENERIC_06.value, 6)}
        assert registry.definitions()['MV-0300-01000001000000000000']

    def test_the_element_type_is_the_type_the_object_declares_for_the_property(self):
        types = table_types(system300_definition(declared={(1, 23): 'PDT_GENERIC_02', (2, 23): 'PDT_GENERIC_04',
                                                           (9, 51): 'PDT_GENERIC_06'}))

        assert types == {'GroupAddressTable': (18, 2), 'GroupAssociationTable': (20, 4),
                         'GroupObjectTable': (22, 6)}

    def test_the_declaration_is_found_by_object_type_and_property(self):
        types = table_types(system300_definition(tables={'GroupAddressTable': ('Property', 4, 30)},
                                                 declared={(4, 30): 'PDT_GENERIC_02', (1, 23): 'PDT_GENERIC_08'}))

        assert types['GroupAddressTable'] == (18, 2)

    def test_a_table_object_type_that_declares_another_property_is_not_used(self):
        definition = system300_definition(declared={(1, 23): None, (1, 24): 'PDT_GENERIC_02'})

        assert types_refusal(definition).source == WIDTH

    def test_the_association_table_has_a_default_when_its_object_declares_nothing(self):
        types = table_types(system300_definition(declared={(2, 23): None}))

        assert types['GroupAssociationTable'] == (20, 4)

    def test_a_declaration_wins_over_the_default_of_the_association_table(self):
        types = table_types(system300_definition(declared={(2, 23): 'PDT_GENERIC_04'}))

        assert types['GroupAssociationTable'] == (20, 4)
        assert types_refusal(system300_definition(declared={(2, 23): 'PDT_GENERIC_02'})).source == WIDTH

    @pytest.mark.parametrize('name', ['GroupAddressTable', 'GroupObjectTable'])
    def test_the_other_tables_have_no_default_type(self, name):
        key = {'GroupAddressTable': (1, 23), 'GroupObjectTable': (9, 51)}[name]

        refusal = types_refusal(system300_definition(declared={key: None}))

        assert refusal.source == WIDTH and refusal.values == {'name': name}

    @pytest.mark.parametrize('key, token, name', [
        ((1, 23), 'PDT_GENERIC_04', 'GroupAddressTable'), ((1, 23), 'PDT_GENERIC_01', 'GroupAddressTable'),
        ((9, 51), 'PDT_GENERIC_08', 'GroupObjectTable'), ((9, 51), 'PDT_GENERIC_04', 'GroupObjectTable'),
        ((1, 23), 'PDT_NOT_EXISTING', 'GroupAddressTable'), ((9, 51), '', 'GroupObjectTable')], ids=safe_id)
    def test_a_type_of_another_size_or_an_unknown_type_is_refused(self, key, token, name):
        refusal = types_refusal(system300_definition(declared={key: token}))

        assert refusal.source == WIDTH and refusal.values == {'name': name}

    @pytest.mark.parametrize('name', ['GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable'])
    def test_a_missing_table_resource_is_refused(self, name):
        refusal = types_refusal(system300_definition(tables={name: None}))

        assert refusal.source == NO_TABLE and refusal.values == {'name': name}

    @pytest.mark.parametrize('space', ['SystemProperty', 'RelativeMemory', 'StandardMemory', 'property'])
    def test_a_table_that_is_not_a_property_is_refused(self, space):
        refusal = types_refusal(system300_definition(tables={'GroupAssociationTable': (space, 2, 23)}))

        assert refusal.source == NO_TABLE and refusal.values == {'name': 'GroupAssociationTable'}

    def test_a_resource_without_a_location_is_refused(self):
        definition = system300_definition()
        resource = next(r for r in definition.iter() if r.get('Name') == 'GroupObjectTable')
        resource.remove(next(iter(resource)))

        assert types_refusal(definition).source == NO_TABLE

    def test_the_first_location_of_a_resource_counts(self):
        definition = system300_definition()
        resource = next(r for r in definition.iter() if r.get('Name') == 'GroupObjectTable')
        resource.append(resource[0].__class__(resource[0].tag, {'AddressSpace': 'SystemProperty'}))

        assert table_types(definition)['GroupObjectTable'] == (22, 6)

    @pytest.mark.parametrize('configs, legacy', [(0, False), (0, True), (2, False), (2, True), (3, False)])
    def test_a_definition_needs_exactly_one_current_configuration(self, configs, legacy):
        definition = system300_definition(configs=configs, legacy=legacy)

        assert types_refusal(definition).source == 'System 300 needs exactly one current mask configuration.'

    def test_a_legacy_configuration_next_to_the_current_one_is_ignored(self):
        assert table_types(system300_definition(legacy=True))['GroupAddressTable'] == (18, 2)

    def test_the_resources_of_several_groups_are_all_known(self):
        definition = system300_definition()
        configuration = next(c for c in definition if c.tag.endswith('HawkConfigurationData'))
        group = next(g for g in configuration if g.tag.endswith('Resources'))
        extra = type(group)(group.tag)
        extra.append(next(r for r in group if r.get('Name') == 'GroupObjectTable'))
        group.remove(extra[0])
        configuration.append(extra)

        assert table_types(definition)['GroupObjectTable'] == (22, 6)

    def test_the_declarations_of_several_interface_object_groups_are_all_known(self):
        definition = system300_definition()
        configuration = next(c for c in definition if c.tag.endswith('HawkConfigurationData'))
        group = next(g for g in configuration if g.tag.endswith('InterfaceObjects'))
        extra = type(group)(group.tag)
        extra.append(group[0])
        configuration.append(extra)

        assert table_types(definition)['GroupAddressTable'] == (18, 2)


class TestWithoutNamespace:
    def test_a_mask_file_without_a_namespace_is_read_through_the_local_names(self):
        definition = system300_definition(namespace=False)

        assert '}' not in definition.tag
        assert table_types(definition)['GroupObjectTable'] == (22, 6)


class TestChildren:
    def test_children_are_found_by_their_local_name(self):
        parent = system300_definition()

        assert [c.tag.rsplit('}', 1)[-1] for c in _children(parent, 'HawkConfigurationData')] == [
            'HawkConfigurationData']

    def test_a_missing_node_has_no_children(self):
        assert _children(None, 'Resource') == []

    def test_another_name_is_not_found(self):
        assert _children(system300_definition(), 'Resource') == []


class TestDefinition:
    @pytest.mark.parametrize('identifier', ['MV-0300', 'MV-0300-01000000000000000000',
                                            'MV-0300-01000001000000000000'])
    def test_the_definition_of_the_profile_is_parsed_from_the_active_masks(self, identifier):
        definition = _definition(SimpleNamespace(definition_id=identifier))

        assert definition.get('Id') == identifier


class TestResolve:
    def test_the_live_descriptor_selects_the_profile(self):
        calls = []
        catalog = SimpleNamespace(resolve=lambda mask, **options: calls.append((mask, options)) or 'profile')
        device = Device({(0, 72): PROPERTY_FORMAT})

        assert run(resolve(device, catalog)) == 'profile'
        assert calls == [(0x0300, {'management_descriptor': PROPERTY_FORMAT})]
        assert device.calls == [('property', 0, 72, 1, 1)]

    @pytest.mark.parametrize('answer', [b'', PROPERTY_FORMAT[:9], PROPERTY_FORMAT + b'\x00'], ids=safe_id)
    def test_a_descriptor_that_is_not_ten_bytes_long_is_refused(self, answer):
        catalog = SimpleNamespace(resolve=lambda *args, **options: 'profile')

        with refused(UnsupportedLayout):
            run(resolve(Device({(0, 72): answer}), catalog))

    def test_the_bundled_catalog_resolves_both_descriptors(self):
        from knxplain.devices.masks.catalog import MaskCatalog
        profile = run(resolve(Device({(0, 72): MEMORY_FORMAT}), MaskCatalog()))

        assert profile.definition_id == 'MV-0300-01000000000000000000'


class TestReadProgram:
    def test_the_property_format_reads_the_application_id_at_the_object_of_its_type(self):
        device = Device({**io_list(), (3, 13): APPLICATION})

        assert run(read_program(device, real_profile(0x0300, PROPERTY_FORMAT))) == (3, APPLICATION)

    def test_the_memory_format_reads_the_application_id_at_its_fixed_object(self):
        device = Device({(7, 13): APPLICATION})

        assert run(read_program(device, real_profile(0x0300, MEMORY_FORMAT))) == (7, APPLICATION)

    def test_an_application_id_of_another_length_is_refused(self):
        with refused(UnsupportedLayout):
            run(read_program(Device({(7, 13): b'\x00\x01'}), real_profile(0x0300, MEMORY_FORMAT)))


class TestReadOrder:
    @pytest.mark.parametrize('descriptor', [PROPERTY_FORMAT, MEMORY_FORMAT], ids=safe_id)
    def test_the_order_number_is_read_from_the_device_object(self, descriptor):
        device = Device({(0, 15): b'0123456789'})

        assert run(read_order(device, real_profile(0x0300, descriptor))) == b'0123456789'
        assert device.calls == [('property', 0, 15, 1, 1)]

    def test_an_answer_of_the_wrong_length_is_refused(self):
        with refused(UnsupportedLayout):
            run(read_order(Device({(0, 15): b'01234'}), real_profile(0x0300, PROPERTY_FORMAT)))


class TestReadTablesOfThePropertyFormat:
    def test_the_elements_of_both_tables_are_returned_raw(self):
        assert read(property_device()) == RawTables('property', ADDRESS, ASSOCIATION)

    def test_the_reads_follow_the_load_check_description_counter_elements_and_counter_check(self):
        device = property_device()

        read(device)

        assert [r for r in device.reads if r[0] != 0] == [
            (1, 5, 1, 1, 15), (2, 5, 1, 1, 15), (1, 23, 1, 0, 15), (1, 23, 2, 1, 15), (1, 23, 1, 0, 15),
            (2, 23, 1, 0, 15), (2, 23, 2, 1, 15), (2, 23, 1, 0, 15)]
        assert [call for call in device.calls if call[0] == 'description'] == [('description', 1, 23),
                                                                               ('description', 2, 23)]

    @pytest.mark.parametrize('index', [1, 2])
    def test_a_table_that_is_not_loaded_is_refused(self, index):
        device = property_device(properties={(index, 5): b'\x00'})

        with pytest.raises(DeviceNotLoaded):
            read(device)

    def test_the_tables_are_not_read_before_the_load_check_is_through(self):
        device = property_device(properties={(2, 5): b'\x00'})

        with pytest.raises(DeviceNotLoaded):
            read(device)

        assert not [read for read in device.reads if read[1] == 23]

    def test_empty_tables_give_empty_elements(self):
        device = property_device(b'', b'')

        assert read(device) == RawTables('property', b'', b'')
        assert not [read for read in device.reads if read[1] == 23 and read[3] == 1]

    def test_a_single_empty_table_does_not_skip_the_counter_check_of_the_other(self):
        assert read(property_device(b'', ASSOCIATION)) == RawTables('property', b'', ASSOCIATION)
        assert read(property_device(ADDRESS, b'')) == RawTables('property', ADDRESS, b'')

    @pytest.mark.parametrize('key, found', [
        ((1, 23), description(22, 18, 20)), ((1, 23), description(23, 20, 20)), ((1, 23), description(23, 19, 20)),
        ((2, 23), description(22, 20, 20)), ((2, 23), description(23, 18, 20)), ((2, 23), description(23, 21, 20))],
        ids=safe_id)
    def test_a_description_of_another_property_or_type_is_refused(self, key, found):
        device = property_device()
        device.descriptions[key] = found

        with refused(UnsupportedLayout) as caught:
            read(device)

        assert caught.value.args[0].source == '{name}: wrong property data type.'
        assert caught.value.args[0].values == {'name': 'GroupAddressTable' if key[0] == 1 else 'GroupAssociationTable'}

    def test_the_high_bits_of_the_description_type_are_ignored(self):
        device = property_device()
        device.descriptions[(1, 23)] = description(23, 0x40 | 18, 20)
        device.descriptions[(2, 23)] = description(23, 0x80 | 20, 20)

        assert read(device) == RawTables('property', ADDRESS, ASSOCIATION)

    @pytest.mark.parametrize('width', [1, 3, 5])
    def test_a_counter_of_another_length_is_refused(self, width):
        device = property_device(properties={(1, 23, 0): bytes(width)})

        assert refusal(device) == 'Invalid table counter.'

    @pytest.mark.parametrize('width', [2, 4])
    def test_a_counter_of_two_or_four_bytes_is_accepted(self, width):
        device = property_device(properties={(1, 23, 0): count_of(2, width), (2, 23, 0): count_of(2, width)})

        assert read(device) == RawTables('property', ADDRESS, ASSOCIATION)

    @pytest.mark.parametrize('key, count, limit', [(1, 3, 2), (2, 3, 2), (1, 21, 20)])
    def test_a_counter_above_the_declared_capacity_is_refused(self, key, count, limit):
        device = property_device(properties={(key, 23, 0): count_of(count)})
        device.descriptions[(key, 23)] = description(23, 18 if key == 1 else 20, limit)

        assert refusal(device) == 'The table counter exceeds the declared capacity.'

    def test_a_counter_at_the_declared_capacity_is_accepted(self):
        device = property_device()
        device.descriptions[(1, 23)] = description(23, 18, 2)
        device.descriptions[(2, 23)] = description(23, 20, 2)

        assert read(device) == RawTables('property', ADDRESS, ASSOCIATION)

    def test_the_counter_is_limited_to_4095(self):
        device = property_device(properties={(1, 23, 0): count_of(4096)})
        device.descriptions[(1, 23)] = description(23, 18, 60000)

        assert refusal(device) == 'The table counter exceeds the declared capacity.'

    def test_a_counter_of_4095_is_accepted(self):
        data = bytes(4095 * 2)
        device = property_device(data)
        device.descriptions[(1, 23)] = description(23, 18, 60000)

        assert read(device).address == data

    def test_the_counter_is_read_big_endian(self):
        device = property_device(properties={(1, 23, 0): b'\x02\x00'})

        assert refusal(device) == 'The table counter exceeds the declared capacity.'

    def test_the_element_width_of_each_table_is_checked(self):
        short_address = property_device(properties={(1, 23): lambda count, start: ADDRESS[:3]})
        short_association = property_device(properties={(2, 23): lambda count, start: ASSOCIATION[:6]})

        for device in (short_address, short_association):
            with refused(UnsupportedLayout) as caught:
                read(device)
            assert caught.value.args[0].source == 'Answer length {length} instead of {size}.'

    @pytest.mark.parametrize('key, first', [(1, 2), (2, 2)])
    def test_a_counter_that_changes_while_reading_is_refused(self, key, first):
        device = property_device(properties={(key, 23, 0): [count_of(first), count_of(1)]})

        assert refusal(device) == 'The table counter changed during reading.'

    def test_the_empty_table_counter_is_checked_again(self):
        device = property_device(b'', ASSOCIATION, properties={(1, 23, 0): [count_of(0), count_of(1)]})

        assert refusal(device) == 'The table counter changed during reading.'

    @pytest.mark.parametrize('descriptor', [None, '', '01000002000000000000', '01000000000000000001'])
    def test_a_profile_without_an_assigned_descriptor_is_refused(self, descriptor):
        assert refusal(property_device(), management_descriptor=descriptor) == (
            'System 300 needs an assigned management descriptor.')

    def test_the_element_types_come_from_the_mask_file_of_the_profile(self, monkeypatch):
        from knxplain.devices.masks import registry
        changed = system300_definition(declared={(1, 23): 'PDT_GENERIC_04', (2, 23): 'PDT_GENERIC_04'})
        monkeypatch.setattr(reader, '_definition', lambda profile: changed)
        device = property_device()

        with refused(UnsupportedLayout) as caught:
            read(device)

        assert caught.value.args[0].source == WIDTH
        assert registry.definitions()


class TestReadTablesOfTheMemoryFormat:
    ADDRESS_TABLE = bytes.fromhex('02' '1101' '0a03')
    ASSOCIATION_TABLE = bytes.fromhex('01' '01' '05')

    def device(self, changes=None):
        properties = {
            (1, 5): b'\x01', (6, 5): b'\x01', (1, 23, 0): count_of(5), (6, 23, 0): count_of(3),
            (1, 23): lambda count, start: self.ADDRESS_TABLE, (6, 23): lambda count, start: self.ASSOCIATION_TABLE,
            **(changes or {})}
        return TableDevice(properties)

    def test_the_byte_tables_are_read_from_the_system_properties(self):
        result = read(self.device(), MEMORY_FORMAT)

        assert isinstance(result, ByteTables)
        assert result.decode().links == frozenset({(5, '1/2/3')})
        assert result.decode().own_address == '1.1.1'

    @pytest.mark.parametrize('index', [1, 6])
    def test_a_table_that_is_not_loaded_is_refused(self, index):
        with pytest.raises(DeviceNotLoaded):
            read(self.device({(index, 5): b'\x00'}), MEMORY_FORMAT)

    def test_the_load_state_is_read_before_the_tables(self):
        device = self.device({(6, 5): b'\x00'})

        with pytest.raises(DeviceNotLoaded):
            read(device, MEMORY_FORMAT)

        assert not [r for r in device.reads if r[1] == 23]

    def test_the_memory_format_does_not_read_property_descriptions(self):
        device = self.device()

        read(device, MEMORY_FORMAT)

        assert not [call for call in device.calls if call[0] == 'description']
