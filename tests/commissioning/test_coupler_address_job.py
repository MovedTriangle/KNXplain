"""Serial-bound coupler address job: fake adapters only, no bus, no network, no device access."""
import asyncio
import copy

import pytest
from device_fixtures import key
from conftest import RAW
from cross_cutting.test_coupler_address_plan import OTHER_SN, SN, description, plan as coupler_plan_for
from commissioning.test_serial_address import plan as device_plan

from knxplain.projects.format import META_KEY, SCHEMA_VERSION
from knxplain.projects.storage import ProjectStore
from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter
from knxplain.commissioning.coupler import CouplerAddressJob, check_coupler_identity
from knxplain.commissioning.project_update import readdress_identity_device

FOREIGN = dict(description=description(serial_number='008300000009'), local_identity=None)


def foreign_plan(target='1.1.0', **changes):
    return coupler_plan_for(target, **{'proj': valid_project(), **FOREIGN, **changes})


def run(adapter=None, p=None, journal=None, approval=None):
    p = p or foreign_plan()
    adapter = adapter or VirtualAddressAdapter(p)
    reports = []
    job = CouplerAddressJob(p, adapter, journal or reports.append)
    return asyncio.run(job.run(p.digest if approval is None else approval)), adapter, job, reports


def test_simulation_moves_foreign_coupler_without_programming_button():
    result, adapter, job, reports = run()
    assert result['status'] == 'verified' and result['verified'] and result['simulated']
    assert result['plan_kind'] == 'coupler' and not adapter.programming_mode
    assert adapter.address == '1.1.0' and len(adapter.writes) == 1
    assert [r['status'] for r in reports] == ['checking', 'delivery_unknown', 'verified']
    after = result['identity_after']
    assert after['program'] is None and after['identity_kind'] == 'serial_only' and after['address'] == '1.1.0'
    with pytest.raises(ValueError, match='erneut'):
        asyncio.run(job.run(foreign_plan().digest))
    assert len(adapter.writes) == 1


def test_wrong_digest_sends_nothing():
    p = foreign_plan()
    adapter = VirtualAddressAdapter(p)
    with pytest.raises(ValueError, match='Freigabe'):
        run(adapter, p, approval='0' * 64)
    assert adapter.writes == []


def test_occupied_target_is_refused_before_writing():
    p = foreign_plan()
    adapter = VirtualAddressAdapter(p, occupied_addresses=['1.1.0'])
    with pytest.raises(ValueError, match='belegt'):
        run(adapter, p)
    assert adapter.writes == []


def test_journal_failure_before_the_write_sends_nothing():
    def broken(report):
        if report['status'] == 'delivery_unknown':
            raise OSError('disk full')
    p = foreign_plan()
    adapter = VirtualAddressAdapter(p)
    with pytest.raises(OSError):
        run(adapter, p, journal=broken)
    assert adapter.writes == []


def test_wrong_identity_after_the_write_stays_delivery_unknown():
    p = foreign_plan()
    adapter = VirtualAddressAdapter(p)
    original = adapter.identity

    async def other_serial(address):
        observation = await original(address)
        return observation | {'serial_number': OTHER_SN} if address == '1.1.0' else observation
    adapter.identity = other_serial
    reports = []
    with pytest.raises(ValueError, match='Identität'):
        asyncio.run(CouplerAddressJob(p, adapter, reports.append).run(p.digest))
    assert reports[-1]['status'] == 'delivery_unknown' and reports[-1]['verified'] is False
    assert len(adapter.writes) == 1


def test_identity_check_accepts_a_serial_only_identity_without_program():
    p = foreign_plan()
    good = asyncio.run(VirtualAddressAdapter(p).identity('15.15.0'))
    check_coupler_identity(good, p, '15.15.0')


