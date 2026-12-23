"""The local System 300 rehearsal: load machines at their mask positions and, for the property descriptor, tables
as interface object properties.

Every archive is synthetic (`system7_data`). Nothing here reaches a bus.
"""
import asyncio
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from configuration.conftest import NS, refused
from configuration.image_snapshots import ref
from knxplain.configuration import decoding
from knxplain.downloads.engine import DownloadWorkflow, SimulationError
from knxplain.downloads.runtime import profile_contract
from knxplain.simulation import system300
from knxplain.simulation.adapter.system300 import System300Adapter
from knxplain.simulation.system300 import (TABLE_CAPACITY, System300Device, System300Execution, _location,
                                           fixed_objects, object_types)
from simulation.system7_data import legacy_archive, property_archive, system7_archive


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


def legacy(parameters=()):
    return System300Execution(legacy_archive(), parameters)


def properties(parameters=()):
    return System300Execution(property_archive(), parameters)


def device(context=None):
    model = System300Device(context or properties())
    model.execute({'service': 'Connect'})
    return model


def node(name, *children, **attributes):
    element = ElementTree.Element(f'{{{NS}}}{name}', {key: str(value) for key, value in attributes.items()})
    element.extend(children)
    return element


def resource(name, space, ref_, pid):
    return node('Resource', node('Location', AddressSpace=space, InterfaceObjectRef=ref_, PropertyID=pid),
                Name=name, Access='remote')


def mask_app(*resources):
    configuration = node('HawkConfigurationData', node('Resources', *resources))
    return SimpleNamespace(mask_definition=node('MaskVersion', configuration))


class TestFixedObjects:
    def objects(self, monkeypatch, locations):
        monkeypatch.setattr(system300, 'lsm_locations', lambda app: locations)
        return fixed_objects(None)

    def test_system_property_positions_give_the_device_object_of_each_lsm(self, monkeypatch):
        found = self.objects(monkeypatch, {1: ('SystemProperty', 1), 3: ('SystemProperty', 7)})

        assert found == {1: 1, 3: 7}

    @pytest.mark.parametrize('locations', [
        lambda: {}, lambda: {1: ('Property', 1)},
        lambda: {1: ('SystemProperty', 1), 2: ('Property', 2)}])
    def test_other_positions_have_no_fixed_objects(self, monkeypatch, locations):
        assert self.objects(monkeypatch, locations()) == {}


class TestLocation:
    def test_space_reference_and_property(self):
        app = mask_app(resource('A', 'Property', 3, 5))

        assert _location(app, 'A') == ('Property', 3, 5)

    @pytest.mark.parametrize('resources', [
        lambda: (), lambda: (node('Resource', Name='A', Access='remote'),)])
    def test_a_missing_resource_or_location_is_refused(self, resources):
        with refused(SimulationError) as caught:
            _location(mask_app(*resources()), 'A')

        assert caught.value.args[0].source == 'System 300 resource {name} is missing in the mask file.'


class TestObjectTypes:
    def test_legacy_objects_take_the_lsm_number_as_their_type(self):
        app = legacy().source()[0]

        assert object_types(app, {}) == {0: 0, 1: 1, 6: 2, 7: 3}

    def types(self, records, application=3):
        app = properties().source()[0]
        return object_types(app, {'application_object': application, 'table_properties': records})

    def test_property_objects_come_from_the_capture(self):
        records = [{'object_index': 4, 'object_type': 1}, {'object_index': 5, 'object_type': 9},
                   {'object_index': 4, 'object_type': 1}]

        assert self.types(records, application=8) == {0: 0, 8: 3, 4: 1, 5: 9}

    def test_two_types_of_one_object_are_refused(self):
        with refused(SimulationError) as caught:
            self.types([{'object_index': 3, 'object_type': 1}])

        assert caught.value.args[0].source == 'Contradicting object types in the capture'


