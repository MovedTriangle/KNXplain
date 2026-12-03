"""Couplers without program identity are taken over as identity-only devices; no bus, no device access."""
import asyncio
import copy
import threading

import pytest
from conftest import RAW
from device_fixtures import key
from devices.test_adopt import fixed_new_device_id  # noqa: F401  (autouse)
from projects.test_device_identity import coupler_observation
from devices.test_scan import FakeManagement

from knxplain.configuration.service import ConfigurationDraft, ConfigurationError
from knxplain.devices import acquisition
from knxplain.devices.acquisition import AdoptionError, IdentityReport, adoption_from_identity, read_device_report
from knxplain.devices.facts import facts_of, is_identity_only
from knxplain.programming.service import Programming
from knxplain.projects.context import ProjectContext
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

MESSAGE = 'Als Identitätsgerät übernommen: keine Parameter, Tabellen oder Downloads.'
GATEWAY_SERIAL = '008312345678'


def identity(address='15.15.0', serial=GATEWAY_SERIAL):
    observation = coupler_observation()
    observation.update(address=address, serial_number=serial, serial_repeat_hex=serial, serial_after_probe_hex=serial)
    observation['serial_address_read'] = {'request_serial': serial, 'responses': [], 'addresses': [], 'status': 'no_response'}
    return observation


def description(address='15.15.0', serial=GATEWAY_SERIAL, **changes):
    return {'endpoint': '10.10.1.61:3671', 'individual_address': address, 'serial_number': serial, 'name': 'MDT IP Router',
            'mac_address': '00:0e:8c:aa:bb:cc', 'core_version': 1, 'read_only': True,
            'services': {'device_management': True, 'tunnelling': True, 'tunnelling_tcp': False, 'routing': True},
            'secure': {'supports': False, 'tunnelling_required': None, 'routing_required': None},
            'tunnelling_slots': None, 'observed_at': '2026-11-20T12:00:00+00:00', **changes}


def local(serial=GATEWAY_SERIAL, additional=('15.15.241', '15.15.242')):
    return {'serial_number': serial, 'router_address_device_object': '15.15.0', 'router_address_parameter_object': '15.15.0',
            'additional_addresses': list(additional), 'problems': {}, 'read_only': True}


def report(address='15.15.0', serial=GATEWAY_SERIAL, **parts):
    values = dict(mask=0x091A, serial_number=serial, identity=identity(address, serial), order_info='',
                  description=None, local_identity=None)
    return IdentityReport(**{**values, **parts})


def adopt(address='15.15.0', **parts):
    return adoption_from_identity(copy.deepcopy(RAW), address, report(address, **parts))


def only_new(new):
    return new['devices'][key('1.1.7')]


def test_adopt_coupler_091a_as_identity_device():
    new, messages = adopt()
    device = only_new(new)
    assert MESSAGE in messages
    assert device['product_source'] == 'identity' and device['individual_address'] == '15.15.0'
    assert 'application' not in device and device['communication_object_ids'] == []
    assert device['knx_serial_number'] == GATEWAY_SERIAL and device['knx_identity']['mask'] == '0x091A'
    assert device['manufacturer_name'] == 'M-0083' and device['hardware_name'] == 'Koppler (Maske 0x091A)'
    assert device['order_number'] == '' and device['device_id'] == key('1.1.7') and device['profile_name']
    assert 'knxnetip_description' not in device and 'tunnel_addresses' not in device
    assert is_identity_only(device) and not is_identity_only(RAW['devices'][key('1.1.1')])
    assert {'knx_serial_number', 'knx_identity', 'product_source'} <= set(facts_of(device))
    assert key('1.1.7') not in RAW['devices']


def test_gateway_is_bound_when_the_description_matches():
    new, messages = adopt(description=description(), local_identity=local())
    device = only_new(new)
    assert device['knxnetip_description']['serial_number'] == GATEWAY_SERIAL
    assert device['hardware_name'] == 'MDT IP Router'
    assert device['tunnel_addresses'] == ['15.15.241', '15.15.242']
    assert 'knxnetip_description' in facts_of(device) and 'tunnel_addresses' in facts_of(device)
    assert MESSAGE in messages