@pytest.mark.parametrize('change', [
    pytest.param(dict(program={'manufacturer': 1, 'number': 1, 'version': 1}), id='program'),
    pytest.param(dict(identity_kind=None), id='identity_kind'),
    pytest.param(dict(mask='0x0705'), id='mask'),
    pytest.param(dict(serial_number=OTHER_SN), id='serial'),
    pytest.param(dict(complete=False), id='incomplete')])
def test_identity_check_requires_serial_only_without_program(change):
    p = foreign_plan()
    good = asyncio.run(VirtualAddressAdapter(p).identity('15.15.0'))
    with pytest.raises(ValueError):
        check_coupler_identity(good | change, p, '15.15.0')


def test_job_refuses_gateway_self_and_device_management_path():
    own = coupler_plan_for('1.1.0', proj=valid_project())
    assert own.gateway_self is True
    with pytest.raises(ValueError, match='Gateway'):
        CouplerAddressJob(own, VirtualAddressAdapter(own), lambda report: None)
    moved = coupler_plan_for('1.1.0', proj=valid_project(), strategy='move', path='device_management')
    with pytest.raises(ValueError, match='Gateway|Geräteverwaltung'):
        CouplerAddressJob(moved, VirtualAddressAdapter(moved), lambda report: None)


def test_adapter_for_device_plan_is_unchanged():
    plan = device_plan()
    assert asyncio.run(VirtualAddressAdapter(plan).identity('1.1.10'))['program'] == plan.program


def valid_project():
    """A project in the real format: the coupler as identity device next to a device with a serial number on line 1.1 (1.1.1)."""
    raw = copy.deepcopy(RAW)
    raw['devices']['2917dbd20f7b5633ba519ca8077600e1']['knx_serial_number'] = OTHER_SN
    raw['devices'][key('15.15.0')] = {
        'name': 'IP Router', 'hardware_name': 'IP Router', 'order_number': '', 'manufacturer_name': 'MDT',
        'individual_address': '15.15.0', 'product_source': 'identity', 'communication_object_ids': [],
        'device_id': key('15.15.0'), 'profile_name': f'mdt_ip_router_{key("15.15.0")}',
        'knx_serial_number': SN, 'knx_identity': {'mask': '0x091A', 'serial_number': SN}}
    raw[META_KEY] = {'schema_version': SCHEMA_VERSION, 'name': 'Koppler', 'created': 'x', 'modified': 'x', 'sources': [],
                     'history': []}
    return raw


class RealModel(VirtualAddressAdapter):
    simulated = False  # Tests only: an injected bus contract, never a real socket.


def verified(p=None, adapter_class=RealModel):
    p = p or foreign_plan()
    return run(adapter_class(p), p)[0]


def test_project_update_writes_address_change_with_plan_kind():
    raw = valid_project()
    result, mapping = readdress_identity_device(raw, verified())
    device = result['devices'][key('15.15.0')]
    assert mapping == {} and device['individual_address'] == '1.1.0'
    change = device['address_changes'][-1]
    assert (change['previous_address'], change['address'], change['plan_kind']) == ('15.15.0', '1.1.0', 'coupler')
    assert change['simulated'] is False and change['serial_write_verified'] is True
    assert device['knx_identity']['address'] == '1.1.0' and device['knx_identity']['program'] is None
    assert device['previous_knx_identities'][0]['mask'] == '0x091A'
    assert raw['devices'][key('15.15.0')]['individual_address'] == '15.15.0'


def project_with_moved_coupler():
    changed = valid_project()
    changed['devices'][key('15.15.0')]['individual_address'] = '15.15.9'
    return changed


@pytest.mark.parametrize('project,report,options,message', [
    pytest.param(valid_project, lambda: verified() | {'status': 'delivery_unknown'}, {}, 'bestätigt',
                 id='delivery_unknown'),
    pytest.param(valid_project, verified, {'simulated': True}, 'bestätigt', id='real_report_as_simulated'),
    pytest.param(valid_project, lambda: verified(adapter_class=VirtualAddressAdapter), {}, 'bestätigt',
                 id='simulated_report_as_real'),
    pytest.param(project_with_moved_coupler, verified, {}, 'Projekt', id='changed_project')])
