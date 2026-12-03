"""Gateway self readdressing via device management: fake gateway only, no bus, no network, no device access."""
import asyncio
import copy
from dataclasses import asdict
import json

import pytest
from device_fixtures import key
from commissioning.test_coupler_address_job import valid_project
from cross_cutting.test_coupler_address_plan import SN, TUNNELS, plan as coupler_plan_for, project as plain_project
from xknx.cemi import CEMIFrame, CEMIMessageCode, CEMIMPropWriteResponse

from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter
from knxplain.commissioning.coupler import GatewaySelfJob, recover_gateway_self, rollback_plan, tunnel_kept_reason
from knxplain.projects.format import META_KEY
from knxplain.projects.storage import ProjectStore
from knxplain.transport.apdu import APDUError
from knxplain.transport.local_identity import LocalAddressWriter
from knxplain.web.app import create_app

GROUPS = ['1/1/1', '1/1/2', '1/1/3']
OLD, NEW = 'epoch-1', 'epoch-2'


def observation(seen):
    # Two sightings each: a group seen only once in the baseline proves no regression when it is missing later.
    return {'transport': 'tunnel', 'group_addresses': {g: 2 for g in seen}, 'project_groups': GROUPS,
            'project_groups_seen': sorted(seen), 'sources_on_line': [], 'duration_s': 60, 'started': None, 'finished': None}


class FakeGateway:
    """The gateway as seen over one tunnel; every mutating step is recorded."""
    simulated = False

    def __init__(self, plan, *, description_follows=True, bad_step=None, stale_epoch=False, seen_after=GROUPS,
                 tunnel_after=None, occupied_addresses=()):
        self.plan, self.steps, self.bad_step = plan, [], bad_step
        self.bus = VirtualAddressAdapter(plan, occupied_addresses=occupied_addresses)
        self.epoch, self.stale_epoch, self.description_follows = OLD, stale_epoch, description_follows
        self.description_ia = self.local_ia = plan.current_address
        self.additional, self.seen, self.seen_after, self.observed = list(TUNNELS), GROUPS, seen_after, 0
        self.tunnel_address = plan.tunnel_address
        self.tunnel_after = tunnel_after

    def write_steps(self):
        p = self.plan
        if p.path == 'serial':
            return ['serial_write']
        return (['tunnel_addresses'] if p.tunnel_targets else []) + ['router_address']

    async def write_step(self, name):
        self.steps.append(name)
        if name == self.bad_step:
            return {'step': name, 'confirmed': False, 'detail': 'Problemcode 7'}
        if name == 'tunnel_addresses':
            self.additional = [new for _, new in self.plan.tunnel_targets]
            self.tunnel_address = dict(self.plan.tunnel_targets).get(self.plan.tunnel_address, self.plan.tunnel_address)
        else:
            self.local_ia = self.bus.address = self.plan.target_address
            if self.description_follows or name == 'serial_write':
                self.description_ia = self.plan.target_address
        return {'step': name, 'confirmed': True, 'detail': ''}

    async def reconnect(self, restart_ms, old_epoch):
        assert restart_ms == self.plan.restart_ms and old_epoch == OLD
        self.epoch = OLD if self.stale_epoch else NEW
        if self.tunnel_after:
            self.tunnel_address = self.tunnel_after
        return self.epoch

    def restart_applied(self):
        self.description_ia, self.epoch = self.plan.target_address, 'epoch-3'

    async def collect(self):
        return {'epoch': self.epoch, 'tunnel_address': self.tunnel_address,
                'description': {'individual_address': self.description_ia, 'serial_number': SN},
                'local_identity': {'serial_number': SN, 'router_address_device_object': self.local_ia,
                                   'router_address_parameter_object': self.local_ia,
                                   'additional_addresses': self.additional}}

    async def observe(self, duration_s):
        self.observed += 1
        return observation(self.seen if self.observed == 1 else self.seen_after)

    async def identity(self, address):
        return await self.bus.identity(address)

    async def occupied(self, address):
        return await self.bus.occupied(address)


