"""The adapters over the System 7 model (direct and cEMI) and the whole rehearsal of one archive.

Every archive is synthetic (`system7_data`). Nothing here reaches a bus.
"""
import asyncio
from types import SimpleNamespace

import pytest

from configuration.image_snapshots import ref
from knxplain.configuration import decoding
from knxplain.downloads import markers
from knxplain.downloads.engine import SimulationError
from knxplain.downloads.markers import DownloadMarker
from knxplain.simulation.adapter import system7 as adapter_module
from knxplain.simulation.adapter.system7 import System7Adapter, System7CemiAdapter, simulate_system7_archive
from knxplain.simulation.system7 import System7CemiLink, System7Device, System7Execution
from knxplain.transport import cemi
from simulation.system7_data import (ADDRESS, ADDRESS_AT, PARAMETERS_AT, SYSTEM7_PROCEDURE, archive, base_reading,
                                     memory, product, system1_archive, system7_archive, with_mcb)

PARAMETER = ref('byte')
SEGMENT_HEX = memory(PARAMETERS_AT, 22).hex()


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


def model(**options):
    return System7Device(System7Execution(system7_archive(), **options))


def simulate(**options):
    return asyncio.run(simulate_system7_archive(system7_archive(), **options))


class TestSystem7Adapter:
    def exchange(self, request, device=None):
        device = device or model()
        device.connected = True
        return asyncio.run(System7Adapter(device).exchange(request))

    def test_only_the_local_model_is_accepted(self):
        with pytest.raises(SimulationError):
            System7Adapter(SimpleNamespace(connected=False))

    def test_a_service_without_an_apdu_returns_the_data_of_the_model(self):
        device = model()

        response = asyncio.run(System7Adapter(device).exchange({'service': 'Connect', 'note': 1}))

        assert response == {'service': 'Connect', 'note': 1, 'data': b''} and device.connected

    def test_a_memory_read_goes_through_the_apdu_encoding(self):
        request = {'service': 'MemoryRead', 'address': PARAMETERS_AT, 'count': 3}

        response = self.exchange(request)

        data = memory(PARAMETERS_AT, 3)
        assert response == {**request, 'data': data, '_apdu': {
            'request_hex': '02030100', 'response_hex': '02430100' + data.hex()}}

    def test_an_unconfirmed_memory_write_has_no_response(self):
        device = model()
        device.states[3] = 2
        request = {'service': 'MemoryWrite', 'address': PARAMETERS_AT, 'count': 1, 'data': b'\x07'}

        response = self.exchange(request, device)

        assert response['data'] == b'' and response['_apdu']['response_hex'] is None
        assert device.memory.memory[PARAMETERS_AT] == 7

    def test_the_request_is_limited_to_the_apdu_length_of_16(self):
        response = self.exchange({'service': 'MemoryRead', 'address': PARAMETERS_AT, 'count': 12})
        assert len(response['data']) == 12

        with pytest.raises(ValueError):
            self.exchange({'service': 'MemoryRead', 'address': PARAMETERS_AT, 'count': 13})

    def test_a_close_disconnects_the_model(self):
        device = model()
        device.connected = True

        System7Adapter(device).close()

        assert device.connected is False


class TestSystem7CemiAdapter:
    def test_it_talks_to_the_address_of_the_device(self):
        link = System7CemiLink(model())

        adapter = System7CemiAdapter(link)

        assert adapter.device is link.model and adapter.channel is link
        assert adapter.target == System7CemiAdapter(link).target
        assert adapter.target == cemi.address(ADDRESS)

    def test_only_the_local_link_is_accepted(self):
        with pytest.raises(SimulationError):
            System7CemiAdapter(SimpleNamespace(model=model()))


