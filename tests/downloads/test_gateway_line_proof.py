"""E5 with tunnel and router address (decision K12): synthetic only, no network and no bus."""
import asyncio

import pytest

from knxplain.downloads.path import coupler_candidates, summarize_path
from knxplain.downloads.preflight import inspect_archive
from downloads.test_download_path import (ARCHIVE, LocalConnection, LocalContext, Management, RouterConnection, description_of,
                                inspect, observed_path)


@pytest.mark.parametrize('changes', [
    {'tunnel': '15.15.241'}, {'tunnel': None}, {'tunnel': 'garbage'},
    {'router': '15.15.0', 'described': '15.15.0'},
    {'described': '15.15.0'}, {'described': None}])
def test_tunnel_router_and_description_must_all_lie_on_the_target_line(changes):
    path = observed_path(**changes)
    summarize_path(path, local_address=path['local_interface']['router_address'], target='1.1.7')
    assert path['status'] == 'unresolved' and path['route_verified'] is False
    assert path['usable_download_budget'] is None


def test_router_address_other_than_the_proven_local_address_stays_unresolved():
    path = observed_path()
    summarize_path(path, local_address='1.1.20', target='1.1.7')
    assert path['status'] == 'unresolved'


def test_description_naming_another_router_address_is_an_address_conflict():
    path = observed_path(described='15.15.0')
    summarize_path(path, local_address='1.1.250', target='1.1.7')
    assert path['address_conflict'] is True and path['status'] == 'unresolved'


def test_description_naming_the_router_address_is_no_conflict_and_a_direct_line():
    path = observed_path()
    summarize_path(path, local_address='1.1.250', target='1.1.7')
    assert path['address_conflict'] is False and path['status'] == 'direct_line'


def test_a_missing_description_is_no_address_conflict_but_stays_unresolved():
    path = observed_path(described=None)
    summarize_path(path, local_address='1.1.250', target='1.1.7')
    assert path['address_conflict'] is False and path['status'] == 'unresolved'


def routers_for(local):
    return Management({a: RouterConnection(a) for a in coupler_candidates(local, '1.1.7')})


def test_router_on_the_target_line_with_a_tunnel_on_it_is_a_direct_line():
    report = inspect(LocalConnection(address='1.1.0'), tunnel='1.1.241')
    path = report['path_capacity']
    local = path['local_interface']
    assert local['router_address'] == '1.1.0' and local['tunnel_address'] == '1.1.241'
    assert local['knxnetip_description']['individual_address'] == '1.1.0'
    assert path['status'] == 'direct_line' and path['address_conflict'] is False and path['candidates'] == []


def test_router_moved_but_tunnel_address_unchanged_keeps_the_path_unresolved():
    report = inspect(LocalConnection(address='1.1.0'), tunnel='15.15.241')
    path = report['path_capacity']
    assert report['complete'] and path['candidates'] == []
    assert path['status'] == 'unresolved' and path['route_verified'] is False
    assert path['usable_download_budget'] is None and path['local_interface']['tunnel_address'] == '15.15.241'


def test_router_on_another_line_stays_unresolved_even_with_a_tunnel_on_the_target_line():
    report = inspect(LocalConnection(address='15.15.0'), routers_for('15.15.0'), tunnel='1.1.241',
                     described=description_of('15.15.0'))
    assert report['path_capacity']['status'] == 'unresolved'
    assert report['path_capacity']['route_verified'] is False


def test_description_address_differing_from_the_local_router_address_is_a_conflict():
    report = inspect(LocalConnection(address='1.1.0'), described=description_of('15.15.0'))
    path = report['path_capacity']
    assert report['complete'] and path['address_conflict'] is True
    assert path['status'] == 'unresolved' and path['usable_download_budget'] is None


def run_with(**readers):
    context = LocalContext(LocalConnection(address='1.1.0'))
    async def scenario():
        return await inspect_archive(ARCHIVE.read_bytes(), Management(), bus_lock=asyncio.Lock(),
            local_management_factory=lambda: context, gateway_endpoint={'host': '10.10.1.61', 'port': 3671},
            connection_epoch=lambda: 'session-1', **readers)
    report = asyncio.run(scenario())
    assert context.opened == context.closed
    return report


@pytest.mark.parametrize('failure', [TimeoutError('keine Antwort'), RuntimeError('defekt')])
def test_unreadable_description_keeps_the_path_unresolved_without_failing_the_preflight(failure):
    async def broken(timeout):
        raise failure
    report = run_with(tunnel_address=lambda: '1.1.241', description_reader=broken)
    path = report['path_capacity']
    description = path['local_interface']['knxnetip_description']
    assert report['complete'] and description['status'] in {'timeout', 'error'} and description['detail']
    assert path['status'] == 'unresolved' and path['address_conflict'] is False


def test_without_tunnel_address_or_description_reader_the_path_never_opens():
    assert inspect(LocalConnection(address='1.1.0'), tunnel=None)['path_capacity']['status'] == 'unresolved'
    path = run_with(tunnel_address=lambda: '1.1.241')['path_capacity']
    assert path['local_interface']['knxnetip_description'] == {'status': 'not_requested'}
    assert path['status'] == 'unresolved'


def test_a_failing_tunnel_address_is_recorded_and_keeps_the_path_unresolved():
    async def described(timeout):
        return description_of('1.1.0')
    def broken():
        raise AttributeError('keine Tunnel-Adresse')
    path = run_with(tunnel_address=broken, description_reader=described)['path_capacity']
    assert path['local_interface']['tunnel_address'] is None and path['local_interface']['tunnel_address_problem']
    assert path['status'] == 'unresolved'


def test_tunnel_address_and_description_reader_must_be_callable():
    with pytest.raises(ValueError):
        asyncio.run(inspect_archive(ARCHIVE.read_bytes(), Management(), bus_lock=asyncio.Lock(), tunnel_address='1.1.241'))