class TestExecution:
    def test_the_family_settings(self):
        context = legacy()

        assert context.MODEL == 'PropertyBased'
        assert context.memory_mapped is False and context.device_control is True
        assert context.native_profile_kind == 'system300_property_lsms'
        assert context.local_types() == (System300Device, (System300Adapter,))

    def test_an_archive_of_another_model_is_refused(self):
        with pytest.raises(ValueError):
            System300Execution(system7_archive()).source()

    @pytest.mark.parametrize(('locations', 'storage'), [({}, 'memory'), ({1: ('SystemProperty', 1)}, None),
                                                        ({1: ('SystemProperty', 1)}, 'other')],
                             ids=['no-controls', 'no-tables', 'unknown-storage'])
    def test_the_descriptor_needs_controls_and_tables(self, monkeypatch, locations, storage):
        monkeypatch.setattr(system300, 'lsm_locations', lambda app: locations)
        monkeypatch.setattr(system300, 'table_storage', lambda app: storage)

        with refused() as caught:
            legacy().check_controls(None)

        assert caught.value.args[0].source == 'System 300 expects PID 5 load controls and tables of the ' \
                                              'management descriptor.'

    @pytest.mark.parametrize('storage', ['memory', 'property'])
    def test_both_table_storages_pass(self, monkeypatch, storage):
        monkeypatch.setattr(system300, 'lsm_locations', lambda app: {1: ('SystemProperty', 1)})
        monkeypatch.setattr(system300, 'table_storage', lambda app: storage)

        assert legacy().check_controls(None) is None

    def test_the_contract_is_the_profile_contract_of_the_candidate(self):
        context = legacy()

        assert context.contract() == profile_contract(context.source()[0], context.candidate())

    def test_legacy_objects_are_fixed_by_the_mask_file(self):
        engine = SimpleNamespace(contract={'types': {3: 3, 1: 1}})

        assert asyncio.run(legacy().discover_objects(engine)) == {3: 7, 1: 1}

    def test_a_contract_object_without_fixed_position_is_refused(self):
        engine = SimpleNamespace(contract={'types': {1: 1, 4: 4}})

        with refused(SimulationError) as caught:
            asyncio.run(legacy().discover_objects(engine))

        assert caught.value.args[0].source == 'System 300 object without a fixed mask position'

    def test_type_addressed_objects_come_from_the_io_list(self):
        async def mapping():
            return {1: 4}

        engine = SimpleNamespace(io_list_mapping=mapping)

        assert asyncio.run(properties().discover_objects(engine)) == {1: 4}


def table(count, data):
    return {'group_object_table': {'count': count, 'data_hex': data}}


class TestGroupObjectCheck:
    @pytest.mark.parametrize(('snapshot', 'expected'), [
        ({}, {}), ({'group_object_table': None}, {}), (table(1, 'aa'), {'group_object_table': {
            'count': 1, 'data_hex': 'aa', 'sha256': 'other'}})])
    def test_the_same_table_passes(self, snapshot, expected):
        assert properties().check_group_objects(snapshot, expected) is None

    @pytest.mark.parametrize(('snapshot', 'expected'), [
        (table(1, 'aa'), table(2, 'aa')), (table(1, 'aa'), table(1, 'ab')), ({}, table(1, 'aa'))])
    def test_a_changed_table_is_refused(self, snapshot, expected):
        with refused() as caught:
            properties().check_group_objects(snapshot, expected)

        assert caught.value.args[0].source == 'The group object table changed.'


class TestDeviceStart:
    def test_the_legacy_machines_sit_at_their_mask_objects(self):
        model = System300Device(legacy())

        assert model.lsms == {1: 1, 2: 6, 3: 7} and model.states == {1: 1, 6: 1, 7: 1}
        assert model.application == 7
        assert model.tables == {} and model.owners == {}
        assert model.memory_tables == {(1, 23): 0x4000, (6, 23): 0x4040}

    def test_the_property_machines_are_resolved_by_object_type(self):
        model = System300Device(properties())

        assert model.object_types == {0: 0, 3: 3, 1: 1, 2: 2, 4: 9}
        assert model.lsms == {1: 1, 2: 2, 3: 3} and model.states == {1: 1, 2: 1, 3: 1}
        assert model.application == 3 and model.memory_tables == {}

    def test_the_tables_have_the_types_of_the_mask_file_and_their_owners(self):
        model = System300Device(properties())

        assert model.tables == {
            (1, 23): [18, 2, bytearray.fromhex('110508010802')],
            (2, 23): [20, 4, bytearray.fromhex('0001000100020002')],
            (4, 51): [22, 6, bytearray(12)]}
        assert model.owners == {(1, 23): 1, (2, 23): 2, (4, 51): 3}

    def test_the_management_descriptor_of_the_mask_file(self):
        app = properties().source()[0]

        assert System300Device(properties()).descriptor == bytes.fromhex(app.mask_definition.get('MgmtDescriptor01'))

    def test_an_object_type_must_be_unique(self):
        model = System300Device(properties())

        assert model._index(None, 'Property', 9) == 4
        assert model._index(None, 'SystemProperty', 9) == 9
        model.object_types[5] = 9
        for kind in (9, 7):
            with refused(SimulationError) as caught:
                model._index(None, 'Property', kind)
            assert caught.value.args[0].source == 'System 300 object type is not unique'

    def test_the_tables_of_a_capture_without_group_objects(self):
        model = System300Device(properties())
        app = properties().source()[0]
        snapshot = {'tables': {'address_hex': '01', 'association_hex': '02'},
                    'table_properties': [{'object_index': 8, 'property_id': 23, 'resource': 'GroupAddressTable'}]}

        tables, owners = model._property_tables(app, snapshot)

        assert tables == {(8, 23): [18, 2, bytearray(b'\x01')]} and owners == {(8, 23): 3}

    def test_a_byte_table_needs_a_fixed_object_position(self, monkeypatch):
        model = System300Device(legacy())
        monkeypatch.setattr(system300, '_location', lambda app, name: ('Property', 1, 23))

        with refused(SimulationError) as caught:
            model._memory_tables(None, {'tables': {'address_location': 1, 'association_location': 2}})

        assert caught.value.args[0].source == 'System 300 byte table without a fixed object position'


