"""Read-only inputs of a coupler plan over a fake monitor: no network, no bus, no writes."""
import asyncio
from contextlib import asynccontextmanager

import pytest
from cross_cutting.test_coupler_address_plan import OTHER_SN, ROUTER_STATE, SN, description, local

from knxplain.commissioning.adapter import xknx as adapter
from knxplain.transport.knxnetip_description import DescriptionError


class Management:
    def __init__(self, error=None):
        self.opened, self.error = [], error

    @asynccontextmanager
    async def connection(self, address):
        self.opened.append(str(address))
        if self.error:
            raise self.error
        yield object()


class Context:
    def __init__(self):
        self.entered = self.left = 0

    async def __aenter__(self):
        self.entered += 1
        return object()

    async def __aexit__(self, *args):
        self.left += 1


class Monitor:
    gateway_endpoint = {'host': '10.10.1.61', 'port': 3671, 'transport': 'TUNNELING'}
    tunnel_address = '15.15.241'

    def __init__(self, error=None):
        self.management, self.context = Management(error), Context()

    def local_management(self):
        return self.context


@pytest.fixture
def patched(monkeypatch):
    calls = {'state': 0}
    async def state(access, profile):
        calls['state'] += 1
        return ROUTER_STATE
    async def identity(reader):
        return local()
    monkeypatch.setattr(adapter, 'read_router_state', state)
    monkeypatch.setattr(adapter, 'read_local_identity', identity)
    monkeypatch.setattr(adapter, 'access_for', lambda connection: connection)
    return calls


def described(monkeypatch, value):
    async def read(host, port, *, timeout):
        assert (host, port) == ('10.10.1.61', 3671)
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(adapter, 'read_gateway_description', read)


def read(monitor, serial=SN):
    return asyncio.run(adapter.read_coupler_inputs(monitor, '15.15.0', 0x091A, serial))


def test_own_gateway_reads_description_local_management_and_router_state(monkeypatch, patched):
    described(monkeypatch, description())
    monitor = Monitor()
    inputs = read(monitor, SN.upper())
    assert inputs['description']['serial_number'] == SN and inputs['local_identity'] == local()
    assert inputs['router_state'] == ROUTER_STATE and inputs['tunnel_address'] == '15.15.241'
    assert monitor.context.entered == monitor.context.left == 1 and monitor.management.opened == ['15.15.0']


def test_foreign_coupler_never_opens_local_device_management(monkeypatch, patched):
    described(monkeypatch, description(serial_number=OTHER_SN))
    monitor = Monitor()
    inputs = read(monitor)
    assert inputs['local_identity'] is None and inputs['router_state'] == ROUTER_STATE
    assert monitor.context.entered == 0


@pytest.mark.parametrize('error', [TimeoutError('weg'), OSError('weg'), ValueError('weg')])
def test_unreachable_router_gives_no_state_instead_of_an_error(monkeypatch, patched, error):
    described(monkeypatch, description())
    assert read(Monitor(error))['router_state'] is None
    assert patched['state'] == 0


def test_unreadable_description_stops_the_plan_with_a_german_reason(monkeypatch, patched):
    described(monkeypatch, DescriptionError('Zeitüberschreitung'))
    with pytest.raises(ValueError, match='KNXnet/IP-Beschreibung'):
        read(Monitor())
