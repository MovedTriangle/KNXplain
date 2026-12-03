"""Basic Restart has no remote success response and opens no execution path."""
from fixture_data import current_archive_path
import asyncio
from pathlib import Path

import pytest
from xknx.telegram.apci import Restart

from knxplain.transport.apdu import APDUError, encode_request
from knxplain.transport.adapter.management import PreparedRealManagementAdapter
from knxplain.programming.release_gate import ReleaseBlocked, inspect_release_evidence
from knxplain.transport.restart import basic_restart_contract, encode_basic_restart, validate_basic_restart


ARCHIVE = current_archive_path('1.1.7')


def test_literal_basic_restart_vector_matches_independent_xknx_encoder():
    assert encode_basic_restart() == b'\x03\x80'
    assert bytes(Restart().to_knx()) == b'\x03\x80'
    assert validate_basic_restart(b'\x03\x80') is None


@pytest.mark.parametrize('raw', [
    b'', b'\x03', b'\x03\x80\x00', b'\x03\x81\x00\x00',
    b'\x03\xa1\x00\x00\x00', b'\x03\x82', b'\x43\x80',
    bytearray(b'\x03\x80'), None,
])
def test_master_reset_responses_reserved_bits_and_noncanonical_data_rejected(raw):
    with pytest.raises(APDUError):
        validate_basic_restart(raw)


def test_every_contract_is_a_fresh_copy_that_a_caller_cannot_empty_for_the_next_one():
    contract = basic_restart_contract()
    assert len(contract['local_requirements_still_open']) == 4
    contract['local_requirements_still_open'].clear()
    assert len(basic_restart_contract()['local_requirements_still_open']) == 4


def test_preparation_does_not_enable_the_generic_transport_request_codec():
    for service in ('Restart', 'BasicRestart'):
        with pytest.raises(APDUError):
            encode_request({'service': service})


def test_profile_reports_protocol_facts_but_keeps_completion_blocked():
    report = inspect_release_evidence(ARCHIVE.read_bytes())
    assert report['basic_restart_contract'] == basic_restart_contract()
    assert 'COMPLETION' in {row['code'] for row in report['blockers']}
    assert report['real_profile_ready'] is False


def test_basic_restart_still_refused_before_any_channel_factory_call():
    calls = []
    adapter = PreparedRealManagementAdapter(ARCHIVE.read_bytes(), lambda: calls.append('opened'))
    adapter.report['basic_restart_contract'].update(profile_completion_proven=True, execution_authorized=True)
    with pytest.raises(ReleaseBlocked):
        asyncio.run(adapter.exchange({'service': 'BasicRestart'}))
    assert calls == []
    adapter.close()