def described(model, obj, pid):
    return model.execute({'service': 'Description', 'object_index': obj, 'property_id': pid})


def read(model, obj, pid, start=1, count=1):
    return model.execute({'service': 'ReadProperty', 'object_index': obj, 'property_id': pid, 'start_index': start,
                          'count': count})


class TestProperties:
    def test_the_object_types(self):
        model = device()

        assert read(model, 4, 1) == b'\x00\x09' and read(model, 0, 1) == b'\x00\x00'
        assert described(model, 4, 1) == bytes([4, 1, 1, 4, 0, 1, 0xff])

    def test_pid_1_of_an_unknown_object_is_the_object_index(self):
        assert read(device(), 9, 1) == b'\x00\x09'

    def test_the_io_list_of_the_property_descriptor(self):
        model = device()

        assert read(model, 0, 71, 1, 5) == bytes.fromhex('00000001000200030009')
        assert described(model, 0, 71) == bytes([0, 71, 1, 4, 0, 5, 0xff])

    def test_an_io_list_with_gaps_is_refused(self):
        model = device()
        model.object_types[6] = 1

        with refused(SimulationError) as caught:
            read(model, 0, 71)

        assert caught.value.args[0].source == 'IO list: the captured object indexes have gaps'

    def test_the_legacy_descriptor_keeps_the_system_7_io_list(self):
        model = device(legacy())

        assert read(model, 0, 71, 1, 4) == bytes.fromhex('0000000100020003')

    def test_the_management_descriptor(self):
        model = device()

        assert read(model, 0, 72) == model.descriptor
        assert described(model, 0, 72) == bytes([0, 72, 1, 26, 0, 1, 0xff])

    def test_the_program_is_pid_13_of_the_application_object_only(self):
        model = device(legacy())

        assert read(model, 7, 13) == bytes.fromhex('008300b00b')
        assert described(model, 7, 13) == bytes([7, 13, 1, 21, 0, 1, 0xff])
        with refused():
            read(model, 3, 13)

    def test_a_property_table(self):
        model = device()

        assert read(model, 1, 23, 0) == b'\x00\x03'
        assert read(model, 1, 23, 2, 2) == bytes.fromhex('08010802')
        assert described(model, 1, 23) == bytes([1, 23, 1, 0x80 | 18, 0x0f, 0xff, 0xff])
        assert TABLE_CAPACITY == 0xfff

    @pytest.mark.parametrize(('start', 'count'), [(1, 0), (1, 4), (3, 2), (4, 1)])
    def test_a_table_read_outside_the_elements_is_refused(self, start, count):
        with refused(SimulationError) as caught:
            read(device(), 1, 23, start, count)

        assert caught.value.args[0].source == 'Table property read outside the element count'

    def test_the_last_element_and_the_whole_table_can_be_read(self):
        model = device()

        assert read(model, 1, 23, 3, 1) == b'\x08\x02'
        assert read(model, 1, 23, 1, 3) == bytes.fromhex('110508010802')

    def test_a_legacy_byte_table_is_the_count_and_the_entries_of_the_memory(self):
        model = device(legacy())

        assert read(model, 1, 23, 1, 7) == bytes.fromhex('03110508010802')
        assert described(model, 6, 23) == bytes([6, 23, 1, 2, 0, 5, 0xff])
        model.memory.memory[0x4040] = 1
        assert read(model, 6, 23, 0) == b'\x00\x03'

    def test_the_load_state_and_other_properties_come_from_the_system_7_model(self):
        model = device(legacy())

        assert read(model, 6, 5) == b'\x01'
        assert described(model, 6, 5)[3] == 0x80 and described(model, 6, 1)[3] == 4
        assert described(model, 7, 13)[3] == 21

    def test_only_tables_and_load_controls_are_writable(self):
        model = device()

        assert [model._writable(*key) for key in [(1, 23), (3, 5), (1, 1), (3, 23)]] == [True, True, False, False]


