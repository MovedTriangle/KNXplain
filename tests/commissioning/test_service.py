"""AddressCommissioning end to end with a real project folder and a model bus. No socket is opened."""
import asyncio
import copy
import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from commissioning.conftest import COUPLER, COUPLER_SERIAL, DEVICE, NEIGHBOUR, SERIAL, make_project, refused
from commissioning.test_coupler import plan_for
from configuration.conftest import translated
from knxplain.commissioning.recovery import _bus_adapter
from knxplain.commissioning.adapter.virtual import (SIMULATED_SERIAL, VirtualAddressAdapter, VirtualGatewayAdapter,
                                                    VirtualNewDeviceAdapter)
from knxplain.commissioning.publishing import assert_published_identity, recover_local_files
from knxplain.commissioning.service import AddressCommissioning
from knxplain.projects.format import META_KEY, read_project
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.storage.atomic import ProjectTransaction

ENDPOINT = {'host': '10.10.1.61', 'port': 3671, 'transport': 'TUNNELING'}


class BusDevice(VirtualAddressAdapter):
    """The model device behind a real (non-simulated) adapter; hooks let a test act between the steps."""
    simulated = False

    def __init__(self, plan, world):
        super().__init__(plan)
        self.world = world
        self.world.adapters.append(self)

    async def occupied(self, address):
        self.world.before_write()
        return await super().occupied(address)

    async def write(self):
        await super().write()
        self.world.after_write()

    async def identity(self, address):
        self.world.busy_seen.append(self.world.service.busy)
        if self.world.device_lost:
            raise TimeoutError('no answer')
        if address != self.address and self.world.device_at_target:
            self.address = address
        return await super().identity(address)


class World:
    def __init__(self, root):
        raw = make_project()
        raw.pop(META_KEY)
        raw['info'] = {}
        ProjectStore.create(root / 'project.json', raw, 'Haus')
        self.root, self.store = root, ProjectStore.open(root / 'project.json')
        self.adapters, self.device_lost, self.device_at_target = [], False, False
        self.before_write = self.after_write = lambda: None
        self.busy_seen, self.reloads, self.reading, self.links = [], [], None, []
        self.configuration = SimpleNamespace(path=root / 'configuration.json', entries=lambda: dict(self.entries),
                                             reading_bytes=lambda device: self.reading if device == DEVICE else None,
                                             reload=lambda: self.reloads.append('configuration'))
        self.entries = {DEVICE: {'values': {'p1': 3}}}
        self.draft = SimpleNamespace(plans=lambda: list(self.links), _flatten=lambda links: [],
                                     reload=lambda model: self.reloads.append(('draft', type(model).__name__)))
        self.configuration.path.write_text('{}')
        (root / 'links.json').write_text('{}')
        self.ctx = SimpleNamespace(store=self.store, model=ProjectModel(self.store.data), editable=True,
                                   reload=lambda apply: apply(ProjectModel(self.store.data)))
        self.bus = SimpleNamespace(gateway_endpoint=dict(ENDPOINT), individual_address='1.1.250',
                                   connection_epoch='epoch-1', address_adapter=lambda plan: BusDevice(plan, self))
        self.connected = True
        self.service = AddressCommissioning(self.ctx, self.configuration, self.draft, root / 'links.json',
                                            lambda: self.bus if self.connected else None)

    def review(self, mode='real', target='1.1.9'):
        preview = self.service.prepare(DEVICE, target, mode)
        return preview, self.service.consume(DEVICE, preview['review_token'], preview['approval_digest'], True)

    def run(self, mode='real'):
        return asyncio.run(self.service.run(self.review(mode)[1]))

    def edit(self, change):
        """Change the saved project like the web server does, then reload the model."""
        data = copy.deepcopy(self.store.data)
        change(data)
        self.store.save('edit', ['test edit'], data)
        self.store.data = read_project(self.store.path)
        self.ctx.model = ProjectModel(self.store.data)

    def project_address(self):
        return read_project(self.store.path)['devices'][DEVICE]['individual_address']

    def job_reports(self):
        return [json.loads(p.read_text()) for p in sorted((self.root / 'address-jobs').glob('*/report.json'))]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


class TestRealJob:
    def test_verified_change_is_published_into_project_drafts_and_backup(self, world):
        report = world.run()
        assert report['status'] == 'verified' and report['project_address_updated'] is True
        assert world.project_address() == '1.1.9'
        configuration = json.loads(world.configuration.path.read_text())
        assert configuration['devices'][DEVICE]['readdress_pending'] is True
        assert configuration['devices'][DEVICE]['previous_address'] == '1.1.4'
        assert json.loads((world.root / 'links.json').read_text())['format'] == 'knxplain-link-draft'
        backup = world.root / 'backups' / f"project-address-{report['job_id']}.json"
        assert json.loads(backup.read_bytes())['devices'][DEVICE]['address'] == '1.1.4'
        assert world.service.jobs() == [] and len(world.adapters[0].writes) == 1

    def test_project_file_changed_during_the_job_blocks_the_takeover(self, world):
        def edit_drafts():
            (world.root / 'links.json').write_text('{"edited": true}')
        world.after_write = edit_drafts
        with refused():
            world.run()
        assert world.project_address() == '1.1.4'
        [job] = world.service.jobs()
        assert job['status'] == 'verified'

    @pytest.mark.parametrize('change', [
        lambda w: w.configuration.path.write_text('{"changed": 1}'),
        lambda w: setattr(w.bus, 'connection_epoch', 'epoch-2'),
    ])
    def test_a_write_refused_by_the_guard_closes_the_job_as_rejected(self, world, change):
        world.before_write = lambda: change(world)
        with refused():
            world.run()
        assert world.adapters[0].writes == []
        [report] = world.job_reports()
        assert (report['status'], report['write_attempted'], report['verified']) == ('rejected', False, False)
        assert report['error'].startswith('WriteNotSent: ')
        assert world.service.jobs() == [] and world.service.busy is False
        world.before_write = lambda: None
        world.bus.connection_epoch = 'epoch-2'
        assert world.service.prepare(DEVICE, '1.1.9', 'real')['review_token']  # usable again at once

    def test_an_open_job_blocks_new_previews_and_runs(self, world):
        world.device_lost = False
        world.after_write = lambda: setattr(world, 'device_lost', True)
        with pytest.raises(TimeoutError):
            world.run()
        assert [job['status'] for job in world.service.jobs()] == ['delivery_unknown']
        with refused():
            world.service.prepare(DEVICE, '1.1.10', 'real')
        assert world.service.capabilities()['pending_jobs'][0]['status'] == 'delivery_unknown'


