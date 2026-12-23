"""The virtual product, its persistent device, the capability to execute it and the local journey."""
import asyncio
import binascii
import copy
import hashlib
import io
import json
import zipfile
from dataclasses import replace

import pytest
from xknx.telegram import apci

from configuration.conftest import refused
from knxplain.configuration import image as image_module
from knxplain.configuration import reader as reader_module
from knxplain.configuration.archive import verify_archive
from knxplain.downloads.engine import SimulationError
from knxplain.simulation import virtual_device as vd
from knxplain.simulation.adapter.virtual_cemi import VirtualCemiAdapter
from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter
from knxplain.simulation.virtual_transport import VirtualCemiLink
from simulation.virtual_data import copied, device, execute, plain_id, prepared, session

UNLOAD = bytes([4]) + bytes(9)
LOAD = bytes([1]) + bytes(9)
COMPLETE = bytes([2]) + bytes(9)


def allocate(size, head=b'\x03\x0b', tail=bytes(4)):
    return head + size.to_bytes(4, 'big') + tail


def read(obj, pid, start=1, count=1):
    return {'service': 'ReadProperty', 'object_index': obj, 'property_id': pid, 'start_index': start, 'count': count}


def event(obj, data):
    return {'service': 'LoadEvent', 'object_index': obj, 'property_id': 5, 'start_index': 1, 'count': 1, 'data': data}


def write_property(obj=0, pid=14, data=b'\x04'):
    return {'service': 'WriteProperty', 'object_index': obj, 'property_id': pid, 'start_index': 1, 'count': 1,
            'data': data}


def memory_read(address, count):
    return {'service': 'MemoryRead', 'address': address, 'count': count}


def memory_write(address, data, count=None):
    return {'service': 'MemoryWrite', 'address': address, 'count': len(data) if count is None else count, 'data': data}


class TestFixtureProduct:
    def test_checksum_matches_the_ccitt_false_reference(self):
        data = bytes(range(256)) + b'123456789'
        assert vd.model_crc16(b'123456789') == 0x29B1
        assert vd.model_crc16(data) == binascii.crc_hqx(data, 0xffff)
        assert vd.model_crc16(b'') == 0xffff

    def test_product_is_deterministic_and_matches_the_declared_profile(self):
        assert hashlib.sha256(vd.product_bytes()).hexdigest() == vd.PROFILE

    def test_application_comes_with_its_product_and_digest(self):
        app, raw, sha = vd.fixture_application()
        assert app.id == vd.APPLICATION and raw == vd.product_bytes() and sha == vd.PROFILE

    def test_contract_names_the_tables_and_their_properties(self):
        contract = vd.virtual_contract()
        assert contract == {
            'types': {1: 1, 2: 2, 3: 9, 4: 3}, 'lsms': [1, 2, 3, 4],
            'properties': {(obj, pid): {'pdt': pdt, 'width': width} for obj in (1, 2, 3, 4)
                           for pid, pdt, width in ((1, 4, 2), (5, 0, 1), (7, 9, 4))},
            'master_data_sha256': vd.fixture_application()[0].master_data_sha256}


class TestPersistentState:
    def test_a_new_file_holds_the_loaded_initial_state(self, tmp_path):
        model = vd.VirtualDevice(str(tmp_path / 'deep' / 'er' / 'device.json'))
        state = dict(model.state)
        epoch = state.pop('epoch')
        assert len(epoch) == 32 and int(epoch, 16) >= 0
        assert state == {
            'format': 'knxplain-virtual-device', 'version': 1, 'simulation_only': True,
            'profile_sha256': vd.PROFILE, 'address': '15.15.250', 'raw_hex': 'a5fffedeadbeef0123456789',
            'load_state': 1, 'allocated': True, 'model_restarts': 0, 'revision': 0,
            'table_regions': {
                '1': {'raw_hex': '00010901cafe', 'load_state': 1, 'allocated': True},
                '2': {'raw_hex': '000100010001aabbccdd', 'load_state': 1, 'allocated': True},
                '3': {'raw_hex': '00010080', 'load_state': 1, 'allocated': True}}}
        assert model.path.read_text() == json.dumps(model.state, sort_keys=True) + '\n'
        assert (model.owner, model.calls, model.session_count, model.control) == (None, [], 0, 0)
        assert model.lease.name == 'device.json.session'
        assert model.raw == bytes.fromhex('a5fffedeadbeef0123456789')

    def test_reopening_loads_the_stored_bytes(self, tmp_path):
        first = device(tmp_path)
        first.state['raw_hex'] = '00' * 12
        first._save()
        again = device(tmp_path)
        assert again.raw == bytes(12) and again.state['epoch'] == first.state['epoch']
        assert sorted(p.name for p in tmp_path.iterdir()) == ['device.json']
        assert first.path.read_text() == json.dumps(first.state, sort_keys=True) + '\n'

    @pytest.mark.parametrize('change', [
        lambda s: s.update(load_state=0), lambda s: s.update(load_state=2), lambda s: s.update(revision=7),
        lambda s: s.update(allocated=False), lambda s: s['table_regions']['1'].update(raw_hex='0002' + '00' * 4),
        lambda s: s['table_regions']['2'].update(raw_hex='0002' + '00' * 8, load_state=0, allocated=False),
        lambda s: s['table_regions']['3'].update(raw_hex='0001' + '00' * 2, load_state=2),
    ], ids=['unloaded', 'loading', 'revision', 'free', 'full-address', 'full-association', 'full-objects'])
    def test_valid_states_are_accepted(self, tmp_path, change):
        model = device(tmp_path)
        change(model.state)
        model._save()
        assert device(tmp_path).state == model.state

    @pytest.mark.parametrize('change', [
        lambda s: s.update(format='x'), lambda s: s.update(version=2), lambda s: s.update(simulation_only=1),
        lambda s: s.update(profile_sha256='0' * 64), lambda s: s.update(address='1.1.1'),
        lambda s: s.update(raw_hex='00' * 11), lambda s: s.update(raw_hex='00' * 13),
        lambda s: s.update(load_state=3), lambda s: s.update(allocated=1), lambda s: s.update(revision='0'),
        lambda s: s.update(revision=-1), lambda s: s.update(epoch=['a'] * 32), lambda s: s.update(epoch='a' * 31),
        lambda s: s.update(epoch='a' * 33), lambda s: s['table_regions'].pop('3'),
        lambda s: s['table_regions'].update({'4': {}}),
        lambda s: s['table_regions']['1'].update(raw_hex='00' * 5),
        lambda s: s['table_regions']['1'].update(raw_hex='0003' + '00' * 4),
        lambda s: s['table_regions']['2'].update(raw_hex='0003' + '00' * 8),
        lambda s: s['table_regions']['3'].update(raw_hex='0002' + '00' * 2),
        lambda s: s['table_regions']['2'].update(load_state=3),
        lambda s: s['table_regions']['3'].update(allocated=0),
    ], ids=['format', 'version', 'not-simulation', 'profile', 'address', 'short', 'long', 'load-state',
            'allocated-int', 'revision-text', 'revision-negative', 'epoch-list', 'epoch-short', 'epoch-long',
            'region-missing', 'region-extra', 'table-length', 'address-count', 'association-count',
            'object-count', 'table-load-state', 'table-allocated-int'])
    def test_a_damaged_file_is_refused(self, tmp_path, change):
        model = device(tmp_path)
        change(model.state)
        model._save()
        with pytest.raises(SimulationError):
            device(tmp_path)

    def test_regions_are_the_parameter_block_and_three_tables(self, tmp_path):
        model = device(tmp_path)
        assert model.region(4) is model.state
        assert [model.region(o) for o in (1, 2, 3)] == [model.state['table_regions'][k] for k in '123']
        for unknown in (0, 5):
            with pytest.raises(SimulationError):
                model.region(unknown)


