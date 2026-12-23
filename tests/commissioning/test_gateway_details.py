"""Details of the own-gateway assessment and the coupler plan that the main coupler tests leave open."""
import asyncio
import datetime
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest
from xknx.cemi import CEMIFrame
from xknx.telegram import IndividualAddress, apci

from commissioning.conftest import COUPLER, COUPLER_SERIAL, make_project, refused
from commissioning.test_coupler import ROUTER_STATE, plan_for
from knxplain import i18n
from knxplain.commissioning.adapter.virtual import VirtualGatewayAdapter
from knxplain.commissioning.coupler import (GatewaySelfJob, _jsonable, _state_digest, assess_gateway, coupler_address,
                                            coupler_plan, recover_gateway_self, rollback_plan)
from knxplain.i18n import Translated, using_language

BASELINE = {'group_addresses': {'1/1/1': 3}, 'project_groups': ['1/1/1'], 'project_groups_seen': ['1/1/1'],
            'duration_s': 60}


class Gateway(VirtualGatewayAdapter):
    """The simulated own gateway, already moved to the target in a new epoch, with switchable faults."""

    def __init__(self, plan, *, moved=True, identity_fails=False, epoch_moves_after_collect=False, **kwargs):
        super().__init__(plan, project_groups=['1/1/1'], **kwargs)
        if moved:
            self.router = self.address = plan.target_address
            self.epoch = 'virtual-epoch-2'
        self.identity_fails, self.epoch_moves = identity_fails, epoch_moves_after_collect
        self.observed = 0

    async def identity(self, address):
        if self.identity_fails:
            raise TimeoutError('no answer')
        return await super().identity(address)

    async def observe(self, duration_s):
        self.observed += 1
        seen = await super().observe(duration_s)
        seen['group_addresses'] = {group: 3 for group in seen['project_groups']}
        return seen

    async def collect(self):
        found = await super().collect()
        if self.epoch_moves:
            self.epoch = 'virtual-epoch-3'  # the tunnel dropped again while the evidence was judged
        return found


def assess(adapter, plan):
    return asyncio.run(assess_gateway(plan, adapter, 'virtual-epoch-1', BASELINE))


class TestAssessment:
    def test_all_evidence_in_a_stable_new_epoch_is_verified_after_one_observation(self):
        plan = plan_for()
        adapter = Gateway(plan)
        outcome, identity, evidence = assess(adapter, plan)
        assert outcome['status'] == 'verified' and identity['address'] == '1.2.0' and adapter.observed == 1
        assert evidence['epoch'] == 'virtual-epoch-2'

    def test_a_failed_identity_read_is_never_counted_as_confirmed(self):
        plan = plan_for()
        outcome, identity, _ = assess(Gateway(plan, identity_fails=True), plan)
        assert outcome['status'] == 'delivery_unknown' and outcome['checks']['d'] is False and identity is None

    def test_no_observation_is_spent_without_a_new_epoch(self):
        plan = plan_for()
        adapter = Gateway(plan)
        adapter.epoch = 'virtual-epoch-1'
        outcome, _, _ = assess(adapter, plan)
        assert outcome['status'] == 'delivery_unknown' and adapter.observed == 0

    def test_epoch_change_during_the_judgement_withdraws_the_verdict(self):
        plan = plan_for()
        outcome, _, _ = assess(Gateway(plan, epoch_moves_after_collect=True), plan)
        assert outcome['status'] == 'delivery_unknown' and outcome['verified'] is False

    def test_recovery_keeps_the_identity_read_at_the_target(self):
        plan = plan_for()
        report = {'plan': asdict(plan), 'epoch_before': 'virtual-epoch-1', 'observation_before': BASELINE}
        result = asyncio.run(recover_gateway_self(report, Gateway(plan)))
        assert result['status'] == 'verified' and result['identity_after']['address'] == '1.2.0'
        assert result['epoch_after'] == 'virtual-epoch-2'