class TestSimulation:
    def test_simulation_writes_a_candidate_and_leaves_the_project(self, world):
        report = world.run('simulation')
        assert report['status'] == 'verified' and report['simulated'] is True
        assert world.project_address() == '1.1.4'
        candidate = json.loads((world.root / 'address-jobs' / report['job_id'] / 'project-candidate.json')
                               .read_text())
        assert candidate['devices'][DEVICE]['address'] == '1.1.9'
        assert report['project_preview']['parameter_proposal_requires_fresh_read'] is True
        assert world.service.jobs() == []

    def test_simulation_needs_no_bus(self, world):
        world.connected = False
        assert world.run('simulation')['status'] == 'verified'
        assert world.service.capabilities()['real_available'] is False


class TestReview:
    def test_preview_shows_the_plan_and_its_effects(self, world):
        preview, _ = world.review()
        assert preview['plan']['target_address'] == '1.1.9' and preview['mode'] == 'real'
        assert preview['device_support_verified'] is False and len(preview['project_effects']) == 3

    @pytest.mark.parametrize('field', ['address', 'approval', 'confirmed'])
    def test_confirmation_must_match_the_preview_exactly(self, world, field):
        preview = world.service.prepare(DEVICE, '1.1.9', 'real')
        arguments = {'address': DEVICE, 'approval': preview['approval_digest'], 'confirmed': True}
        arguments[field] = {'address': NEIGHBOUR, 'approval': '0' * 64, 'confirmed': 'yes'}[field]
        with refused():
            world.service.consume(arguments['address'], preview['review_token'], arguments['approval'],
                                  arguments['confirmed'])

    def test_a_preview_can_be_used_once(self, world):
        preview = world.service.prepare(DEVICE, '1.1.9', 'real')
        world.service.consume(DEVICE, preview['review_token'], preview['approval_digest'], True)
        with refused():
            world.service.consume(DEVICE, preview['review_token'], preview['approval_digest'], True)

    def test_expired_preview_is_refused(self, world, monkeypatch):
        preview = world.service.prepare(DEVICE, '1.1.9', 'real')
        world.service.reviews[preview['review_token']]['expires'] = 0
        with refused():
            world.service.consume(DEVICE, preview['review_token'], preview['approval_digest'], True)

    @pytest.mark.parametrize('change', [
        lambda w: setattr(w.bus, 'individual_address', '1.1.251'),
        lambda w: setattr(w.bus, 'connection_epoch', 'epoch-2'),
        lambda w: w.bus.gateway_endpoint.update(host='10.10.1.62'),
        lambda w: setattr(w, 'connected', False),
        lambda w: w.configuration.path.write_text('{"changed": 1}'),
    ])
    def test_changed_tunnel_or_local_files_invalidate_the_preview(self, world, change):
        preview = world.service.prepare(DEVICE, '1.1.9', 'real')
        change(world)
        with refused():
            world.service.consume(DEVICE, preview['review_token'], preview['approval_digest'], True)

    @pytest.mark.parametrize('change', [
        lambda w: setattr(w, 'connected', False),
        lambda w: w.bus.gateway_endpoint.update(transport='TUNNELING_TCP'),
        lambda w: w.bus.gateway_endpoint.update(port=3700),
    ])
    def test_real_preview_needs_the_checked_udp_tunnel(self, world, change):
        change(world)
        with refused():
            world.service.prepare(DEVICE, '1.1.9', 'real')

    def test_unknown_mode_and_external_project_edit_are_refused(self, world):
        with refused():
            world.service.prepare(DEVICE, '1.1.9', 'dry-run')
        world.store.path.write_text(world.store.path.read_text().replace('"1.1.7"', '"1.1.8"'))
        with refused():
            world.service.prepare(DEVICE, '1.1.9', 'real')

    def test_previews_are_limited(self, world):
        for _ in range(64):
            world.service.prepare(DEVICE, '1.1.9', 'simulation')
        with refused():
            world.service.prepare(DEVICE, '1.1.9', 'simulation')