class TestSessions:
    def test_a_session_takes_the_lease_and_releases_it(self, tmp_path):
        model = device(tmp_path)
        model.control = 4
        owner = object()
        model.connect(owner)
        assert model.owner is owner and model.lease.read_text() == 'virtual session\n'
        assert (model.control, model.session_count) == (0, 1)
        model.control = 4
        model.disconnect(object())
        assert model.owner is owner and model.lease.exists() and model.control == 4
        model.disconnect(owner)
        assert model.owner is None and not model.lease.exists() and model.control == 0
        model.connect(owner)
        assert model.session_count == 2

    def test_a_session_needs_an_owner_and_is_exclusive(self, tmp_path):
        model = device(tmp_path)
        with pytest.raises(SimulationError):
            model.connect(None)
        assert not model.lease.exists()
        with session(model):
            with pytest.raises(SimulationError):
                model.connect(object())
            with pytest.raises(FileExistsError):
                device(tmp_path).connect(object())

    def test_connecting_reloads_the_file_and_releases_the_lease_on_damage(self, tmp_path):
        model, other = device(tmp_path), device(tmp_path)
        other.state['raw_hex'] = '11' * 12
        other._save()
        with session(model):
            assert model.raw == bytes([17]) * 12
        model.path.write_text('{}')
        with pytest.raises(SimulationError):
            model.connect(object())
        assert model.owner is None and not model.lease.exists()

    def test_reset_restores_the_initial_bytes_under_a_new_epoch(self, tmp_path):
        model = device(tmp_path)
        initial = copy.deepcopy(model.state)
        model.state.update(raw_hex='00' * 12, load_state=0, allocated=False, model_restarts=3, revision=9)
        model.state['table_regions']['1']['load_state'] = 0
        model._save()
        model.reset()
        state = device(tmp_path).state
        assert state.pop('epoch') != initial.pop('epoch')
        assert state == initial and model.owner is None and not model.lease.exists()
        with session(model), pytest.raises(SimulationError):
            model.reset()


class TestDescriptions:
    @pytest.mark.parametrize('obj,pid,pdt,writable,count', [
        (0, 1, 4, False, 1), (0, 71, 4, False, 5), (0, 14, 51, True, 1), (0, 56, 4, False, 1),
        (1, 5, 0, True, 1), (4, 5, 0, True, 1), (1, 7, 9, False, 1), (4, 7, 9, False, 1),
        (1, 23, 4, False, 2), (2, 23, 20, False, 2), (3, 23, 18, False, 1), (4, 13, 21, False, 1),
    ])
    def test_declared_properties(self, tmp_path, obj, pid, pdt, writable, count):
        model = device(tmp_path)
        d = model.description(obj, pid)
        assert (d.object_index, d.property_id, d.property_index, d.pdt, d.writable, d.max_count, d.read_level,
                d.write_level) == (obj, pid, 1, pdt, writable, count, 15, 15)
        assert model.knows(obj, pid) is True

    @pytest.mark.parametrize('obj,pid', [(5, 1), (0, 5), (0, 7), (1, 99), (4, 23)])
    def test_absent_properties(self, tmp_path, obj, pid):
        model = device(tmp_path)
        assert model.knows(obj, pid) is False
        with pytest.raises(SimulationError):
            model.description(obj, pid)


