"""The byte rehearsal of an archive against a sparse memory of the captured bytes."""
import hashlib
import json

import pytest

from configuration.conftest import APP, refused
from configuration.image_snapshots import ADDRESS, Product, reading, ref
from diagnostics import diagnostics_data as data
from knxplain.configuration import archive as archive_module
from knxplain.configuration import decoding
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.diagnostics import archive_rehearsal as rehearsal
from knxplain.diagnostics.archive_rehearsal import ArchiveMemory, rehearse_archive
from knxplain.transport import apdu as wire
from knxplain.transport.apdu import APDUError


@pytest.fixture(autouse=True)
def fresh_caches():
    archive_module._VERIFIED.clear()
    decoding._CACHE.clear()
    yield
    archive_module._VERIFIED.clear()
    decoding._CACHE.clear()


def captured(address, raw, identifier='s1', **changes):
    return {'id': identifier, 'address': address, 'size': len(raw), 'data_hex': raw.hex()} | changes


def request(service, address, count, **more):
    return wire.encode_request({'service': service, 'address': address, 'count': count} | more, limit=16)


class TestArchiveMemory:
    def test_reads_and_writes_the_captured_bytes(self):
        memory = ArchiveMemory([captured(0x100, b'\x01\x02\x03')])

        written = memory.exchange(request('MemoryWrite', 0x101, 2, data=b'\xaa\xbb'))
        answer = memory.exchange(request('MemoryRead', 0x100, 3))

        assert written is None
        read = {'service': 'MemoryRead', 'address': 0x100, 'count': 3}
        assert wire.decode_response(read, answer, limit=16) == b'\x01\xaa\xbb'

    def test_user_memory(self):
        memory = ArchiveMemory([captured(0x12000, b'\x01\x02')])

        memory.exchange(request('UserMemoryWrite', 0x12001, 1, data=b'\x07'))

        assert memory.memory == {0x12000: 1, 0x12001: 7}

    @pytest.mark.parametrize('segment', [
        captured(0x10, b'ab', size=3), captured(0x10, b'ab', size=1), captured(-1, b'a'),
        captured(0x1000000, b''), captured(0xFFFFFF, b'ab')], ids=['short', 'long', 'negative', 'past', 'overflow'])
    def test_an_invalid_region_is_refused(self, segment):
        with refused():
            ArchiveMemory([segment])

    def test_the_last_byte_of_the_address_space(self):
        assert ArchiveMemory([captured(0xFFFFFF, b'a')]).memory == {0xFFFFFF: 97}

    def test_address_zero(self):
        assert ArchiveMemory([captured(0, b'a')]).memory == {0: 97}

    def test_overlapping_equal_bytes_are_merged(self):
        memory = ArchiveMemory([captured(0, b'ab'), captured(1, b'bc')])

        assert memory.memory == {0: 97, 1: 98, 2: 99}

    def test_contradicting_bytes_are_refused(self):
        with refused():
            ArchiveMemory([captured(0, b'ab'), captured(1, b'x')])

    @pytest.mark.parametrize('address, count', [(0xFF, 2), (0x101, 2)])
    def test_every_byte_must_be_captured(self, address, count):
        memory = ArchiveMemory([captured(0x100, b'ab')])

        with refused():
            memory.exchange(request('MemoryRead', address, count))

        with refused():
            memory.exchange(request('MemoryWrite', address, count, data=bytes(count)))

        assert memory.memory == {0x100: 97, 0x101: 98}

    def test_other_services_are_refused(self):
        raw = wire.encode_request({'service': 'ReadProperty', 'object_index': 0, 'property_id': 1,
                                   'start_index': 1, 'count': 1}, limit=16)

        with refused():
            ArchiveMemory([]).exchange(raw)

    def test_the_apdu_limit_is_sixteen(self):
        memory = ArchiveMemory([captured(0, bytes(20))])
        long = wire.encode_request({'service': 'MemoryWrite', 'address': 0, 'count': 13, 'data': bytes(13)}, limit=17)

        with pytest.raises(APDUError):
            memory.exchange(long)

        memory.exchange(request('MemoryWrite', 0, 12, data=bytes(12)))

    def test_a_response_longer_than_the_limit_is_refused(self):
        memory = ArchiveMemory([captured(0, bytes(20))])

        assert len(memory.exchange(request('MemoryRead', 0, 12))) == 16
        with pytest.raises(APDUError):
            memory.exchange(request('MemoryRead', 0, 13))


def original(segments, **changes):
    snapshot = {'segments': segments, 'mask': '0x0020', 'coverage_complete': True}
    return {'application': APP, 'address': '1.1.5', 'product_sha256': 'ab' * 32, 'source_snapshot': snapshot,
            'bound_load_plan': {'blockers': ['old']}} | changes


