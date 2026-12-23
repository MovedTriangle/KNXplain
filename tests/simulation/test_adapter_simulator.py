"""The simulator adapter of the download workflow and the rehearsal of an archive on the in-memory device."""
import pytest

from downloads.engine_fakes import FAST, FakeClock
from knxplain.downloads.engine import SimulationError
from knxplain.simulation.adapter import simulator
from knxplain.simulation.adapter.simulator import SimulatorAdapter, _Rehearsal, simulate_archive
from knxplain.simulation.download import Fault, SimulatedSystemBDevice
from knxplain.transport.apdu import APDUCapacity
from simulation.systemb_data import run, schneider_contract, schneider_image


class TestSimulatorAdapter:
    def test_another_object_than_the_model_device_is_refused(self):
        with pytest.raises(SimulationError):
            SimulatorAdapter(object())

    def test_a_subclass_of_the_model_device_is_supported(self):
        device = type('Model', (SimulatedSystemBDevice,), {})()

        assert SimulatorAdapter(device).device is device

    @pytest.mark.parametrize('level, asks', [(None, False), (0, True), (7, True)])
    def test_the_free_key_is_asked_only_when_the_model_names_a_level(self, level, asks):
        assert SimulatorAdapter(SimulatedSystemBDevice(free_authorize_level=level)).free_authorize is asks

    def test_a_restart_is_the_restart_of_the_model_and_answers_as_restart(self):
        device = SimulatedSystemBDevice()
        device.connected = True

        response = run(SimulatorAdapter(device).exchange({'service': 'Restart'}))

        assert response == {'service': 'Restart', 'data': b''}
        assert device.calls == [{'service': 'RestartModel'}]

    def test_another_request_is_passed_on_unchanged(self):
        device = SimulatedSystemBDevice()

        response = run(SimulatorAdapter(device).exchange({'service': 'Connect'}))

        assert response == {'service': 'Connect', 'data': b''} and device.connected

    def test_closing_ends_the_session_of_the_device(self):
        device = SimulatedSystemBDevice()
        device.connected = True

        SimulatorAdapter(device).close()

        assert device.connected is False


class Rehearsal:
    @pytest.fixture(autouse=True)
    def archive(self, monkeypatch):
        self.opened = []
        monkeypatch.setattr(simulator, 'simulation_input',
                            lambda raw: self.opened.append(raw) or (schneider_image(), schneider_contract()))

    @staticmethod
    def report(**options):
        return run(simulate_archive(b'archive', **options))


class TestSimulateArchive(Rehearsal):
    def test_the_rehearsal_succeeds_on_the_model(self):
        report = self.report()

        assert report['success'] is True and report['error'] is None and self.opened == [b'archive']
        assert report['format'] == 'knxplain-download-simulation' and report['simulation_only'] is True
        assert report['simulated_mutation_attempted'] is True and report['simulated_state_uncertain'] is False
        assert report['faults'] == [] and len(report['limitations']) == 6
        assert report['apdu_capacity']['source'] == 'configured_simulator'
        assert report['model_configuration'] == {'object_indices': {1: 1, 2: 2, 3: 3, 4: 4, 5: 5},
                                                 'transition_delay': 0, 'stuck_transitions': False}
        assert 'mutation_attempted' not in report and 'state_uncertain' not in report
        assert 'request_count' not in report

    def test_the_restart_of_the_trace_is_the_model_restart(self):
        report = self.report()
        services = [entry['service'] for entry in report['trace']]

        assert 'RestartModel' in services and 'Restart' not in services
        assert report['simulated_requests'] == len(services)

    def test_the_settings_reach_the_device_and_the_workflow(self):
        report = self.report(object_indices={1: 2, 2: 1, 3: 3, 4: 5, 5: 4}, capacity=APDUCapacity(20, 30),
                             timeout=1, memory_verify_mode=True, bases={4: 0x8000, 3: 0x12000, 1: 0x13000, 2: 0x14000},
                             wait_policy=FAST, transition_delay=.001)

        assert report['success'] is True and report['memory_verify_mode'] is True
        assert report['apdu_capacity']['request_limit'] == 20 and report['request_deadline_seconds'] == 1
        assert report['model_configuration'] == {'object_indices': {1: 2, 2: 1, 3: 3, 4: 5, 5: 4},
                                                 'transition_delay': .001, 'stuck_transitions': False}
        assert report['accelerated_model_timing'] is True
        assert any(e.get('address') == 0x8000 for e in report['trace'])

    def test_the_default_deadline_of_a_request(self):
        assert self.report()['request_deadline_seconds'] == .25

    def test_the_memory_verify_mode_is_off_by_default(self):
        assert self.report()['memory_verify_mode'] is False

    def test_a_fault_of_a_service_that_is_never_used_fails_the_rehearsal(self):
        report = self.report(faults=[Fault('UserMemoryWrite')])

        assert all(entry['service'] != 'UserMemoryWrite' for entry in report['trace'])
        assert report['success'] is False and report['error']['type'] == 'SimulationError'

    def test_a_stuck_model_does_not_finish(self):
        report = self.report(stuck_transitions=True, wait_policy=FAST)

        assert report['success'] is False and report['model_configuration']['stuck_transitions'] is True

    def test_a_failed_fault_leaves_the_state_uncertain_after_a_change(self):
        report = self.report(faults=[Fault('LoadEvent', 2, 'reject')])

        assert report['success'] is False and report['simulated_state_uncertain'] is True
        assert report['faults'] == [{'service': 'LoadEvent', 'occurrence': 2, 'kind': 'reject'}]

    def test_a_failure_before_the_first_change_is_not_uncertain(self):
        report = self.report(faults=[Fault('Identity', 1, 'reject')])

        assert report['success'] is False and report['simulated_mutation_attempted'] is False
        assert report['simulated_state_uncertain'] is False

    def test_a_fault_that_is_never_reached_fails_the_rehearsal(self):
        report = self.report(faults=[Fault('Connect', 99)])

        assert report['success'] is False and report['error'] is not None
        assert report['simulated_state_uncertain'] is True

    def test_a_fault_reached_by_its_last_occurrence_does_not_fail_the_rehearsal(self):
        connects = sum(1 for e in self.report()['trace'] if e['service'] == 'Connect')

        report = self.report(faults=[Fault('Connect', connects + 1)])
        assert report['success'] is False
        report = self.report(faults=[Fault('Disconnect', 1, 'short')])
        assert report['success'] is True and report['error'] is None


class TestRehearsal(Rehearsal):
    def rehearsal(self, device=None, **options):
        return _Rehearsal(schneider_image(), device or SimulatedSystemBDevice(), 1, contract=schneider_contract(),
                          **options)

    def test_the_workflow_runs_on_a_simulator_adapter_of_its_device(self):
        device = SimulatedSystemBDevice(memory_verify_mode=True, capacity=APDUCapacity(20, 21))

        flow = self.rehearsal(device, wait_policy=FAST)

        assert flow.device is device and flow.adapter.device is device
        assert flow.memory_verify_mode is True and flow.capacity is device.capacity
        assert flow.wait_policy is FAST

    def test_a_workflow_is_used_only_once(self):
        flow = self.rehearsal()
        run(flow.run())

        with pytest.raises(SimulationError):
            run(flow.run())

    def test_the_state_wait_uses_the_replaceable_clock(self, monkeypatch):
        clock = FakeClock()
        monkeypatch.setattr(simulator, 'asyncio', clock)
        flow = self.rehearsal()

        report = run(flow.run())

        assert report['success'] is True and clock.timeouts