def dm_plan(**changes):
    return coupler_plan_for('1.1.0', strategy='move', path='device_management', **changes)


def run(plan=None, **options):
    plan = plan or dm_plan()
    gateway = FakeGateway(plan, **options)
    reports = []
    job = GatewaySelfJob(plan, gateway, reports.append)
    try:
        return asyncio.run(job.run(plan.digest)), gateway, reports
    except Exception as error:
        return error, gateway, reports


def statuses(reports):
    result = []
    for report in reports:
        if not result or result[-1] != report['status']:
            result.append(report['status'])
    return result


def test_dm_path_writes_tunnel_then_router_address_and_checks_each_con():
    report, gateway, reports = run()
    assert gateway.steps == ['tunnel_addresses', 'router_address']
    assert report['status'] == 'verified' and report['verified'] is True and report['plan_kind'] == 'coupler'
    assert [(w['step'], w['confirmed']) for w in report['writes']] == [('tunnel_addresses', True), ('router_address', True)]
    assert statuses(reports) == ['checking', 'observing_before', 'delivery_unknown', 'awaiting_reconnect', 'verified']
    assert report['identity_after']['address'] == '1.1.0' and report['rollback_offer'] is False
    assert report['cause'] is None
    json.dumps(report)


def test_negative_con_stops_without_further_writes():
    error, gateway, reports = run(bad_step='tunnel_addresses')
    assert isinstance(error, ValueError) and 'Problemcode 7' in str(error)
    assert gateway.steps == ['tunnel_addresses'] and gateway.local_ia == '15.15.0'
    assert reports[-1]['status'] == 'delivery_unknown' and reports[-1]['verified'] is False
    assert reports[-1]['writes'][-1]['confirmed'] is False


def test_verified_only_with_all_evidence_in_new_epoch():
    report, _, _ = run()
    assert report['epoch_before'] == OLD and report['epoch_after'] == NEW
    assert all(report['checks'][name] for name in 'abcde')
    error, gateway, reports = run(tunnel_after='15.15.250')
    assert isinstance(error, ValueError) and 'Tunnel' in str(error)
    assert reports[-1]['status'] == 'delivery_unknown' and reports[-1]['checks']['c'] is False


def test_description_old_local_new_is_pending_restart():
    report, gateway, _ = run(description_follows=False)
    assert report['status'] == 'written_pending_restart' and report['verified'] is False
    assert report['checks']['a'] is False and report['checks']['b'] is True
    assert 'Neustart' in report['reason'] and gateway.steps == ['tunnel_addresses', 'router_address']


def test_kept_tunnel_with_target_address_asks_for_a_new_connection():
    # A2 on the MDT gateway: both writes take effect at once and the tunnel is not dropped
    error, gateway, reports = run(stale_epoch=True)
    assert isinstance(error, ValueError) and str(error) == tunnel_kept_reason()
    assert reports[-1]['status'] == 'delivery_unknown' and reports[-1]['verified'] is False
    assert reports[-1]['checks']['a'] and reports[-1]['checks']['b'] and gateway.observed == 1
    assert reports[-1]['cause'] == 'tunnel_kept'


def test_old_epoch_without_target_address_keeps_the_epoch_reason():
    error, _, reports = run(stale_epoch=True, description_follows=False, bad_step=None)
    assert str(error) != tunnel_kept_reason() and 'Epoche' in str(error)
    assert reports[-1]['cause'] == 'no_new_epoch'


def test_forwarding_regression_offers_rollback_and_is_not_verified():
    report, gateway, _ = run(seen_after=['1/1/1'])
    assert report['status'] == 'forwarding_regression' and report['verified'] is False
    assert report['rollback_offer'] is True and report['forwarding']['missing_project_groups'] == ['1/1/2', '1/1/3']
    assert gateway.steps == ['tunnel_addresses', 'router_address']


