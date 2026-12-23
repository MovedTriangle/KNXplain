import asyncio
import copy
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from commissioning.conftest import COUPLER, COUPLER_SERIAL, coupler, identity, make_project, refused
from knxplain import i18n
from knxplain.i18n import Translated, using_language
from knxplain.commissioning.adapter.virtual import VirtualGatewayAdapter
from knxplain.commissioning.coupler import (CouplerAddressJob, CouplerAddressPlan, GatewaySelfJob,
                                            check_coupler_identity, choose_path, coupler_address, coupler_plan,
                                            gateway_outcome, missing_acceptance, recover_gateway_self, rollback_plan,
                                            simulated_inputs)

PROFILE = SimpleNamespace(features={'RestartTime': '5000'})
ROUTER_STATE = {'resources': {'MainLcGrpConfig': {'status': 'gelesen'}}, 'filter_table': {'status': 'gelesen'}}


def description(**changes):
    value = {'individual_address': '1.1.0', 'serial_number': COUPLER_SERIAL, 'services': {'device_management': True},
             'secure': {'supports': False, 'tunnelling_required': None, 'routing_required': None},
             'tunnelling_slots': [{'address': '1.1.250', 'usable': True, 'free': False},
                                  {'address': '1.1.251', 'usable': True, 'free': True}]}
    value.update(changes)
    return value


def local(**changes):
    value = {'serial_number': COUPLER_SERIAL, 'router_address_device_object': '1.1.0',
             'router_address_parameter_object': '1.1.0', 'additional_addresses': ['1.1.250', '1.1.251'],
             'problems': {}}
    value.update(changes)
    return value


def plan_for(project=None, target='1.2.0', **inputs):
    arguments = dict(gateway='10.10.1.61', tunnel_address='1.1.250', local_identity=local(),
                     description=description(), router_state=ROUTER_STATE, tunnel_strategy='keep', path='serial',
                     profile=PROFILE)
    arguments.update(inputs)
    return coupler_plan(project or make_project(), COUPLER, target, **arguments)


def coupler_reading(address, plan, /, **changes):
    return identity(address, plan.serial_number, plan.mask, None, **{'identity_kind': 'serial_only', **changes})


