import asyncio
from types import SimpleNamespace

import pytest
from xknx.telegram import IndividualAddress

from knxplain import i18n
from knxplain.i18n import english, using_language
from knxplain.transport.knxnetip_description import (DescriptionError, description_problem, read_gateway_description,
                                                      secure_notice, secure_notice_text, secure_problem, secure_text)


def gateway(**changes):
    values = dict(
        serial_number='0083:A1B2C3D4', individual_address='1.1.0', mac_address='00:24:6d:01:02:03', name='IP Router',
        core_version=2, service_families={'core': 2, 'device_management': 2, 'tunnelling': 2},
        supports_tunnelling=True, supports_tunnelling_tcp=0, supports_routing=1, supports_secure=False,
        tunnelling_requires_secure=None, routing_requires_secure=False,
        tunnelling_slots={'1.1.252': SimpleNamespace(usable=1, free=0), '1.1.251': SimpleNamespace(usable=1, free=1)})
    values.update(changes)
    return SimpleNamespace(**values)


def read(raw=None, *, error=None, delay=0, timeout=1):
    async def request(host, port):
        assert (host, port) == ('10.10.1.61', 3671)
        await asyncio.sleep(delay)
        if error:
            raise error
        return raw
    return asyncio.run(read_gateway_description('10.10.1.61', 3671, timeout=timeout, request=request))


class TestReadGatewayDescription:
    def test_description_is_normalised_to_plain_values(self):
        description = read(gateway())
        assert description['endpoint'] == '10.10.1.61:3671'
        assert description['serial_number'] == '0083a1b2c3d4'
        assert description['services'] == {'device_management': True, 'tunnelling': True, 'tunnelling_tcp': False,
                                           'routing': True}
        assert description['secure'] == {'supports': False, 'tunnelling_required': None, 'routing_required': False}
        assert description['tunnelling_slots'] == [{'address': '1.1.251', 'usable': True, 'free': True},
                                                   {'address': '1.1.252', 'usable': True, 'free': False}]
        assert (description['individual_address'], description['core_version'], description['read_only']) == (
            '1.1.0', 2, True)
        assert (description['mac_address'], description['name']) == ('00:24:6d:01:02:03', 'IP Router')
        assert description['observed_at'].endswith('+00:00')

    def test_flags_are_read_from_their_own_fields(self):
        description = read(gateway(supports_tunnelling=0, supports_tunnelling_tcp=1, supports_routing=0,
                                   supports_secure=1))
        assert description['services']['tunnelling'] is False
        assert description['services']['tunnelling_tcp'] is True
        assert description['services']['routing'] is False
        assert description['secure']['supports'] is True

    def test_tunnelling_slots_are_listed_in_address_order(self):
        slots = {IndividualAddress('1.1.10'): SimpleNamespace(usable=1, free=1),
                 IndividualAddress('1.1.9'): SimpleNamespace(usable=1, free=1)}
        assert [s['address'] for s in read(gateway(tunnelling_slots=slots))['tunnelling_slots']] == ['1.1.9', '1.1.10']

    def test_unknown_service_families_and_no_slots_stay_unknown(self):
        raw = gateway(tunnelling_slots={})
        del raw.service_families
        description = read(raw)
        assert description['services']['device_management'] is None
        assert description['tunnelling_slots'] is None

    def test_missing_device_management_family_is_false(self):
        assert read(gateway(service_families={'core': 1}))['services']['device_management'] is False

    @pytest.mark.parametrize('serial', ['0000:00000000', 'ffff:ffffffff', 'not hex', '0083:A1B2'])
    def test_gateway_without_valid_serial_is_refused(self, serial):
        with pytest.raises(DescriptionError):
            read(gateway(serial_number=serial))

    def test_timeout_names_the_endpoint(self):
        with pytest.raises(DescriptionError, match='10.10.1.61:3671') as caught:
            read(gateway(), delay=1, timeout=0.01)
        assert caught.value.__cause__ is None

    def test_any_other_failure_becomes_a_description_error_with_its_cause(self):
        failure = OSError('network unreachable')
        with pytest.raises(DescriptionError, match='network unreachable') as caught:
            read(error=failure)
        assert caught.value.__cause__ is failure
        assert '10.10.1.61:3671' in str(caught.value)

    @pytest.mark.parametrize('kind', ['failure', 'serial'])
    def test_errors_reach_the_user_translated(self, kind):
        with using_language('de'), pytest.raises(DescriptionError) as caught:
            read(gateway(serial_number='0000:00000000')) if kind == 'serial' else read(error=OSError('x'))
        message = caught.value.args[0]
        assert message.source in i18n.catalog('de') and message != english(message)

    def test_a_description_error_passes_unchanged(self):
        own = DescriptionError('own')
        with pytest.raises(DescriptionError) as caught:
            read(error=own)
        assert caught.value is own


class TestChecks:
    DESCRIPTION = {'individual_address': '1.1.0', 'serial_number': '0083a1b2c3d4',
                   'secure': {'supports': False, 'tunnelling_required': None, 'routing_required': None}}

    def test_matching_or_unasked_identity_has_no_problem(self):
        assert description_problem(self.DESCRIPTION) is None
        assert description_problem(self.DESCRIPTION, address='1.1.0', serial='0083a1b2c3d4') is None

    @pytest.mark.parametrize('expected', [dict(address='1.2.0'), dict(serial='0083a1b2c3d5')])
    def test_another_identity_is_a_problem_that_names_both_values(self, expected):
        with using_language('de'):
            problem = description_problem(self.DESCRIPTION, **expected)
        key = 'individual_address' if 'address' in expected else 'serial_number'
        assert list(expected.values())[0] in problem and self.DESCRIPTION[key] in problem
        assert problem.source in i18n.catalog('de')

    def test_secure_texts_are_translated(self):
        with using_language('de'):
            texts = [secure_text(), secure_notice_text()]
        assert all(text.source in i18n.catalog('de') and text != english(text) for text in texts)

    @pytest.mark.parametrize('secure, problem, notice', [
        ({'supports': False, 'tunnelling_required': None, 'routing_required': None}, None, None),
        ({'supports': True, 'tunnelling_required': None, 'routing_required': None}, None, 'notice'),
        ({'supports': True, 'tunnelling_required': False, 'routing_required': False}, None, 'notice'),
        ({'supports': True, 'tunnelling_required': True, 'routing_required': False}, 'refused', None),
        ({'supports': True, 'tunnelling_required': None, 'routing_required': True}, 'refused', None),
        ({'supports': True, 'tunnelling_required': 1, 'routing_required': None}, None, 'notice'),
    ])
    def test_only_a_set_requirement_flag_refuses_secure(self, secure, problem, notice):
        description = {**self.DESCRIPTION, 'secure': secure}
        assert secure_problem(description) == {None: None, 'refused': secure_text()}[problem]
        assert secure_notice(description) == {None: None, 'notice': secure_notice_text()}[notice]
