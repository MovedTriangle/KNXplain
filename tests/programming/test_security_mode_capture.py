"""The capture reads the ETS security mode query only for secure-capable products and stores its answer.

Local System-B models of the pinned captures: 1.1.19 (IsSecureEnabled) and 1.1.7 (not secure-capable).
"""
from fixture_data import current_archive
import asyncio
import copy

import pytest

from knxplain.configuration.decoding import SnapshotError, decode_snapshot
from knxplain.programming.job import context_for
from knxplain.programming.offline import OfflineProgrammingBackend

SECURE, PLAIN = '1.1.19', '1.1.7'
QUERY_ROW = {'type': 'FunctionPropertyExtStateRead', 'interface_object_type': 17, 'object_instance': 1,
             'property_id': 51, 'data_hex': '0000'}


def backend(address, mode='off'):
    raw = current_archive(address)
    context = context_for(raw, {}, '', simulated=True)
    result = OfflineProgrammingBackend(context)
    result.device.security_mode = mode
    return context, result


def capture(address, mode='off'):
    context, local = backend(address, mode)
    return local, asyncio.run(local.acquire(context))


def decode(local, snapshot):
    return decode_snapshot(local.application, snapshot, address=local.original['address'],
                           product_sha256=local.original['product_sha256'])


@pytest.mark.parametrize('mode,record', [
    ('off', {'return_code': 0, 'data_hex': '0000', 'state': 'off'}),
    ('on', {'return_code': 0, 'data_hex': '0001', 'state': 'on'})])
def test_a_secure_capable_device_answers_and_the_state_is_stored(mode, record):
    local, snapshot = capture(SECURE, mode)
    assert snapshot['complete'] and snapshot['security_mode'] == record
    assert [row for row in snapshot['audit'] if row['type'].startswith('Function')] == [QUERY_ROW]
    assert snapshot['request_counts']['FunctionPropertyExtStateRead'] == 1
    assert decode(local, snapshot)['values']


def test_a_device_without_the_service_is_unknown_and_the_capture_still_completes():
    local, snapshot = capture(SECURE, 'unsupported')
    assert snapshot['complete']
    record = snapshot['security_mode']
    assert (record['return_code'], record['data_hex'], record['state']) == (None, None, 'unknown')
    assert record['reason']
    assert decode(local, snapshot)['values']


def test_a_non_secure_product_gets_no_extra_request():
    local, snapshot = capture(PLAIN)
    assert 'security_mode' not in snapshot
    assert not any(row['type'].startswith('Function') for row in snapshot['audit'])
    assert local.device.counts.get('SecurityModeRead') is None


def invalid(change, address=SECURE):
    local, snapshot = capture(address)
    snapshot = copy.deepcopy(snapshot)
    change(snapshot)
    with pytest.raises(SnapshotError):
        decode(local, snapshot)


def test_a_state_that_contradicts_the_answer_is_rejected():
    invalid(lambda s: s['security_mode'].update(data_hex='0001'))


def test_a_state_without_its_read_is_rejected():
    invalid(lambda s: s.update(audit=[r for r in s['audit'] if r['type'] != 'FunctionPropertyExtStateRead']))


def test_a_read_of_another_security_property_is_rejected():
    invalid(lambda s: s['audit'].append({**QUERY_ROW, 'property_id': 52}))


def test_a_security_mode_on_a_non_secure_product_is_rejected():
    def add(snapshot):
        snapshot['security_mode'] = {'return_code': 0, 'data_hex': '0000', 'state': 'off'}
        snapshot['audit'].append(dict(QUERY_ROW))
    invalid(add, PLAIN)


def test_an_answer_without_a_stored_state_is_rejected():
    invalid(lambda s: s.pop('security_mode'))