class TestDispatch:
    def test_requests_need_the_active_session(self, tmp_path):
        model = device(tmp_path)
        with pytest.raises(SimulationError):
            model.dispatch({'service': 'Identity'}, None)
        with session(model) as owner:
            with pytest.raises(SimulationError):
                model.dispatch({'service': 'Identity'}, object())
            assert model.dispatch({'service': 'Identity'}, owner) == bytes.fromhex('07b0fffa000101')

    def test_every_request_is_recorded_as_a_copy(self, tmp_path):
        model, request = device(tmp_path), {'service': 'Identity', 'extra': [1]}
        with session(model) as owner:
            model.dispatch(request, owner)
        request['extra'].append(2)
        assert model.calls == [{'service': 'Identity', 'extra': [1]}]

    def test_an_unknown_service_is_refused(self, tmp_path):
        model = device(tmp_path)
        with session(model) as owner, refused():
            model.dispatch({'service': 'SecurityModeRead'}, owner)

    @pytest.mark.parametrize('obj,pid,answer', [
        (0, 71, '004701040005ff'), (1, 5, '010501800001ff'), (0, 14, '000e01b30001ff'),
    ])
    def test_description_bytes(self, tmp_path, obj, pid, answer):
        model = device(tmp_path)
        with session(model) as owner:
            raw = model.dispatch({'service': 'Description', 'object_index': obj, 'property_id': pid}, owner)
        assert raw.hex() == answer

    @pytest.mark.parametrize('request_,answer', [
        (read(0, 1), '0000'), (read(1, 1), '0001'), (read(2, 1), '0002'), (read(3, 1), '0009'),
        (read(4, 1), '0003'), (read(1, 5), '01'), (read(1, 7), '00003000'), (read(2, 7), '00003100'),
        (read(3, 7), '00003200'), (read(4, 7), '00002000'), (read(4, 13), 'fffa000101'),
        (read(0, 71, 1, 5), '00000001000200090003'), (read(0, 71, 2, 2), '00010002'), (read(0, 71, 5, 1), '0003'),
        (read(0, 71, 0, 1), '0005'), (read(0, 14), '00'), (read(0, 56), '000f'), (read(1, 23), '0901'),
        (read(2, 23), '00010001'), (read(3, 23), '0080'), (read(1, 23, 0), '0001'),
    ], ids=plain_id)
    def test_property_values(self, tmp_path, request_, answer):
        model = device(tmp_path)
        with session(model) as owner:
            assert model.dispatch(request_, owner).hex() == answer

    @pytest.mark.parametrize('request_', [
        read(1, 23, 2, 1), read(0, 71, 0, 2), read(0, 71, 1, 6), read(0, 71, 6, 1), read(1, 1, 1, 2),
        write_property(data=b'\x01'), write_property(data=b'\x04\x00'), write_property(1, 5, b'\x04'),
        write_property(0, 56, b'\x04'), event(0, UNLOAD) | {'property_id': 14}, event(1, UNLOAD[:9]),
        event(1, UNLOAD + b'\x00'), event(1, LOAD), event(1, allocate(6)), event(1, COMPLETE),
        event(1, UNLOAD) | {'property_id': 7},
    ], ids=plain_id)
    def test_refused_property_requests_change_nothing(self, tmp_path, request_):
        model = device(tmp_path)
        stored = model.path.read_text()
        with session(model) as owner, pytest.raises(ValueError):
            model.dispatch(request_, owner)
        assert model.path.read_text() == stored

    def test_the_device_control_property_is_session_state(self, tmp_path):
        model = device(tmp_path)
        with session(model) as owner:
            assert model.dispatch(write_property(data=b'\x04'), owner) == b'\x04'
            assert model.dispatch(read(0, 14), owner) == b'\x04'
            assert model.dispatch(write_property(data=b'\x00'), owner) == b'\x00'
            assert model.control == 0

    def test_load_events_walk_the_load_states_and_are_stored(self, tmp_path):
        model = device(tmp_path)
        with session(model) as owner:
            def send(data):
                answer = model.dispatch(event(1, data), owner)
                stored = json.loads(model.path.read_text())['table_regions']['1']
                return answer, stored['load_state'], stored['allocated']
            assert send(UNLOAD) == (b'\x00', 0, False)
            assert model.dispatch(read(1, 7), owner) == bytes(4)
            with pytest.raises(SimulationError):
                model.dispatch(memory_read(0x3000, 1), owner)
            assert send(LOAD) == (b'\x02', 2, False)
            with pytest.raises(SimulationError):
                send(COMPLETE)
            assert send(allocate(6)) == (b'\x02', 2, True)
            assert send(COMPLETE) == (b'\x01', 1, True)

    @pytest.mark.parametrize('data', [allocate(5), allocate(7), allocate(6 + 0x1000000), allocate(6, head=b'\x03\x00'),
                                      allocate(6, tail=b'\x00\x00\x00\x01')], ids=plain_id)
    def test_only_the_exact_allocation_is_accepted(self, tmp_path, data):
        model = device(tmp_path)
        with session(model) as owner:
            model.dispatch(event(1, UNLOAD), owner)
            model.dispatch(event(1, LOAD), owner)
            with pytest.raises(SimulationError):
                model.dispatch(event(1, data), owner)
            assert model.region(1)['allocated'] is False

    @pytest.mark.parametrize('state', [0, 1])
    def test_allocation_needs_the_loading_state(self, tmp_path, state):
        model = device(tmp_path)
        model.state['table_regions']['1']['load_state'] = state
        model._save()
        with session(model) as owner, pytest.raises(SimulationError):
            model.dispatch(event(1, allocate(6)), owner)

    def test_an_unknown_load_command_is_refused(self, tmp_path):
        model = device(tmp_path)
        with session(model) as owner, refused():
            model.dispatch(event(1, bytes([5]) + bytes(9)), owner)

    def test_restart_counts_and_ends_the_session(self, tmp_path):
        model = device(tmp_path)
        with session(model) as owner:
            assert model.dispatch({'service': 'Restart'}, owner) == b''
            assert model.owner is None and not model.lease.exists()
        assert device(tmp_path).state['model_restarts'] == 1
        with session(model) as owner:
            model.dispatch({'service': 'Restart'}, owner)
        assert device(tmp_path).state['model_restarts'] == 2

    @pytest.mark.parametrize('obj', [1, 2, 3, 4])
    def test_restart_waits_for_every_region(self, tmp_path, obj):
        model = device(tmp_path)
        model.region(obj)['load_state'] = 2
        model._save()
        with session(model) as owner, pytest.raises(SimulationError):
            model.dispatch({'service': 'Restart'}, owner)
        assert model.state['model_restarts'] == 0


class TestMemory:
    @pytest.mark.parametrize('address,count,answer', [
        (0x2000, 12, 'a5fffedeadbeef0123456789'), (0x2001, 2, 'fffe'), (0x200b, 1, '89'),
        (0x3000, 6, '00010901cafe'), (0x3103, 1, '01'), (0x3200, 4, '00010080'),
    ])
    def test_reads_inside_an_allocation(self, tmp_path, address, count, answer):
        model = device(tmp_path)
        with session(model) as owner:
            assert model.dispatch(memory_read(address, count), owner).hex() == answer

    @pytest.mark.parametrize('request_', [
        memory_read(0x1fff, 1), memory_read(0x200c, 1), memory_read(0x200b, 2), memory_read(0x2000, 0),
        {'service': 'UserMemoryRead', 'address': 0x2000, 'count': 1},
        memory_write(0x2000, b'\x00'), {'service': 'UserMemoryWrite', 'address': 0x2000, 'count': 1, 'data': b'0'},
    ], ids=plain_id)
    def test_refused_memory_requests(self, tmp_path, request_):
        model = device(tmp_path)
        with session(model) as owner, pytest.raises(SimulationError):
            model.dispatch(request_, owner)

    @pytest.mark.parametrize('control,answer', [(0, b''), (4, b'\x11\x22')], ids=plain_id)
    def test_a_write_while_loading_is_stored_and_counted(self, tmp_path, control, answer):
        model = device(tmp_path)
        with session(model) as owner:
            model.dispatch(event(4, UNLOAD), owner)
            model.dispatch(event(4, LOAD), owner)
            model.dispatch(event(4, allocate(12)), owner)
            model.control = control
            assert model.dispatch(memory_write(0x2001, b'\x11\x22'), owner) == answer
            with pytest.raises(SimulationError):
                model.dispatch(memory_write(0x2000, b'\x11', count=2), owner)
        stored = device(tmp_path).state
        assert stored['raw_hex'] == 'a51122deadbeef0123456789' and stored['revision'] == 1
        with session(model) as owner:
            model.dispatch(memory_write(0x2000, b'\x00'), owner)
        assert model.state['revision'] == 2


