"""The offline job executions and the backend that runs them against local device models."""
import asyncio
from types import SimpleNamespace

import pytest

from configuration.conftest import refused
from knxplain.configuration import decoding
from knxplain.downloads import differential
from knxplain.programming import offline
from knxplain.programming.job import check_snapshot, context_for
from knxplain.programming.offline import (OfflineCouplerExecution, OfflineProgrammingBackend,
                                          OfflineSystem1Execution, OfflineSystem2Execution,
                                          OfflineSystem300Execution, OfflineSystem7Execution,
                                          OfflineSystemBExecution)
from knxplain.simulation import system_b_reading
from knxplain.simulation.adapter import system1 as adapter1, system2 as adapter2
from knxplain.simulation.adapter import system300 as adapter300, system7 as adapter7
from knxplain.simulation.system_b import SystemBExecution
from programming.job_data import SERIAL
from simulation.system7_data import ADDRESS, legacy_archive, system7_archive

MEMORY_FAMILIES = (OfflineSystem7Execution, OfflineSystem2Execution, OfflineSystem1Execution,
                   OfflineSystem300Execution)


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


def run(coroutine):
    return asyncio.run(coroutine)


class TestModes:
    @pytest.mark.parametrize('execution', MEMORY_FAMILIES + (OfflineCouplerExecution,),
                             ids=lambda c: c.__name__)
    def test_the_memory_families_and_couplers_run_only_complete_downloads(self, execution):
        assert execution(b'a', serial_number=SERIAL).download_mode == 'full'
        with refused():
            execution(b'a', download_mode='par')

    def test_system_b_accepts_a_partial_mode(self):
        assert OfflineSystemBExecution(b'a', download_mode='par').download_mode == 'par'

    @pytest.mark.parametrize('execution,module,adapter', [
        (OfflineSystem7Execution, adapter7, 'System7Adapter'), (OfflineSystem2Execution, adapter2, 'System2Adapter'),
        (OfflineSystem1Execution, adapter1, 'System1Adapter'),
        (OfflineSystem300Execution, adapter300, 'System300Adapter'),
    ], ids=('system7', 'system2', 'system1', 'system300'))
    def test_the_adapter_of_the_family_is_used(self, monkeypatch, execution, module, adapter):
        monkeypatch.setattr(module, adapter, lambda device: (adapter, device))

        assert execution(b'a').local_adapter('device') == (adapter, 'device')

    def test_a_coupler_has_its_own_model(self, monkeypatch):
        context = OfflineCouplerExecution(b'a')
        monkeypatch.setattr(offline, 'CouplerDevice', lambda c: ('coupler', c))

        device, reader, partial = context.local_device()

        assert device == ('coupler', context) and reader is device and partial is None

    def test_the_device_of_a_memory_family_answers_reads_itself(self):
        context = context_for(system7_archive(), {}, SERIAL, simulated=True)

        device, reader, partial = context.local_device()

        assert type(device).__name__ == 'System7Device' and reader is device and partial is None


@pytest.fixture
def models(monkeypatch):
    """System B device and reading as recorders."""
    seen = SimpleNamespace(executions=[])

    def device(context):
        return SimpleNamespace(context=context)

    monkeypatch.setattr(offline, 'SystemBDevice', device)
    monkeypatch.setattr(offline, 'SystemBExecution', lambda archive: ('plain', archive))
    monkeypatch.setattr(system_b_reading, 'SystemBReading', lambda d, app, original: ('reading', d, app, original))
    return seen


class TestSystemBDevice:
    def test_a_full_job_starts_from_its_own_source(self, models, monkeypatch):
        context = OfflineSystemBExecution(b'a')
        monkeypatch.setattr(OfflineSystemBExecution, 'source', lambda self: ('app', 'original'))

        device, reader, partial = context.local_device()

        assert device.context is context and partial is None
        assert reader == ('reading', device, 'app', 'original')

    def test_a_partial_job_starts_from_the_baseline(self, models, monkeypatch):
        baseline = SimpleNamespace(archive=b'baseline', source=lambda: ('app', 'baseline', 'ignored'))
        monkeypatch.setattr(OfflineSystemBExecution, 'partial', lambda self: baseline)

        device, reader, partial = OfflineSystemBExecution(b'a', download_mode='par').local_device()

        assert device.context == ('plain', b'baseline') and partial is baseline
        assert reader == ('reading', device, 'app', 'baseline')

    def test_the_adapter_is_the_local_system_b_adapter(self, monkeypatch):
        monkeypatch.setattr(offline, 'SystemBAdapter', lambda device: ('adapter', device))

        assert OfflineSystemBExecution(b'a').local_adapter('device') == ('adapter', 'device')


