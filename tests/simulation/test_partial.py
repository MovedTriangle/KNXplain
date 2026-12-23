"""The partial rehearsal on a model that was fully loaded first: the two runs of the real engine are replaced by
fakes, so the tests see which settings reach them."""
import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.simulation import partial
from knxplain.simulation.adapter.management import ConnectedManagementAdapter
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.simulation.download import Fault
from knxplain.simulation.partial import simulate_partial_archive
from knxplain.simulation.transport import SimulatedCemiLink
from simulation.systemb_data import run

ORIGINAL, CONTRACT = {'image': 'original'}, {'contract': 'original'}


class FakeContext:
    def __init__(self, raw, mode, patches):
        self.raw, self.mode, self.patches = raw, mode, patches

    def source(self):
        return 'app', ORIGINAL, CONTRACT

    def candidate(self):
        return {'image': 'candidate'}

    def contract(self):
        return {'contract': 'candidate'}


class Rehearsal:
    """Replaces the workflow: records each construction and returns the reports in the order of the runs."""

    def __init__(self, monkeypatch, *, seeded=True):
        self.flows, self.contexts = [], []
        self.seeded = seeded
        monkeypatch.setattr(partial, 'PartialExecution', self.context)
        monkeypatch.setattr(partial, 'DownloadWorkflow', self.workflow)

    def context(self, *args):
        self.contexts.append(FakeContext(*args))
        return self.contexts[-1]

    def workflow(self, image, adapter, timeout, **options):
        rehearsal, number = self, len(self.flows)

        class Flow:
            def __init__(self):
                self.image, self.adapter, self.timeout, self.options = image, adapter, timeout, options
                self.report = {}

            async def run(self):
                if number == 0:
                    adapter.device.calls.append('seed')
                    adapter.device.counts['seed'] = 1
                    return {'success': rehearsal.seeded, 'error': 'broken'}
                device = getattr(adapter, 'device', None) or adapter.channel.device
                self.seen = (list(device.calls), dict(device.counts), device.faults)
                self.report['success'] = True
                return self.report

        self.flows.append(Flow())
        return self.flows[-1]


class TestBaseline:
    def test_the_original_image_is_loaded_in_full_first(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)

        run(simulate_partial_archive(b'archive'))

        seed = rehearsal.flows[0]
        assert seed.image is ORIGINAL and type(seed.adapter) is SimulatorAdapter and seed.timeout == .25
        assert seed.options == {'contract': CONTRACT, 'capacity': seed.adapter.device.capacity}

    def test_a_failed_baseline_stops_the_rehearsal(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch, seeded=False)

        with refused():
            run(simulate_partial_archive(b'archive'))

        assert len(rehearsal.flows) == 1

    def test_the_context_names_the_archive_mode_and_patches(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)

        run(simulate_partial_archive(b'archive', patches=[(1, 2)], mode='grp'))

        context = rehearsal.contexts[0]
        assert (context.raw, context.mode, context.patches) == (b'archive', 'grp', ((1, 2),))

    def test_the_defaults_are_the_parameter_mode_without_patches(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)

        run(simulate_partial_archive(b'archive'))

        assert (rehearsal.contexts[0].mode, rehearsal.contexts[0].patches) == ('par', ())


class TestPartialRun:
    def test_the_candidate_runs_on_the_loaded_device_with_its_context(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)

        report = run(simulate_partial_archive(b'archive', timeout=1))

        seed, flow = rehearsal.flows
        context = rehearsal.contexts[0]
        assert flow.image == {'image': 'candidate'} and flow.timeout == 1 and seed.timeout == 1
        assert flow.adapter.device is seed.adapter.device and type(flow.adapter) is SimulatorAdapter
        assert flow.options == {'contract': {'contract': 'candidate'}, 'capacity': flow.adapter.device.capacity,
                                'partial_context': context}
        assert report is flow.report

    def test_the_report_names_the_local_origin(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)

        report = run(simulate_partial_archive(b'archive', patches=[(1, 2), (3, 4)]))

        assert report['simulation_only'] is True and report['hardware_verified'] is False
        assert report['offline_byte_patches'] == [[1, 2], [3, 4]]
        assert report['baseline_origin'] == 'local full rehearsal of verified archive'
        assert 'channel_closed' not in report and len(rehearsal.flows) == 2

    def test_the_history_of_the_baseline_is_cleared_and_the_faults_are_set(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)
        fault = Fault('Connect')

        run(simulate_partial_archive(b'archive', faults=[fault]))

        assert rehearsal.flows[1].seen == ([], {}, (fault,))

    def test_the_device_setup_sees_the_loaded_device_before_the_partial_run(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)
        seen = []

        run(simulate_partial_archive(b'archive', device_setup=lambda device: seen.append((device, list(device.calls)))))

        device, calls = seen[0]
        assert device is rehearsal.flows[0].adapter.device and calls == ['seed']

    def test_the_adapter_is_closed_at_the_end(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)

        run(simulate_partial_archive(b'archive', device_setup=lambda device: setattr(device, 'connected', True)))

        assert rehearsal.flows[0].adapter.device.connected is False


class TestTransportRun:
    def test_the_partial_run_goes_over_the_cemi_channel(self, monkeypatch):
        rehearsal = Rehearsal(monkeypatch)

        report = run(simulate_partial_archive(b'archive', transport=True, timeout=1))

        seed, flow = rehearsal.flows
        adapter = flow.adapter
        assert type(adapter) is ConnectedManagementAdapter and type(adapter.channel) is SimulatedCemiLink
        assert adapter.channel.device is seed.adapter.device and adapter.capacity is seed.adapter.device.capacity
        assert adapter.timeout == 1 and type(seed.adapter) is SimulatorAdapter
        assert report['channel_closed'] is True and report['transport_trace'] == [] and report[
            'synthetic_actions'] == []

    @pytest.mark.parametrize('transport', [False, True], ids=safe_id)
    def test_a_failing_run_still_closes_the_adapter(self, monkeypatch, transport):
        rehearsal = Rehearsal(monkeypatch)

        async def fail():
            raise KeyError('x')

        def workflow(*args, **options):
            flow = rehearsal.workflow(*args, **options)
            if len(rehearsal.flows) == 2:
                flow.run = fail
            return flow

        monkeypatch.setattr(partial, 'DownloadWorkflow', workflow)

        with pytest.raises(KeyError):
            run(simulate_partial_archive(b'archive', transport=transport,
                                         device_setup=lambda device: setattr(device, 'connected', True)))

        assert rehearsal.flows[0].adapter.device.connected is False
        assert ('channel_closed' in rehearsal.flows[1].report) is transport
