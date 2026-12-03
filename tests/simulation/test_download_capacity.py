from fixture_data import current_archive_path, current_image
import asyncio
import json
from pathlib import Path
import subprocess
import sys

import pytest

from knxplain.transport.apdu import APDUCapacity, APDUError, property_read_requests
from knxplain.simulation.download import Fault, SimulatedSystemBDevice, simulation_input
from knxplain.simulation.adapter.simulator import _Rehearsal, simulate_archive

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = current_archive_path('1.1.7')


def run(capacity=None, **kwargs):
    return asyncio.run(simulate_archive(ARCHIVE.read_bytes(), capacity=capacity, **kwargs))


def ranges(capacity, *, start=1, count=8, width=10):
    return property_read_requests(4, 27, start, count, element_width=width, capacity=capacity)


@pytest.mark.parametrize('response_limit,expected', [
    (16, [(1, 1), (2, 1), (3, 1), (4, 1), (5, 1), (6, 1), (7, 1), (8, 1)]),
    (25, [(1, 1), (2, 1), (3, 1), (4, 1), (5, 1), (6, 1), (7, 1), (8, 1)]),
    (26, [(1, 2), (3, 2), (5, 2), (7, 2)]), (36, [(1, 3), (4, 3), (7, 2)]),
    (86, [(1, 8)]), (255, [(1, 8)]),
])
def test_response_header_and_whole_element_boundaries(response_limit, expected):
    requests = ranges(APDUCapacity(6, response_limit))
    assert [(r['start_index'], r['count']) for r in requests] == expected


def test_four_bit_counts_limit_even_large_apdus_and_range_is_contiguous():
    requests = ranges(APDUCapacity(16, 255), start=0xabc, count=32, width=1)
    assert [(r['start_index'], r['count']) for r in requests] == [(0xabc, 15), (0xacb, 15), (0xada, 2)]
    assert [j for r in requests for j in range(r['start_index'], r['start_index']+r['count'])] == list(range(0xabc, 0xabc+32))


def test_last_property_element_and_invalid_logical_range():
    assert ranges(APDUCapacity(), start=4095, count=1)[0]['start_index'] == 4095
    with pytest.raises(APDUError): ranges(APDUCapacity(), start=4095, count=2)


@pytest.mark.parametrize('request_limit,response_limit,width', [(5, 255, 10), (16, 15, 10), (16, 16, 11)])
def test_indivisible_header_or_element_cannot_be_silently_truncated(request_limit, response_limit, width):
    with pytest.raises(APDUError): ranges(APDUCapacity(request_limit, response_limit), width=width)


@pytest.mark.parametrize('kwargs', [{'count': 0}, {'count': -1}, {'count': True}, {'width': 0}, {'width': None},
                                   {'start': -1}, {'count': 4097}])
def test_invalid_read_ranges_rejected_before_planning(kwargs):
    with pytest.raises(APDUError): ranges(APDUCapacity(), **kwargs)


@pytest.mark.parametrize('request_limit,response_limit', [(1, 16), (16, 256), (True, 16), (16, 16.0), (-1, 16)])
def test_capacity_context_rejects_invalid_values(request_limit, response_limit):
    with pytest.raises(APDUError): APDUCapacity(request_limit, response_limit)


CAPACITIES = [(16, 16), (16, 255), (255, 16), (16, 26), (255, 255)]

# Eight 8-byte metadata descriptors of the 1.1.7 image (4-byte size, 2 bytes, CRC16 with initial value 0x1d0f);
# literal bytes, so a wrong CRC in production cannot hide in the oracle.
IMAGE_METADATA_HEX = ('00000014003279080000001100321287' '000000040032e38f000000680032a784'
                      '0000000b00326836000000080032eb6b' '0000000100325d140000002a0032adf9')


@pytest.mark.parametrize('request_limit,response_limit', CAPACITIES)
def test_full_rehearsal_obeys_both_directional_limits(request_limit, response_limit):
    report = run(APDUCapacity(request_limit, response_limit))
    assert report['success'], report['error']
    assert report['apdu_capacity']['source'] == 'configured_simulator'
    apdus = [t['apdu'] for t in report['trace'] if 'apdu' in t]
    assert max(len(bytes.fromhex(a['request_hex'])) for a in apdus) <= request_limit
    assert max(len(bytes.fromhex(a['response_hex'])) for a in apdus if a['response_hex'] is not None) <= response_limit