class TestReadConnection:
    def ask(self, model, payload):
        async def run():
            async with model.connection('15.15.250') as connection:
                return (await connection.request(payload, expected=None)).payload
        return asyncio.run(run())

    def test_device_descriptor(self, tmp_path):
        answer = self.ask(device(tmp_path), apci.DeviceDescriptorRead(descriptor=0))
        assert (answer.descriptor, answer.value) == (0, 0x07B0)

    def test_memory(self, tmp_path):
        answer = self.ask(device(tmp_path), apci.MemoryRead(address=0x2001, count=2))
        assert (answer.address, answer.data) == (0x2001, b'\xff\xfe')

    def test_property_description(self, tmp_path):
        payload = apci.PropertyDescriptionRead(object_index=0, property_id=71, property_index=0)
        answer = self.ask(device(tmp_path), payload)
        assert (answer.object_index, answer.property_id, answer.type_, answer.max_count) == (0, 71, 4, 5)

    def test_property_value(self, tmp_path):
        payload = apci.PropertyValueRead(object_index=0, property_id=71, start_index=2, count=2)
        answer = self.ask(device(tmp_path), payload)
        assert (answer.data, answer.count) == (b'\x00\x01\x00\x02', 2)

    def test_an_absent_property_answers_with_no_elements(self, tmp_path):
        model = device(tmp_path)
        answer = self.ask(model, apci.PropertyValueRead(object_index=1, property_id=99, start_index=1, count=1))
        assert (answer.data, answer.count) == (b'', 0) and model.calls == []

    def test_other_payloads_are_refused(self, tmp_path):
        with refused():
            self.ask(device(tmp_path), apci.MemoryWrite(address=0x2000, data=b'\x00', count=1))

    @pytest.mark.parametrize('payload', [
        lambda: apci.DeviceDescriptorRead(descriptor=0),
        lambda: apci.PropertyValueRead(object_index=1, property_id=99, start_index=1, count=1),
    ], ids=['descriptor', 'absent-property'])
    def test_a_closed_connection_answers_nothing(self, tmp_path, payload):
        model = device(tmp_path)
        with pytest.raises(SimulationError):
            asyncio.run(vd.VirtualReadConnection(model).request(payload()))

    def test_the_connection_is_bound_to_the_address_and_released_after_an_error(self, tmp_path):
        model = device(tmp_path)

        async def run(address):
            async with model.connection(address):
                raise KeyError('inside')
        with pytest.raises(SimulationError):
            asyncio.run(run('1.1.1'))
        with pytest.raises(KeyError):
            asyncio.run(run('15.15.250'))
        assert model.owner is None and not model.lease.exists()


class TestFaults:
    @pytest.mark.parametrize('service,kind,occurrence', [
        ('Connect', 'reject', 1), ('Disconnect', 'timeout_after_apply', 2), ('Identity', 'wrong_target', 1),
        ('Restart', 'corrupt', 1), ('MemoryRead', 'corrupt', 1), ('MemoryWrite', 'reject', 1),
    ])
    def test_valid_faults(self, service, kind, occurrence):
        assert vd.VirtualFault(service, kind, occurrence).occurrence == occurrence

    @pytest.mark.parametrize('service,kind,occurrence', [
        ('Descriptor', 'reject', 1), ('Connect', 'drop_ack', 1), ('MemoryWrite', 'corrupt', 1),
        ('UserMemoryWrite', 'corrupt', 1), ('Connect', 'reject', 0), ('Connect', 'reject', True),
        ('Connect', 'reject', 1.5),
    ])
    def test_invalid_faults(self, service, kind, occurrence):
        with pytest.raises(SimulationError):
            vd.VirtualFault(service, kind, occurrence)

    def test_a_fault_hits_the_first_occurrence_by_default(self):
        assert vd.VirtualFault('Connect', 'reject').occurrence == 1


class TestCapture:
    def test_snapshot_carries_the_virtual_provenance(self, tmp_path):
        model = device(tmp_path)
        snapshot = asyncio.run(vd.capture(model))
        assert snapshot['complete'] is True and snapshot['simulation_only'] is True
        assert snapshot['source_sha256'] == vd.PROFILE and snapshot['address'] == '15.15.250'
        assert snapshot['virtual_context'] == {'profile_sha256': vd.PROFILE, 'revision': 0,
                                               'epoch': model.state['epoch']}
        assert snapshot['virtual_scope'] == {
            'description': 'Only the four declared synthetic nonvolatile allocations', 'captured_bytes': 32,
            'region_objects': [1, 2, 3, 4], 'hardware_backup_complete': False}
        metadata = snapshot['virtual_region_metadata']
        assert metadata['before'] == metadata['after'] == {
            str(obj): {'load_state_hex': '01', 'reference_hex': f'0000{base:04x}', 'load_control_pdt': 0,
                       'load_control_writable': True}
            for obj, base in ((4, 0x2000), (1, 0x3000), (2, 0x3100), (3, 0x3200))}
        assert len(metadata['before_audit']) == len(metadata['after_audit']) == 12
        assert metadata['before_audit'][0] == {'type': 'PropertyDescriptionRead', 'object_index': 4,
                                               'property_id': 5}
        assert model.owner is None

    @pytest.mark.parametrize('change', [
        lambda s: s.update(load_state=2), lambda s: s['table_regions']['1'].update(allocated=False),
    ], ids=['loading', 'no-reference'])
    def test_an_unfinished_region_is_not_captured(self, tmp_path, change):
        model = device(tmp_path)
        change(model.state)
        model._save()
        with pytest.raises(SimulationError):
            asyncio.run(vd.capture(model))

    @pytest.mark.parametrize('change', [
        {'object_index': 9}, {'property_id': 6}, {'writable': False}, {'max_count': 2},
    ], ids=plain_id)
    def test_a_wrong_load_control_description_stops_the_capture(self, tmp_path, monkeypatch, change):
        model = device(tmp_path)
        original = model.description

        def description(obj, pid):
            found = original(obj, pid)
            return replace(found, **change) if (obj, pid) == (4, 5) else found
        monkeypatch.setattr(model, 'description', description)
        with pytest.raises(SimulationError):
            asyncio.run(vd.capture(model))

    @pytest.mark.parametrize('change', [{'revision': 5}, {'epoch': 'f' * 32}], ids=plain_id)
    def test_a_change_during_the_reading_makes_it_unstable(self, tmp_path, monkeypatch, change):
        model = device(tmp_path)
        original = reader_module.read_configuration

        async def read_and_change(*args):
            result = await original(*args)
            model.state.update(change)
            model._save()
            return result
        monkeypatch.setattr(reader_module, 'read_configuration', read_and_change)
        with pytest.raises(SimulationError):
            asyncio.run(vd.capture(model))