class Origin(VirtualGatewayAdapter):
    def __init__(self, plan, **changes):
        super().__init__(plan, project_groups=['1/1/1'])
        self.changes = changes

    async def collect(self):
        found = await super().collect()
        found['description'].update(self.changes)
        return found


class TestGatewayJobGuards:
    @pytest.mark.parametrize('changes', [{'individual_address': '1.1.9'}, {'serial_number': '00fa99999999'}])
    def test_description_of_another_gateway_rejects_before_writing(self, journal, changes):
        plan = plan_for()
        adapter = Origin(plan, **changes)
        with refused():
            asyncio.run(GatewaySelfJob(plan, adapter, journal).run(plan.digest))
        assert adapter.steps == []

    def test_wrong_approval_and_second_run_are_refused(self, journal):
        plan = plan_for()
        job = GatewaySelfJob(plan, VirtualGatewayAdapter(plan), journal)
        with refused():
            asyncio.run(job.run(replace(plan, observation_s=30).digest))
        with refused():
            asyncio.run(job.run(plan.digest))
        assert journal == []

    def test_each_write_is_journalled_with_its_confirmation(self, journal):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        report = asyncio.run(GatewaySelfJob(plan, VirtualGatewayAdapter(plan, project_groups=['1/1/1']),
                                            journal).run(plan.digest))
        assert [(w['step'], w['confirmed']) for w in report['writes']] == [('tunnel_addresses', True),
                                                                          ('router_address', True)]
        pending = [entry for entry in journal if entry['writes'] and entry['writes'][-1]['confirmed'] is None]
        assert pending, 'each step is saved before its write is sent'


class TestPlanPreview:
    def test_device_management_preview_holds_the_exact_property_writes(self):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        preview = plan.preview()
        router = CEMIFrame.from_knx(bytes.fromhex(preview['cemi_hex'])).data
        tunnels = CEMIFrame.from_knx(bytes.fromhex(preview['tunnel_cemi_hex'])).data
        assert (router.property_info.property_id, router.property_info.object_instance,
                router.property_info.start_index, router.property_info.number_of_elements) == (52, 1, 1, 1)
        assert router.data == IndividualAddress('1.2.0').raw.to_bytes(2, 'big')
        assert tunnels.property_info.number_of_elements == 2
        assert tunnels.data == bytes.fromhex('12fa12fb')
        assert (preview['service'], preview['address_change']) == ('M_PropWrite', True)
        assert preview['programming_button_required_by_workflow'] is False
        assert preview['device_support_verified'] is False

    def test_serial_preview_holds_the_broadcast(self):
        preview = plan_for(local_identity=None, description=None).preview()
        payload = apci.IndividualAddressSerialWrite.from_knx(bytes.fromhex(preview['apdu_hex']))
        assert (payload.serial.hex(), str(payload.address)) == (COUPLER_SERIAL, '1.2.0')
        assert preview['service'] == 'IndividualAddressSerialWrite' and 'cemi_hex' not in preview

    def test_network_impact_names_roles_effects_and_new_senders_in_the_user_language(self):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        with using_language('de'):
            lines = plan.preview()['network_impact']
        assert all(isinstance(line, Translated) and line.source in i18n.catalog('de') for line in lines)
        assert '1.1 → 1.2' in lines[0] and '1.2.0' in lines[0]
        assert any('1.2.250' in line and '1.1.250' in line for line in lines)
        assert len(lines) == 2 + len(plan.forwarding_effect) + 4

    def test_kept_tunnels_say_that_forwarding_stays(self):
        kept = plan_for().preview()['network_impact']
        foreign = plan_for(local_identity=None, description=None).preview()['network_impact']
        assert len(kept) == len(foreign) + 2
        assert not any('1.1.250' in line for line in kept)


