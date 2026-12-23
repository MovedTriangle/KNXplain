"""The real backend over a fake bus connection: identity, reading, the workflow it starts and the diagnosis."""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from configuration.conftest import refused
from knxplain.programming import backend as backend_module
from knxplain.programming.backend import ProgrammingBackend
from programming.job_data import SERIAL

ADDRESS = '1.1.4'


class Context:
    def __init__(self, **changes):
        self.serial_number = SERIAL
        self.app = SimpleNamespace(mask_version=0x07B0)
        self.original = {'source_snapshot': {'program': 'program'}, 'product_sha256': 'sha'}
        self.__dict__.update(changes)

    def source(self):
        return self.app, {'address': ADDRESS, **self.original}

    def candidate(self):
        return {'address': ADDRESS}

    def contract(self):
        return 'contract'

    def partial(self):
        return 'partial execution'


def xknx():
    return SimpleNamespace(management=object())


class TestConstruction:
    def test_it_is_a_real_counterpart(self):
        bus = xknx()

        backend = ProgrammingBackend(bus, 'gateway')

        assert backend.simulated is False and backend.xknx is bus and backend.gateway == 'gateway'


class TestIdentity:
    def answer(self, monkeypatch, serial=SERIAL, status='confirmed_at_expected_address'):
        calls = []
        result = {'serial_number': serial, 'serial_address_read': {'status': status}}

        async def read_serial_identity(*args, **kwargs):
            calls.append((args, kwargs))
            return result

        monkeypatch.setattr(backend_module, 'read_serial_identity', read_serial_identity)
        return calls, result

    def test_the_device_is_asked_for_the_expected_mask_and_program(self, monkeypatch):
        calls, result = self.answer(monkeypatch)
        bus = xknx()

        assert asyncio.run(ProgrammingBackend(bus, 'g').identity(Context())) is result
        assert calls == [((bus.management, ADDRESS), {'expected_mask': 0x07B0, 'expected_program': 'program'})]

    @pytest.mark.parametrize('serial,status', [('000000000000', 'confirmed_at_expected_address'),
                                               (SERIAL, 'no_answer')], ids=('serial', 'address'))
    def test_another_device_is_refused(self, monkeypatch, serial, status):
        self.answer(monkeypatch, serial, status)

        with refused():
            asyncio.run(ProgrammingBackend(xknx(), 'g').identity(Context()))


class TestAcquire:
    def test_the_configuration_of_the_job_address_is_read(self, monkeypatch):
        calls = []

        async def read_configuration(*args):
            calls.append(args)
            return 'snapshot'

        monkeypatch.setattr(backend_module, 'read_configuration', read_configuration)
        bus, context = xknx(), Context()

        assert asyncio.run(ProgrammingBackend(bus, 'g').acquire(context)) == 'snapshot'
        assert calls == [(bus.management, ADDRESS, context.app, 'sha')]


class TestExecute:
    @pytest.fixture
    def flow(self, monkeypatch):
        seen = SimpleNamespace(adapters=[], workflows=[])

        def adapter_for(context):
            def adapter(*args, **kwargs):
                seen.adapters.append((args, kwargs))
                return 'adapter'
            return adapter

        class Workflow:
            def __init__(self, *args, **kwargs):
                seen.workflows.append((args, kwargs))

            async def run(self):
                return 'report'

        monkeypatch.setattr(backend_module, 'real_adapter_for', adapter_for)
        monkeypatch.setattr(backend_module, 'DownloadWorkflow', Workflow)
        return seen

    def test_the_workflow_gets_the_adapter_of_the_context(self, flow):
        bus, context = xknx(), Context()

        assert asyncio.run(ProgrammingBackend(bus, 'gw').execute(context, 'journal')) == 'report'
        assert flow.adapters == [((bus, context), {'gateway': 'gw', 'journal': 'journal', 'allow_mutations': True})]
        [(args, options)] = flow.workflows
        assert args == ({'address': ADDRESS}, 'adapter', 15)
        capacity = options.pop('capacity')
        assert (capacity.request_limit, capacity.response_limit) == (16, 16)
        assert options == {'contract': 'contract', 'archive_context': context, 'partial_context': None}

    @pytest.mark.parametrize('mode,partial', [('full', None), ('par', 'partial execution')])
    def test_only_a_partial_mode_runs_the_partial_plan(self, flow, mode, partial):
        asyncio.run(ProgrammingBackend(xknx(), 'gw').execute(Context(download_mode=mode), 'journal'))

        assert flow.workflows[0][1]['partial_context'] == partial


class Connection:
    def __init__(self, replies):
        self.replies, self.requests = replies, []

    async def request(self, payload):
        self.requests.append((payload.object_index, payload.property_id, payload.start_index, payload.count))
        return self.replies(payload)


class Management:
    def __init__(self, replies):
        self.opened, self.link = [], Connection(replies)

    @asynccontextmanager
    async def connection(self, address):
        self.opened.append(str(address))
        yield self.link


def reply(serial=SERIAL, source=ADDRESS, serial_count=1):
    def answer(payload):
        if payload.property_id == 11:
            return SimpleNamespace(source_address=source,
                                   payload=SimpleNamespace(count=serial_count, data=bytes.fromhex(serial)))
        data = bytes([payload.object_index, payload.property_id])
        return SimpleNamespace(source_address=source, payload=SimpleNamespace(count=1, data=data))
    return answer


def diagnose(replies):
    management = Management(replies)
    backend = ProgrammingBackend(SimpleNamespace(management=management), 'g')
    return management, backend


class TestDiagnose:
    def test_the_serial_number_and_the_error_states_are_read_only(self):
        management, backend = diagnose(reply())

        result = asyncio.run(backend.diagnose(Context()))

        wanted = [(0, 11), (3, 13), (1, 5), (2, 5), (3, 5), (3, 28)]
        assert management.opened == [ADDRESS]
        assert management.link.requests == [(obj, pid, 1, 1) for obj, pid in wanted]
        assert result['read_only'] is True and result['address'] == ADDRESS
        assert result['properties'][0] == {'object_index': 0, 'property_id': 11, 'count': 1, 'data_hex': SERIAL}
        assert result['properties'][1:] == [
            {'object_index': obj, 'property_id': pid, 'count': 1, 'data_hex': bytes([obj, pid]).hex()}
            for obj, pid in wanted[1:]]

    @pytest.mark.parametrize('replies', [
        lambda: reply(source='1.1.5'), lambda: reply(serial='000000000000'), lambda: reply(serial_count=0),
    ], ids=('source', 'serial', 'count'))
    def test_a_foreign_reply_stops_the_diagnosis_at_once(self, replies):
        management, backend = diagnose(replies())

        with refused():
            asyncio.run(backend.diagnose(Context()))

        assert len(management.link.requests) == 1
