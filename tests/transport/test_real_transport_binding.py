"""Structural pre-open checks using a stubbed gate, never a real connection.

Stubbing the gate exercises a currently blocked future branch. This does not
demonstrate an authorized hardware session, active route, or operational adapter.
"""
from fixture_data import current_archive_path
import asyncio
import copy
from pathlib import Path

import pytest

from knxplain.transport.adapter import management as transport


ARCHIVE = current_archive_path('1.1.7')


def binding():
    return {'address': '1.1.7', 'transport_binding': {
        'local_address': '1.1.20', 'request_limit': 16, 'response_limit': 25,
        'capacity_units': 'apci_data_bytes'}}


@pytest.mark.parametrize('mutate', [
    pytest.param(lambda proof: proof.pop('transport_binding'), id='no_binding'),
    pytest.param(lambda proof: proof.update(transport_binding=[]), id='not_mapping'),
    pytest.param(lambda proof: proof['transport_binding'].pop('capacity_units'), id='no_units'),
    pytest.param(lambda proof: proof['transport_binding'].update(capacity_units='management_apdu_length'),
                 id='management_units'),
    pytest.param(lambda proof: proof['transport_binding'].pop('local_address'), id='missing_source'),
    pytest.param(lambda proof: proof['transport_binding'].update(local_address='0.0.0'), id='zero_source'),
    pytest.param(lambda proof: proof['transport_binding'].update(local_address='01.01.007'), id='same_source'),
    pytest.param(lambda proof: proof['transport_binding'].update(local_address='1.16.20'), id='invalid_source'),
    pytest.param(lambda proof: proof.update(address='0.0.0'), id='zero_target'),
    pytest.param(lambda proof: proof['transport_binding'].pop('request_limit'), id='missing_request'),
    pytest.param(lambda proof: proof['transport_binding'].pop('response_limit'), id='missing_response'),
    pytest.param(lambda proof: proof['transport_binding'].update(request_limit=256), id='oversized_request'),
    pytest.param(lambda proof: proof['transport_binding'].update(response_limit=1), id='small_response'),
    pytest.param(lambda proof: proof['transport_binding'].update(request_limit=True), id='bool_request'),
    pytest.param(lambda proof: proof['transport_binding'].update(response_limit=16.0), id='float_response'),
])
def test_invalid_binding_never_opens_factory_after_stubbed_gate(monkeypatch, mutate):
    proof = binding()
    mutate(proof)
    monkeypatch.setattr(transport, 'require_release', lambda _: proof)
    calls = []
    adapter = transport.PreparedRealManagementAdapter(ARCHIVE.read_bytes(), lambda: calls.append('opened'))
    with pytest.raises(ValueError):
        asyncio.run(adapter.exchange({'service': 'Connect'}))
    assert calls == [] and adapter._adapter is None
    adapter.close()


def test_valid_structure_preserves_directional_limits_and_normalized_addresses(monkeypatch):
    proof = binding()
    before = copy.deepcopy(proof)
    monkeypatch.setattr(transport, 'require_release', lambda _: proof)
    calls = []
    channel = object()

    class LocalCoreStub:
        def __init__(self, received_channel, **parameters):
            assert received_channel is channel
            assert calls == ['factory']
            calls.append(parameters)

        async def exchange(self, request):
            return {'local_stub': True}

        def close(self):
            calls.append('closed')

    monkeypatch.setattr(transport, 'ConnectedManagementCore', LocalCoreStub)
    def factory():
        calls.append('factory')
        return channel
    adapter = transport.PreparedRealManagementAdapter(ARCHIVE.read_bytes(), factory)
    assert asyncio.run(adapter.exchange({'service': 'Connect'})) == {'local_stub': True}
    parameters = calls[1]
    assert parameters['source'] == 0x1114 and parameters['target'] == 0x1107
    assert parameters['capacity'].request_limit == 16
    assert parameters['capacity'].response_limit == 25
    assert proof == before
    adapter.close()
    assert calls[-1] == 'closed'