def candidate(segments, **changes):
    return {'application': APP, 'address': '1.1.5', 'segments': segments, 'changes': [
        {'kind': 'ets_parameter_policy', 'n': 1}, {'kind': 'other'}, {}],
        'bound_load_plan': {'blockers': ['b'], 'instruction_graph_complete': False}} | changes


def raw_of(document):
    product = data.zipped([('p', b'x')])
    return data.zipped([('offline-image.json', json.dumps(document).encode()), ('product.knxprod', product)])


@pytest.fixture
def boundary(monkeypatch):
    """Verification, product parsing and image building are replaced: their own tests own them."""
    state = {'calls': [], 'image': None}
    monkeypatch.setattr(rehearsal, 'verify_archive', lambda raw: state['calls'].append(('verify', raw)))

    class Fake:
        @staticmethod
        def from_archive(product, application):
            state['calls'].append(('app', product.namelist(), application))
            return 'app'

    def build(app, snapshot, parameters, **options):
        state['calls'].append(('build', app, snapshot, parameters, options))
        return state['image']

    monkeypatch.setattr(rehearsal, 'Application', Fake)
    monkeypatch.setattr(rehearsal, 'build_image', build)
    return state


def run(boundary, old, new, address=0x100, *, document=None, size=None, **kwargs):
    """Rehearse one segment from `old` to `new` bytes."""
    boundary['image'] = document or candidate([{'id': 's1', 'address': 0, 'size': size or len(new),
                                                'data_hex': new.hex()}])
    return rehearse_archive(raw_of(original([captured(address, old)])), **kwargs)


class Recording(ArchiveMemory):
    log = []

    def exchange(self, raw):
        type(self).log.append(wire.decode_request(raw, limit=16))
        return super().exchange(raw)


@pytest.fixture
def recording():
    Recording.log = []
    return Recording


def transfers(log):
    return [(r['service'], r['address'], r['count']) for r in log]