def memory_segment(**changes):
    return {'object_index': 3, 'offset': 0, 'address': 0x100, 'size': 4, 'data_hex': '00020a0b', **changes}


GROUP = {'count': 2, 'data_hex': '0a0b'}


class TestSystemBRegions:
    def regions(self, source, expected):
        return OfflineSystemBExecution(b'a').snapshot_regions(source, expected)

    def test_the_group_object_memory_of_a_new_reading_is_checked_and_left_out(self):
        source = {'segments': [memory_segment(), memory_segment(object_index=4, address=0x200)]}

        regions = self.regions(source, {'group_object_table': GROUP, 'segments': []})

        assert regions == [(0x200, 4, '00020a0b')]

    def test_another_group_object_memory_is_refused(self):
        with refused():
            self.regions({'segments': [memory_segment(data_hex='00020a0c')]}, {'group_object_table': GROUP})

    def test_a_segment_without_offset_starts_at_zero(self):
        segment = memory_segment()
        del segment['offset']

        assert self.regions({'segments': [segment]}, {'group_object_table': GROUP}) == []

    @pytest.mark.parametrize('expected,segment', [
        (lambda: {}, lambda: memory_segment()),
        (lambda: {'group_object_table': GROUP, 'segments': [memory_segment()]}, lambda: memory_segment()),
        (lambda: {'group_object_table': GROUP}, lambda: memory_segment(offset=1)),
        (lambda: {'group_object_table': GROUP}, lambda: memory_segment(object_index=2)),
    ], ids=('no-table', 'old-reading', 'offset', 'object'))
    def test_other_segments_are_compared(self, expected, segment):
        assert self.regions({'segments': [segment()]}, expected()) == [(0x100, 4, '00020a0b')]

    def test_table_segments_are_compared_too(self):
        source = {'table_segments': [memory_segment(object_index=1)]}

        assert self.regions(source, {}) == [(0x100, 4, '00020a0b')]


class TestSystemBGroupObjects:
    def check(self, snapshot, expected):
        OfflineSystemBExecution(b'a').check_group_objects(snapshot, expected)

    @pytest.mark.parametrize('table', [lambda: {}, lambda: {'group_object_table': GROUP}], ids=('none', 'table'))
    def test_the_same_table_passes(self, table):
        assert self.check(table(), table()) is None

    @pytest.mark.parametrize('snapshot', [
        lambda: {}, lambda: {'group_object_table': {'count': 3, 'data_hex': '0a0b'}},
        lambda: {'group_object_table': {'count': 2, 'data_hex': '0a0c'}},
    ], ids=('missing', 'count', 'data'))
    def test_a_changed_table_is_refused(self, snapshot):
        with refused():
            self.check(snapshot(), {'group_object_table': GROUP})


class TestSystemBBaseline:
    def test_the_baseline_is_marked_as_simulation(self, monkeypatch):
        seen = []
        monkeypatch.setattr(OfflineSystemBExecution, 'candidate', lambda self: 'candidate')
        monkeypatch.setattr(differential, 'baseline_state',
                            lambda image, **k: seen.append((image, k)) or {'state': 1})

        state = OfflineSystemBExecution(b'a').difference_baseline({'s': 1}, device_id='d')

        assert state == {'state': 1}
        [(image, options)] = seen
        assert image == 'candidate' and options == {
            'device_id': 'd', 'observed_snapshot': {'s': 1}, 'session': {
                'connection_epoch': 'offline-readback:' + differential.digest({'s': 1}),
                'route_evidence_digest': 'local-model-only', 'simulation_only': True,
                'apdu_capacity': {'request_limit': 16, 'response_limit': 16}}}


def backend(raw=None, **changes):
    context = context_for(raw or system7_archive(), {}, SERIAL, simulated=True)
    return context, OfflineProgrammingBackend(context)