class TestPlanning:
    def test_foreign_coupler_gets_a_serial_plan_without_gateway_steps(self):
        plan = plan_for(local_identity=None, description=None)
        assert (plan.current_address, plan.target_address, plan.gateway_self, plan.path) == ('1.1.0', '1.2.0',
                                                                                          False, 'serial')
        assert (plan.router_local_address, plan.restart_ms, plan.tunnel_slots) == (None, 0, ())
        assert plan.write_steps() == ['serial_write']
        assert plan.preview()['service'] == 'IndividualAddressSerialWrite'

    def test_own_gateway_is_recognised_by_its_serial_number(self):
        plan = plan_for()
        assert plan.gateway_self is True and plan.router_local_address == '1.1.0'
        assert plan.restart_ms == 5000
        assert plan.tunnel_slots == (('1.1.250', False), ('1.1.251', True))

    def test_device_management_path_moves_tunnels_first_then_the_router(self):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        assert plan.tunnel_targets == (('1.1.250', '1.2.250'), ('1.1.251', '1.2.251'))
        assert plan.write_steps() == ['tunnel_addresses', 'router_address']
        preview = plan.preview()
        assert preview['service'] == 'M_PropWrite' and 'tunnel_cemi_hex' in preview
        assert plan_for(path='device_management').write_steps() == ['router_address']

    @pytest.mark.parametrize('target', ['1.1.0', '1.2.1', '1.0.0', '0.1.0', '1.02.0', '1.3.0'])
    def test_unchanged_device_area_unused_line_and_non_canonical_targets_are_refused(self, target):
        with refused():
            plan_for(local_identity=None, description=None, target=target)

    def test_target_taken_by_another_device_or_tunnel_is_refused(self):
        taken = make_project(e=coupler('1.2.0', '00fa99999999', device_id='e' * 32))
        taken['devices']['e' * 32] = taken['devices'].pop('e')
        with refused():
            plan_for(taken, local_identity=None, description=None)
        tunnel = make_project()
        tunnel['devices']['d' * 32]['tunnel_addresses'] = ['1.2.0']
        with refused():
            plan_for(tunnel, local_identity=None, description=None)

    def test_duplicate_serial_number_in_the_project_is_refused(self):
        project = make_project()
        project['devices']['d' * 32]['knx_serial_number'] = COUPLER_SERIAL.upper()
        with refused():
            plan_for(project, local_identity=None, description=None)

    @pytest.mark.parametrize('row', [{'product_source': 'ets'}, {'knx_serial_number': None}, {'knx_identity': None}])
    def test_only_complete_identity_devices_are_planned(self, row):
        project = make_project()
        project['devices'][COUPLER].update(row)
        with refused():
            plan_for(project, local_identity=None, description=None)

    @pytest.mark.parametrize('inputs', [
        dict(description=description(secure={'supports': True, 'tunnelling_required': True,
                                              'routing_required': None})),
        dict(description=description(individual_address='1.1.9')),
        dict(local_identity=local(serial_number='00fa11223345')),
        dict(local_identity=local(router_address_parameter_object='1.1.9')),
        dict(local_identity=local(router_address_device_object=None, router_address_parameter_object=None)),
        dict(local_identity=None),
    ])
    def test_own_gateway_with_contradicting_readings_is_refused(self, inputs):
        with refused():
            plan_for(**inputs)

    def test_description_of_another_gateway_makes_a_foreign_coupler_plan(self):
        plan = plan_for(description=description(serial_number='00fa99999999'), local_identity=None)
        assert plan.gateway_self is False and plan.router_local_address is None and plan.restart_ms == 0

    def test_a_line_with_only_couplers_is_not_in_use(self):
        project = make_project()
        project['devices']['d' * 32].update(individual_address='1.2.0')
        with refused():
            plan_for(project, target='1.2.0', local_identity=None, description=None)
        project['devices']['d' * 32].update(individual_address='1.3.0')
        with refused():
            plan_for(project, target='1.2.0', local_identity=None, description=None)

    def test_secure_requirement_also_refuses_a_foreign_description(self):
        with refused():
            plan_for(description=description(serial_number='00fa99999999',
                                             secure={'supports': True, 'tunnelling_required': None,
                                                     'routing_required': True}))

    @pytest.mark.parametrize('inputs', [
        dict(path='device_management', description=None, local_identity=None),
        dict(path='device_management', description=description(services={'device_management': None})),
        dict(path='serial', tunnel_strategy='move'),
        dict(path='usb'), dict(tunnel_strategy='swap'),
        dict(tunnel_address='1.1.0'),
    ])
    def test_impossible_paths_and_strategies_are_refused(self, inputs):
        with refused():
            plan_for(**inputs)

    def test_tunnel_move_into_a_taken_address_is_refused(self):
        project = make_project()
        project['devices']['d' * 32]['tunnel_addresses'] = ['1.2.251']
        with refused():
            plan_for(project, path='device_management', tunnel_strategy='move')

    def test_tunnel_move_without_known_tunnel_addresses_uses_the_slots_or_is_refused(self):
        plan = plan_for(path='device_management', tunnel_strategy='move',
                        local_identity=local(additional_addresses=None))
        assert [old for old, _ in plan.tunnel_targets] == ['1.1.250', '1.1.251']
        with refused():
            plan_for(path='device_management', tunnel_strategy='move', local_identity=local(additional_addresses=[]))


class TestAcceptance:
    def test_unreadable_router_state_needs_an_explicit_acceptance(self):
        for state in (None, {'resources': {'MainLcGrpConfig': {'status': 'nicht lesbar'}},
                             'filter_table': {'status': 'gelesen'}}):
            plan = plan_for(local_identity=None, description=None, router_state=state)
            assert plan.acceptance_required == ('router_state_unreadable',)
            assert missing_acceptance(plan, []) == ['router_state_unreadable']
            assert missing_acceptance(plan, ['router_state_unreadable']) == []

    def test_unknown_slots_need_acceptance(self):
        assert 'tunnel_slots_unknown' in plan_for(description=description(tunnelling_slots=None)).acceptance_required

    def test_own_slot_missing_from_the_description_needs_acceptance(self):
        slots = [{'address': '1.1.251', 'usable': True, 'free': False}]
        assert plan_for(description=description(tunnelling_slots=slots)).acceptance_required == (
            'tunnel_slots_contradicted',)

    def test_no_free_slot_for_home_assistant_is_refused(self):
        slots = [{'address': '1.1.250', 'usable': True, 'free': False},
                 {'address': '1.1.251', 'usable': True, 'free': False}]
        with refused():
            plan_for(description=description(tunnelling_slots=slots))

    def test_the_router_state_is_bound_into_the_digest(self):
        other = copy.deepcopy(ROUTER_STATE)
        other['filter_table']['entries'] = 3
        assert plan_for().digest != plan_for(router_state=other).digest


