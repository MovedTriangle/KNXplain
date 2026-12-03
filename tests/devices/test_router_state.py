"""Router forwarding state is read-only and reports raw bytes; no bus, no device access."""
import asyncio

import pytest

from mask_peers import Peer
from xknx.exceptions import ManagementConnectionError

from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.router_state import FORWARDING_RESOURCES, forwarding_effect, read_router_state

IO_LIST = (2, bytes.fromhex('0000000600090006'))  # object index 1 is the router object (type 6)
PIDS = {'MainLcConfig': 52, 'SubLcConfig': 53, 'MainLcGrpConfig': 54, 'SubLcGrpConfig': 55, 'CouplServControl': 57}


class RouterPeer(Peer):
    """Peer with the router memory of the filter table; only read services exist, any write call would fail."""

    def __init__(self, raw: bytes, *, values=None, **kwargs):
        values = {'MainLcConfig': 1, 'SubLcConfig': 2, 'MainLcGrpConfig': 3, 'SubLcGrpConfig': 4, 'CouplServControl': 5} | (values or {})
        properties = {(0, 71): IO_LIST, (1, 5): b'\x01'} | {(1, PIDS[name]): bytes([value]) for name, value in values.items()}
        super().__init__(properties=properties, **kwargs)
        self.raw = raw

    async def router_memory(self, address, count):
        self.calls.append(('router_memory', address, count))
        assert address == 512 and count == len(self.raw)
        return self.raw

    async def write_property(self, *args, **kwargs):
        raise AssertionError("Router state is read-only")

    async def write_memory(self, *args, **kwargs):
        raise AssertionError("Router state is read-only")

    async def write(self, *args, **kwargs):
        raise AssertionError("Router state is read-only")

        assert address == 512 and count == len(self.raw)
        return self.raw


def profile():
    return MaskCatalog().resolve(0x091A)


def table(*group_addresses):
    raw = bytearray(8192)
    for address in group_addresses:
        raw[address // 8] |= 1 << (address % 8)
    return bytes(raw)


def read(peer):
    return asyncio.run(read_router_state(peer, profile()))


def test_state_lists_every_declared_resource_with_raw_bytes_only():
    peer = RouterPeer(table(1, 232))
    state = read(peer)
    assert state['read_only'] is True and list(state['resources']) == list(FORWARDING_RESOURCES)
    assert state['resources']['MainLcConfig'] == {'raw_hex': '01', 'decoded': None, 'status': 'gelesen'}
    assert state['resources']['CouplServControl']['raw_hex'] == '05'
    assert all(row['decoded'] is None for row in state['resources'].values())
    assert state['filter_table']['status'] == 'gelesen' and state['filter_table']['size'] == 8192
    assert state['filter_table']['count'] == 2 and state['filter_table']['group_addresses'] == ['0/0/1', '0/0/232']
    assert state['filter_table']['use'] is None


def test_only_read_services_are_used():
    peer = RouterPeer(table())
    read(peer)
    assert {call[0] for call in peer.calls} <= {'property', 'memory', 'router_memory'}


def test_property_problem_is_reported_as_not_readable_and_not_replaced():
    peer = RouterPeer(table())
    original = peer.property

    async def property_with_fault(index, pid, count=1, start=1, max_apdu=15):
        if pid == 54:
            raise ManagementConnectionError('Keine Antwort')
        return await original(index, pid, count, start, max_apdu)

    peer.property = property_with_fault
    state = read(peer)
    row = state['resources']['MainLcGrpConfig']
    assert row['status'] == 'nicht lesbar' and row['raw_hex'] is None and 'Keine Antwort' in row['problem']
    assert state['resources']['MainLcConfig']['status'] == 'gelesen'
    assert forwarding_effect(state)[0].endswith('(Konfiguration nicht lesbar).')


def test_undeclared_resource_is_marked(monkeypatch):
    from dataclasses import replace
    from xml.etree import ElementTree as E
    base = profile()
    kept = tuple(raw for raw in base.resources if E.fromstring(raw).get('Name') not in {'CouplServControl', 'GroupFilterTable'})
    state = asyncio.run(read_router_state(RouterPeer(table()), replace(base, resources=kept)))
    assert state['resources']['CouplServControl'] == {'raw_hex': None, 'decoded': None, 'status': 'nicht deklariert'}
    assert state['filter_table'] == {'status': 'nicht deklariert'}


def effect(mode, filter_table, status='gelesen'):
    state = {'resources': {'MainLcGrpConfig': {'raw_hex': '03', 'decoded': {'mode': mode}, 'status': status}},
             'filter_table': filter_table, 'read_only': True}
    return forwarding_effect(state)


def test_filtering_with_empty_table_warns_routing_and_tunnel():
    lines = effect('filtern', {'status': 'gelesen', 'count': 0})
    assert lines == ['Gruppentelegramme Hauptlinie: filtern; Filtertabelle leer. Routing-Teilnehmer erhalten '
                     'TP-Gruppentelegramme voraussichtlich nicht. Wirkung auf Tunnel (Home Assistant): '
                     'zu prüfen, Nachprüfung beobachtet sie.']


@pytest.mark.parametrize('mode,count,fragment', [
    ('filtern', 2, 'Filtertabelle mit 2 Gruppenadressen'),
    ('filtern', 1, 'Filtertabelle mit 1 Gruppenadresse. Wirkung'),
    ('weiterleiten', 0, 'Filtertabelle wirkt nicht'),
    ('sperren', 0, 'keine TP-Gruppentelegramme')])
def test_filtering_with_entries_and_other_modes(mode, count, fragment):
    assert fragment in effect(mode, {'status': 'gelesen', 'count': count})[0]


def test_unknown_values_give_unclear_effect():
    assert 'Wirkung ungeklärt' in effect('anders', {'status': 'gelesen', 'count': 0})[0]
    assert 'Wirkung ungeklärt' in effect('filtern', {'status': 'nicht lesbar'})[0]
    undecoded = forwarding_effect(read(RouterPeer(table())))
    assert undecoded == ['Gruppentelegramme Hauptlinie: Wirkung ungeklärt (Konfiguration gelesen; Bit-Dekodierung nicht belegt).']
