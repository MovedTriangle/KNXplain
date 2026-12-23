import asyncio

import pytest

from knxplain.programming.release_gate import ReleaseBlocked
from knxplain.simulation.adapter.management import ConnectedManagementCore
from knxplain.transport import download_channel
from knxplain.transport.adapter import management
from knxplain.transport.download_channel import KnxIpDownloadChannel
from knxplain.transport.adapter.management import (PreparedRealManagementAdapter, _RealConnectedCore,
                                                   _transport_parameters)
from knxplain.transport.apdu import APDUCapacity

ARCHIVE = b'PK\x03\x04 verified archive bytes'
PROOF = {'address': '1.1.7', 'approved_operations': ['basic_restart'],
         'transport_binding': {'local_address': '1.1.250', 'capacity_units': 'apci_data_bytes',
                               'request_limit': 56, 'response_limit': 56}}


class FakeChannel:
    def __init__(self, proof=PROOF):
        self.closed, self._proof = False, proof

    def proof(self):
        return self._proof, {'host': '10.10.1.61', 'port': 3671}

    def close(self):
        self.closed = True


class FakeCore:
    created = []

    def __init__(self, channel, **parameters):
        self.channel, self.parameters, self.requests, self.closed = channel, parameters, [], False
        FakeCore.created.append(self)

    async def exchange(self, request):
        self.requests.append(request)
        return {**request, 'data': b'\x01'}

    def close(self):
        self.closed = True


@pytest.fixture
def gate(monkeypatch):
    """The gate is replaced; `state['proof']` None means blocked."""
    state = {'proof': PROOF, 'checks': 0}

    def require_release(raw):
        assert raw == ARCHIVE
        state['checks'] += 1
        if state['proof'] is None:
            raise ReleaseBlocked({'blockers': [{'code': 'REAL_TRANSPORT'}]})
        return state['proof']
    monkeypatch.setattr(management, 'inspect_release_evidence', lambda raw: {'blockers': [], 'raw': raw})
    monkeypatch.setattr(management, 'require_release', require_release)
    monkeypatch.setattr(management, 'ConnectedManagementCore', FakeCore)
    FakeCore.created = []
    return state


class TestTransportParameters:
    def test_valid_binding_gives_addresses_and_capacity(self):
        assert _transport_parameters(PROOF) == {'source': 0x11fa, 'target': 0x1107, 'capacity': APDUCapacity(56, 56)}

    @pytest.mark.parametrize('change', [
        lambda p: p.pop('transport_binding'),
        lambda p: p.update(transport_binding=[]),
        lambda p: p['transport_binding'].update(capacity_units='bytes'),
        lambda p: p['transport_binding'].pop('request_limit'),
        lambda p: p['transport_binding'].pop('local_address'),
        lambda p: p.pop('address'),
        lambda p: p['transport_binding'].update(local_address='1.1.7'),
    ])
    def test_incomplete_or_inconsistent_binding_is_refused(self, change):
        proof = {**PROOF, 'transport_binding': dict(PROOF['transport_binding'])}
        change(proof)
        with pytest.raises(ValueError):
            _transport_parameters(proof)