class TestSimulate:
    @pytest.mark.parametrize('cemi', [False, True])
    def test_a_successful_rehearsal_reads_the_configuration_back(self, cemi):
        report = simulate(cemi=cemi, parameters={PARAMETER: '42'})

        assert report['success'], report.get('error')
        assert report['fresh_readback_complete'] is True
        assert report['fresh_parameter_values'] == {PARAMETER: '42'}
        assert report['derived_parameter_segments'] == []
        assert report['simulation_only'] is True and report['hardware_verified'] is False
        assert report['m112_control_size'] == 11
        assert len(report['model_assumptions']) == 4 and all(report['model_assumptions'])
        assert report['execution_plan_preparations'] == System7Execution(
            system7_archive()).candidate()['bound_load_plan']['native_execution_preparation']

    def test_without_parameters_there_are_no_fresh_values(self):
        report = simulate()

        assert report['success'] and report['fresh_parameter_values'] == {}

    def test_the_cemi_rehearsal_reports_its_transport(self):
        report = simulate(cemi=True)

        assert report['transport_trace'] and report['channel_closed'] is True
        assert isinstance(report['synthetic_actions'], list)

    def test_the_direct_rehearsal_has_no_transport(self):
        report = simulate()

        assert 'transport_trace' not in report and 'channel_closed' not in report

    def test_the_load_context_reaches_the_candidate(self):
        plain = simulate()

        other = simulate(load_context={'text_encoding': 'ascii'})

        assert other['success'] and other['image_sha256'] != plain['image_sha256']

    def test_without_a_load_context_the_stored_one_of_the_archive_stays(self):
        item = product('MV-0705', SYSTEM7_PROCEDURE)
        raw, image = archive(item, with_mcb(base_reading(item, '0x0705')), load_context={'text_encoding': 'utf-8'})

        report = asyncio.run(simulate_system7_archive(raw))

        assert report['success'] and report['image_sha256'] == image['sha256']

    def test_the_parameters_reach_the_candidate(self):
        assert simulate(parameters={PARAMETER: '42'})['image_sha256'] != simulate()['image_sha256']

    def test_the_adapter_is_closed_at_the_end(self, monkeypatch):
        closed = []
        monkeypatch.setattr(System7Adapter, 'close', lambda self: closed.append(self))

        simulate()

        assert len(closed) == 1

    def test_an_archive_of_another_model_is_refused(self):
        with pytest.raises(ValueError):
            asyncio.run(simulate_system7_archive(system1_archive()))

    def test_a_failed_run_is_returned_without_a_readback(self, monkeypatch):
        original = System7Device.execute

        def fail(device, request):
            if request['service'] == 'MemoryWrite':
                raise SimulationError('no')
            return original(device, request)

        monkeypatch.setattr(System7Device, 'execute', fail)

        report = simulate(cemi=False, parameters={PARAMETER: '42'})

        assert report['success'] is False
        assert 'fresh_readback_complete' not in report and 'fresh_parameter_values' not in report

    def test_a_parameter_that_the_readback_does_not_show_is_refused(self, monkeypatch):
        import knxplain.configuration.decoding as module
        real = module.decode_snapshot

        def forget(*args, **kwargs):
            return {**real(*args, **kwargs), 'values': {}}

        def run():
            monkeypatch.setattr(module, 'decode_snapshot', forget)
            return simulate(parameters={PARAMETER: '42'})

        with pytest.raises(SimulationError):
            run()


class FakeRun:
    """The rehearsal with a workflow that reports success and derived segments, and a fixed fresh reading."""

    def __init__(self, monkeypatch, segments, fresh, *, application=None):
        image = {'bound_load_plan': {'native_execution_preparation': []}, 'application': application}
        if segments is not None:
            image['parameter_segment_preparation'] = {'segments': segments} if segments != {} else {}
        fresh = {'complete': 'yes', **fresh}

        class Workflow:
            def __init__(self, *args, **kwargs):
                self.image, self.report = image, {}

            async def run(self):
                self.report['success'] = True
                return self.report

        async def read(*args):
            return fresh

        import knxplain.configuration.decoding as decoding_module
        import knxplain.configuration.reader as reader_module
        monkeypatch.setattr(adapter_module, 'DownloadWorkflow', Workflow)
        monkeypatch.setattr(reader_module, 'read_configuration', read)
        monkeypatch.setattr(decoding_module, 'decode_snapshot', lambda *a, **k: {'values': {}})

    def run(self):
        return simulate()


def derived(data='aabb', *, address=0x100, size=2, mask='ffff', **more):
    return {'address': address, 'size': size, 'data_hex': data, 'write_mask_hex': mask, **more}


def observed(data='aabb', *, address=0x100, size=2, **more):
    return {'address': address, 'size': size, 'data_hex': data, **more}