class TestRecovery:
    def open_job(self, world):
        world.after_write = lambda: setattr(world, 'device_lost', True)
        with pytest.raises(TimeoutError):
            world.run()
        world.device_lost = False
        return world.service.jobs()[0]['job_id']

    def test_device_found_at_the_target_is_verified_and_published(self, world):
        job_id = self.open_job(world)
        world.device_at_target = True
        report = asyncio.run(world.service.recover(job_id))
        assert report['status'] == 'verified' and report['project_address_updated'] is True
        assert world.project_address() == '1.1.9' and world.service.jobs() == []

    def test_device_found_at_the_origin_closes_the_job_without_a_change(self, world):
        job_id = self.open_job(world)
        world.adapters.clear()
        world.bus.address_adapter = lambda plan: VirtualAddressAdapter(plan)  # the device never moved
        report = asyncio.run(world.service.recover(job_id))
        assert report['status'] == 'confirmed_at_original_address' and report['verified'] is False
        assert world.project_address() == '1.1.4' and world.service.jobs() == []

    def test_recovery_reads_only(self, world):
        job_id = self.open_job(world)
        world.device_at_target = True
        asyncio.run(world.service.recover(job_id))
        assert all(adapter.writes == [] for adapter in world.adapters[1:])

    def test_recovery_needs_the_bus_and_a_valid_job(self, world):
        job_id = self.open_job(world)
        world.connected = False
        with refused():
            asyncio.run(world.service.recover(job_id))
        for bad in ('../x', job_id.upper(), job_id[:-1], None):
            with refused():
                asyncio.run(world.service.recover(bad))

    def test_simulation_is_never_recovered_into_the_project(self, world):
        world.run('simulation')
        job_id = world.job_reports()[0]['job_id'] if 'job_id' in world.job_reports()[0] else None
        folder = next((world.root / 'address-jobs').iterdir())
        with refused():
            asyncio.run(world.service.recover(job_id or folder.name))

    def test_interrupted_publication_is_finished_before_drafts_load(self, world, monkeypatch):
        real_commit = ProjectTransaction.commit
        monkeypatch.setattr(ProjectTransaction, 'commit', lambda self: (_ for _ in ()).throw(OSError('crash')))
        with pytest.raises(OSError):
            world.run()
        assert world.project_address() == '1.1.4'
        monkeypatch.setattr(ProjectTransaction, 'commit', real_commit)
        assert recover_local_files(world.store, world.configuration.path, world.root / 'links.json') is True
        assert world.project_address() == '1.1.9'
        assert world.store.data['devices'][DEVICE]['individual_address'] == '1.1.9'
        assert world.job_reports()[0]['project_address_updated'] is True
        assert recover_local_files(world.store, world.configuration.path, world.root / 'links.json') is False
        assert recover_local_files(None, world.configuration.path, world.root / 'links.json') is False


class TestCouplerAndNewDevices:
    def test_coupler_simulation_needs_the_acceptance_and_writes_a_candidate(self, world):
        service = world.service
        inputs = asyncio.run(service.read_coupler_inputs(COUPLER, 'simulation'))
        preview = service.prepare_coupler(COUPLER, '1.2.0', 'simulation', inputs)
        assert preview['acceptance_required'] == ['router_state_unreadable']
        with refused():
            service.consume(COUPLER, preview['review_token'], preview['approval_digest'], True)
        preview = service.prepare_coupler(COUPLER, '1.2.0', 'simulation', inputs)
        review = service.consume(COUPLER, preview['review_token'], preview['approval_digest'], True,
                                 accept=['router_state_unreadable'])
        report = asyncio.run(service.run(review))
        assert report['status'] == 'verified' and report['plan_kind'] == 'coupler'
        candidate = json.loads((world.root / 'address-jobs' / report['job_id'] / 'project-candidate.json')
                               .read_text())
        assert candidate['devices'][COUPLER]['address'] == '1.2.0' and world.service.jobs() == []

    def test_only_identity_devices_are_read_as_couplers(self, world):
        with refused():
            asyncio.run(world.service.read_coupler_inputs(DEVICE, 'simulation'))

    def test_new_device_simulation_takes_the_first_free_address_and_changes_nothing(self, world):
        preview = world.service.prepare_new_device('serial', None, 'simulation', serial_number='00c5f0e1d2c3')
        assert preview['plan']['target_address'] == '1.1.1' and preview['plan']['local_address'] == '1.1.240'
        review = world.service.consume(None, preview['review_token'], preview['approval_digest'], True)
        report = asyncio.run(world.service.run(review))
        assert report['status'] == 'verified' and world.service.jobs() == []
        assert not (world.root / 'address-jobs' / report['job_id'] / 'source.json').exists()
        assert world.project_address() == '1.1.4'

    def test_real_new_device_target_follows_the_tunnel_line(self, world):
        preview = world.service.prepare_new_device('serial', None, 'real', serial_number='00c5f0e1d2c3')
        assert preview['plan']['target_address'] == '1.1.1' and preview['plan']['gateway'] == '10.10.1.61'

    @pytest.mark.parametrize('arguments', [dict(method='button'),
                                           dict(method='serial', detected_address='1.1.5',
                                                serial_number='00c5f0e1d2c3'),
                                           dict(method='serial', target='1.1.7', serial_number='00c5f0e1d2c3'),
                                           dict(method='serial', serial_number='0083a1b2c3d4')])
    def test_new_device_previews_refuse_impossible_starts_and_project_devices(self, world, arguments):
        arguments = dict(arguments)
        method = arguments.pop('method')
        with refused():
            world.service.prepare_new_device(method, arguments.pop('target', None), 'simulation', **arguments)

    def test_rollback_preview_needs_a_regression_of_the_same_mode(self, world):
        folder = world.root / 'address-jobs' / ('9' * 32)
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text(json.dumps({'status': 'delivery_unknown', 'simulated': True,
                                                        'plan': {'device_id': COUPLER}}))
        with refused():
            world.service.prepare_rollback('9' * 32, 'real')
        with refused():
            world.service.prepare_rollback('9' * 32, 'simulation')
        with refused():
            world.service.prepare_rollback('9' * 32, 'dry-run')


