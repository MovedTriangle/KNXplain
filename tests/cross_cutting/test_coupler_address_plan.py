"""Coupler address plan: pure planning, no bus, no network, no device access."""
import copy
from dataclasses import replace

import pytest
from device_fixtures import key

from knxplain.commissioning.coupler import OBSERVATION_S, CouplerAddressPlan, coupler_plan
from knxplain.devices.masks.catalog import MaskCatalog

SN = '008379400c71'
OTHER_SN = '008300000001'
TUNNELS = ['15.15.241', '15.15.242', '15.15.243', '15.15.244']
ROUTER_STATE = {'resources': {'MainLcGrpConfig': {'raw_hex': '03', 'decoded': None, 'status': 'gelesen'}},
                'filter_table': {'status': 'gelesen', 'count': 0}, 'read_only': True}


def device(address, serial, **extra):
    return {'device_id': key(address), 'individual_address': address, 'knx_serial_number': serial, **extra}


def project(**changes):
    coupler = device('15.15.0', SN, product_source='identity', knx_identity={'mask': '0x091A', 'serial_number': SN})
    devices = {key('15.15.0'): coupler, key('1.1.7'): device('1.1.7', OTHER_SN)}
    return {'devices': devices | changes}


def description(**changes):
    slots = [{'address': a, 'usable': True, 'free': a != '15.15.241'} for a in TUNNELS]
    base = {'endpoint': '10.10.1.61:3671', 'individual_address': '15.15.0', 'serial_number': SN, 'name': 'MDT',
            'services': {'device_management': True, 'tunnelling': True, 'tunnelling_tcp': False, 'routing': True},
            'secure': {'supports': False, 'tunnelling_required': None, 'routing_required': None},
            'tunnelling_slots': slots, 'read_only': True}
    return base | changes


def local(**changes):
    base = {'serial_number': SN, 'router_address_device_object': '15.15.0', 'router_address_parameter_object': '15.15.0',
            'additional_addresses': list(TUNNELS), 'problems': {}, 'read_only': True}
    return base | changes


def plan(target='1.1.0', *, proj=None, strategy='keep', **changes):
    values = dict(gateway='10.10.1.61', tunnel_address='15.15.241', local_identity=local(), description=description(),
                  router_state=ROUTER_STATE, tunnel_strategy=strategy)
    return coupler_plan(proj or project(), key('15.15.0'), target, **(values | changes))


def refused(target='1.1.0', match=None, **kwargs):
    with pytest.raises(ValueError, match=match):
        plan(target, **kwargs)


def test_router_and_tunnel_targets_are_accepted():
    result = plan(strategy='move', path='device_management')
    assert isinstance(result, CouplerAddressPlan)
    assert (result.current_address, result.target_address, result.serial_number, result.mask) == ('15.15.0', '1.1.0', SN, 0x091A)
    assert result.tunnel_targets == tuple((a, a.replace('15.15.', '1.1.')) for a in TUNNELS)
    assert result.gateway_self is True and result.path == 'device_management' and result.restart_ms == 5000
    assert result.router_local_address == '15.15.0' and result.observation_s == OBSERVATION_S


def test_keep_strategy_leaves_tunnel_addresses():
    result = plan()
    assert result.tunnel_targets == () and result.path == 'serial'


def test_tunnel_move_needs_device_management_path():
    refused(strategy='move', match='Geräteverwaltung')


@pytest.mark.parametrize('target,expected_error', [
    ('1.1.5', 'Nur Linienkoppler'),
    ('1.0.0', 'Nur Linienkoppler'),
    ('1.2.0', 'nicht belegt'),
    ('0.1.0', 'Nur Linienkoppler'),
    ('15.15.0', 'nicht geändert')
])
def test_non_coupler_unoccupied_or_unchanged_targets_are_refused(target, expected_error):
    refused(target, match=expected_error)


def test_rollback_to_previous_address_is_allowed_on_unoccupied_line():
    proj = project()
    proj['devices'][key('15.15.0')]['address_changes'] = [{'previous_address': '2.3.0', 'address': '15.15.0', 'serial_number': SN.upper()}]
    assert plan('2.3.0', proj=proj).target_address == '2.3.0'
    refused('2.4.0', proj=proj)


def test_occupied_addresses_are_refused():
    refused(proj=project(**{key('1.1.9'): device('1.1.0', OTHER_SN.replace('1', '2'))}), match='belegt')
    proj = project()
    proj['devices'][key('1.1.7')]['tunnel_addresses'] = ['1.1.241']
    refused(proj=proj, strategy='move', path='device_management', match='belegt')


