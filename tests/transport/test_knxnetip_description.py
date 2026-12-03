import asyncio
from types import SimpleNamespace

import pytest
from xknx.knxip.dib import TunnelingSlotStatus
from xknx.telegram import IndividualAddress

from knxplain.transport.knxnetip_description import (DescriptionError, description_problem, read_gateway_description,
                                                     secure_notice, secure_problem)

SECURE_TEXT = 'Das Gateway verlangt KNX IP Secure. Dieser Ablauf unterstützt kein Secure.'


def descriptor(**changes):
    values = dict(
        ip_addr='10.10.1.61', port=3671, name='MDT IP Router', individual_address=IndividualAddress('15.15.0'),
        serial_number='00:83:79:40:0c:71', mac_address='00:0e:8c:aa:bb:cc', core_version=1, supports_routing=True,
        supports_tunnelling=True, supports_tunnelling_tcp=False, supports_secure=False,
        routing_requires_secure=None, tunnelling_requires_secure=None, tunnelling_slots={},
        service_families={'core': 1, 'device_management': 1, 'tunneling': 1, 'routing': 1})
    return SimpleNamespace(**{**values, **changes})


def read(result, **kwargs):
    async def request(host, port):
        assert (host, port) == ('10.10.1.61', 3671)
        return result
    return asyncio.run(read_gateway_description('10.10.1.61', timeout=1, request=request, **kwargs))


def test_serial_and_address_are_normalised():
    d = read(descriptor())
    assert d['individual_address'] == '15.15.0' and d['serial_number'] == '008379400c71'
    assert d['endpoint'] == '10.10.1.61:3671' and d['mac_address'] == '00:0e:8c:aa:bb:cc'
    assert d['name'] == 'MDT IP Router' and d['core_version'] == 1
    assert d['read_only'] is True and d['observed_at']
    assert d['services'] == {'device_management': True, 'tunnelling': True, 'tunnelling_tcp': False, 'routing': True}
    assert d['secure'] == {'supports': False, 'tunnelling_required': None, 'routing_required': None}
    assert d['tunnelling_slots'] is None


def test_unknown_service_families_stay_unknown():
    assert read(descriptor(service_families=None))['services']['device_management'] is None


def test_tunnel_slots_of_core_v2():
    slots = {IndividualAddress('15.15.242'): TunnelingSlotStatus(True, True, False),
             IndividualAddress('15.15.241'): TunnelingSlotStatus(True, True, True)}
    d = read(descriptor(core_version=2, tunnelling_slots=slots))
    assert d['tunnelling_slots'] == [{'address': '15.15.241', 'usable': True, 'free': True},
                                     {'address': '15.15.242', 'usable': True, 'free': False}]


def test_timeout_has_a_german_message():
    async def request(host, port):
        await asyncio.sleep(5)
    with pytest.raises(DescriptionError, match='Zeitüberschreitung'):
        asyncio.run(read_gateway_description('10.10.1.61', timeout=0.05, request=request))


def test_communication_failure_is_reported_in_german():
    async def request(host, port):
        raise OSError('boom')
    with pytest.raises(DescriptionError, match='keine KNXnet/IP-Beschreibung'):
        asyncio.run(read_gateway_description('10.10.1.61', timeout=1, request=request))


def test_invalid_serial_is_refused():
    with pytest.raises(DescriptionError, match='Seriennummer'):
        read(descriptor(serial_number='00:00:00:00:00:00'))


def test_other_serial_or_address_is_detected():
    d = read(descriptor())
    assert description_problem(d) is None
    assert description_problem(d, address='15.15.0', serial='008379400c71') is None
    assert 'Seriennummer' in description_problem(d, serial='008379400c72')
    assert 'Adresse' in description_problem(d, address='1.1.20')


@pytest.mark.parametrize('secure', [{'tunnelling_requires_secure': True}, {'routing_requires_secure': True},
                                    {'supports_secure': True, 'tunnelling_requires_secure': True}])
def test_a_gateway_that_requires_secure_is_refused(secure):
    d = read(descriptor(**secure))
    assert secure_problem(d) == SECURE_TEXT


@pytest.mark.parametrize('required', [None, False])
def test_a_secure_capable_gateway_without_the_required_flag_is_only_noted(required):
    """K13 (24. November 2026): like secure-capable devices, only the set flag refuses. Unknown is decided by the
    plain connection, which fails if the gateway requires secure."""
    d = read(descriptor(supports_secure=True, tunnelling_requires_secure=required, routing_requires_secure=required))
    assert secure_problem(d) is None
    assert 'ungesichert' in secure_notice(d)


def test_plain_gateway_is_not_secure():
    assert secure_problem(read(descriptor())) is None and secure_notice(read(descriptor())) is None