class BusGateway(VirtualGatewayAdapter):
    """The own gateway behind the real tunnel, as a model. `world.regression` drops the group traffic after a write."""
    simulated = False

    def __init__(self, plan, world, project_groups=()):
        super().__init__(plan, project_groups=['1/1/1', '1/1/2'])
        self.world = world
        world.adapters.append(self)
        if world.gateway_at:
            self.router = self.address = world.gateway_at
            self.epoch = 'virtual-epoch-2'

    async def reconnect(self, restart_ms, old_epoch):
        return await super().reconnect(restart_ms, old_epoch) if self.world.reconnects else self.epoch

    async def occupied(self, address):
        self.world.before_write()
        return await super().occupied(address)

    async def observe(self, duration_s):
        seen = await super().observe(duration_s)
        seen['group_addresses'] = {group: 3 for group in seen['project_groups']}
        if self.steps and self.world.regression:
            seen['group_addresses'], seen['project_groups_seen'] = {}, []
        return seen


def gateway_inputs(world):
    return {'tunnel_address': '1.1.250', 'router_state': None,
            'description': {'individual_address': '1.1.0', 'serial_number': COUPLER_SERIAL,
                            'services': {'device_management': True},
                            'secure': {'supports': False, 'tunnelling_required': None, 'routing_required': None},
                            'tunnelling_slots': [{'address': '1.1.250', 'usable': True, 'free': False},
                                                 {'address': '1.1.251', 'usable': True, 'free': True}]},
            'local_identity': {'serial_number': COUPLER_SERIAL, 'router_address_device_object': '1.1.0',
                               'router_address_parameter_object': '1.1.0', 'additional_addresses': ['1.1.250'],
                               'problems': {}}}


@pytest.fixture
def gateway_world(world, monkeypatch):
    world.regression, world.reconnects, world.gateway_at = False, True, None
    world.input_requests, world.router_state = [], None
    world.bus.gateway_adapter = lambda plan, groups: BusGateway(plan, world)

    async def coupler_inputs(address, mask, serial):
        world.input_requests.append((address, mask, serial))
        return {**gateway_inputs(world), 'router_state': world.router_state}
    world.bus.coupler_inputs = coupler_inputs
    # The mask catalogue knows no restart time for this mask; the plan takes it from the profile.
    monkeypatch.setattr('knxplain.commissioning.coupler._restart_ms', lambda profile, mask: 5000)
    return world


def run_gateway_job(world):
    inputs = asyncio.run(world.service.read_coupler_inputs(COUPLER, 'real'))
    preview = world.service.prepare_coupler(COUPLER, '1.2.0', 'real', inputs)
    review = world.service.consume(COUPLER, preview['review_token'], preview['approval_digest'], True,
                                   accept=preview['acceptance_required'])
    return asyncio.run(world.service.run(review))