class TestPathChoice:
    INPUTS = {'description': description(), 'local_identity': local()}

    def test_auto_takes_device_management_only_when_everything_agrees(self):
        assert choose_path('auto', COUPLER_SERIAL, self.INPUTS) == 'device_management'

    @pytest.mark.parametrize('inputs', [
        {'description': None, 'local_identity': local()},
        {'description': description(), 'local_identity': None},
        {'description': description(serial_number='00fa99999999'), 'local_identity': local()},
        {'description': description(), 'local_identity': local(serial_number='00fa99999999')},
        {'description': description(services={'device_management': False}), 'local_identity': local()},
        {'description': description(), 'local_identity': local(problems={'serial_number': 'code 7'})},
        {'description': description(), 'local_identity': local(additional_addresses=None)},
    ])
    def test_auto_falls_back_to_the_serial_path(self, inputs):
        assert choose_path('auto', COUPLER_SERIAL, inputs) == 'serial'

    @pytest.mark.parametrize('requested', ['serial', 'device_management'])
    def test_an_explicit_path_is_kept(self, requested):
        assert choose_path(requested, COUPLER_SERIAL, {'description': None, 'local_identity': None}) == requested

    def test_simulation_inputs_use_only_what_the_project_stores(self):
        row = coupler(tunnel_addresses=['1.1.251'], knxnetip_description={'serial_number': COUPLER_SERIAL,
                                                                           'services': {'device_management': True}})
        inputs = simulated_inputs(row)
        assert inputs['router_state'] is None and inputs['tunnel_address'] == '1.1.251'
        assert inputs['description']['individual_address'] == '1.1.0'
        assert inputs['local_identity']['additional_addresses'] == ['1.1.251']
        assert simulated_inputs(coupler()) == {'description': None, 'local_identity': None, 'router_state': None,
                                               'tunnel_address': '0.0.240'}


class TestPlanObject:
    def test_report_round_trip_restores_tuples(self):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        stored = asdict(plan)
        stored = {k: [list(i) for i in v] if k in ('tunnel_targets', 'tunnel_slots') else
                  list(v) if isinstance(v, tuple) else v for k, v in stored.items()}
        assert CouplerAddressPlan.from_report(stored) == plan

    @pytest.mark.parametrize('change', [dict(target_address='1.1.0'), dict(serial_number='00FA11223344'),
                                        dict(path='usb'), dict(acceptance_required=('everything',)),
                                        dict(restart_ms=-1), dict(observation_s=0), dict(mask=65536),
                                        dict(router_local_address='1.1.4'),
                                        dict(tunnel_targets=(('1.1.250', '1.2.0'),))])
    def test_inconsistent_plans_are_refused(self, change):
        with refused():
            replace(plan_for(), **change)

    @pytest.mark.parametrize('gateway', ['gw', '10.10.1.256', None])
    def test_gateway_must_be_an_ipv4_address(self, gateway):
        with refused():
            replace(plan_for(), gateway=gateway)

    @pytest.mark.parametrize('value', ['1.1.0', '15.15.0'])
    def test_line_couplers_are_valid_targets(self, value):
        assert str(coupler_address(value)) == value


class TestRollback:
    def regression_report(self):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        return {'plan_kind': 'coupler', 'status': 'forwarding_regression', 'rollback_offer': True,
                'plan': asdict(plan)}, plan

    def test_rollback_reverses_addresses_and_tunnels_with_its_own_digest(self):
        report, plan = self.regression_report()
        rollback = rollback_plan(make_project(), COUPLER, report)
        assert (rollback.current_address, rollback.target_address) == ('1.2.0', '1.1.0')
        assert rollback.tunnel_targets == (('1.2.250', '1.1.250'), ('1.2.251', '1.1.251'))
        assert rollback.tunnel_address == '1.2.250' and rollback.router_local_address == '1.2.0'
        assert 'tunnel_slots_unknown' in rollback.acceptance_required
        assert rollback.digest != plan.digest
        assert rollback.router_state_digest == plan.router_state_digest and rollback.tunnel_slots == ()
        [note] = rollback.forwarding_effect
        assert '1.1.0' in note and '1.2.0' in note

    @pytest.mark.parametrize('change', [dict(status='verified'), dict(rollback_offer=False), dict(plan_kind=None)])
    def test_rollback_needs_an_offered_regression(self, change):
        report, _ = self.regression_report()
        with refused():
            rollback_plan(make_project(), COUPLER, {**report, **change})

    def test_rollback_needs_the_project_still_at_the_old_address(self):
        report, _ = self.regression_report()
        moved = make_project()
        moved['devices'][COUPLER]['individual_address'] = '1.2.0'
        with refused():
            rollback_plan(moved, COUPLER, report)
        taken = make_project()
        taken['devices']['d' * 32]['tunnel_addresses'] = ['1.1.250']
        with refused():
            rollback_plan(taken, COUPLER, report)