@pytest.mark.parametrize('parts,note', [
    pytest.param(dict(description=description(serial='008379400c71'), local_identity=local()), 'Seriennummer', id='other_serial'),
    pytest.param(dict(description=description(address='1.1.0')), 'Adresse', id='other_address')])
def test_gateway_is_not_bound_when_the_description_does_not_match(parts, note):
    new, notes = adopt(**parts)
    assert 'knxnetip_description' not in only_new(new)
    assert any(note in n for n in notes)


def test_tunnel_addresses_are_not_taken_when_the_description_has_another_serial():
    new, _ = adopt(description=description(serial='008379400c71'), local_identity=local())
    assert 'tunnel_addresses' not in only_new(new)


def test_tunnel_addresses_come_from_the_description_of_the_same_endpoint_without_local_reads():
    slots = [{'address': '15.15.241', 'usable': True, 'free': True}, {'address': '15.15.242', 'usable': True, 'free': False}]
    device = only_new(adopt(description=description(core_version=2, tunnelling_slots=slots))[0])
    assert device['tunnel_addresses'] == ['15.15.241', '15.15.242']
    assert 'tunnel_addresses' not in only_new(adopt(description=description())[0])


def test_local_addresses_of_another_device_are_not_taken():
    new, _ = adopt(description=description(), local_identity=local(serial='008379400c71'))
    assert 'tunnel_addresses' not in only_new(new)


def test_a_coupler_with_another_serial_than_the_gateway_description_is_not_bound_as_gateway():
    gateway = description(address='15.15.0', serial='008379400c71')
    new, notes = adopt('1.1.20', serial='008379400c72', description=gateway, local_identity=local(serial='008379400c71'))
    device = only_new(new)
    assert device['individual_address'] == '1.1.20' and device['knx_serial_number'] == '008379400c72'
    assert 'knxnetip_description' not in device and 'tunnel_addresses' not in device
    assert device['hardware_name'] == 'Koppler (Maske 0x091A)'
    assert any('nicht als Gateway gebunden' in note for note in notes)


def test_identity_without_stable_observation_is_refused():
    bad = identity()
    bad['serial_after_probe_hex'] = '008312345679'
    with pytest.raises(AdoptionError, match='Seriennummer'):
        adoption_from_identity(copy.deepcopy(RAW), '15.15.0', report(identity=bad))
    with pytest.raises(AdoptionError, match='Adresse'):
        adoption_from_identity(copy.deepcopy(RAW), '15.15.0', report(identity=identity('15.15.1')))


def test_report_is_an_identity_report_for_a_mask_without_program_identity(monkeypatch):
    observation = identity()

    async def mask(conn):
        return 0x091A

    async def serial_identity(management, address, *, expected_mask, expected_program):
        assert (address, expected_mask, expected_program) == ('15.15.0', 0x091A, None)
        return observation

    async def forbidden(*args, **kwargs):
        raise AssertionError('no program or table reads for an identity device')

    monkeypatch.setattr(acquisition, 'read_device_mask', mask)
    monkeypatch.setattr(acquisition, 'read_serial_identity', serial_identity)
    for name in ('read_program_version', 'read_raw_tables', 'read_order_info'):
        monkeypatch.setattr(acquisition, name, forbidden)
    found = asyncio.run(read_device_report(FakeManagement(), '15.15.0', description=description(), local_identity=local()))
    assert isinstance(found, IdentityReport) and found.mask == 0x091A and found.serial_number == GATEWAY_SERIAL
    assert found.description['serial_number'] == GATEWAY_SERIAL and found.local_identity['additional_addresses']


def test_the_configuration_refuses_an_identity_device():
    raw = adopt()[0]
    draft = ConfigurationDraft(lambda: ProjectModel(raw), [])
    with pytest.raises(ConfigurationError, match='Identitätsgerät'):
        draft.describe(key('1.1.7'))


def test_programming_refuses_an_identity_device(tmp_path):
    store = ProjectStore.create(tmp_path / 'project.json', adopt()[0], 'Identity')
    ctx = ProjectContext(ProjectModel(store.data), store)
    configuration = ConfigurationDraft(lambda: ctx.model, [])
    service = Programming(ctx, configuration, None, lambda: None, asyncio.Lock(), threading.Lock())
    with pytest.raises(ValueError, match='Identitätsgerät'):
        service.prepare(key('1.1.7'), 'x', {}, 'simulation')
