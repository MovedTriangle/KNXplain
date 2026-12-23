import copy
from dataclasses import asdict

import pytest

from commissioning.conftest import (COUPLER, COUPLER_SERIAL, DEVICE, MASK, NEIGHBOUR, PROGRAM, SERIAL, identity,
                                    make_project, refused)
from commissioning.test_coupler import coupler_reading, plan_for
from knxplain.commissioning.new_devices import NewDevicePlan
from knxplain.commissioning.project_update import (pending_configuration, plan_from_report, project_plan,
                                                   readdress_any, readdress_identity_device, readdress_project,
                                                   remap_link_plans)
from knxplain.commissioning.serial import AddressPlan
from knxplain.i18n import t


def device_plan(project, target='1.1.9'):
    return project_plan(project, DEVICE, target, '10.10.1.61', '1.1.250')


def verified_report(plan, *, simulated=False, **changes):
    report = {'plan': asdict(plan), 'approval_digest': plan.digest, 'status': 'verified', 'verified': True,
              'write_attempted': True, 'simulated': simulated,
              'identity_after': identity(plan.target_address, SERIAL, MASK, PROGRAM)}
    report.update(changes)
    return report


class TestProjectPlan:
    def test_plan_takes_address_serial_mask_and_program_from_the_project(self, project):
        plan = device_plan(project)
        assert (plan.current_address, plan.target_address, plan.serial_number) == ('1.1.4', '1.1.9', SERIAL)
        assert (plan.mask, plan.program) == (MASK, PROGRAM) and plan.device_id == DEVICE

    @pytest.mark.parametrize('change, target', [
        ({'work_excluded': True}, '1.1.9'),
        ({'profile_problem': {'detail': t('The device profile lacks device data (manufacturer, product).')}},
         '1.1.9'),
        ({'knx_identity': None}, '1.1.9'),
        ({'knx_serial_number': None}, '1.1.9'),
        ({'knx_identity': {'program': {**PROGRAM, 'version': 1}, 'serial_number': SERIAL, 'mask': '0x07B0'}}, '1.1.9'),
        ({'knx_identity': {'program': PROGRAM, 'serial_number': '0083a1b2c3d9', 'mask': '0x07B0'}}, '1.1.9'),
        ({}, '1.1.7'),     # taken by the push button
        ({}, '1.1.20'),    # on the house exclusion list
    ])
    def test_unsafe_or_contradicting_devices_are_refused(self, project, change, target):
        project['devices'][DEVICE].update(change)
        with refused():
            device_plan(project, target)

    def test_profile_problem_is_reported_with_its_own_text(self, project):
        project['devices'][DEVICE]['profile_problem'] = {'detail': 'The product file is missing.'}
        with pytest.raises(ValueError, match='The product file is missing.'):
            device_plan(project)

    def test_serial_number_used_twice_is_refused_case_insensitively(self, project):
        project['devices'][NEIGHBOUR]['knx_serial_number'] = SERIAL.upper()
        with refused():
            device_plan(project)

    def test_device_must_be_named_by_its_permanent_id(self, project):
        with refused():
            project_plan(project, '1.1.4', '1.1.9', '10.10.1.61', '1.1.250')