class TestProjectFixture:
    def test_the_draft_uses_an_isolated_synthetic_project(self, tmp_path):
        draft = vd.virtual_draft(str(tmp_path / 'device.json'), tmp_path / 'readings')
        vd.virtual_draft(tmp_path / 'device.json', tmp_path / 'readings')
        assert (tmp_path / 'device.json.fixture' / 'virtual.knxprod').read_bytes() == vd.product_bytes()
        assert draft.path == tmp_path / 'device.json.draft.json'
        model = draft.model()
        assert sorted(p.name for p in tmp_path.iterdir()) == ['device.json.fixture']
        assert [p.name for p in (tmp_path / 'device.json.fixture').iterdir()] == ['virtual.knxprod']
        assert {k: v for k, v in model._raw.items() if k not in ('info', 'devices')} == {
            'locations': {}, 'group_ranges': {}, 'group_addresses': {}, 'communication_objects': {}}
        assert model._raw['info'] == {'name': 'Virtual configuration fixture'}
        assert model._raw['devices'] == {vd.DEVICE_ID: {
            'device_id': vd.DEVICE_ID, 'profile_name': 'knxplain_virtual_' + vd.DEVICE_ID,
            'individual_address': '15.15.250', 'name': 'Virtual device', 'application': vd.APPLICATION,
            'hardware_name': 'Synthetic KNXplain model', 'communication_object_ids': []}}

    def test_a_changed_product_fixture_is_refused(self, tmp_path):
        vd.virtual_draft(tmp_path / 'device.json', tmp_path / 'readings')
        (tmp_path / 'device.json.fixture' / 'virtual.knxprod').write_bytes(b'x')
        with pytest.raises(SimulationError):
            vd.virtual_draft(tmp_path / 'device.json', tmp_path / 'readings')

    def test_one_operation_at_a_time(self, tmp_path):
        path = tmp_path / 'deep' / 'er' / 'device.json'
        lease = path.parent / 'device.json.operation'
        with pytest.raises(KeyError), vd.virtual_operation(str(path)):
            assert lease.read_text() == 'virtual configuration operation\n'
            with pytest.raises(FileExistsError), vd.virtual_operation(path):
                pass
            assert lease.exists()
            raise KeyError('inside')
        assert not lease.exists()
        with vd.virtual_operation(path):
            assert lease.exists()


@pytest.fixture(scope='module')
def plain(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp('plain'))


@pytest.fixture(scope='module')
def linked(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp('linked'), table_additions=[[1, '1/0/1']])


class TestCandidate:
    def test_the_archive_holds_the_reviewed_image(self, plain):
        assert plain.image['parameters'] == {vd.PARAMETERS['switch']: '1', vd.PARAMETERS['mode']: '2',
                                             vd.PARAMETERS['delay']: '-2'}
        assert not plain.image.get('table_additions') and verify_archive(plain.archive)['address'] == '15.15.250'
        with zipfile.ZipFile(io.BytesIO(plain.archive)) as packaged:
            assert json.loads(packaged.read('offline-image.json')) == plain.image

    def test_link_additions_are_part_of_the_image_and_the_archive(self, linked):
        assert [list(row) for row in linked.image['table_additions']] == [[1, '1/0/1']]
        assert linked.image['parameters'][vd.PARAMETERS['mode']] == '2'
        with zipfile.ZipFile(io.BytesIO(linked.archive)) as packaged:
            assert json.loads(packaged.read('offline-image.json')) == linked.image

    def test_unknown_parameters_and_old_reviews_are_refused(self, plain, tmp_path):
        job = copied(plain, tmp_path)
        with pytest.raises(SimulationError):
            vd.prepare_candidate(job.path, {'colour': '1'})
        with pytest.raises(ValueError):
            vd.prepare_candidate(plain.path, {'switch': '1'}, fingerprint='outdated')
        assert vd.prepare_candidate(str(plain.path), {}, fingerprint=plain.fingerprint)[2] == plain.fingerprint


def context_for(job, **changes):
    snapshot = job.image['source_snapshot']
    values = {'snapshot_sha256': image_module.digest(snapshot), 'revision': 0, 'device_path': job.path,
              'epoch': snapshot['virtual_context']['epoch']}
    return vd.VirtualExecution(**{**values, **changes})


def validate(job, *, image=None, context=None, adapter=None, contract=None):
    adapter = adapter or VirtualDownloadAdapter(vd.VirtualDevice(job.path))
    context = context or context_for(job)
    answer = context.validate(image or job.image, adapter, contract or vd.virtual_contract())
    return answer, adapter


class TestExecutionCapability:
    @pytest.fixture
    def unverified(self, monkeypatch):
        """Only the checks of the capability: the image itself counts as verified."""
        monkeypatch.setattr(image_module, 'verify_image', lambda *args, **kwargs: None)

    def test_the_captured_revision_of_the_bound_device_is_admitted(self, plain):
        answer, adapter = validate(plain)
        assert answer == vd.IDENTITY
        assert adapter.expected_context == (plain.image['source_snapshot']['virtual_context']['epoch'], 0)

    def test_the_cemi_adapter_is_admitted_too(self, plain):
        model = vd.VirtualDevice(plain.path)
        answer, adapter = validate(plain, adapter=VirtualCemiAdapter(VirtualCemiLink(model)))
        assert answer == vd.IDENTITY and adapter.expected_context[1] == 0

    def test_the_image_is_rebuilt_against_the_fixture(self, plain):
        image = copy.deepcopy(plain.image)
        image['sha256'] = '0' * 64
        with pytest.raises(ValueError):
            validate(plain, image=image)

    def test_other_adapters_and_devices_are_refused(self, plain):
        class Other(VirtualDownloadAdapter):
            pass
        foreign = VirtualDownloadAdapter(vd.VirtualDevice(plain.path))
        foreign.device = object()
        for adapter in (Other(vd.VirtualDevice(plain.path)), foreign):
            with pytest.raises(SimulationError):
                validate(plain, adapter=adapter)

    @pytest.mark.parametrize('change', [
        {'version': 6}, {'version': 12}, {'address': '1.1.1'}, {'application': 'x'}, {'product_sha256': '0' * 64},
        {'parameters': {'x': '1'}},
    ], ids=plain_id)
    def test_a_foreign_image_is_refused(self, plain, unverified, change):
        with pytest.raises(SimulationError):
            validate(plain, image={**plain.image, **change})

    @pytest.mark.parametrize('version', [7, 8, 9, 10, 11])
    def test_known_image_versions(self, plain, unverified, version):
        assert validate(plain, image={**plain.image, 'version': version})[0] == vd.IDENTITY

    def test_another_profile_or_contract_is_refused(self, plain, unverified):
        with pytest.raises(SimulationError):
            validate(plain, context=context_for(plain, profile_sha256='0' * 64))
        with pytest.raises(SimulationError):
            validate(plain, contract={**vd.virtual_contract(), 'lsms': []})

    @pytest.mark.parametrize('change', [
        lambda s: s.pop('simulation_only'), lambda s: s.update(simulation_only=1),
        lambda s: s['virtual_context'].update(profile_sha256='x'),
        lambda s: s['virtual_context'].update(revision=1), lambda s: s['virtual_context'].update(epoch='x'),
    ], ids=['no-flag', 'flag-int', 'profile', 'revision', 'epoch'])
    def test_a_foreign_snapshot_is_refused(self, plain, unverified, change):
        image = copy.deepcopy(plain.image)
        change(image['source_snapshot'])
        context = context_for(plain, snapshot_sha256=image_module.digest(image['source_snapshot']))
        with pytest.raises(SimulationError):
            validate(plain, image=image, context=context)

    def test_the_snapshot_must_have_the_captured_digest(self, plain, unverified):
        with pytest.raises(SimulationError):
            validate(plain, context=context_for(plain, snapshot_sha256='0' * 64))

    def test_the_device_file_must_be_the_captured_one_without_a_session(self, plain, unverified, tmp_path):
        other = copied(plain, tmp_path)
        with pytest.raises(SimulationError):
            validate(plain, adapter=VirtualDownloadAdapter(vd.VirtualDevice(other.path)))
        model = vd.VirtualDevice(plain.path)
        with session(model), pytest.raises(SimulationError):
            validate(plain, adapter=VirtualDownloadAdapter(model))

    @pytest.mark.parametrize('change', [
        lambda s: s.update(revision=1), lambda s: s.update(epoch='f' * 32), lambda s: s.update(load_state=2),
        lambda s: s.update(raw_hex='00' * 12),
        lambda s: s['table_regions']['1'].update(load_state=2),
        lambda s: s['table_regions']['2'].update(allocated=False),
        lambda s: s['table_regions']['3'].update(raw_hex='00000000'),
    ], ids=['revision', 'epoch', 'loading', 'bytes', 'table-loading', 'table-free', 'table-bytes'])
    def test_a_stale_reading_is_refused(self, plain, unverified, tmp_path, change):
        job = copied(plain, tmp_path)
        model = vd.VirtualDevice(job.path)
        change(model.state)
        model._save()
        with pytest.raises(SimulationError):
            validate(job)

    def test_the_checksums_of_the_image_are_recomputed(self, plain, unverified):
        image = copy.deepcopy(plain.image)
        image['segments'][-1]['candidate_crc16_ccitt_false'] = '0000'
        with pytest.raises(SimulationError):
            validate(plain, image=image)

    @pytest.mark.parametrize('mode,parameters,additions', [
        ('full', True, True), ('par', True, False), ('grp', False, True), ('par,grp', True, True),
    ])
    def test_allowed_download_modes(self, plain, unverified, mode, parameters, additions):
        image = {**plain.image, 'parameters': plain.image['parameters'] if parameters else {},
                 'table_additions': [[1, '1/0/1']] if additions else []}
        assert validate(plain, image=image, context=context_for(plain, mode=mode))[0] == vd.IDENTITY

    @pytest.mark.parametrize('mode,additions', [('cfg', False), ('par', True), ('grp', False)])
    def test_changes_outside_the_download_mode_are_refused(self, plain, unverified, mode, additions):
        image = {**plain.image, 'table_additions': [[1, '1/0/1']] if additions else []}
        with pytest.raises(SimulationError):
            validate(plain, image=image, context=context_for(plain, mode=mode))