class TestOwnGateway:
    def test_verified_gateway_change_is_published_for_the_coupler(self, gateway_world):
        report = run_gateway_job(gateway_world)
        assert report['status'] == 'verified' and report['project_address_updated'] is True
        assert read_project(gateway_world.store.path)['devices'][COUPLER]['individual_address'] == '1.2.0'
        assert gateway_world.adapters[0].steps == ['router_address']

    def test_regression_stays_open_and_its_rollback_closes_it_without_a_project_change(self, gateway_world):
        gateway_world.regression = True
        report = run_gateway_job(gateway_world)
        assert report['status'] == 'forwarding_regression' and report['rollback_offer'] is True
        [job] = gateway_world.service.jobs()
        gateway_world.regression = False
        preview = gateway_world.service.prepare_rollback(job['job_id'], 'real')
        assert preview['rollback_of'] == job['job_id'] and preview['plan']['target_address'] == '1.1.0'
        review = gateway_world.service.consume(COUPLER, preview['review_token'], preview['approval_digest'], True,
                                               accept=preview['acceptance_required'])
        rollback = asyncio.run(gateway_world.service.run(review))
        assert rollback['status'] == 'verified' and rollback['rollback_of'] == job['job_id']
        original = json.loads((gateway_world.root / 'address-jobs' / job['job_id'] / 'report.json').read_text())
        assert (original['status'], original['rolled_back_by']) == ('rolled_back', rollback['job_id'])
        assert read_project(gateway_world.store.path)['devices'][COUPLER]['individual_address'] == '1.1.0'
        assert gateway_world.service.jobs() == []

    def test_rollback_preview_needs_the_tunnel_of_the_job(self, gateway_world):
        gateway_world.regression = True
        run_gateway_job(gateway_world)
        [job] = gateway_world.service.jobs()
        gateway_world.bus.individual_address = '1.1.251'
        with refused():
            gateway_world.service.prepare_rollback(job['job_id'], 'real')
        gateway_world.bus.gateway_endpoint['host'] = '10.10.1.62'
        with refused():
            gateway_world.service.prepare_rollback(job['job_id'], 'real')

    def test_missing_reconnect_is_resolved_later_by_reading_only(self, gateway_world):
        gateway_world.reconnects = False
        with refused():
            run_gateway_job(gateway_world)
        [job] = gateway_world.service.jobs()
        gateway_world.gateway_at = '1.2.0'
        report = asyncio.run(gateway_world.service.recover(job['job_id']))
        assert report['status'] == 'verified' and report['project_address_updated'] is True
        assert gateway_world.adapters[-1].steps == []
        assert read_project(gateway_world.store.path)['devices'][COUPLER]['individual_address'] == '1.2.0'

    def test_recovery_without_proof_keeps_the_job_open(self, gateway_world):
        gateway_world.reconnects = False
        with refused():
            run_gateway_job(gateway_world)
        [job] = gateway_world.service.jobs()
        report = asyncio.run(gateway_world.service.recover(job['job_id']))
        assert report['status'] == 'delivery_unknown' and gateway_world.service.jobs() != []
        saved = json.loads((gateway_world.root / 'address-jobs' / job['job_id'] / 'report.json').read_text())
        assert saved['position'] == 'open' and saved['epoch_after'] == report['epoch_after']

    def test_coupler_inputs_are_read_for_the_stored_identity(self, gateway_world):
        asyncio.run(gateway_world.service.read_coupler_inputs(COUPLER, 'real'))
        assert gateway_world.input_requests == [('1.1.0', 0x0910, COUPLER_SERIAL)]

    def test_readable_router_state_and_explicit_path_reach_the_plan(self, gateway_world):
        gateway_world.router_state = {'resources': {'MainLcGrpConfig': {'status': 'gelesen'}},
                                      'filter_table': {'status': 'gelesen'}}
        inputs = asyncio.run(gateway_world.service.read_coupler_inputs(COUPLER, 'real'))
        preview = gateway_world.service.prepare_coupler(COUPLER, '1.2.0', 'real', inputs, path='serial')
        assert preview['acceptance_required'] == [] and preview['plan']['path'] == 'serial'
        assert preview['mode'] == 'real' and preview['expires_in_seconds'] == 300 and preview['project_effects']
        auto = gateway_world.service.prepare_coupler(COUPLER, '1.2.0', 'real', inputs)
        assert auto['plan']['path'] == 'device_management'

    def test_dummy_couplers_are_refused(self, gateway_world):
        gateway_world.edit(lambda data: data['devices'][COUPLER].update(hardware_name='Dummy'))
        with refused():
            asyncio.run(gateway_world.service.read_coupler_inputs(COUPLER, 'simulation'))
        with refused():
            gateway_world.service.prepare_coupler(COUPLER, '1.2.0', 'simulation', gateway_inputs(gateway_world))

    def test_real_rollback_needs_a_connected_tunnel(self, gateway_world):
        gateway_world.regression = True
        run_gateway_job(gateway_world)
        [job] = gateway_world.service.jobs()
        gateway_world.connected = False
        with refused():
            gateway_world.service.prepare_rollback(job['job_id'], 'real')

    def test_gateway_writes_are_guarded_against_a_changed_basis(self, gateway_world):
        gateway_world.before_write = lambda: gateway_world.configuration.path.write_text('{"changed": 1}')
        with refused():
            run_gateway_job(gateway_world)
        assert gateway_world.adapters[0].steps == []
        [report] = gateway_world.job_reports()
        assert (report['status'], report['write_attempted'], report['writes']) == ('rejected', False, [])
        assert gateway_world.service.jobs() == []

    def test_open_rollback_is_resolved_by_reading_and_closes_the_original_job(self, gateway_world):
        gateway_world.regression = True
        run_gateway_job(gateway_world)
        [original] = gateway_world.service.jobs()
        gateway_world.regression, gateway_world.reconnects = False, False
        preview = gateway_world.service.prepare_rollback(original['job_id'], 'real')
        review = gateway_world.service.consume(COUPLER, preview['review_token'], preview['approval_digest'], True,
                                               accept=preview['acceptance_required'])
        with refused():
            asyncio.run(gateway_world.service.run(review))
        rollback_job = next(j for j in gateway_world.service.jobs() if j['job_id'] != original['job_id'])
        gateway_world.gateway_at = '1.1.0'
        report = asyncio.run(gateway_world.service.recover(rollback_job['job_id']))
        assert report['status'] == 'verified' and report['rollback_of'] == original['job_id']
        closed = json.loads((gateway_world.root / 'address-jobs' / original['job_id'] / 'report.json').read_text())
        assert (closed['status'], closed['rolled_back_by']) == ('rolled_back', rollback_job['job_id'])
        assert gateway_world.service.jobs() == []
        assert read_project(gateway_world.store.path)['devices'][COUPLER]['individual_address'] == '1.1.0'

    def test_another_open_job_blocks_a_rollback_preview(self, gateway_world):
        gateway_world.regression = True
        run_gateway_job(gateway_world)
        [job] = gateway_world.service.jobs()
        other = gateway_world.root / 'address-jobs' / ('6' * 32)
        other.mkdir()
        (other / 'report.json').write_text(json.dumps({'status': 'delivery_unknown', 'simulated': False,
                                                       'plan': {}}))
        with refused():
            gateway_world.service.prepare_rollback(job['job_id'], 'real')

    def test_recovery_of_a_gateway_job_needs_the_bus(self, gateway_world):
        gateway_world.reconnects = False
        with refused():
            run_gateway_job(gateway_world)
        [job] = gateway_world.service.jobs()
        gateway_world.connected = False
        with refused():
            asyncio.run(gateway_world.service.recover(job['job_id']))

    def test_lost_answer_of_a_foreign_coupler_is_resolved_at_the_target(self, gateway_world):
        gateway_world.bus.coupler_adapter = lambda plan: BusDevice(plan, gateway_world)

        async def foreign_inputs(address, mask, serial):
            return {'tunnel_address': '1.1.250', 'router_state': None, 'description': None, 'local_identity': None}
        gateway_world.bus.coupler_inputs = foreign_inputs
        gateway_world.after_write = lambda: setattr(gateway_world, 'device_lost', True)
        with pytest.raises(TimeoutError):
            run_gateway_job(gateway_world)
        [job] = gateway_world.service.jobs()
        gateway_world.device_lost, gateway_world.device_at_target = False, True
        report = asyncio.run(gateway_world.service.recover(job['job_id']))
        assert report['status'] == 'verified' and report['identity_after']['identity_kind'] == 'serial_only'
        assert read_project(gateway_world.store.path)['devices'][COUPLER]['individual_address'] == '1.2.0'

    def test_coupler_simulation_needs_no_bus(self, gateway_world):
        gateway_world.connected = False
        inputs = asyncio.run(gateway_world.service.read_coupler_inputs(COUPLER, 'simulation'))
        assert gateway_world.service.prepare_coupler(COUPLER, '1.2.0', 'simulation', inputs)['mode'] == 'simulation'

    def test_real_coupler_preview_needs_the_tunnel_that_was_read(self, gateway_world):
        inputs = asyncio.run(gateway_world.service.read_coupler_inputs(COUPLER, 'real'))
        gateway_world.bus.individual_address = '1.1.251'
        with refused():
            gateway_world.service.prepare_coupler(COUPLER, '1.2.0', 'real', inputs)