class TestReaddressProject:
    def test_verified_change_moves_the_device_and_keeps_its_history(self, project):
        plan = device_plan(project)
        report = verified_report(plan)
        result, mapping = readdress_project(project, report)
        moved = result['devices'][DEVICE]
        assert moved['individual_address'] == '1.1.9' and mapping == {}
        assert moved['knx_identity'] == report['identity_after']
        assert moved['previous_knx_identities'] == [project['devices'][DEVICE]['knx_identity']]
        assert moved['address_changes'] == [{
            'previous_address': '1.1.4', 'address': '1.1.9', 'serial_number': SERIAL,
            'approval_digest': plan.digest, 'simulated': False, 'serial_write_verified': True,
            'verified_at': '2026-12-01T10:00:00+00:00', 'historical_reading_address': '1.1.4'}]
        assert project['devices'][DEVICE]['individual_address'] == '1.1.4'  # input unchanged

    def test_simulated_change_is_marked_as_unverified_on_the_bus(self, project):
        plan = device_plan(project)
        result, _ = readdress_project(project, verified_report(plan, simulated=True), simulated=True)
        change = result['devices'][DEVICE]['address_changes'][-1]
        assert (change['simulated'], change['serial_write_verified']) == (True, False)

    @pytest.mark.parametrize('change', [
        dict(status='delivery_unknown'), dict(verified=1), dict(write_attempted=False), dict(simulated=True),
        dict(approval_digest='0' * 64),
    ])
    def test_only_a_verified_real_result_is_accepted(self, project, change):
        with refused():
            readdress_project(project, verified_report(device_plan(project), **change))

    def test_simulation_is_never_taken_as_real_and_vice_versa(self, project):
        plan = device_plan(project)
        with refused():
            readdress_project(project, verified_report(plan), simulated=True)

    def test_identity_at_the_target_must_match(self, project):
        report = verified_report(device_plan(project))
        report['identity_after']['serial_number'] = '0083a1b2c3d5'
        with refused():
            readdress_project(project, report)

    @pytest.mark.parametrize('broken', [lambda r: r.pop('plan'), lambda r: r['plan'].pop('mask'),
                                        lambda r: r['plan'].update(colour='red')])
    def test_incomplete_proof_is_refused(self, project, broken):
        report = verified_report(device_plan(project))
        broken(report)
        with refused():
            readdress_project(project, report)

    @pytest.mark.parametrize('change', [{'individual_address': '1.1.5'}, {'knx_serial_number': '0083a1b2c3d9'}])
    def test_project_changed_since_the_job_is_refused(self, project, change):
        report = verified_report(device_plan(project))
        project['devices'][DEVICE].update(change)
        with refused():
            readdress_project(project, report)

    def test_target_taken_since_the_job_is_refused(self, project):
        report = verified_report(device_plan(project))
        project['devices'][NEIGHBOUR]['individual_address'] = '1.1.9'
        with refused():
            readdress_project(project, report)

    def test_unchanged_address_is_no_change(self, project):
        plan = AddressPlan('1.1.4', '1.1.4', SERIAL, MASK, PROGRAM['manufacturer'], PROGRAM['number'],
                           PROGRAM['version'], '10.10.1.61', '1.1.250', device_id=DEVICE)
        report = verified_report(plan)
        with refused():
            readdress_project(project, report)