class TestDerivedSegments:
    @pytest.mark.parametrize('segments', [lambda: None, lambda: {}], ids=['no-preparation', 'no-segments'])
    def test_an_image_without_derived_segments_records_none(self, monkeypatch, segments):
        report = FakeRun(monkeypatch, segments(), {}).run()

        assert report['derived_parameter_segments'] == []

    def test_the_readback_of_a_derived_segment_is_recorded(self, monkeypatch):
        fake = FakeRun(monkeypatch, [derived(id='x')], {'segments': [observed()]})

        report = fake.run()

        assert report['derived_parameter_segments'] == [derived(id='x') | {
            'readback_hex': 'aabb', 'readback_source': 'fresh_configuration_reader', 'mapping_verified': True}]
        assert report['fresh_readback_complete'] == 'yes'

    def test_a_supplemental_segment_counts_and_keeps_its_mapping_state(self, monkeypatch):
        fake = FakeRun(monkeypatch, [derived()],
                       {'supplemental_segments': [observed(mapping_verified=False)],
                        'segments': [observed(address=0x200), observed(size=3)]})

        [record] = fake.run()['derived_parameter_segments']

        assert record['mapping_verified'] is False and record['readback_hex'] == 'aabb'

    @pytest.mark.parametrize('fresh', [
        lambda: {}, lambda: {'segments': [observed(), observed()]},
        lambda: {'segments': [observed()], 'supplemental_segments': [observed()]}])
    def test_exactly_one_fresh_segment_is_needed(self, monkeypatch, fresh):
        fake = FakeRun(monkeypatch, [derived()], fresh())

        with pytest.raises(SimulationError, match='Missing fresh readback'):
            fake.run()

    @pytest.mark.parametrize(('read', 'mask'), [('aabb', 'ffff'), ('aacd', 'ff00'), ('abbb', 'fe00')])
    def test_only_the_masked_bits_must_match(self, monkeypatch, read, mask):
        fake = FakeRun(monkeypatch, [derived(mask=mask)], {'segments': [observed(read)]})

        assert fake.run()['derived_parameter_segments'][0]['readback_hex'] == read

    @pytest.mark.parametrize(('read', 'mask'), [('aabc', 'ffff'), ('abbb', 'ff00'), ('aabb00', 'ffff'),
                                                ('aaff', '00ff')])
    def test_a_masked_bit_that_differs_is_refused(self, monkeypatch, read, mask):
        if read == 'aabb00':
            read = 'abbb'
        fake = FakeRun(monkeypatch, [derived(mask=mask)], {'segments': [observed(read)]})

        with pytest.raises(SimulationError, match='Derived parameter readback mismatch'):
            fake.run()

    def marker(self, monkeypatch, read):
        monkeypatch.setattr(markers, 'MARKERS', (DownloadMarker('APP', 's', 0x100, 2, '0101', '0001', 'x'),))
        return FakeRun(monkeypatch, [derived('0101')], {'segments': [observed(read)]}, application='APP')

    @pytest.mark.parametrize('read', ['0101', '0001'])
    def test_a_marker_that_the_restart_reset_is_accepted(self, monkeypatch, read):
        assert self.marker(monkeypatch, read).run()['success']

    def test_another_value_of_a_marker_is_refused(self, monkeypatch):
        with pytest.raises(SimulationError):
            self.marker(monkeypatch, '0201').run()

    def test_the_fresh_parameters_must_match(self, monkeypatch):
        FakeRun(monkeypatch, [], {})

        with pytest.raises(SimulationError, match='fresh parameter mismatch'):
            simulate(parameters={PARAMETER: '42'})


class TestSimulationAddress:
    def test_the_rehearsal_reads_the_address_of_the_archive(self, monkeypatch):
        seen = []
        import knxplain.configuration.reader as reader_module
        real = reader_module.read_configuration

        async def read(device, address, app, sha):
            seen.append((type(device), address, app.id, sha))
            return await real(device, address, app, sha)

        monkeypatch.setattr(reader_module, 'read_configuration', read)

        report = simulate()

        original = System7Execution(system7_archive()).source()[1]
        assert report['address'] == ADDRESS == original['address']
        assert seen == [(System7Device, ADDRESS, original['application'], original['product_sha256'])]
        assert ADDRESS_AT