def test_a_gateway_that_requires_secure_is_refused():
    secure = description(secure={'supports': True, 'tunnelling_required': True, 'routing_required': None})
    refused(description=secure, match='Secure')


def test_local_identity_must_match_the_coupler():
    refused(local_identity=local(serial_number='008300000009'), match='Seriennummer')
    refused(local_identity=local(router_address_device_object='1.1.0'), match='Router-Adresse')


def test_description_of_other_address_is_refused():
    refused(description=description(individual_address='1.1.0'), match='Beschreibung')


def test_foreign_coupler_uses_serial_path_without_restart_time():
    result = plan(description=description(serial_number='008300000009'), local_identity=None)
    assert result.gateway_self is False and result.path == 'serial' and result.restart_ms == 0
    assert result.router_local_address is None


def test_missing_restart_time_in_gateway_self_case_is_refused():
    base = MaskCatalog().resolve(0x091A)
    without = replace(base, features={k: v for k, v in base.features.items() if k != 'RestartTime'})
    refused(profile=without, match='RestartTime')


FULL = [{'address': a, 'usable': False, 'free': False} for a in TUNNELS]


def test_a_slot_report_that_calls_our_own_tunnel_unusable_needs_acceptance():
    """Observed on 10.10.1.61 (A1, 24 November 2026): every slot 'not free, not usable', also the one our open
    tunnel uses. A report that is merely full (usable slots, all taken) stays refused, see below."""
    result = plan(description=description(tunnelling_slots=FULL))
    assert result.acceptance_required == ('tunnel_slots_contradicted',)
    assert result.tunnel_slots == tuple((a, False) for a in TUNNELS)


def test_without_our_tunnel_there_is_no_plan_to_accept():
    refused(description=description(tunnelling_slots=FULL), tunnel_address=None, match='Tunnel-Adresse')


def test_unreadable_state_or_unknown_slots_need_acceptance():
    unreadable = {**ROUTER_STATE, 'filter_table': {'status': 'nicht lesbar', 'problem': 'x'}}
    assert 'router_state_unreadable' in plan(router_state=unreadable).acceptance_required
    assert 'router_state_unreadable' in plan(router_state=None).acceptance_required
    unknown = plan(description=description(tunnelling_slots=None))
    assert unknown.acceptance_required == ('tunnel_slots_unknown',) and unknown.tunnel_slots == ()
    assert plan().acceptance_required == ()


def test_no_free_slot_besides_knxplain_is_refused():
    full = description(tunnelling_slots=[{'address': a, 'usable': True, 'free': False} for a in TUNNELS])
    refused(description=full, match='Tunnel')
    one = description(tunnelling_slots=[{'address': a, 'usable': True, 'free': a == '15.15.242'} for a in TUNNELS])
    assert plan(description=one).tunnel_slots[1] == ('15.15.242', True)


def test_preview_names_ha_disconnect_and_new_sender_address():
    preview = plan(strategy='move', path='device_management').preview()
    impact = ' '.join(preview['network_impact'])
    assert 'HA-Absenderadresse wechselt von' in impact and '15.15.241' in impact and '1.1.241' in impact
    assert preview['service'] == 'M_PropWrite' and preview['cemi_hex'] and 'apdu_hex' not in preview
    assert preview['programming_button_required_by_workflow'] is False
    assert preview['approval_digest'] == plan(strategy='move', path='device_management').digest


def test_keep_preview_has_no_sender_address_change_and_serial_apdu():
    preview = plan().preview()
    assert 'HA-Absenderadresse wechselt' not in ' '.join(preview['network_impact'])
    assert preview['service'] == 'IndividualAddressSerialWrite' and preview['apdu_hex'] and 'cemi_hex' not in preview


def test_digest_binds_path_targets_slots_and_router_state():
    base = plan(strategy='move', path='device_management')
    assert base.digest == plan(strategy='move', path='device_management').digest
    assert base.digest != plan().digest
    assert base.digest != replace(base, tunnel_targets=base.tunnel_targets[:2]).digest
    assert base.digest != replace(base, tunnel_slots=()).digest
    changed = copy.deepcopy(ROUTER_STATE)
    changed['resources']['MainLcGrpConfig']['raw_hex'] = '01'
    assert base.digest != plan(strategy='move', path='device_management', router_state=changed).digest


def test_application_device_is_refused():
    proj = project()
    proj['devices'][key('15.15.0')]['product_source'] = 'application'
    refused(proj=proj, match='Identitätsgerät')