def test_inconclusive_observation_is_not_verified():
    plan = dm_plan()
    gateway = FakeGateway(plan)
    gateway.seen = []
    reports = []
    with pytest.raises(ValueError, match='Weiterleitung'):
        asyncio.run(GatewaySelfJob(plan, gateway, reports.append).run(plan.digest))
    assert reports[-1]['status'] == 'delivery_unknown' and reports[-1]['verified'] is False


def test_recover_after_manual_restart_verifies_without_writing():
    report, gateway, _ = run(description_follows=False)
    assert report['status'] == 'written_pending_restart'
    writes = list(gateway.steps)
    gateway.restart_applied()
    recovered = asyncio.run(recover_gateway_self(report, gateway))
    assert recovered['status'] == 'verified' and recovered['verified'] is True and recovered['position'] == 'target'
    assert recovered['identity_after']['address'] == '1.1.0' and gateway.steps == writes


def test_recover_without_new_epoch_stays_open():
    report, gateway, _ = run(description_follows=False)
    gateway.epoch = OLD
    recovered = asyncio.run(recover_gateway_self(report, gateway))
    assert recovered['status'] != 'verified' and recovered['verified'] is False and recovered['position'] == 'open'


def test_recover_reports_original_address_without_writing():
    plan = dm_plan()
    gateway = FakeGateway(plan)
    report = {'plan': json.loads(json.dumps(asdict(plan))), 'status': 'delivery_unknown',
              'epoch_before': OLD, 'observation_before': observation(GROUPS), 'plan_kind': 'coupler'}
    gateway.epoch = NEW
    recovered = asyncio.run(recover_gateway_self(report, gateway))
    assert recovered['position'] == 'origin' and recovered['status'] == 'confirmed_at_original_address'
    assert recovered['verified'] is False and gateway.steps == []


def test_serial_path_keeps_tunnel_addresses():
    plan = coupler_plan_for('1.1.0')
    assert plan.gateway_self and plan.path == 'serial' and plan.tunnel_targets == ()
    report, gateway, _ = run(plan)
    assert gateway.steps == ['serial_write'] and gateway.tunnel_address == '15.15.241'
    assert gateway.additional == list(TUNNELS) and report['status'] == 'verified'


def test_wrong_digest_sends_nothing():
    plan = dm_plan()
    gateway = FakeGateway(plan)
    with pytest.raises(ValueError, match='Freigabe'):
        asyncio.run(GatewaySelfJob(plan, gateway, lambda r: None).run('0' * 64))
    assert gateway.steps == []


@pytest.mark.parametrize('occupied', ['1.1.0', '1.1.241'], ids=['router_target', 'tunnel_target'])
def test_occupied_target_sends_nothing(occupied):
    error, gateway, _ = run(occupied_addresses=[occupied])
    assert isinstance(error, ValueError) and 'belegt' in str(error) and gateway.steps == []


def test_baseline_mismatch_sends_nothing():
    plan = dm_plan()
    gateway = FakeGateway(plan)
    gateway.local_ia = '1.1.0'
    with pytest.raises(ValueError, match='Router-Adresse'):
        asyncio.run(GatewaySelfJob(plan, gateway, lambda r: None).run(plan.digest))
    assert gateway.steps == []


def test_journal_failure_before_the_first_write_sends_nothing():
    plan = dm_plan()
    gateway = FakeGateway(plan)

    def broken(report):
        if report['status'] == 'delivery_unknown':
            raise OSError('disk full')
    with pytest.raises(OSError):
        asyncio.run(GatewaySelfJob(plan, gateway, broken).run(plan.digest))
    assert gateway.steps == []


class WriteConnection:
    """Local device management that answers every M_PropWrite; `problem` makes the confirmation negative."""
    def __init__(self, problem=None):
        self.sent, self.problem = [], problem

    async def request(self, frame, *, matches):
        self.sent.append(frame)
        assert frame.code == CEMIMessageCode.M_PROP_WRITE_REQ
        info = copy.deepcopy(frame.data.property_info)
        if self.problem is not None:
            info.number_of_elements = 0
            response = CEMIMPropWriteResponse(property_info=info, error_code=self.problem)
        else:
            response = CEMIMPropWriteResponse(property_info=info)
        reply = CEMIFrame(code=CEMIMessageCode.M_PROP_WRITE_CON, data=response)
        assert matches(reply)
        return reply


