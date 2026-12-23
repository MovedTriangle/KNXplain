"""The local adapters of the native System B device and the rehearsal of one archive."""
import pytest

from knxplain.downloads.engine import SimulationError
from knxplain.simulation.adapter import system_b as adapters
from knxplain.simulation.adapter.system_b import SystemBAdapter, SystemBCemiAdapter, simulate_system_b
from knxplain.simulation.system_b import SystemBCemiLink, SystemBDevice, SystemBExecution
from simulation.systemb_data import Context, fake_app, run, schneider_contract, schneider_image


def native():
    return SystemBDevice(Context())


class TestAdapter:
    @pytest.mark.parametrize('other', [object, lambda: type('Other', (SystemBDevice,), {})(Context())],
                             ids=['object', 'subclass'])
    def test_only_the_native_device_is_accepted(self, other):
        with pytest.raises(SimulationError):
            SystemBAdapter(other())

    def test_a_restart_is_the_model_restart_and_answers_as_restart(self):
        device = native()
        device.connected = True

        response = run(SystemBAdapter(device).exchange({'service': 'Restart'}))

        assert response == {'service': 'Restart', 'data': b''} and device.calls == [{'service': 'RestartModel'}]

    def test_another_request_is_passed_on(self):
        device = native()

        assert run(SystemBAdapter(device).exchange({'service': 'Connect'})) == {'service': 'Connect', 'data': b''}
        assert device.connected

    def test_closing_ends_the_session(self):
        device = native()
        device.connected = True

        SystemBAdapter(device).close()

        assert not device.connected


class TestCemiAdapter:
    def test_only_the_native_link_is_accepted(self):
        with pytest.raises(SimulationError):
            SystemBCemiAdapter(object())

    def test_the_session_uses_the_default_settings(self):
        adapter = SystemBCemiAdapter(SystemBCemiLink(native()))

        assert (adapter.source, adapter.memory_verify_mode, adapter.timeout, adapter.max_frames) == (
            0x00F0, False, .25, 128)

    def test_the_target_is_the_address_of_the_captured_image(self):
        context = Context()
        context.original['address'] = '2.3.4'
        link = SystemBCemiLink(SystemBDevice(context))

        adapter = SystemBCemiAdapter(link)

        assert adapter.channel is link and adapter.device is link.device and adapter.target == 0x2304


class TestSimulateSystemB:
    @pytest.fixture(autouse=True)
    def archive(self, monkeypatch):
        """One product whose plan reloads the application object; the engine and the device are real."""
        self.made = []

        def source(execution):
            self.made.append(execution)
            original = dict(Context().original, address='1.1.7')
            return fake_app(), original

        image = schneider_image()
        image['bound_load_plan']['native_execution_preparation'] = ['prepared']
        contract = schneider_contract()
        monkeypatch.setattr(SystemBExecution, 'source', source)
        monkeypatch.setattr(SystemBExecution, 'candidate', lambda execution: image)
        monkeypatch.setattr(SystemBExecution, 'contract', lambda execution: contract)

    @pytest.mark.parametrize('cemi', [True, False], ids=['cemi', 'direct'])
    def test_the_rehearsal_succeeds(self, cemi):
        report = run(simulate_system_b(b'raw', cemi=cemi))

        assert report['success'] is True and report['error'] is None
        assert report['simulation_only'] is True and report['hardware_verified'] is False
        assert report['execution_plan_preparations'] == ['prepared']
        assert report['source_recipe_blockers'] == ['captured blocker']
        assert len(report['model_assumptions']) == 3 and report['request_deadline_seconds'] == .25
        assert report['native_profile_kind'] == 'system_b'
        assert ('transport_trace' in report) is cemi

    def test_the_cemi_channel_is_the_default_and_closed_at_the_end(self):
        report = run(simulate_system_b(b'raw'))

        assert report['channel_closed'] is True and report['transport_trace']
        assert report['synthetic_actions']

    def test_the_direct_adapter_is_closed_too(self, monkeypatch):
        closed = []
        monkeypatch.setattr(adapters.SystemBAdapter, 'close', lambda adapter: closed.append(adapter))

        run(simulate_system_b(b'raw', cemi=False))

        assert closed

    def test_the_parameters_are_sorted_into_the_execution(self):
        run(simulate_system_b(b'raw', parameters={'b': 2, 'a': 1}, cemi=False))

        assert self.made[0].parameters == (('a', 1), ('b', 2)) and self.made[0].archive == b'raw'

    def test_without_parameters_the_execution_has_none(self):
        run(simulate_system_b(b'raw', cemi=False))

        assert self.made[0].parameters == ()