class TestSimulatedOwnGateway:
    @pytest.fixture
    def sim_world(self, world, monkeypatch):
        stored = {'serial_number': COUPLER_SERIAL, 'services': {'device_management': True},
                  'secure': {'supports': False, 'tunnelling_required': None, 'routing_required': None}}
        world.edit(lambda data: data['devices'][COUPLER].update(knxnetip_description=stored,
                                                               tunnel_addresses=['1.1.250']))
        monkeypatch.setattr('knxplain.commissioning.coupler._restart_ms', lambda profile, mask: 5000)
        return world

    def test_simulated_own_gateway_runs_the_device_management_path(self, sim_world):
        inputs = asyncio.run(sim_world.service.read_coupler_inputs(COUPLER, 'simulation'))
        preview = sim_world.service.prepare_coupler(COUPLER, '1.2.0', 'simulation', inputs)
        assert preview['plan']['gateway_self'] is True and preview['plan']['path'] == 'device_management'
        review = sim_world.service.consume(COUPLER, preview['review_token'], preview['approval_digest'], True,
                                           accept=preview['acceptance_required'])
        report = asyncio.run(sim_world.service.run(review))
        assert report['status'] == 'verified' and [w['step'] for w in report['writes']] == ['router_address']
        candidate = json.loads((sim_world.root / 'address-jobs' / report['job_id'] / 'project-candidate.json')
                               .read_text())
        assert candidate['devices'][COUPLER]['address'] == '1.2.0'
        assert read_project(sim_world.store.path)['devices'][COUPLER]['individual_address'] == '1.1.0'

    def test_simulated_regression_offers_a_simulated_rollback_only(self, sim_world):
        plan = asdict(plan_for(make_project(), gateway='127.0.0.1'))
        folder = sim_world.root / 'address-jobs' / ('5' * 32)
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text(json.dumps({
            'status': 'forwarding_regression', 'rollback_offer': True, 'plan_kind': 'coupler', 'simulated': True,
            'plan': plan}))
        preview = sim_world.service.prepare_rollback('5' * 32, 'simulation')
        assert preview['rollback_of'] == '5' * 32 and preview['mode'] == 'simulation'
        assert preview['expires_in_seconds'] == 300 and len(preview['project_effects']) == 1
        with refused():
            sim_world.service.prepare_rollback('5' * 32, 'real')


class TestBusAdapterChoice:
    def test_each_plan_kind_gets_its_bus_adapter(self):
        calls = []
        bus = SimpleNamespace(new_device_adapter=lambda plan: calls.append(('new', plan.plan_kind)),
                              address_adapter=lambda plan: calls.append(('device', plan.plan_kind)),
                              coupler_adapter=lambda plan: calls.append(('coupler', plan.gateway_self)),
                              gateway_adapter=lambda plan, groups: calls.append(('gateway', tuple(groups))))
        for plan in (SimpleNamespace(plan_kind='new_device'), SimpleNamespace(plan_kind='device'),
                     SimpleNamespace(plan_kind='coupler', gateway_self=False),
                     SimpleNamespace(plan_kind='coupler', gateway_self=True)):
            _bus_adapter(bus, plan, ('1/1/1',))
        assert calls == [('new', 'new_device'), ('device', 'device'), ('coupler', False), ('gateway', ('1/1/1',))]


class TestNewDeviceRecovery:
    @pytest.mark.parametrize('method', ['serial', 'button'])
    def test_lost_answer_of_either_new_device_path_is_resolved_at_the_target(self, world, method):
        class BusNewDevice(VirtualNewDeviceAdapter):
            simulated = False

            def __init__(self, plan):
                super().__init__(plan)
                world.adapters.append(self)
                if world.device_at_target:
                    self.address = plan.target_address

            async def identity(self, address):
                if world.device_lost:
                    raise TimeoutError('no answer')
                return await super().identity(address)

            async def write(self):
                await super().write()
                world.device_lost = True
        world.bus.new_device_adapter = BusNewDevice
        options = ({'serial_number': SIMULATED_SERIAL} if method == 'serial' else {'detected_address': '1.1.5'})
        preview = world.service.prepare_new_device(method, '1.1.30', 'real', **options)
        review = world.service.consume(None, preview['review_token'], preview['approval_digest'], True)
        with pytest.raises(TimeoutError):
            asyncio.run(world.service.run(review))
        [job] = world.service.jobs()
        world.device_lost, world.device_at_target = False, True
        report = asyncio.run(world.service.recover(job['job_id']))
        expected = 'verified' if method == 'serial' else 'verified_programming_mode_open'
        assert report['status'] == expected and world.adapters[-1].writes == []
        saved = json.loads((world.root / 'address-jobs' / job['job_id'] / 'report.json').read_text())
        assert saved['status'] == expected
        assert world.service.jobs() == [] and world.project_address() == '1.1.4'

    def test_closed_new_device_job_is_not_recovered(self, world):
        folder = world.root / 'address-jobs' / ('7' * 32)
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text(json.dumps({'status': 'verified', 'plan_kind': 'new_device',
                                                        'simulated': False, 'plan': {}}))
        with refused():
            asyncio.run(world.service.recover('7' * 32))