class TestRehearsal:
    def test_the_wiring_of_the_boundary(self, boundary):
        raw_old = original([captured(0x100, b'ab')])
        boundary['image'] = candidate([])
        raw = raw_of(raw_old)

        rehearse_archive(raw, parameters={'p': '1'})

        assert boundary['calls'] == [
            ('verify', raw), ('app', ['p'], APP),
            ('build', 'app', raw_old['source_snapshot'], {'p': '1'},
             {'address': '1.1.5', 'product_sha256': 'ab' * 32})]

    def test_the_report(self, boundary):
        result = run(boundary, b'abcdefgh', b'abcdefgX')

        assert result == {
            'format': 'knxplain-native-archive-rehearsal', 'version': 1, 'address': '1.1.5', 'application': APP,
            'mask': '0x0020', 'archive_sha256': result['archive_sha256'], 'simulation_only': True, 'written': False,
            'hardware_verified': False, 'download_ready': False, 'restore_ready': False,
            'captured_memory_rehearsal_success': True,
            'segments': [{'segment': 's1', 'address': 0x100, 'bytes_verified': 8,
                          'before_sha256': data.sha(b'abcdefgh'), 'after_sha256': data.sha(b'abcdefgX'),
                          'changed': True}],
            'bytes_verified': 8, 'parameters': {}, 'full_recipe_blockers': ['b'],
            'parameter_policy_changes': [{'kind': 'ets_parameter_policy', 'n': 1}],
            'historical_recipe_diagnostics': ['old'], 'derived_segments_outside_capture': [],
            'full_recipe_graph_complete': False, 'capture_coverage_complete': True,
            'full_transaction_executed': False, 'scope': result['scope']}
        assert len(result['archive_sha256']) == 64

    def test_the_archive_hash_and_unchanged_bytes(self, boundary):
        result = run(boundary, b'ab', b'ab')

        expected = raw_of(original([captured(0x100, b'ab')]))
        assert result['segments'][0]['changed'] is False
        assert result['archive_sha256'] == hashlib.sha256(expected).hexdigest()

    def test_six_bytes_per_transfer_each_read_written_and_read_back(self, boundary, recording):
        run(boundary, bytes(8), bytes(range(8)), memory_factory=recording)

        assert transfers(recording.log) == [
            ('MemoryRead', 0x100, 6), ('MemoryWrite', 0x100, 6), ('MemoryRead', 0x100, 6),
            ('MemoryRead', 0x106, 2), ('MemoryWrite', 0x106, 2), ('MemoryRead', 0x106, 2)]
        assert [r['data'] for r in recording.log if 'data' in r] == [bytes(range(6)), b'\x06\x07']

    def test_a_transfer_ends_at_the_standard_memory_boundary(self, boundary, recording):
        run(boundary, bytes(6), bytes(6), address=0xFFFC, memory_factory=recording)

        assert transfers(recording.log)[::3] == [('MemoryRead', 0xFFFC, 4), ('UserMemoryRead', 0x10000, 2)]
        assert recording.log[4]['service'] == 'UserMemoryWrite'

    def test_the_last_user_memory_bytes(self, boundary, recording):
        run(boundary, bytes(2), b'ab', address=0xFFFFE, memory_factory=recording)

        assert transfers(recording.log)[0] == ('UserMemoryRead', 0xFFFFE, 2)

    def test_user_memory_ends_at_one_megabyte(self, boundary):
        with refused() as caught:
            run(boundary, bytes(3), bytes(3), address=0xFFFFE)

        assert caught.value.args[0].source == 'Archived address exceeds supported user memory'

    def test_a_segment_without_captured_source_is_refused(self, boundary):
        with refused():
            run(boundary, b'ab', b'abc')

    def test_the_source_has_the_same_identifier(self, boundary):
        boundary['image'] = candidate([{'id': 'other', 'size': 2, 'data_hex': '0000'}])

        with refused():
            rehearse_archive(raw_of(original([captured(0x100, b'ab')])))

    def test_two_sources_are_not_unique(self, boundary):
        boundary['image'] = candidate([{'id': 's1', 'size': 2, 'data_hex': '6162'}])

        with refused():
            rehearse_archive(raw_of(original([captured(0x100, b'ab'), captured(0x200, b'ab')])))

    @pytest.mark.parametrize('wrong_read, source', [
        (0, 'Archived baseline differs before transfer'), (1, 'Archive rehearsal readback mismatch')])
    def test_the_bytes_read_are_checked(self, boundary, wrong_read, source):
        def factory(segments):
            memory = ArchiveMemory(segments)
            exchange, reads = memory.exchange, []

            def lying(raw):
                if wire.decode_request(raw, limit=16)['service'] == 'MemoryRead':
                    reads.append(raw)
                    if len(reads) == wrong_read + 1:
                        memory.memory[0x100] ^= 1
                return exchange(raw)

            memory.exchange = lying
            return memory

        with refused() as caught:
            run(boundary, b'ab', b'cd', memory_factory=factory)

        assert caught.value.args[0].source == source

    def test_derived_download_bytes_are_listed_and_not_transferred(self, boundary, recording):
        derived = {'id': 'd', 'address': 9, 'size': 4, 'data_hex': '00000000', 'source': 'ets_parameter_policy',
                   'device_values': False}
        normal = [{'id': 's1', 'size': 2, 'data_hex': '6162', 'source': 'ets_parameter_policy',
                   'device_values': True},
                  {'id': 's2', 'size': 1, 'data_hex': '63', 'source': 'other', 'device_values': False}]
        boundary['image'] = candidate([derived, *normal])

        result = rehearse_archive(raw_of(original([captured(0x100, b'ab'), captured(0x200, b'c', 's2')])),
                                  memory_factory=recording)

        listed = result['derived_segments_outside_capture']
        assert listed == [{'segment': 'd', 'address': 9, 'size': 4, 'reason': listed[0]['reason']}]
        assert [r['segment'] for r in result['segments']] == ['s1', 's2']
        assert result['bytes_verified'] == 3

    def test_a_reading_without_coverage_claim(self, boundary):
        document = original([captured(0x100, b'a')])
        del document['source_snapshot']['coverage_complete']
        boundary['image'] = candidate([])

        result = rehearse_archive(raw_of(document))

        assert result['capture_coverage_complete'] is None and result['bytes_verified'] == 0

    def test_the_report_owns_copies(self, boundary):
        boundary['image'] = candidate([], bound_load_plan={'blockers': [{'a': []}], 'instruction_graph_complete': True})

        result = rehearse_archive(raw_of(original([])))
        result['full_recipe_blockers'][0]['a'].append(1)
        result['parameter_policy_changes'][0]['n'] = 9

        assert boundary['image']['bound_load_plan']['blockers'] == [{'a': []}]
        assert boundary['image']['changes'][0]['n'] == 1
        assert result['full_recipe_graph_complete'] is True


class TestWithARealArchive:
    def test_a_changed_parameter_is_rehearsed_on_the_captured_bytes(self):
        product = Product()
        snapshot = reading(product)
        image = build_image(product.app, snapshot, {}, address=ADDRESS, product_sha256=product.sha256)
        raw = package_image(image, product.bytes, json.dumps(snapshot).encode())

        result = rehearse_archive(raw, parameters={ref('byte'): '42'})

        assert result['address'] == ADDRESS and result['segments'][0]['changed'] is True
        assert result['parameters'] == {ref('byte'): '42'}