class TestCouplerIdentity:
    def test_matching_serial_only_reading_passes(self):
        plan = plan_for(local_identity=None, description=None)
        assert check_coupler_identity(coupler_reading('1.1.0', plan), plan, '1.1.0') is None

    @pytest.mark.parametrize('change', [
        dict(identity_kind='full'), dict(program={'number': 1}), dict(mask='0x0911'), dict(written=True),
        dict(serial_after_probe_hex='00fa11223345'), dict(complete=False), dict(read_only=False),
        dict(address='1.1.9'), dict(serial_number='00fa11223345'), dict(serial_repeat_hex='00fa11223345'),
        dict(serial_address_read={'status': 'ambiguous', 'request_serial': COUPLER_SERIAL, 'addresses': ['1.1.0'],
                                  'responses': [{'source_address': '1.1.0', 'serial_number': COUPLER_SERIAL}]}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': '00fa11223345',
                                  'addresses': ['1.1.0'],
                                  'responses': [{'source_address': '1.1.0', 'serial_number': COUPLER_SERIAL}]}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': COUPLER_SERIAL,
                                  'addresses': ['1.1.0', '1.1.9'],
                                  'responses': [{'source_address': '1.1.0', 'serial_number': COUPLER_SERIAL}]}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': COUPLER_SERIAL,
                                  'addresses': ['1.1.0'], 'responses': []}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': COUPLER_SERIAL,
                                  'addresses': ['1.1.0'],
                                  'responses': [{'source_address': '1.1.9', 'serial_number': COUPLER_SERIAL}]}),
        dict(serial_address_read={'status': 'confirmed_at_expected_address', 'request_serial': COUPLER_SERIAL,
                                  'addresses': ['1.1.0'],
                                  'responses': [{'source_address': '1.1.0', 'serial_number': '00fa11223345'}]}),
    ])
    def test_reading_with_program_or_other_identity_is_refused(self, change):
        plan = plan_for(local_identity=None, description=None)
        with refused():
            check_coupler_identity(coupler_reading('1.1.0', plan, **change), plan, '1.1.0')


def evidence(plan, *, epoch='e2', address=None, router=None, tunnel=None):
    address = address or plan.target_address
    return {'epoch': epoch, 'tunnel_address': tunnel or plan.tunnel_address,
            'description': {'individual_address': address, 'serial_number': plan.serial_number},
            'local_identity': {'router_address_device_object': router or plan.target_address,
                               'router_address_parameter_object': router or plan.target_address,
                               'additional_addresses': [new for _, new in plan.tunnel_targets]}}


UNCHANGED = {'forwarding_regression': False, 'verdict': 'unverändert', 'reason': 'ok', 'missing_project_groups': []}