class TestBackend:
    @pytest.mark.parametrize('context', [object, lambda: SystemBExecution(b'a'),
                                         lambda: type('Other', (OfflineSystem7Execution,), {})(b'a')],
                             ids=('object', 'plain', 'subclass'))
    def test_only_a_registered_offline_context_is_accepted(self, context):
        with refused():
            OfflineProgrammingBackend(context())

    def test_it_is_a_simulated_counterpart_without_bus(self):
        context, counterpart = backend()

        assert counterpart.simulated is True and counterpart.xknx is None and counterpart.context is context
        assert counterpart.partial is None and counterpart.reader is counterpart.device

    @pytest.mark.parametrize('method', ['identity', 'acquire', 'diagnose', 'execute'])
    def test_every_call_is_bound_to_its_context(self, method):
        _, counterpart = backend()
        other = context_for(system7_archive(), {}, '000000000001', simulated=True)
        journal = []
        arguments = (other, journal.append) if method == 'execute' else (other,)

        with refused():
            run(getattr(counterpart, method)(*arguments))

        assert journal == [] and counterpart.device.connected is False

    def test_an_equal_context_is_the_same_job(self):
        _, counterpart = backend()

        counterpart.require_context(context_for(system7_archive(), {}, SERIAL, simulated=True))

    def test_the_identity_is_the_one_of_the_reading(self):
        context, counterpart = backend()

        assert run(counterpart.identity(context)) == {
            'simulated': True, 'address': ADDRESS, 'serial_number': SERIAL, 'hardware_verified': False}

    def test_the_diagnosis_reports_the_load_states_of_the_model(self):
        context, counterpart = backend()
        counterpart.device.states = {1: 1, 3: 3}

        assert run(counterpart.diagnose(context)) == {
            'read_only': True, 'simulated': True, 'address': ADDRESS, 'properties': [
                {'object_index': 1, 'property_id': 5, 'count': 1, 'data_hex': '01'},
                {'object_index': 3, 'property_id': 5, 'count': 1, 'data_hex': '03'}]}

    @pytest.mark.parametrize('raw', [system7_archive, legacy_archive], ids=('system7', 'system300'))
    def test_a_whole_job_on_the_local_model(self, raw):
        context, counterpart = backend(raw())
        journal = []
        check_snapshot(context, run(counterpart.acquire(context)), desired=False)

        report = run(counterpart.execute(context, journal.append))

        assert report['success'] is True and journal == []  # the model writes need no durable intent
        assert (report['simulation_only'], report['hardware_verified'], report['written']) == (True, False, False)
        assert len(report['model_assumptions']) == 4
        check_snapshot(context, run(counterpart.acquire(context)), desired=True)

    def test_a_coupler_reads_its_filter_table_and_runs_its_own_procedure(self):
        class Coupler:
            async def reading(self):
                return 'reading'

            def run(self, plan, journal):
                return plan, journal

        counterpart = object.__new__(OfflineProgrammingBackend)
        context = OfflineCouplerExecution(b'a')
        counterpart.context, counterpart.device = context, Coupler()
        object.__setattr__(context, 'candidate', lambda: {'bound_load_plan': 'plan'})

        assert run(counterpart.acquire(context)) == 'reading'
        assert run(counterpart.execute(context, 'journal')) == ('plan', 'journal')


class Workflow:
    created = []
    error = None

    def __init__(self, image, adapter, timeout, **options):
        self.image, self.adapter, self.timeout, self.options = image, adapter, timeout, options
        self.report = {}
        Workflow.created.append(self)

    async def run(self):
        if Workflow.error:
            raise Workflow.error
        return self.report


class Adapter:
    def __init__(self, device):
        self.device, self.closed = device, False

    def close(self):
        self.closed = True


class TestBackendWorkflow:
    @pytest.fixture(autouse=True)
    def workflow(self, monkeypatch):
        Workflow.created, Workflow.error = [], None
        monkeypatch.setattr(offline, 'DownloadWorkflow', Workflow)
        monkeypatch.setattr(offline, 'SimulatorAdapter', Adapter)

    def counterpart(self, partial=None):
        counterpart = object.__new__(OfflineProgrammingBackend)
        context = SimpleNamespace(candidate=lambda: 'candidate', contract=lambda: 'contract', local_adapter=Adapter)
        counterpart.context, counterpart.partial = context, partial
        counterpart.device = SimpleNamespace(capacity='capacity')
        return context, counterpart

    def test_a_full_job_runs_the_candidate(self):
        context, counterpart = self.counterpart()

        report = run(counterpart.execute(context, 'journal'))

        [flow] = Workflow.created
        assert (flow.image, flow.timeout) == ('candidate', .25) and flow.adapter.closed
        assert flow.options == {'contract': 'contract', 'archive_context': context}
        assert (report['simulation_only'], report['hardware_verified'], report['written']) == (True, False, False)

    def test_a_partial_job_runs_the_partial_plan(self):
        partial = SimpleNamespace(candidate=lambda: 'partial image', contract=lambda: 'partial contract')
        context, counterpart = self.counterpart(partial)

        run(counterpart.execute(context, 'journal'))

        [flow] = Workflow.created
        assert (flow.image, flow.timeout) == ('partial image', .25) and flow.adapter.device is counterpart.device
        assert flow.options == {'contract': 'partial contract', 'partial_context': partial, 'capacity': 'capacity'}

    def test_the_adapter_is_closed_after_a_failure(self):
        context, counterpart = self.counterpart()
        Workflow.error = KeyError('x')

        with pytest.raises(KeyError):
            run(counterpart.execute(context, 'journal'))

        assert Workflow.created[0].adapter.closed