def write_table(model, obj=1, pid=23, start=1, data=b'\x11\x07', count=None):
    return model.execute({'service': 'WriteProperty', 'object_index': obj, 'property_id': pid, 'start_index': start,
                          'count': len(data) // 2 if count is None else count, 'data': data})


def loading(*objects):
    model = device()
    for obj in objects:
        model.states[obj] = 2
    return model


class TestTableWrites:
    def test_a_write_returns_the_bytes_and_cuts_the_table_behind_them(self):
        model = loading(1)

        assert write_table(model, start=2) == b'\x11\x07'
        assert model.tables[1, 23][2] == bytearray.fromhex('11051107')

    def test_an_element_can_follow_the_last_one(self):
        model = loading(1)

        write_table(model, start=4)

        assert model.tables[1, 23][2] == bytearray.fromhex('1105080108021107')

    def test_the_first_element(self):
        model = loading(1)

        write_table(model, start=1, data=bytes(4))

        assert model.tables[1, 23][2] == bytearray(4)

    def test_the_data_may_be_a_byte_array(self):
        assert type(write_table(loading(1), data=bytearray(2))) is bytes

    @pytest.mark.parametrize(('start', 'data', 'count'), [
        (0, b'\x00\x00', 1), (5, b'\x00\x00', 1), (1, b'\x00', 1), (1, b'\x00\x00', 2), (1, b'\x00' * 3, 1)],
        ids=['before', 'gap', 'short', 'count', 'long'])
    def test_an_invalid_write_is_refused(self, start, data, count):
        model = loading(1)

        with refused(SimulationError) as caught:
            write_table(model, start=start, data=data, count=count)

        assert caught.value.args[0].source == 'Invalid System 300 table write'
        assert len(model.tables[1, 23][2]) == 6

    @pytest.mark.parametrize('state', [0, 1])
    def test_the_owning_machine_must_be_loading(self, state):
        model = loading(2)
        model.states[1] = state

        with refused(SimulationError) as caught:
            write_table(model)

        assert caught.value.args[0].source == 'System 300 table write outside the load state Loading'

    def test_the_object_table_belongs_to_the_application(self):
        model = loading(3)

        assert write_table(model, obj=4, pid=51, data=bytes(6), count=1) == bytes(6)

    def test_a_write_needs_a_connection(self):
        model = loading(1)
        model.connected = False

        with pytest.raises(SimulationError):
            write_table(model)

    def test_a_write_of_another_property_is_a_load_event(self):
        model = device()

        state = model.execute({'service': 'WriteProperty', 'object_index': 2, 'property_id': 5,
                               'data': bytes([4]) + bytes(9)})

        assert state == b'\x00' and model.states[2] == 0

    def test_a_request_without_object_is_no_table_write(self):
        with pytest.raises(KeyError):
            device().execute({'service': 'WriteProperty'})


class TestUnload:
    def command(self, model, obj, command):
        model.execute({'service': 'LoadEvent', 'object_index': obj, 'property_id': 5,
                       'data': bytes([command]) + bytes(9)})

    def lengths(self, model):
        return {key[0]: len(value[2]) for key, value in model.tables.items()}

    def test_unload_empties_the_tables_of_that_machine(self):
        model = device()

        self.command(model, 1, 4)

        assert self.lengths(model) == {1: 0, 2: 8, 4: 12}
        self.command(model, 3, 4)
        assert self.lengths(model) == {1: 0, 2: 8, 4: 0}

    def test_other_commands_keep_the_tables(self):
        model = device()
        model.states[1] = 0

        self.command(model, 1, 1)
        self.command(model, 1, 2)

        assert self.lengths(model) == {1: 6, 2: 8, 4: 12}


class TestDownload:
    def download(self, context):
        model = System300Device(context)
        engine = DownloadWorkflow(context.candidate(), System300Adapter(model), .25, contract=context.contract(),
                                  archive_context=context)
        return model, asyncio.run(engine.run())

    def test_the_legacy_download_succeeds_and_changes_the_parameter(self):
        model, report = self.download(legacy(((ref('byte'), '42'),)))

        assert report['success'], report.get('error')
        assert model.memory.memory[0x100] == 42 and model.states == {1: 1, 6: 1, 7: 1}

    def test_the_property_descriptor_unloads_and_loads_its_machines(self):
        model, report = self.download(properties())

        assert report['success'], report.get('error')
        assert model.states == {1: 1, 2: 1, 3: 1}
        assert all(value[2] == bytearray() for value in model.tables.values())


class TestAdapter:
    def test_only_the_local_model_is_accepted(self):
        with pytest.raises(SimulationError):
            System300Adapter(SimpleNamespace())

    def test_the_adapter_holds_the_device(self):
        model = System300Device(properties())

        assert System300Adapter(model).device is model