class Contradicting(VirtualGatewayAdapter):
    """New epoch; the description still names the origin, the two router properties disagree."""

    def __init__(self, plan):
        super().__init__(plan, project_groups=['1/1/1'])
        self.epoch = 'virtual-epoch-2'

    async def collect(self):
        found = await super().collect()
        found['local_identity']['router_address_parameter_object'] = self.plan.target_address
        return found


class TestOriginJudgement:
    def test_contradicting_router_properties_never_confirm_the_origin(self):
        plan = plan_for()
        report = {'plan': asdict(plan), 'epoch_before': 'virtual-epoch-1', 'observation_before': BASELINE}
        result = asyncio.run(recover_gateway_self(report, Contradicting(plan)))
        assert (result['status'], result['position']) == ('delivery_unknown', 'open')


class TestPlanInputs:
    def test_plan_defaults_to_the_serial_path_and_keeps_the_stored_mask(self):
        plan = coupler_plan(make_project(), COUPLER, '1.2.0', gateway='10.10.1.61', tunnel_address='1.1.250',
                            local_identity=None, description=None, router_state=None, tunnel_strategy='keep')
        assert plan.path == 'serial' and plan.mask == 0x0910

    def test_router_state_with_timestamps_has_a_digest(self):
        state = {**ROUTER_STATE, 'read_at': datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)}
        assert len(_state_digest(state)) == 64

    def test_own_gateway_without_a_known_restart_time_is_refused(self):
        with refused():
            plan_for(profile=SimpleNamespace(features={}))

    @pytest.mark.parametrize('value', [0x1100, '1.x.0', None])
    def test_non_text_and_unreadable_coupler_addresses_are_refused(self, value):
        with refused():
            coupler_address(value)

    def test_unknown_device_and_invalid_serial_are_refused(self):
        with refused():
            coupler_plan(make_project(), 'e' * 32, '1.2.0', gateway='10.10.1.61', tunnel_address='1.1.250',
                         local_identity=None, description=None, router_state=None, tunnel_strategy='keep')
        with refused():
            replace(plan_for(), serial_number='zz')

    def test_rollback_must_belong_to_the_device(self):
        plan = plan_for()
        report = {'plan_kind': 'coupler', 'status': 'forwarding_regression', 'rollback_offer': True,
                  'plan': asdict(plan)}
        with refused():
            rollback_plan(make_project(), 'd' * 32, report)


class TestPlanDetails:
    @pytest.mark.parametrize('value', ['1.0.0', '0.1.0', '0.0.0', '1.1.5'])
    def test_only_line_couplers_are_coupler_addresses(self, value):
        with refused():
            coupler_address(value)

    def test_widest_mask_and_zero_restart_are_valid(self):
        plan = plan_for()
        assert replace(plan, mask=0, restart_ms=0).mask == 0
        assert replace(plan, mask=65535, observation_s=1).mask == 65535

    def test_router_state_digest_ignores_the_key_order(self):
        reordered = {'filter_table': dict(ROUTER_STATE['filter_table']),
                     'resources': dict(ROUTER_STATE['resources'])}
        assert _state_digest(reordered) == _state_digest(ROUTER_STATE)

    def test_observations_with_timestamps_become_plain_json(self):
        started = datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.timezone.utc)
        value = _jsonable({'started': started, 'groups': ('1/1/1',), 'peer': IndividualAddress('1.1.4')})
        assert value == {'started': '2026-12-01T10:00:00+00:00', 'groups': ['1/1/1'], 'peer': '1.1.4'}

    def test_moving_back_to_a_former_line_is_allowed_by_its_history(self):
        project = make_project()
        project['devices'][COUPLER]['address_changes'] = [{'previous_address': '1.3.0',
                                                           'serial_number': COUPLER_SERIAL}]
        plan = plan_for(project, target='1.3.0', local_identity=None, description=None)
        assert plan.target_address == '1.3.0'
        project['devices'][COUPLER]['address_changes'][0]['serial_number'] = '00fa99999999'
        with refused():
            plan_for(project, target='1.3.0', local_identity=None, description=None)