def writer(connection, plan=None):
    plan = plan or dm_plan()
    return LocalAddressWriter(connection, .1, router_address=plan.target_address,
                              additional_addresses=[new for _, new in plan.tunnel_targets]), plan


def test_writer_sends_exactly_the_previewed_frames_and_checks_the_con():
    connection = WriteConnection()
    local, plan = writer(connection)
    preview = plan.preview()
    tunnels = asyncio.run(local.write('tunnel_addresses'))
    router = asyncio.run(local.write('router_address'))
    assert tunnels['confirmed'] is True and router['confirmed'] is True
    assert [r['request_hex'] for r in local.audit] == [preview['tunnel_cemi_hex'], preview['cemi_hex']]
    assert all('confirmation_hex' in r for r in local.audit) and len(connection.sent) == 2


def test_writer_reports_a_negative_con_as_unconfirmed():
    local, _ = writer(WriteConnection(problem=7))
    result = asyncio.run(local.write('router_address'))
    assert result['confirmed'] is False and 'Problemcode 7' in result['detail']
    assert local.audit[0]['problem_code'] == 7


@pytest.mark.parametrize('step', ['filter_table', 'router_properties', 'restart', '', None])
def test_writer_refuses_every_other_property_without_sending(step):
    connection = WriteConnection()
    local, _ = writer(connection)
    with pytest.raises(APDUError):
        asyncio.run(local.write(step))
    assert connection.sent == []


def test_writer_refuses_non_coupler_router_address_and_empty_tunnel_write():
    with pytest.raises(APDUError):
        LocalAddressWriter(WriteConnection(), .1, router_address='1.1.5')
    connection = WriteConnection()
    local, _ = writer(connection, coupler_plan_for('1.1.0'))
    with pytest.raises(APDUError):
        asyncio.run(local.write('tunnel_addresses'))
    assert connection.sent == []


class GatewayBus:
    individual_address = '15.15.241'
    gateway_endpoint = {'host': '10.10.1.61', 'port': 3671, 'transport': 'TUNNELING'}
    connection_epoch = OLD

    def __init__(self, **options):
        self.adapter, self.options = None, options

    def gateway_adapter(self, plan, project_groups):
        if self.adapter is None:
            self.adapter = FakeGateway(plan, **self.options)
        return self.adapter


def gateway_service(tmp_path, bus, **plan_changes):
    raw = valid_project()
    raw.pop(META_KEY)
    raw['devices'][key('15.15.0')]['tunnel_addresses'] = list(TUNNELS)
    store = ProjectStore.create(tmp_path / 'project.json', raw, 'Koppler')
    app = create_app(store=store, products=[tmp_path / 'product-data'], draft_path=tmp_path / 'draft.json',
                     configuration_path=tmp_path / 'configuration-draft.json')
    service = app.state.address_commissioning
    service.connected_bus = lambda: bus
    plan = dm_plan(proj=store.data, **plan_changes)
    return store, service, {'plan': plan, 'basis': service.basis(plan), 'mode': 'real', 'expires': 0,
                            'connection_epoch': bus.connection_epoch}


def stored_device(store):
    return ProjectStore.open(store.path).data['devices'][key('15.15.0')]


def test_service_publishes_verified_gateway_move_with_tunnel_addresses(tmp_path):
    bus = GatewayBus()
    store, service, review = gateway_service(tmp_path, bus)
    report = asyncio.run(service.run(review))
    assert report['status'] == 'verified' and report['project_address_updated'] and service.jobs() == []
    device = stored_device(store)
    assert device['individual_address'] == '1.1.0'
    assert device['tunnel_addresses'] == [a.replace('15.15.', '1.1.') for a in TUNNELS]
    assert bus.adapter.steps == ['tunnel_addresses', 'router_address']


