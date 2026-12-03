from device_fixtures import key
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from xknx.telegram import apci, IndividualAddress

from knxplain.devices.identity import attach_serial_identity, read_serial_identity, serial_hex
from configuration.test_configuration_reader import Connection


class IdentityConnection(Connection):
    serial = bytes.fromhex('008312345678')
    mask = None

    async def request(self, payload, **kwargs):
        if isinstance(payload, apci.DeviceDescriptorRead) and self.mask is not None:
            self.sent.append(payload)
            return SimpleNamespace(payload=SimpleNamespace(descriptor=0, value=self.mask))
        if isinstance(payload, apci.PropertyDescriptionRead):
            self.sent.append(payload)
            return SimpleNamespace(payload=SimpleNamespace(object_index=0, property_id=11, type_=150, max_count=1))
        if isinstance(payload, apci.PropertyValueRead) and payload.property_id == 11:
            self.sent.append(payload)
            return SimpleNamespace(payload=SimpleNamespace(data=b'\0\1' if payload.start_index == 0 else self.serial, count=1))
        return await super().request(payload, **kwargs)


class Manager:
    def __init__(self, addresses, mask=None):
        self.conn = IdentityConnection()
        self.conn.mask = mask
        self.addresses = addresses
        self.broadcast = self
        self.requests = []

    @asynccontextmanager
    async def connection(self, address):
        assert str(address) in {'1.1.10', '15.15.0'}
        yield self.conn

    async def request(self, payload, **kwargs):
        assert type(payload) is apci.IndividualAddressSerialRead
        self.requests.append(payload)
        for address in self.addresses:
            yield SimpleNamespace(source_address=IndividualAddress(address),
                payload=apci.IndividualAddressSerialResponse(serial=self.conn.serial, address=IndividualAddress('0.0.0')))


@pytest.mark.parametrize('addresses,status', [(['1.1.10'], 'confirmed_at_expected_address'),
    (['1.1.10', '1.1.10'], 'confirmed_at_expected_address'), ([], 'no_response'),
    (['1.1.10', '1.1.11'], 'conflicting_responses')])
def test_serial_identity_uses_repeated_unicast_reads_and_collects_all_serial_responders(addresses, status):
    manager = Manager(addresses)
    r = asyncio.run(read_serial_identity(manager, '1.1.10', expected_mask=0x0705,
        expected_program={'manufacturer': 1, 'number': 1, 'version': 16}))
    assert r['serial_number'] == '008312345678'
    assert r['serial_address_read']['status'] == status
    assert not r['written'] and not r['address_write_tested']
    assert sum(isinstance(p, apci.PropertyValueRead) and p.property_id == 11 and p.start_index == 1 for p in manager.conn.sent) == 3
    assert all(type(p) in {apci.DeviceDescriptorRead, apci.PropertyValueRead, apci.PropertyDescriptionRead} for p in manager.conn.sent)


@pytest.mark.parametrize('value', [b'', b'\0'*6, b'\xff'*6, b'12345', b'1234567'])
def test_serial_placeholders_and_wrong_lengths_are_not_persistable(value):
    with pytest.raises(ValueError):
        serial_hex(value)


def test_wrong_program_stops_before_serial_broadcast():
    manager = Manager(['1.1.10'])
    with pytest.raises(ValueError):
        asyncio.run(read_serial_identity(manager, '1.1.10', expected_mask=0x0705,
            expected_program={'manufacturer': 1, 'number': 99, 'version': 16}))
    assert manager.requests == []


def observation():
    return asyncio.run(read_serial_identity(Manager(['1.1.10']), '1.1.10', expected_mask=0x0705,
        expected_program={'manufacturer': 1, 'number': 1, 'version': 16}))


def device_without_serial():
    return {'devices': {key('1.1.10'): {'device_id': key('1.1.10'), 'individual_address': '1.1.10', 'application': 'M-0001_A-0001-10-AAAA'}}}


def test_identity_is_attached_to_a_copy_and_leaves_the_input_unchanged():
    import copy
    project = device_without_serial()
    before = copy.deepcopy(project)
    result = attach_serial_identity(project, key('1.1.10'), observation())
    assert project == before
    assert result['devices']['e853ca55d7c359e0963e1b093bc4ecef']['knx_serial_number'] == '008312345678'


def test_identity_cannot_replace_a_different_stored_serial():
    project = device_without_serial()
    project['devices'][key('1.1.10')]['knx_serial_number'] = '008311111111'
    with pytest.raises(ValueError, match='andere gespeicherte'):
        attach_serial_identity(project, key('1.1.10'), observation())


def test_identity_cannot_take_the_serial_of_another_device():
    project = device_without_serial()
    project['devices']['5f7522b7060953b980aaaf93b475e868'] = {'knx_serial_number': '008312345678'}
    with pytest.raises(ValueError, match='anderen Gerät'):
        attach_serial_identity(project, key('1.1.10'), observation())


@pytest.mark.parametrize('field,value', [('complete', False), ('serial_repeat_hex', '008300000001'),
    ('serial_after_probe_hex', '008300000001'), ('written', True)])