def test_project_update_rejects_wrong_mode_unverified_and_changed_projects(project, report, options, message):
    with pytest.raises(ValueError, match=message):
        readdress_identity_device(project(), report(), **options)


def test_project_update_accepts_a_simulated_report_in_simulated_mode_without_serial_write_verification():
    simulated = verified(adapter_class=VirtualAddressAdapter)
    result, _ = readdress_identity_device(valid_project(), simulated, simulated=True)
    assert result['devices'][key('15.15.0')]['address_changes'][-1]['serial_write_verified'] is False


def test_project_update_leaves_tunnel_addresses_with_keep_strategy():
    raw = valid_project()
    raw['devices'][key('15.15.0')]['tunnel_addresses'] = ['15.15.241']
    result, _ = readdress_identity_device(raw, verified())
    assert result['devices'][key('15.15.0')]['tunnel_addresses'] == ['15.15.241']


class CouplerBus:
    individual_address = '15.15.241'
    gateway_endpoint = {'host': '10.10.1.61', 'port': 3671, 'transport': 'TUNNELING'}
    connection_epoch = 'fixture-session-1'

    def __init__(self, *, lose_ack=False):
        self.adapter, self.lose_ack = None, lose_ack

    def coupler_adapter(self, plan):
        if self.adapter is None:
            self.adapter = RealModel(plan)
            if self.lose_ack:
                original = self.adapter.write

                async def lost():
                    await original()
                    raise TimeoutError('confirmation lost')
                self.adapter.write = lost
        return self.adapter


def service_with_coupler(tmp_path, bus):
    from knxplain.web.app import create_app
    raw = valid_project()
    raw.pop(META_KEY)
    store = ProjectStore.create(tmp_path / 'project.json', raw, 'Koppler')
    app = create_app(store=store, products=[tmp_path / 'product-data'], draft_path=tmp_path / 'draft.json',
                     configuration_path=tmp_path / 'configuration-draft.json')
    service = app.state.address_commissioning
    service.connected_bus = lambda: bus
    plan = foreign_plan(proj=store.data)
    review = {'plan': plan, 'basis': service.basis(plan), 'mode': 'real', 'expires': 0,
              'connection_epoch': bus.connection_epoch}
    return store, service, review

@pytest.mark.integration

def test_service_publishes_verified_coupler_move_to_the_project(tmp_path):
    bus = CouplerBus()
    store, service, review = service_with_coupler(tmp_path, bus)
    report = asyncio.run(service.run(review))
    assert report['plan_kind'] == 'coupler' and report['project_address_updated'] and len(bus.adapter.writes) == 1
    device = ProjectStore.open(store.path).data['devices'][key('15.15.0')]
    assert device['individual_address'] == '1.1.0' and device['address_changes'][-1]['plan_kind'] == 'coupler'
    assert service.jobs() == []


@pytest.mark.integration
def test_lost_confirmation_is_recovered_by_reading_only(tmp_path):
    bus = CouplerBus(lose_ack=True)
    store, service, review = service_with_coupler(tmp_path, bus)
    with pytest.raises(TimeoutError):
        asyncio.run(service.run(review))
    jobs = service.jobs()
    assert len(jobs) == 1 and jobs[0]['status'] == 'delivery_unknown'
    assert ProjectStore.open(store.path).data['devices'][key('15.15.0')]['individual_address'] == '15.15.0'
    recovered = asyncio.run(service.recover(jobs[0]['job_id']))
    assert recovered['project_address_updated'] and recovered['status'] == 'verified'
    assert len(bus.adapter.writes) == 1 and service.jobs() == []
    assert ProjectStore.open(store.path).data['devices'][key('15.15.0')]['individual_address'] == '1.1.0'