def test_service_keeps_pending_restart_open_until_read_only_recovery(tmp_path):
    bus = GatewayBus(description_follows=False)
    store, service, review = gateway_service(tmp_path, bus)
    report = asyncio.run(service.run(review))
    assert report['status'] == 'written_pending_restart' and not report.get('project_address_updated')
    jobs = service.jobs()
    assert [j['status'] for j in jobs] == ['written_pending_restart']
    assert stored_device(store)['individual_address'] == '15.15.0'
    with pytest.raises(ValueError, match='Zustandsklärung'):
        service.prepare(key('15.15.0'), '1.1.0', 'simulation')
    writes = list(bus.adapter.steps)
    bus.adapter.restart_applied()
    recovered = asyncio.run(service.recover(jobs[0]['job_id']))
    assert recovered['status'] == 'verified' and recovered['project_address_updated'] and service.jobs() == []
    assert bus.adapter.steps == writes and stored_device(store)['individual_address'] == '1.1.0'


def test_service_keeps_forwarding_regression_open_and_project_unchanged(tmp_path):
    bus = GatewayBus(seen_after=['1/1/1'])
    store, service, review = gateway_service(tmp_path, bus)
    report = asyncio.run(service.run(review))
    assert report['status'] == 'forwarding_regression' and report['rollback_offer'] is True
    assert [j['status'] for j in service.jobs()] == ['forwarding_regression']
    assert stored_device(store)['individual_address'] == '15.15.0'
    recovered = asyncio.run(service.recover(service.jobs()[0]['job_id']))
    assert recovered['status'] == 'forwarding_regression' and bus.adapter.steps.count('router_address') == 1


def test_simulation_runs_the_gateway_job_on_the_virtual_gateway(tmp_path):
    bus = GatewayBus()
    store, service, review = gateway_service(tmp_path, bus)
    review['mode'] = 'simulation'
    report = asyncio.run(service.run(review))
    assert report['status'] == 'verified' and report['simulated'] is True and report['project_preview']
    assert bus.adapter is None and stored_device(store)['individual_address'] == '15.15.0' and service.jobs() == []


def regression_report():
    report, _, _ = run(seen_after=['1/1/1'])
    assert report['status'] == 'forwarding_regression'
    return json.loads(json.dumps(report))


def test_rollback_plan_targets_previous_addresses():
    report = regression_report()
    original = dm_plan()
    plan = rollback_plan(plain_project(), key('15.15.0'), report)
    assert (plan.current_address, plan.target_address) == ('1.1.0', '15.15.0')
    assert plan.tunnel_targets == tuple((new, old) for old, new in original.tunnel_targets)
    assert plan.tunnel_address == '1.1.241' and plan.router_local_address == '1.1.0'
    assert plan.gateway_self and plan.path == 'device_management' and plan.serial_number == original.serial_number
    assert plan.write_steps() == ['tunnel_addresses', 'router_address'] and plan.digest != original.digest
    assert plan.preview()['programming_button_required_by_workflow'] is False


@pytest.mark.parametrize('change', [dict(status='verified', verified=True), dict(rollback_offer=False), dict(plan_kind='address')],
                         ids=['verified', 'no_offer', 'address_plan'])
def test_rollback_plan_refuses_a_report_without_an_offered_rollback(change):
    report = regression_report()
    with pytest.raises(ValueError, match='Rücknahme'):
        rollback_plan(plain_project(), key('15.15.0'), report | change)


def test_rollback_plan_refuses_a_project_that_moved_on():
    moved = plain_project()
    moved['devices'][key('15.15.0')]['individual_address'] = '15.15.9'
    with pytest.raises(ValueError, match='Projekt'):
        rollback_plan(moved, key('15.15.0'), regression_report())


def test_rollback_plan_refuses_another_device():
    with pytest.raises(ValueError, match='Gerät'):
        rollback_plan(plain_project(), key('1.1.7'), regression_report())