class TestReaddressCoupler:
    def coupler_report(self, plan, **changes):
        report = {'plan': asdict(plan), 'approval_digest': plan.digest, 'status': 'verified', 'verified': True,
                  'write_attempted': True, 'simulated': False, 'plan_kind': 'coupler',
                  'identity_after': coupler_reading(plan.target_address, plan)}
        report.update(changes)
        return report

    def test_verified_coupler_change_also_renames_moved_tunnels(self):
        project = make_project()
        project['devices'][COUPLER]['tunnel_addresses'] = ['1.1.250', '1.1.251', '1.1.252']
        plan = plan_for(project, path='device_management', tunnel_strategy='move',
                        local_identity={'serial_number': COUPLER_SERIAL, 'router_address_device_object': '1.1.0',
                                        'router_address_parameter_object': '1.1.0',
                                        'additional_addresses': ['1.1.250', '1.1.251'], 'problems': {}})
        result, mapping = readdress_any(project, self.coupler_report(plan))
        moved = result['devices'][COUPLER]
        assert moved['individual_address'] == '1.2.0' and mapping == {}
        assert moved['tunnel_addresses'] == ['1.2.250', '1.2.251', '1.1.252']
        assert moved['address_changes'][-1]['plan_kind'] == 'coupler'

    @pytest.mark.parametrize('change', [dict(plan_kind='device'), dict(status='forwarding_regression'),
                                        dict(simulated=True), dict(verified=1), dict(write_attempted=False),
                                        dict(approval_digest='0' * 64)])
    def test_unverified_or_foreign_reports_are_refused(self, change):
        plan = plan_for(local_identity=None, description=None)
        with refused():
            readdress_identity_device(make_project(), self.coupler_report(plan, **change))

    def test_coupler_moved_in_the_project_meanwhile_is_refused(self):
        plan = plan_for(local_identity=None, description=None)
        project = make_project()
        project['devices'][COUPLER]['individual_address'] = '1.3.0'
        with refused():
            readdress_identity_device(project, self.coupler_report(plan))

    def test_serial_number_assigned_to_another_device_meanwhile_is_refused(self):
        plan = plan_for(local_identity=None, description=None)
        project = make_project()
        project['devices']['d' * 32]['knx_serial_number'] = COUPLER_SERIAL
        with refused():
            readdress_identity_device(project, self.coupler_report(plan))

    def test_moved_tunnels_without_tunnel_entries_in_the_project_change_only_the_address(self):
        plan = plan_for(path='device_management', tunnel_strategy='move')
        result, _ = readdress_identity_device(make_project(), self.coupler_report(plan))
        moved = result['devices'][COUPLER]
        assert 'tunnel_addresses' not in moved and moved['individual_address'] == '1.2.0'
        assert moved['knx_identity'] == self.coupler_report(plan)['identity_after']
        assert moved['previous_knx_identities'] == [make_project()['devices'][COUPLER]['knx_identity']]
        change = moved['address_changes'][-1]
        assert {k: change[k] for k in ('previous_address', 'address', 'serial_number', 'simulated')} == {
            'previous_address': '1.1.0', 'address': '1.2.0', 'serial_number': COUPLER_SERIAL, 'simulated': False}


class TestReportHelpers:
    def test_plan_from_report_rebuilds_every_kind(self, project):
        device = device_plan(project)
        coupler = plan_for(local_identity=None, description=None)
        new = NewDevicePlan('15.15.255', '1.1.20', '00c5f0e1d2c3', '10.10.1.61', '1.1.250', 'serial')
        assert plan_from_report({'plan': asdict(device)}) == device
        assert plan_from_report({'plan_kind': 'coupler', 'plan': asdict(coupler)}) == coupler
        assert plan_from_report({'plan_kind': 'new_device', 'plan': asdict(new)}) == new

    def test_remap_renames_senders_receivers_and_objects_without_touching_the_input(self):
        plans = [{'sender': 'x/1', 'receiver': 'y/2',
                  'changes': [{'object_id': 'x/1', 'ga': '1/1/1'}, {'ga': '1/1/2'}, {'object_id': 'q/3'}]}]
        original = copy.deepcopy(plans)
        result = remap_link_plans(plans, {'x/1': 'z/1'})
        assert result == [{'sender': 'z/1', 'receiver': 'y/2',
                           'changes': [{'object_id': 'z/1', 'ga': '1/1/1'}, {'ga': '1/1/2'}, {'object_id': 'q/3'}]}]
        assert plans == original

    def test_pending_configuration_marks_only_the_moved_device(self):
        entries = {DEVICE: {'values': {'p1': 3}}, NEIGHBOUR: {'values': {}}}
        result = pending_configuration(entries, DEVICE, '1.1.4')
        assert result[DEVICE] == {'values': {'p1': 3}, 'readdress_pending': True, 'previous_address': '1.1.4'}
        assert result[NEIGHBOUR] == {'values': {}} and 'readdress_pending' not in entries[DEVICE]
        assert pending_configuration({}, DEVICE, '1.1.4') == {}
        with refused():
            pending_configuration(entries, '1.1.4', '1.1.4')