CHECKSUMS = {'simulation_only': True,
             'scope': 'All bytes of each complete allocation, including counts and opaque bytes',
             'polynomial': '1021', 'init': 'ffff', 'refin': False, 'refout': False, 'xorout': '0000'}
INITIAL_TABLES = {1: '00010901cafe', 2: '000100010001aabbccdd', 3: '00010080'}


def checksums(hex_by_object):
    return {obj: f'{binascii.crc_hqx(bytes.fromhex(data), 0xffff):04x}' for obj, data in hex_by_object.items()}


def artifacts(result):
    from pathlib import Path
    folder = Path(result['artifacts'])
    return {p.name: p.read_bytes() for p in folder.iterdir()}


class TestJourney:
    def test_direct_download_is_verified_by_a_fresh_reading(self, plain, tmp_path):
        job = copied(plain, tmp_path)
        result = execute(job)
        before_hex, after_hex = 'a5fffedeadbeef0123456789', result['after_hex']
        assert bytes.fromhex(after_hex)[:3] == b'\xc5\xff\xfe' and after_hex[6:] == before_hex[6:]
        expected = {
            'format': 'knxplain-virtual-configuration-journey', 'version': 1, 'download_mode': 'full',
            'simulation_only': True, 'profile_sha256': vd.PROFILE, 'model_assumptions': vd.ASSUMPTIONS,
            'hardware_verified': False, 'spec_conformant': False, 'written': False, 'download_ready': False,
            'restore_ready': False, 'success': True, 'fresh_connection': True,
            'before_values': {'switch': '1', 'mode': '1', 'delay': '-2'},
            'after_values': {'switch': '1', 'mode': '2', 'delay': '-2'},
            'unrequested_bits_preserved': True, 'tables_preserved': True, 'table_allocations_preserved': True,
            'table_allocations_verified': True, 'links_verified': True, 'before_links': [[1, '1/1/1']],
            'after_links': [[1, '1/1/1']], 'before_table_allocations': INITIAL_TABLES,
            'after_table_allocations': INITIAL_TABLES, 'before_hex': before_hex,
            'image_sha256': job.image['sha256'], 'changes': job.image['changes'],
            'archive_check': verify_archive(job.archive), 'draft_fingerprint': job.fingerprint,
            'simulated_mutation_attempted': True, 'simulated_state_uncertain': False, 'readback_error': None,
            'model_checksum_contract': {**CHECKSUMS,
                                        'before': checksums({4: before_hex, **INITIAL_TABLES}),
                                        'after': checksums({4: after_hex, **INITIAL_TABLES})}}
        assert {k: result[k] for k in expected} == expected
        assert set(result) - set(expected) == {'after_hex', 'workflow', 'artifacts'}
        workflow = result['workflow']
        assert workflow['success'] is True and workflow['request_deadline_seconds'] == .25
        assert workflow['memory_verify_mode'] is False and 'transport_trace' not in workflow
        files = artifacts(result)
        assert set(files) == {'candidate.zip', 'before.json', 'after.json', 'report.json'}
        assert files['candidate.zip'] == job.archive
        assert files['before.json'].decode() == json.dumps(job.image['source_snapshot'], indent=2) + '\n'
        assert json.loads(files['after.json'])['segments'][0]['data_hex'] == after_hex
        assert files['report.json'].decode() == json.dumps(result, indent=2) + '\n'
        assert files['after.json'].decode() == json.dumps(json.loads(files['after.json']), indent=2) + '\n'
        assert sorted(p.name for p in tmp_path.iterdir()) == ['device-readings', 'device.json',
                                                             'device.json.readings', 'device.json.runs']
        stored = sorted(p.name for p in (tmp_path / 'device.json.readings').rglob('*') if p.is_file())
        assert stored and vd.VirtualDevice(job.path).state['model_restarts'] == 1

    def test_link_additions_over_cemi(self, linked, tmp_path):
        result = execute(copied(linked, tmp_path), cemi=True, memory_verify_mode=True, timeout=1)
        assert result['success'] is True and result['links_verified'] is True
        assert result['after_links'] == [[1, '1/0/1'], [1, '1/1/1']]
        assert result['table_allocations_verified'] is True
        assert (result['table_allocations_preserved'], result['tables_preserved']) == (False, False)
        workflow = result['workflow']
        assert workflow['memory_verify_mode'] is True and workflow['request_deadline_seconds'] == 1
        assert workflow['transport_trace'] and workflow['synthetic_actions'] and workflow['channel_closed'] is True

    def test_parameter_mode(self, plain, tmp_path):
        result = execute(copied(plain, tmp_path), mode='par')
        assert result['success'] is True and result['download_mode'] == 'par'
        assert result['workflow']['partial_mode'] == 'par'

    @pytest.mark.parametrize('options,service', [
        ({}, 'faults'), ({'cemi': True}, 'faults'), ({'cemi': True}, 'transport_faults'),
    ], ids=['direct', 'cemi', 'transport'])
    def test_a_requested_fault_that_never_happened_fails_the_run(self, plain, tmp_path, options, service):
        from knxplain.simulation.transport import TransportFault
        fault = (vd.VirtualFault if service == 'faults' else TransportFault)('MemoryRead', 'reject' if
                 service == 'faults' else 'nak', 9999)
        result = execute(copied(plain, tmp_path), **options, **{service: (fault,)})
        assert result['success'] is False and result['after_values'] == {}
        assert result['simulated_state_uncertain'] is True
        error = result['workflow']['error']
        assert set(error) == {'type', 'message', 'operation_index'}
        assert error['type'] == 'ValueError' and isinstance(error['operation_index'], int)
        assert result['workflow']['state_uncertain'] is True and result['workflow']['success'] is False

    @pytest.mark.parametrize('cemi', [False, True], ids=['direct', 'cemi'])
    def test_a_fault_for_a_service_that_never_ran_fails_the_run(self, plain, tmp_path, cemi):
        from knxplain.simulation.transport import TransportFault
        options = {'transport_faults': (TransportFault('UserMemoryRead', 'nak'),), 'cemi': True} if cemi else {
            'faults': (vd.VirtualFault('UserMemoryRead', 'reject'),)}
        assert execute(copied(plain, tmp_path), **options)['success'] is False

    def test_a_transport_fault_that_happened_once_and_was_absorbed_keeps_the_success(self, plain, tmp_path):
        from knxplain.simulation.transport import TransportFault
        result = execute(copied(plain, tmp_path), cemi=True,
                         transport_faults=(TransportFault('ReadProperty', 'duplicate'),))
        assert result['success'] is True

    def test_a_fault_on_the_very_last_occurrence_counts_as_exercised(self, plain, tmp_path, monkeypatch):
        from knxplain.simulation.transport import TransportFault
        links = []
        original = VirtualCemiLink.__init__

        def init(self, model, **options):
            links.append(self)
            original(self, model, **options)
        monkeypatch.setattr(VirtualCemiLink, '__init__', init)
        (tmp_path / 'first').mkdir()
        execute(copied(plain, tmp_path / 'first'), cemi=True)
        last = TransportFault('ReadProperty', 'duplicate', links[0].counts['ReadProperty'])
        result = execute(copied(plain, tmp_path), cemi=True, transport_faults=(last,))
        assert result['success'] is True and links[1].counts['ReadProperty'] == last.occurrence

    def test_an_injected_transport_fault_reaches_the_channel(self, plain, tmp_path):
        from knxplain.simulation.transport import TransportFault
        fault = TransportFault('Connect', 'disconnect')
        result = execute(copied(plain, tmp_path), cemi=True, transport_faults=(fault,))
        assert result['success'] is False and result['fresh_connection'] is False

    def test_the_cemi_adapter_gets_the_requested_deadline(self, plain, tmp_path, monkeypatch):
        seen = []
        original = VirtualCemiAdapter.__init__

        def init(self, channel, **options):
            seen.append(options)
            original(self, channel, **options)
        monkeypatch.setattr(VirtualCemiAdapter, '__init__', init)
        execute(copied(plain, tmp_path), cemi=True, timeout=2)
        assert seen == [{'timeout': 2, 'memory_verify_mode': False}]

    def test_a_rejected_connection_writes_nothing(self, plain, tmp_path):
        job = copied(plain, tmp_path)
        result = execute(job, faults=(vd.VirtualFault('Connect', 'reject'),))
        assert result['success'] is False and result['fresh_connection'] is False
        assert (result['after_values'], result['after_hex'], result['after_links'],
                result['after_table_allocations'], result['model_checksum_contract']['after']) == ({}, None, None,
                                                                                               None, None)
        assert not any(result[k] for k in ('unrequested_bits_preserved', 'tables_preserved', 'links_verified',
                       'table_allocations_preserved', 'table_allocations_verified', 'simulated_mutation_attempted',
                       'simulated_state_uncertain'))
        assert set(artifacts(result)) == {'candidate.zip', 'before.json', 'report.json'}

    def test_transport_faults_need_the_cemi_channel(self, plain, tmp_path):
        from knxplain.simulation.transport import TransportFault
        with pytest.raises(SimulationError):
            execute(copied(plain, tmp_path), transport_faults=(TransportFault('Connect', 'nak'),))

    def test_the_archive_must_hold_the_reviewed_candidate(self, plain, tmp_path):
        job = copied(plain, tmp_path)
        job.image = {**job.image, 'sha256': '0' * 64}
        with pytest.raises(SimulationError):
            execute(job)

    def test_a_cancelled_run_leaves_its_uncertain_state_on_disk(self, plain, tmp_path):
        job = copied(plain, tmp_path)
        fault = vd.VirtualFault('MemoryWrite', 'timeout_after_apply')

        async def cancelled():
            task = asyncio.create_task(vd.execute_journey(job.path, job.image, job.archive, job.fingerprint,
                                                          faults=(fault,), timeout=30))
            for _ in range(2000):
                await asyncio.sleep(.001)
                if json.loads(job.path.read_text())['revision']:
                    break
            task.cancel()
            await task
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(cancelled())
        [report] = (tmp_path / 'device.json.runs').glob('*/report.json')
        written = json.loads(report.read_text())
        workflow = written.pop('workflow')
        assert written == {'simulation_only': True, 'hardware_verified': False, 'spec_conformant': False,
                           'written': False, 'download_ready': False, 'restore_ready': False, 'success': False,
                           'cancelled': True, 'simulated_mutation_attempted': True,
                           'simulated_state_uncertain': workflow['state_uncertain']}
        assert report.read_text() == json.dumps({**written, 'workflow': workflow}, indent=2) + '\n'
        assert not vd.VirtualDevice(job.path).lease.exists()

    def test_a_failed_readback_is_reported(self, plain, tmp_path, monkeypatch):
        async def broken(model):
            raise OSError('no answer')
        monkeypatch.setattr(vd, 'capture', broken)
        result = execute(copied(plain, tmp_path))
        assert result['readback_error'] == {'type': 'OSError', 'message': 'no answer'}
        assert result['success'] is False and result['simulated_state_uncertain'] is True
        assert result['workflow']['success'] is True


