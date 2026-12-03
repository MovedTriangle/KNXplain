"""Before the first write a secure-capable device must answer the ETS security mode query with "off".

Offline jobs on the local System-B models of the pinned captures: 1.1.19 (IsSecureEnabled), 1.1.7 (not secure-capable).
"""
from fixture_data import current_archive
import asyncio

import pytest

from knxplain.programming.job import context_for
from knxplain.programming.offline import OfflineProgrammingBackend
from knxplain.simulation.adapter.system_b import simulate_system_b

SECURE, PLAIN = '1.1.19', '1.1.7'
MUTATING = {'LoadEvent', 'WriteProperty', 'MemoryWrite', 'UserMemoryWrite', 'Restart', 'RestartModel'}
QUERY_APDU = '01d50011001033' + '0000'


def archive(address):
    return current_archive(address)


def execute(address, mode='off'):
    context = context_for(archive(address), {}, '', simulated=True)
    local = OfflineProgrammingBackend(context)
    local.device.security_mode = mode
    return local, asyncio.run(local.execute(context, lambda audit: None))


def services(report):
    return [entry['service'] for entry in report['trace']]


def test_security_off_is_read_once_right_after_identity_and_before_any_write():
    local, report = execute(SECURE)
    assert report['success'], report['error']
    trace = services(report)
    assert trace.count('SecurityModeRead') == 1
    position = trace.index('SecurityModeRead')
    assert trace[position - 1] == 'Identity' and not set(trace[:position]) & MUTATING
    entry = report['trace'][position]
    assert entry['apdu']['request_hex'] == QUERY_APDU
    assert entry['apdu']['response_hex'] == '01d60011001033' + '000000'
    assert report['security_mode_checks'] == [{'operation_index': entry['operation_index'], 'return_code': 0,
                                               'data_hex': '0000', 'state': 'off'}]


@pytest.mark.parametrize('mode,message', [('on', 'Secure aktiv'), ('unsupported', 'beantwortet die Sicherheitsmodus-Abfrage nicht')])
def test_a_device_that_does_not_report_security_off_stops_before_any_write(mode, message):
    local, report = execute(SECURE, mode)
    assert not report['success'] and message in report['error']['message']
    assert report['mutation_attempted'] is False
    assert not {call['service'] for call in local.device.calls} & MUTATING


def test_a_non_secure_product_sends_no_security_query():
    local, report = execute(PLAIN)
    assert report['success'], report['error']
    assert 'SecurityModeRead' not in services(report) and 'security_mode_checks' not in report
    assert 'SecurityModeRead' not in local.device.counts


def test_the_cemi_peer_answers_the_query_on_the_wire():
    report = asyncio.run(simulate_system_b(archive(SECURE), cemi=True))
    assert report['success'], report['error']
    outgoing = [row['cemi_hex'] for row in report['transport_trace'] if row['direction'] == 'out']
    assert sum(QUERY_APDU[2:] in raw for raw in outgoing) == 1