class TestGatewayOutcome:
    PLAN = None

    @pytest.fixture(autouse=True)
    def plan(self):
        TestGatewayOutcome.PLAN = plan_for()

    def test_all_evidence_in_a_new_epoch_is_verified(self):
        outcome = gateway_outcome(self.PLAN, evidence(self.PLAN), 'e1', True, UNCHANGED)
        assert outcome['status'] == 'verified' and outcome['verified'] is True and outcome['rollback_offer'] is False
        assert outcome['checks'] == {'a': True, 'b': True, 'c': True, 'd': True, 'e': True}

    @pytest.mark.parametrize('epoch, found, identity_ok, forwarding', [
        ('e2', {}, True, UNCHANGED), (None, {}, True, UNCHANGED), ('e2', {'address': '1.1.0'}, True, UNCHANGED),
        ('e2', {'router': '1.1.0'}, True, UNCHANGED), ('e2', {'tunnel': '1.1.251'}, True, UNCHANGED),
        ('e2', {}, False, UNCHANGED), ('e2', {}, True, None),
        ('e2', {}, True, {**UNCHANGED, 'verdict': 'nicht aussagekräftig', 'reason': 'x'}),
    ])
    def test_every_outcome_explains_itself_in_the_user_language(self, epoch, found, identity_ok, forwarding):
        with using_language('de'):
            outcome = gateway_outcome(self.PLAN, evidence(self.PLAN, epoch=epoch, **found), 'e1', identity_ok,
                                      forwarding)
        assert isinstance(outcome['reason'], Translated) and outcome['reason'].source in i18n.catalog('de')

    def test_unclear_forwarding_names_the_reason_of_the_comparison(self):
        unclear = {**UNCHANGED, 'verdict': 'nicht aussagekräftig', 'reason': 'baseline empty'}
        assert 'baseline empty' in gateway_outcome(self.PLAN, evidence(self.PLAN), 'e1', True, unclear)['reason']

    @pytest.mark.parametrize('epoch, address, cause', [('e1', None, 'tunnel_kept'), (None, None, 'no_new_epoch'),
                                                       ('e1', '1.1.0', 'no_new_epoch')])
    def test_without_a_new_epoch_nothing_is_proven(self, epoch, address, cause):
        outcome = gateway_outcome(self.PLAN, evidence(self.PLAN, epoch=epoch, address=address), 'e1', True,
                                  UNCHANGED)
        assert (outcome['status'], outcome['cause'], outcome['verified']) == ('delivery_unknown', cause, False)

    def test_new_local_address_with_old_description_waits_for_a_restart(self):
        outcome = gateway_outcome(self.PLAN, evidence(self.PLAN, address='1.1.0'), 'e1', True, UNCHANGED)
        assert outcome['status'] == 'written_pending_restart'

    @pytest.mark.parametrize('kind', ['router', 'tunnel', 'identity', 'no_forwarding', 'forwarding_unclear'])
    def test_each_missing_proof_leaves_delivery_unknown(self, kind):
        found = evidence(self.PLAN, router='1.1.0' if kind == 'router' else None,
                         tunnel='1.1.251' if kind == 'tunnel' else None)
        forwarding = {None: UNCHANGED, 'no_forwarding': None,
                      'forwarding_unclear': {**UNCHANGED, 'verdict': 'nicht aussagekräftig'}}.get(kind, UNCHANGED)
        outcome = gateway_outcome(self.PLAN, found, 'e1', kind != 'identity', forwarding)
        assert outcome['status'] == 'delivery_unknown' and outcome['verified'] is False

    def test_forwarding_regression_offers_a_rollback(self):
        regression = {'forwarding_regression': True, 'verdict': 'Weiterleitung verschlechtert', 'reason': '2 missing'}
        outcome = gateway_outcome(self.PLAN, evidence(self.PLAN), 'e1', True, regression)
        assert (outcome['status'], outcome['rollback_offer'], outcome['reason']) == ('forwarding_regression', True,
                                                                                    '2 missing')

    def test_moved_tunnels_must_be_reported_at_their_new_addresses(self):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        assert gateway_outcome(plan, evidence(plan, tunnel='1.2.250'), 'e1', True, UNCHANGED)['status'] == 'verified'
        found = evidence(plan, tunnel='1.2.250')
        found['local_identity']['additional_addresses'] = ['1.2.250']
        assert gateway_outcome(plan, found, 'e1', True, UNCHANGED)['status'] == 'delivery_unknown'


class FlakyGateway(VirtualGatewayAdapter):
    """The simulation adapter with switchable faults."""

    def __init__(self, plan, *, confirm=True, reconnect=True, epoch_moves=False, **kwargs):
        super().__init__(plan, **kwargs)
        self.confirm, self.do_reconnect, self.epoch_moves = confirm, reconnect, epoch_moves

    async def write_step(self, name):
        result = await super().write_step(name)
        return result if self.confirm else {**result, 'confirmed': False, 'detail': 'code 3'}

    async def reconnect(self, restart_ms, old_epoch):
        return await super().reconnect(restart_ms, old_epoch) if self.do_reconnect else self.epoch

    async def collect(self):
        found = await super().collect()
        if self.epoch_moves:  # the tunnel reconnected on its own between the identity read and the check
            found['epoch'] = 'virtual-epoch-0'
        return found