def altered_readback(monkeypatch, alter):
    original = vd.capture

    async def capture(model):
        snapshot = await original(model)
        alter(snapshot)
        return snapshot
    monkeypatch.setattr(vd, 'capture', capture)
    monkeypatch.setattr(reader_module, 'save_reading', lambda *args, **kwargs: None)


def flip(segment, offset, mask):
    def alter(snapshot):
        row = next(s for s in snapshot['segments'] if s['object_index'] == segment)
        raw = bytearray.fromhex(row['data_hex'])
        raw[offset] ^= mask
        row.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
    return alter


class TestIndependentReadbackOracle:
    @pytest.mark.parametrize('offset,mask', [(0, 0x01), (3, 0x01), (11, 0x80)])
    def test_an_unrequested_bit_fails_the_run(self, plain, tmp_path, monkeypatch, offset, mask):
        altered_readback(monkeypatch, flip(4, offset, mask))
        result = execute(copied(plain, tmp_path))
        assert result['unrequested_bits_preserved'] is False and result['success'] is False
        assert result['simulated_state_uncertain'] is True

    @pytest.mark.parametrize('obj,key,entries,old,verified', [
        (1, 'address_hex', '0901', '00010901cafe', True), (1, 'address_hex', '0901', '00010901caff', False),
        (1, 'address_hex', '0901', '00010901cbfe', False),
        (2, 'association_hex', '00010001', '000100010001aabbccdd', True),
        (2, 'association_hex', '00010001', '000100010001abbbccdd', False),
    ], ids=plain_id)
    def test_a_link_addition_must_keep_the_bytes_behind_each_table(self, linked, tmp_path, monkeypatch, obj, key,
                                                                   entries, old, verified):
        def alter(snapshot):
            snapshot['tables'][key] = entries
            row = next(s for s in snapshot['segments'] if s['object_index'] == obj)
            row.update(data_hex=old, sha256=hashlib.sha256(bytes.fromhex(old)).hexdigest())
        altered_readback(monkeypatch, alter)
        monkeypatch.setattr('knxplain.configuration.decoding.decode_snapshot', lambda *a, **k: {'values': {}})
        result = execute(copied(linked, tmp_path))
        assert result['table_allocations_verified'] is verified

    def test_a_changed_object_table_fails_a_link_addition(self, linked, tmp_path, monkeypatch):
        altered_readback(monkeypatch, flip(3, -1, 1))
        result = execute(copied(linked, tmp_path))
        assert result['table_allocations_verified'] is False and result['success'] is False

    def test_a_changed_table_fails_a_parameter_download(self, plain, tmp_path, monkeypatch):
        altered_readback(monkeypatch, flip(1, -1, 1))
        result = execute(copied(plain, tmp_path))
        assert result['table_allocations_verified'] is False and result['success'] is False
        assert result['table_allocations_preserved'] is False

    def test_a_missing_link_fails_the_run(self, plain, tmp_path, monkeypatch):
        altered_readback(monkeypatch, lambda s: s['tables'].update(links=[]))
        result = execute(copied(plain, tmp_path))
        assert result['links_verified'] is False and result['success'] is False
        assert result['tables_preserved'] is False

    def test_a_changed_object_entry_is_not_preserved(self, plain, tmp_path, monkeypatch):
        altered_readback(monkeypatch, lambda s: s.update(group_object_table={}))
        assert execute(copied(plain, tmp_path))['tables_preserved'] is False