def test_incomplete_or_unstable_observation_is_not_attached(field, value):
    obs = observation();obs[field] = value
    with pytest.raises(ValueError, match='stabile Leseaufnahme'):
        attach_serial_identity({'devices': {key('1.1.10'): {'device_id':key('1.1.10'), 'individual_address':'1.1.10', 'application': 'M-0001_A-0001-10-AAAA'}}}, key('1.1.10'), obs)


def test_serial_persists_in_native_device_record_and_is_exposed_by_model(tmp_path):
    from knxplain.projects.storage import ProjectStore
    from knxplain.projects.model import ProjectModel
    from cross_cutting.test_configuration import project_raw
    obs = observation();obs['address'] = '1.1.1'
    obs['serial_address_read']['addresses'] = ['1.1.1']
    obs['serial_address_read']['responses'][0]['source_address'] = '1.1.1'
    store = ProjectStore.create(tmp_path/'project.json', project_raw(), 'Identity fixture')
    updated = attach_serial_identity(store.data, key('1.1.1'), obs)
    store.save('observe_serial', ['serial read fixture'], updated)
    loaded = ProjectStore.open(store.path)
    detail = ProjectModel(loaded.data).device_detail('2917dbd20f7b5633ba519ca8077600e1')
    assert detail['knx_serial_number'] == '008312345678'
    assert detail['knx_identity']['serial_address_read']['status'] == 'confirmed_at_expected_address'


def coupler_observation(mask=0x091A, address='15.15.0'):
    return asyncio.run(read_serial_identity(Manager([address], mask), address, expected_mask=mask, expected_program=None))


def coupler_device(**extra):
    return {'devices': {key('15.15.0'): {'device_id': key('15.15.0'), 'individual_address': '15.15.0',
                                         'product_source': 'identity', **extra}}}


def test_serial_only_identity_for_coupler_mask():
    manager = Manager(['15.15.0'], 0x091A)
    r = asyncio.run(read_serial_identity(manager, '15.15.0', expected_mask=0x091A, expected_program=None))
    assert r['serial_number'] == '008312345678' and r['program'] is None and r['identity_kind'] == 'serial_only'
    assert r['mask'] == '0x091A' and r['complete'] and not r['written'] and not r['address_write_tested']
    assert r['serial_address_read']['status'] == 'confirmed_at_expected_address'
    assert not any(isinstance(p, apci.MemoryRead) or isinstance(p, apci.PropertyValueRead) and p.property_id == 13
                   for p in manager.conn.sent)
    assert all(type(p) in {apci.DeviceDescriptorRead, apci.PropertyValueRead, apci.PropertyDescriptionRead} for p in manager.conn.sent)


def test_serial_only_refused_for_mask_with_program_identity():
    manager = Manager(['1.1.10'])
    with pytest.raises(ValueError, match='Programmkennung'):
        asyncio.run(read_serial_identity(manager, '1.1.10', expected_mask=0x0705, expected_program=None))
    assert manager.requests == []


def test_serial_only_refused_for_unknown_mask_before_any_serial_read():
    manager = Manager(['15.15.0'], 0x0999)
    with pytest.raises(ValueError):
        asyncio.run(read_serial_identity(manager, '15.15.0', expected_mask=0x0999, expected_program=None))
    assert manager.requests == [] and not any(isinstance(p, apci.PropertyValueRead) for p in manager.conn.sent)


def test_serial_only_refused_for_other_live_mask():
    manager = Manager(['15.15.0'], 0x07B0)
    with pytest.raises(ValueError, match='Maskenversion'):
        asyncio.run(read_serial_identity(manager, '15.15.0', expected_mask=0x091A, expected_program=None))
    assert manager.requests == []


def test_attach_serial_only_identity_stores_serial_and_leaves_the_input_untouched():
    project = coupler_device()
    result = attach_serial_identity(project, key('15.15.0'), coupler_observation())
    device = result['devices'][key('15.15.0')]
    assert device['knx_serial_number'] == '008312345678' and device['knx_identity']['identity_kind'] == 'serial_only'
    assert 'knx_serial_number' not in project['devices'][key('15.15.0')]


@pytest.mark.parametrize('field, value, match', [
    pytest.param('mask', '0x0705', 'Maske', id='wrong-mask'),
    pytest.param('mask', '0x0999', 'Maske', id='unknown-mask'),
    pytest.param('program', {'manufacturer': 1, 'number': 1, 'version': 16}, 'Programm', id='observation-with-a-program'),
])
def test_attach_serial_only_identity_checks_mask(field, value, match):
    observation = coupler_observation()
    observation[field] = value
    with pytest.raises(ValueError, match=match):
        attach_serial_identity(coupler_device(), key('15.15.0'), observation)


def test_attach_serial_only_identity_keeps_stored_mask():
    project = coupler_device(knx_identity={'mask': '0x091A'})
    attach_serial_identity(project, key('15.15.0'), coupler_observation())
    other = coupler_device(knx_identity={'mask': '0x07B0'})
    with pytest.raises(ValueError, match='Maske'):
        attach_serial_identity(other, key('15.15.0'), coupler_observation())


def test_program_device_without_program_observation_is_refused():
    project = {'devices': {key('1.1.10'): {'device_id': key('1.1.10'), 'individual_address': '1.1.10',
                                           'application': 'M-0001_A-0001-10-AAAA'}}}
    obs = observation()
    obs['program'] = None
    with pytest.raises(ValueError):
        attach_serial_identity(project, key('1.1.10'), obs)