@pytest.mark.parametrize('request_limit,response_limit', CAPACITIES)
def test_full_rehearsal_preserves_all_data_and_writes_nothing(request_limit, response_limit):
    report = run(APDUCapacity(request_limit, response_limit))
    assert report['success'], report['error']
    assert report['bytes_verified'] == 295 and report['completed_operations'] == list(range(39))
    assert report['version'] == 6 and not report['written'] and not report['restore_ready']
    assert all(r['completed'] for r in report['property_reads'])


@pytest.mark.parametrize('request_limit,response_limit', CAPACITIES)
def test_full_rehearsal_reads_the_image_metadata_whatever_the_chunking(request_limit, response_limit):
    report = run(APDUCapacity(request_limit, response_limit))
    metadata = [t for t in report['trace'] if t['operation_index'] == 37 and t['service'] == 'ReadProperty']
    assert [j for t in metadata for j in range(t['start_index'], t['start_index']+t['count'])] == list(range(1, 9))
    joined = b''.join(bytes.fromhex(t['response_hex']) for t in metadata)
    assert joined.hex() == IMAGE_METADATA_HEX
    assert report['read_image_properties'][-1]['data_hex'] == IMAGE_METADATA_HEX


def test_default_short_capacity_splits_capture_and_three_metadata_checks():
    report = run()
    assert report['success'] and report['apdu_capacity']['request_limit'] == 16
    large_reads = [r for r in report['property_reads'] if r['object_index'] == 4 and r['property_id'] == 27 and r['count'] == 8]
    assert len(large_reads) == 4 and all(r['chunks'] == 8 for r in large_reads)
    memory_writes = [t for t in report['trace'] if t['service'] in {'MemoryWrite', 'UserMemoryWrite'}]
    assert sum(t['count'] for t in memory_writes) == 295
    assert max(t['count'] for t in memory_writes) == 11


@pytest.mark.parametrize('capacity', [APDUCapacity(15, 255), APDUCapacity(255, 13), APDUCapacity(6, 16), APDUCapacity(16, 8)])
def test_impossible_plan_rejected_before_connect_or_unload(capacity):
    candidate = current_image('1.1.7')
    device = SimulatedSystemBDevice(capacity=capacity)
    report = asyncio.run(_Rehearsal(candidate, device, .1, contract=simulation_input(ARCHIVE.read_bytes())[1]).run())
    assert not report['success'] and not device.calls
    assert not report['simulated_mutation_attempted'] and not report['simulated_state_uncertain']
    assert all(s == 1 for s in device.states.values())


@pytest.mark.parametrize('kind', ['short', 'wrong_count', 'wrong_target', 'wrong_apci', 'timeout', 'disconnect'])
def test_second_chunk_failure_does_not_publish_partial_image_or_continue(kind):
    baseline = run()
    occurrence = 0
    for t in baseline['trace']:
        if t['service'] == 'ReadProperty':
            occurrence += 1
            if t['operation_index'] == 37 and t['start_index'] == 2: break
    report = run(faults=[Fault('ReadProperty', occurrence, kind)], timeout=.005)
    assert not report['success'] and report['error']['operation_index'] == 37
    assert len(report['read_image_properties']) == 3
    logical_read = report['property_reads'][-1]
    assert logical_read['chunks'] == 8 and not logical_read['completed']
    reads = [t for t in report['trace'] if t['operation_index'] == 37 and t['service'] == 'ReadProperty']
    assert [r['start_index'] for r in reads] == [1, 2]
    assert not any(t['service'] == 'RestartModel' for t in report['trace'])
    assert report['simulated_state_uncertain']


def test_cli_capacity_flags_use_explicit_context_and_fail_impossible_plan(tmp_path):
    output = tmp_path / 'short.json'
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/simulation/simulate_download.py'), str(ARCHIVE), '--request-apdu-limit', '16',
                             '--response-apdu-limit', '26', '--output', str(output)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'property_reads' not in json.loads(result.stdout)
    report = json.loads(output.read_text())
    assert report['apdu_capacity']['response_limit'] == 26
    assert next(r for r in report['property_reads'] if r['count'] == 8)['chunks'] == 4
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/simulation/simulate_download.py'), str(ARCHIVE), '--request-apdu-limit', '15'],
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert json.loads(result.stdout)['simulated_requests'] == 0