def regressed_service(tmp_path):
    bus = GatewayBus(seen_after=['1/1/1'])
    store, service, review = gateway_service(tmp_path, bus)
    report = asyncio.run(service.run(review))
    assert report['status'] == 'forwarding_regression'
    first, bus.adapter, bus.individual_address = bus.adapter, None, '1.1.241'
    return store, service, bus, report, first


def test_rollback_offer_after_regression_does_not_execute(tmp_path):
    store, service, bus, report, first = regressed_service(tmp_path)
    assert first.steps == ['tunnel_addresses', 'router_address'] and service.reviews == {}
    assert bus.adapter is None and [j['status'] for j in service.jobs()] == ['forwarding_regression']
    job_id = service.jobs()[0]['job_id']
    preview = service.prepare_rollback(job_id, 'real')
    assert preview['plan']['target_address'] == '15.15.0' and preview['rollback_of'] == job_id
    assert bus.adapter is None and first.steps == ['tunnel_addresses', 'router_address']
    assert len(service.reviews) == 1 and [j['status'] for j in service.jobs()] == ['forwarding_regression']
    assert stored_device(store)['individual_address'] == '15.15.0'


def test_rollback_requires_own_approval(tmp_path):
    store, service, bus, report, first = regressed_service(tmp_path)
    job_id = service.jobs()[0]['job_id']
    preview = service.prepare_rollback(job_id, 'real')
    token, device_id = preview['review_token'], key('15.15.0')
    original_digest = dm_plan(proj=store.data).digest
    with pytest.raises(ValueError, match='Bestätigung'):
        service.consume(device_id, token, original_digest, True)
    token = service.prepare_rollback(job_id, 'real')['review_token']
    with pytest.raises(ValueError, match='Bestätigung'):
        service.consume(device_id, token, preview['approval_digest'], False)
    token = service.prepare_rollback(job_id, 'real')['review_token']
    review = service.consume(device_id, token, preview['approval_digest'], True, preview['acceptance_required'])
    assert review['rollback_of'] == job_id and bus.adapter is None


def test_approved_rollback_restores_addresses_and_closes_the_offer(tmp_path):
    store, service, bus, report, first = regressed_service(tmp_path)
    job_id = service.jobs()[0]['job_id']
    preview = service.prepare_rollback(job_id, 'real')
    review = service.consume(key('15.15.0'), preview['review_token'], preview['approval_digest'], True, preview['acceptance_required'])
    bus.options = {}
    rollback = asyncio.run(service.run(review))
    assert rollback['status'] == 'verified' and bus.adapter.steps == ['tunnel_addresses', 'router_address']
    assert bus.adapter.local_ia == '15.15.0' and service.jobs() == []
    assert json.loads((service.job_folder(job_id) / 'report.json').read_text())['status'] == 'rolled_back'
    device = stored_device(store)
    assert device['individual_address'] == '15.15.0' and device['tunnel_addresses'] == list(TUNNELS)


def test_rollback_pending_restart_is_closed_by_read_only_recovery(tmp_path):
    store, service, bus, report, first = regressed_service(tmp_path)
    origin_id = service.jobs()[0]['job_id']
    preview = service.prepare_rollback(origin_id, 'real')
    review = service.consume(key('15.15.0'), preview['review_token'], preview['approval_digest'], True, preview['acceptance_required'])
    bus.options = {'description_follows': False}
    pending = asyncio.run(service.run(review))
    assert pending['status'] == 'written_pending_restart'
    assert {j['status'] for j in service.jobs()} == {'forwarding_regression', 'written_pending_restart'}
    rollback_id = next(j['job_id'] for j in service.jobs() if j['status'] == 'written_pending_restart')
    writes = list(bus.adapter.steps)
    bus.adapter.restart_applied()
    recovered = asyncio.run(service.recover(rollback_id))
    assert recovered['status'] == 'verified' and bus.adapter.steps == writes and service.jobs() == []
    assert json.loads((service.job_folder(origin_id) / 'report.json').read_text())['status'] == 'rolled_back'
    assert stored_device(store)['individual_address'] == '15.15.0'