class TestJobList:
    def test_closed_simulated_and_new_device_jobs_are_not_pending(self, world):
        folder = world.root / 'address-jobs'
        for job_id, report in {
            'a' * 32: {'status': 'verified', 'plan_kind': 'new_device', 'simulated': False, 'plan': {}},
            'b' * 32: {'status': 'delivery_unknown', 'simulated': True, 'plan': {}},
            'c' * 32: {'status': 'rolled_back', 'simulated': False, 'plan': {}},
            'd' * 32: {'status': 'verified', 'simulated': False, 'project_address_updated': True, 'plan': {}},
            'e' * 32: {'status': 'forwarding_regression', 'simulated': False, 'plan': {}},
            'f' * 32: {'status': 'verified', 'simulated': False, 'plan': {}},
        }.items():
            (folder / job_id).mkdir(parents=True)
            (folder / job_id / 'report.json').write_text(json.dumps(report))
        assert [job['job_id'] for job in world.service.jobs()] == ['e' * 32, 'f' * 32]

    def test_paths_must_be_saved_and_distinct(self, world):
        assert len(world.service.paths) == 3
        world.service.draft_path = world.configuration.path
        with refused():
            world.service.paths
        world.service.draft_path = None
        with refused():
            world.service.paths

    def test_without_a_saved_project_there_are_no_jobs(self, world):
        service = AddressCommissioning(SimpleNamespace(store=None, editable=False), world.configuration, world.draft,
                                       None, lambda: None)
        assert service.jobs() == [] and service.root is None
        assert service.capabilities() == {'real_available': False, 'simulation_available': False,
                                          'pending_jobs': [], 'busy': False}

    @pytest.mark.parametrize('change', [lambda w: setattr(w.ctx, 'editable', False),
                                        lambda w: setattr(w.service, 'draft_path', None),
                                        lambda w: setattr(w.configuration, 'path', None)])
    def test_simulation_needs_an_editable_project_with_saved_drafts(self, world, change):
        assert world.service.capabilities()['simulation_available'] is True
        change(world)
        assert world.service.capabilities()['simulation_available'] is False


class TestPublicationDetails:
    def test_drafts_are_rewritten_in_their_formats_and_the_views_reload(self, world):
        world.links = [{'sender': f'{NEIGHBOUR}/1', 'receiver': f'{DEVICE}/2', 'changes': []}]
        world.run()
        assert json.loads((world.root / 'links.json').read_text()) == {
            'format': 'knxplain-link-draft', 'version': 2, 'plans': world.links}
        configuration = json.loads(world.configuration.path.read_text())
        assert (configuration['format'], configuration['version'], list(configuration['devices'])) == (
            'knxplain-configuration-draft', 2, [DEVICE])
        assert world.reloads == [('draft', 'ProjectModel'), 'configuration']

    def test_interrupted_publication_leaves_the_device_profile_untouched(self, world, monkeypatch):
        profile = world.store.device_profiles_folder / (world.store.data['devices'][DEVICE]['profile_name'] + '.json')
        before = profile.read_bytes()
        monkeypatch.setattr(ProjectTransaction, 'commit', lambda self: (_ for _ in ()).throw(OSError('crash')))
        with pytest.raises(OSError):
            world.run()
        assert profile.read_bytes() == before

    def test_recovery_of_local_files_skips_finished_jobs_and_needs_all_paths(self, world, monkeypatch):
        finished = world.root / 'address-jobs' / ('0' * 32)
        finished.mkdir(parents=True)
        (finished / 'project-transaction.json').write_text('{}')
        (finished / 'report.json').write_text(json.dumps({'project_address_updated': True}))
        real_commit = ProjectTransaction.commit
        monkeypatch.setattr(ProjectTransaction, 'commit', lambda self: (_ for _ in ()).throw(OSError('crash')))
        with pytest.raises(OSError):
            world.run()
        monkeypatch.setattr(ProjectTransaction, 'commit', real_commit)
        assert recover_local_files(world.store, None, world.root / 'links.json') is False
        assert recover_local_files(world.store, world.configuration.path, world.root / 'links.json') is True
        assert world.project_address() == '1.1.9'

    def test_published_identity_must_carry_the_approved_change(self, world):
        report = world.run()
        assert_published_identity(world.store.path, report) is None
        with refused():
            assert_published_identity(world.store.path, {**report, 'approval_digest': '0' * 64})
        with refused():
            assert_published_identity(world.store.path, {**report, 'plan': {**report['plan'],
                                                                               'target_address': '1.1.10'}})
        with refused():
            assert_published_identity(world.store.path, {**report, 'plan': {**report['plan'],
                                                                               'serial_number': '0083a1b2c3d9'}})