class TestPreparedAdapter:
    def test_blocked_gate_never_creates_a_channel(self, gate):
        gate['proof'] = None
        adapter = PreparedRealManagementAdapter(ARCHIVE, channel_factory=pytest.fail)
        with pytest.raises(ReleaseBlocked):
            asyncio.run(adapter.exchange({'service': 'MemoryRead', 'address': 0, 'count': 1}))

    def test_gate_is_checked_again_for_every_exchange(self, gate):
        channels = []
        adapter = PreparedRealManagementAdapter(ARCHIVE, channel_factory=lambda: channels.append(FakeChannel())
                                                or channels[-1])
        request = {'service': 'MemoryRead', 'address': 0, 'count': 1}
        assert asyncio.run(adapter.exchange(request)) == {**request, 'data': b'\x01'}
        asyncio.run(adapter.exchange(request))
        assert gate['checks'] == 2 and len(channels) == 1
        assert FakeCore.created[0].parameters == _transport_parameters(PROOF)
        gate['proof'] = None
        with pytest.raises(ReleaseBlocked):
            asyncio.run(adapter.exchange(request))
        assert len(FakeCore.created[0].requests) == 2

    def test_report_comes_from_the_archive(self, gate):
        adapter = PreparedRealManagementAdapter(ARCHIVE)
        assert adapter.report == {'blockers': [], 'raw': ARCHIVE} and adapter.closed is False

    def test_default_channel_is_the_gated_udp_tunnel_with_restart_support(self, gate, monkeypatch):
        # The real tunnel's own gate stays blocked, so the first exchange fails after the adapter was built.
        monkeypatch.setattr(download_channel, 'require_release',
                            lambda raw: (_ for _ in ()).throw(ReleaseBlocked({'blockers': [{'code': 'X'}]})))
        adapter = PreparedRealManagementAdapter(ARCHIVE)
        with pytest.raises(ReleaseBlocked):
            asyncio.run(adapter.exchange({'service': 'Restart'}))
        assert type(adapter._adapter) is _RealConnectedCore
        assert type(adapter._adapter.channel) is KnxIpDownloadChannel
        assert adapter._adapter.channel.archive == ARCHIVE

    def test_closed_adapter_refuses_and_closes_its_connection(self, gate):
        adapter = PreparedRealManagementAdapter(ARCHIVE, channel_factory=FakeChannel)
        asyncio.run(adapter.exchange({'service': 'MemoryRead', 'address': 0, 'count': 1}))
        adapter.close()
        assert FakeCore.created[0].closed is True
        with pytest.raises(ValueError):
            asyncio.run(adapter.exchange({'service': 'MemoryRead', 'address': 0, 'count': 1}))

    def test_close_before_any_exchange_is_harmless(self, gate):
        adapter = PreparedRealManagementAdapter(ARCHIVE, channel_factory=pytest.fail)
        adapter.close()
        assert adapter.closed is True

    @pytest.mark.parametrize('raw, factory', [(bytearray(ARCHIVE), None), (ARCHIVE, 'not callable')])
    def test_needs_archive_bytes_and_a_callable_factory(self, gate, raw, factory):
        with pytest.raises(TypeError):
            PreparedRealManagementAdapter(raw, channel_factory=factory)


class TestRealRestart:
    def core(self, proof=PROOF):
        core = _RealConnectedCore(FakeChannel(proof), source='1.1.250', target='1.1.7')
        core.sent = []

        async def apdu(raw, *, response=True):
            core.sent.append((raw, response))
        core._apdu = apdu
        return core

    def test_basic_restart_sends_0380_without_waiting_for_an_answer(self):
        core = self.core()
        core.connected, core.descriptions = True, {'cached': 1}
        assert asyncio.run(core.exchange({'service': 'Restart'})) == {'service': 'Restart', 'data': b''}
        assert core.sent == [(bytes.fromhex('0380'), False)]
        assert (core.connected, core.descriptions, core.failed) == (False, {}, False)

    def test_restart_needs_its_own_approval(self):
        core = self.core({**PROOF, 'approved_operations': ['download']})
        core.connected = True
        with pytest.raises(ValueError):
            asyncio.run(core.exchange({'service': 'Restart'}))
        assert core.sent == []

    @pytest.mark.parametrize('connected, failed', [(False, False), (True, True)])
    def test_restart_needs_a_healthy_connection(self, connected, failed):
        core = self.core()
        core.connected, core.failed = connected, failed
        with pytest.raises(ConnectionError):
            asyncio.run(core.exchange({'service': 'Restart'}))
        assert core.sent == []

    def test_failed_restart_marks_the_connection_failed(self):
        core = self.core()
        core.connected = True

        async def broken(raw, *, response=True):
            raise OSError('lost')
        core._apdu = broken
        with pytest.raises(OSError):
            asyncio.run(core.exchange({'service': 'Restart'}))
        assert core.failed is True

    def test_other_services_use_the_shared_exchange(self, monkeypatch):
        async def shared(self, request):
            return ('shared', request)
        monkeypatch.setattr(ConnectedManagementCore, 'exchange', shared)
        request = {'service': 'MemoryRead'}
        assert asyncio.run(self.core().exchange(request)) == ('shared', request)

    def test_proof_without_approved_operations_refuses_restart(self):
        core = self.core({key: value for key, value in PROOF.items() if key != 'approved_operations'})
        core.connected = True
        with pytest.raises(ValueError):
            asyncio.run(core.exchange({'service': 'Restart'}))

    def test_restart_that_hangs_runs_into_the_timeout(self):
        core = _RealConnectedCore(FakeChannel(), source='1.1.250', target='1.1.7', timeout=0.01)
        core.connected = True

        async def hang(raw, *, response=True):
            await asyncio.sleep(1)
        core._apdu = hang
        with pytest.raises(TimeoutError):
            asyncio.run(core.exchange({'service': 'Restart'}))
        assert core.failed is True