class TestGatewayJob:
    def test_simulated_own_gateway_job_is_verified_in_the_new_epoch(self, journal):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        adapter = VirtualGatewayAdapter(plan, project_groups=['1/1/1'])
        report = asyncio.run(GatewaySelfJob(plan, adapter, journal).run(plan.digest))
        assert report['status'] == 'verified' and report['epoch_after'] == 'virtual-epoch-2'
        assert adapter.steps == ['tunnel_addresses', 'router_address']
        assert [w['step'] for w in report['writes']] == adapter.steps
        assert journal.statuses[:3] == ['checking', 'observing_before', 'delivery_unknown']
        assert 'awaiting_reconnect' in journal.statuses and report['project_reconciliation_required'] is True

    def test_negative_confirmation_stops_before_the_router_address(self, journal):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        adapter = FlakyGateway(plan, confirm=False)
        with refused():
            asyncio.run(GatewaySelfJob(plan, adapter, journal).run(plan.digest))
        assert adapter.steps == ['tunnel_addresses']
        assert journal[-1]['status'] == 'delivery_unknown'

    def test_missing_reconnect_leaves_the_job_open(self, journal):
        plan = plan_for()
        with refused():
            asyncio.run(GatewaySelfJob(plan, FlakyGateway(plan, reconnect=False), journal).run(plan.digest))
        assert journal[-1]['status'] == 'delivery_unknown' and journal[-1]['cause'] == 'tunnel_kept'

    def test_occupied_tunnel_target_is_rejected_before_writing(self, journal):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        adapter = VirtualGatewayAdapter(plan, occupied_addresses={'1.2.251'})
        with refused():
            asyncio.run(GatewaySelfJob(plan, adapter, journal).run(plan.digest))
        assert adapter.steps == [] and journal[-1]['status'] == 'rejected'

    def test_epoch_change_during_the_check_is_rejected(self, journal):
        plan = plan_for()
        with refused():
            asyncio.run(GatewaySelfJob(plan, FlakyGateway(plan, epoch_moves=True), journal).run(plan.digest))
        assert journal[-1]['status'] == 'rejected'

    def test_job_classes_accept_only_their_kind_of_plan(self, journal):
        own, foreign = plan_for(), plan_for(local_identity=None, description=None)
        with refused():
            CouplerAddressJob(own, VirtualGatewayAdapter(own), journal)
        with refused():
            GatewaySelfJob(foreign, VirtualGatewayAdapter(foreign), journal)
        with refused():
            CouplerAddressJob(replace(foreign, path='device_management'), VirtualGatewayAdapter(foreign), journal)

    def test_foreign_coupler_job_writes_once_and_reports_its_kind(self, journal):
        plan = plan_for(local_identity=None, description=None)
        adapter = VirtualGatewayAdapter(plan)
        report = asyncio.run(CouplerAddressJob(plan, adapter, journal).run(plan.digest))
        assert report['status'] == 'verified' and report['plan_kind'] == 'coupler' and len(adapter.writes) == 1


class TestRecoverGateway:
    def open_report(self, plan):
        return {'plan': asdict(plan), 'epoch_before': 'virtual-epoch-1', 'status': 'delivery_unknown',
                'observation_before': {'group_addresses': {'1/1/1': 3}, 'project_groups': ['1/1/1'],
                                       'project_groups_seen': ['1/1/1'], 'duration_s': plan.observation_s}}

    def test_gateway_found_at_the_target_in_a_new_epoch_is_verified(self):
        plan = plan_for()
        adapter = VirtualGatewayAdapter(plan, project_groups=['1/1/1'])
        adapter.router = adapter.address = plan.target_address
        adapter.epoch = 'virtual-epoch-2'
        result = asyncio.run(recover_gateway_self(self.open_report(plan), adapter))
        assert (result['status'], result['position']) == ('verified', 'target')

    def test_gateway_still_at_the_origin_is_confirmed_there(self):
        plan = plan_for()
        adapter = VirtualGatewayAdapter(plan, project_groups=['1/1/1'])
        adapter.epoch = 'virtual-epoch-2'
        result = asyncio.run(recover_gateway_self(self.open_report(plan), adapter))
        assert (result['status'], result['position']) == ('confirmed_at_original_address', 'origin')
        assert result['resolution_identity']['address'] == '1.1.0'

    def test_same_epoch_stays_open(self):
        plan = plan_for()
        result = asyncio.run(recover_gateway_self(self.open_report(plan), VirtualGatewayAdapter(plan)))
        assert (result['status'], result['position']) == ('delivery_unknown', 'open')