class TestBusyAndPreviewDetails:
    def test_the_service_is_busy_while_a_job_or_a_recovery_runs(self, world):
        world.after_write = lambda: setattr(world, 'device_lost', True)
        with pytest.raises(TimeoutError):
            world.run()
        assert world.busy_seen and all(world.busy_seen) and world.service.busy is False
        world.busy_seen.clear()
        world.device_lost, world.device_at_target = False, True
        asyncio.run(world.service.recover(world.service.jobs()[0]['job_id']))
        assert world.busy_seen and all(world.busy_seen) and world.service.busy is False

    def test_a_busy_service_refuses_runs_and_recoveries(self, world):
        _, review = world.review()
        world.service.busy = True
        with refused():
            asyncio.run(world.service.run(review))
        with refused():
            asyncio.run(world.service.recover('a' * 32))

    @pytest.mark.parametrize('job_id', ['X' * 32, 'g' * 32, 'a' * 31, 'a' * 33])
    def test_job_identifiers_are_32_lowercase_hex_characters(self, world, job_id):
        assert world.service.job_folder('0123456789abcdef' * 2).name == '0123456789abcdef' * 2
        with refused():
            world.service.job_folder(job_id)

    def test_a_new_reading_invalidates_the_preview(self, world):
        world.reading = b'reading-1'
        preview = world.service.prepare(DEVICE, '1.1.9', 'real')
        world.reading = b'reading-2'
        with refused():
            world.service.consume(DEVICE, preview['review_token'], preview['approval_digest'], True)

    def test_dummy_devices_get_no_address_job(self, world):
        world.edit(lambda data: data['devices'][DEVICE].update(hardware_name='Dummy'))
        with refused():
            world.service.prepare(DEVICE, '1.1.9', 'simulation')

    @pytest.mark.parametrize('record, supported', [
        ({'serial_write_verified': True, 'simulated': False, 'serial_number': SERIAL}, True),
        ({'serial_write_verified': True, 'simulated': True, 'serial_number': SERIAL}, False),
        ({'serial_write_verified': False, 'simulated': False, 'serial_number': SERIAL}, False),
        ({'serial_write_verified': True, 'simulated': False, 'serial_number': '0083a1b2c3d9'}, False),
    ])
    def test_device_support_counts_only_a_real_verified_write_with_this_serial(self, world, record, supported):
        world.edit(lambda data: data['devices'][DEVICE].update(address_changes=[record]))
        preview = world.service.prepare(DEVICE, '1.1.9', 'simulation')
        assert preview['device_support_verified'] is supported
        assert preview['expires_in_seconds'] == 300 and preview['mode'] == 'simulation'

    def test_simulation_preview_reports_the_candidate_effects(self, world):
        report = world.run('simulation')
        assert report['project_preview'] == {'previous_address': '1.1.4', 'address': '1.1.9',
                                             'objects_remapped': 0, 'historical_reading_preserved': True,
                                             'parameter_proposal_requires_fresh_read': True}
        assert world.adapters == []  # the simulation never asks the bus

    def test_a_basis_change_after_the_confirmation_stops_the_run(self, world):
        _, review = world.review()
        world.configuration.path.write_text('{"changed": 1}')
        with refused():
            asyncio.run(world.service.run(review))
        assert world.adapters == []

    def test_a_job_that_is_not_an_address_change_is_not_recovered(self, world):
        folder = world.root / 'address-jobs' / ('8' * 32)
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text(json.dumps({'status': 'rejected', 'simulated': False, 'plan': {}}))
        with refused():
            asyncio.run(world.service.recover('8' * 32))

    def test_new_device_previews_do_not_depend_on_project_edits(self, world):
        preview = world.service.prepare_new_device('serial', '1.1.30', 'simulation', serial_number='00c5f0e1d2c3')
        world.edit(lambda data: data['devices'][NEIGHBOUR].update(name='Renamed'))
        assert world.service.consume(None, preview['review_token'], preview['approval_digest'], True)

    @pytest.mark.parametrize('mode', ['real', 'simulation'])
    def test_new_device_target_skips_addresses_of_project_devices(self, world, mode):
        world.edit(lambda data: data['devices'][NEIGHBOUR].update(individual_address='1.1.1'))
        preview = world.service.prepare_new_device('serial', None, mode, serial_number='00c5f0e1d2c3')
        assert preview['plan']['target_address'] == '1.1.2'

    def test_a_new_device_never_gets_the_address_of_the_tunnel(self, world):
        world.bus.individual_address = '1.1.1'
        preview = world.service.prepare_new_device('serial', None, 'real', serial_number='00c5f0e1d2c3')
        assert preview['plan']['target_address'] == '1.1.2' and preview['plan']['local_address'] == '1.1.1'

    @pytest.mark.parametrize('prepare', [
        lambda service: service.prepare(DEVICE, '1.1.9', 'simulation'),
        lambda service: service.prepare_new_device('serial', None, 'simulation', serial_number='00c5f0e1d2c3'),
    ], ids=['project device', 'new device'])
    def test_the_effects_on_the_project_are_translated(self, world, prepare):
        assert all(translated(text) for text in prepare(world.service)['project_effects'])

    def test_recovery_of_a_new_device_job_needs_the_bus(self, world):
        folder = world.root / 'address-jobs' / ('9' * 32)
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text(json.dumps({
            'status': 'delivery_unknown', 'plan_kind': 'new_device', 'simulated': False,
            'plan': {'current_address': '15.15.255', 'target_address': '1.1.30', 'serial_number': SIMULATED_SERIAL,
                     'gateway': '10.10.1.61', 'local_address': '1.1.250', 'method': 'serial'}}))
        world.connected = False
        with refused():
            asyncio.run(world.service.recover('9' * 32))

    @pytest.mark.parametrize('current, target', [('0.0.240', '0.0.5'), ('0.0.5', '0.0.240')])
    def test_simulated_tunnel_moves_aside_for_the_device(self, world, current, target):
        world.edit(lambda data: data['devices'][DEVICE].update(individual_address=current))
        assert world.service.prepare(DEVICE, target, 'simulation')['plan']['local_address'] == '0.0.241'

    @pytest.mark.parametrize('target, tunnel', [('1.1.240', '1.1.241'), ('1.1.20', '1.1.240')])
    def test_simulated_new_device_tunnel_never_takes_the_target(self, world, target, tunnel):
        preview = world.service.prepare_new_device('serial', target, 'simulation', serial_number='00c5f0e1d2c3')
        assert preview['plan']['local_address'] == tunnel and preview['expires_in_seconds'] == 300
        assert preview['mode'] == 'simulation' and preview['project_effects']