class TestAllowedBits:
    @pytest.mark.parametrize('name,offset,mask,preserved', [
        ('switch', 0, 0x80, True), ('switch', 0, 0x40, False), ('mode', 0, 0x60, True), ('mode', 0, 0x80, False),
        ('mode', 0, 0x10, False), ('delay', 1, 0x01, True), ('delay', 2, 0x80, True), ('delay', 3, 0x01, False),
        ('delay', 0, 0x01, False),
    ])
    def test_only_the_bits_of_the_requested_parameter_may_change(self, only, tmp_path, monkeypatch, name, offset,
                                                                 mask, preserved):
        altered_readback(monkeypatch, flip(4, offset, mask))
        monkeypatch.setattr('knxplain.configuration.decoding.decode_snapshot', lambda *a, **k: {'values': {}})
        assert execute(copied(only[name], tmp_path))['unrequested_bits_preserved'] is preserved


@pytest.fixture(scope='module')
def only(tmp_path_factory):
    return {name: prepared(tmp_path_factory.mktemp(name), {name: value})
            for name, value in (('switch', '0'), ('mode', '2'), ('delay', '5'))}


class TestRunJourney:
    def test_reads_builds_and_downloads_under_the_operation_lease(self, tmp_path):
        result = asyncio.run(vd.run_journey(tmp_path / 'device.json', {'mode': '2'}))
        assert result['success'] is True and result['after_values']['mode'] == '2'
        assert 'transport_trace' not in result['workflow'] and result['download_mode'] == 'full'
        assert result['workflow']['request_deadline_seconds'] == .25
        assert result['workflow']['memory_verify_mode'] is False
        assert len(result['draft_fingerprint']) == 64
        assert sorted(p.name for p in tmp_path.iterdir()) == [
            'device-readings', 'device.json', 'device.json.draft.json', 'device.json.fixture', 'device.json.readings',
            'device.json.runs']
        with vd.virtual_operation(tmp_path / 'device.json'), pytest.raises(FileExistsError):
            asyncio.run(vd.run_journey(tmp_path / 'device.json', {}))

    def test_passes_every_option_on(self, tmp_path):
        from knxplain.simulation.transport import TransportFault
        result = asyncio.run(vd.run_journey(
            tmp_path / 'device.json', {'switch': '0'}, table_additions=[[1, '1/0/1']], cemi=True,
            memory_verify_mode=True, timeout=1, mode='par,grp',
            transport_faults=(TransportFault('MemoryRead', 'nak', 9999),)))
        assert result['success'] is False and result['download_mode'] == 'par,grp'
        workflow = result['workflow']
        assert workflow['memory_verify_mode'] is True and workflow['request_deadline_seconds'] == 1
        assert workflow['transport_trace'] and result['changes'][-1]['group_address'] == '1/0/1'

    @pytest.mark.parametrize('names', [('switch', 'mode'), ('mode', 'switch')], ids=['switch-first', 'mode-first'])
    def test_two_parameters_in_one_byte_may_both_change(self, tmp_path, names):
        values = {'switch': '0', 'mode': '2'}
        result = asyncio.run(vd.run_journey(tmp_path / 'device.json', {name: values[name] for name in names}))
        assert result['unrequested_bits_preserved'] is True and result['success'] is True
        assert result['after_hex'][:2] == '45'

    def test_the_candidate_is_saved_as_a_draft_first(self, tmp_path):
        asyncio.run(vd.run_journey(tmp_path / 'device.json', {'mode': '2'}))
        assert vd.PARAMETERS['mode'] in (tmp_path / 'device.json.draft.json').read_text()

    def test_passes_model_faults_on(self, tmp_path):
        result = asyncio.run(vd.run_journey(tmp_path / 'device.json', {'switch': '0'},
                                            faults=(vd.VirtualFault('Connect', 'reject'),)))
        assert result['success'] is False and result['simulated_mutation_attempted'] is False
