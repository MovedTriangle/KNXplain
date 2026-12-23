"""Function templates: the fixed table of logical function sets and the rules that each template must meet."""
import dataclasses

import pytest

from configuration.conftest import refused, translated
from knxplain.i18n import using_language
from knxplain.projects import function_templates
from knxplain.projects.function_templates import FunctionTemplate, Role, template_catalog, templates, trades

# id -> (trade, allowed trades, block size, default scope, ((role, offset, data type, required, direction), ...))
TABLE = {
    'switch': (1, (1, 4), 10, 'area', (
        ('switch', 0, '1.001', True, 'command'), ('switch_status', 1, '1.001', False, 'status'))),
    'dimming': (1, (1,), 10, 'area', (
        ('switch', 0, '1.001', True, 'command'), ('switch_status', 1, '1.001', False, 'status'),
        ('dim_relative', 2, '3.007', False, 'command'), ('brightness', 3, '5.001', False, 'command'),
        ('brightness_status', 4, '5.001', False, 'status'))),
    'socket': (4, (4,), 10, 'area', (
        ('switch', 0, '1.001', True, 'command'), ('switch_status', 1, '1.001', False, 'status'),
        ('power', 2, '14.056', False, 'status'), ('current', 3, '14.019', False, 'status'),
        ('energy', 4, '13.010', False, 'status'))),
    'roller_shutter': (2, (2,), 20, 'area', (
        ('move', 0, '1.008', True, 'command'), ('stop', 1, '1.007', False, 'command'),
        ('position', 2, '5.001', False, 'command'), ('position_status', 3, '5.001', False, 'status'),
        ('lock', 4, '1.003', False, 'command'), ('wind_alarm', 5, '1.005', False, 'command'))),
    'shading': (2, (2,), 20, 'area', (
        ('move', 0, '1.008', True, 'command'), ('stop', 1, '1.007', False, 'command'),
        ('position', 2, '5.001', False, 'command'), ('position_status', 3, '5.001', False, 'status'),
        ('slat', 4, '5.001', False, 'command'), ('slat_status', 5, '5.001', False, 'status'),
        ('wind_alarm', 6, '1.005', False, 'command'), ('lock', 7, '1.003', False, 'command'))),
    'heating': (3, (3,), 20, 'area', (
        ('setpoint', 0, '9.001', True, 'command'), ('temperature', 1, '9.001', False, 'status'),
        ('mode', 2, '20.102', False, 'command'), ('mode_status', 3, '20.102', False, 'status'),
        ('control', 4, '5.001', False, 'command'), ('control_status', 5, '5.001', False, 'status'),
        ('lock', 6, '1.003', False, 'command'))),
    'window_contact': (5, (5,), 10, 'area', (
        ('open', 0, '1.019', True, 'status'), ('tilted', 1, '1.002', False, 'status'))),
    'door_contact': (5, (5,), 10, 'area', (
        ('open', 0, '1.019', True, 'status'), ('locked', 1, '1.002', False, 'status'))),
    'presence': (5, (5,), 10, 'area', (
        ('presence', 0, '1.018', True, 'status'), ('brightness', 1, '9.004', False, 'status'),
        ('switch_output', 2, '1.001', False, 'status'))),
    'temperature': (3, (3,), 10, 'area', (
        ('temperature', 0, '9.001', True, 'status'), ('frost_alarm', 1, '1.005', False, 'status'))),
    'humidity': (3, (3,), 10, 'area', (
        ('humidity', 0, '9.007', True, 'status'), ('limit_exceeded', 1, '1.002', False, 'status'))),
    'ventilation': (9, (9,), 20, 'area', (
        ('switch', 0, '1.001', True, 'command'), ('switch_status', 1, '1.001', False, 'status'),
        ('speed', 2, '5.001', False, 'command'), ('speed_status', 3, '5.001', False, 'status'),
        ('stage', 4, '5.010', False, 'command'), ('stage_status', 5, '5.010', False, 'status'),
        ('mode', 6, '20.111', False, 'command'), ('mode_status', 7, '20.111', False, 'status'))),
    'scene': (8, (8,), 10, 'area', (
        ('scene', 0, '18.001', True, 'command'), ('scene_status', 1, '17.001', False, 'status'))),
    'central': (0, (0, 1, 2, 3, 4, 9), 10, 'central', (
        ('command', 0, '1.001', True, 'command'), ('status', 1, '1.001', False, 'status'))),
    'measurement': (3, (0, 1, 2, 3, 4, 5, 9), 10, 'area', (
        ('value', 0, '', True, 'status'),)),
}
ORDER = ('switch', 'dimming', 'socket', 'roller_shutter', 'shading', 'heating', 'window_contact', 'door_contact',
         'presence', 'temperature', 'humidity', 'ventilation', 'scene', 'central', 'measurement')


@pytest.fixture(autouse=True)
def fresh_cache():
    """`templates()` keeps one set per language. A mutant must not meet the set that an earlier test built."""
    function_templates._templates.cache_clear()
    yield
    function_templates._templates.cache_clear()


def role(identifier='a', offset=0, *, required=True, direction='command'):
    return Role(identifier, 'Label', offset, '1.001', required, direction)


def template(roles=None, *, size=10, trade=1, allowed=(1,), scope='area'):
    return FunctionTemplate('t', 'Test', trade, allowed, size, (role(),) if roles is None else roles,
                            default_scope=scope)


class TestTrades:
    def test_the_trades_are_numbered_from_0_to_11(self):
        assert list(trades()) == list(range(12))

    def test_every_trade_name_has_a_german_text(self):
        with using_language('de'):
            names = trades()

        assert all(translated(name) for name in names.values())

    def test_the_trade_names_follow_the_language(self):
        with using_language('de'):
            german = trades()

        assert german != trades()


class TestTemplateTable:
    def test_the_templates_come_in_a_fixed_order(self):
        assert tuple(templates()) == ORDER

    def test_every_template_is_keyed_by_its_own_id(self):
        assert all(key == value.id for key, value in templates().items())

    @pytest.mark.parametrize('identifier', ORDER)
    def test_a_template_has_the_documented_blocks_and_roles(self, identifier):
        found = templates()[identifier]

        assert (found.trade, found.allowed_trades, found.block_size, found.default_scope,
                tuple((r.id, r.offset, r.dpt, r.required, r.direction) for r in found.roles)
                ) == TABLE[identifier]
        assert found.version == 1

    @pytest.mark.parametrize('identifier', ORDER)
    def test_the_texts_of_a_template_have_german_texts(self, identifier):
        with using_language('de'):
            found = templates()[identifier]

        assert translated(found.name)
        assert all(translated(r.label) for r in found.roles)

    def test_the_ids_do_not_change_with_the_language(self):
        english = templates()
        with using_language('de'):
            german = templates()

        assert list(german) == list(english)
        assert german['switch'].name != english['switch'].name
        assert [r.id for r in german['dimming'].roles] == [r.id for r in english['dimming'].roles]

    def test_a_language_gets_its_own_set_and_keeps_it(self):
        with using_language('de'):
            first = templates()
            second = templates()

        assert first is second
        assert first is not templates()

    def test_a_single_set_is_shared_within_one_language(self):
        assert templates() is templates()

    def test_the_templates_are_the_same_in_the_same_order_after_a_cache_reset(self):
        before = tuple(templates())
        function_templates._templates.cache_clear()

        assert tuple(templates()) == before

    def test_the_heating_template_leads_the_climate_group(self):
        """The order decides ties when devices are adopted: heating comes before the measurements."""
        order = list(templates())

        assert order.index('heating') < order.index('temperature') < order.index('humidity')

    def test_the_measurement_role_takes_the_data_type_of_its_sender(self):
        (value,) = templates()['measurement'].roles

        assert value.dpt == ''
        assert value.required


class TestDefaults:
    def test_a_role_is_an_optional_command_by_default(self):
        found = Role('a', 'Label', 0, '1.001')

        assert (found.required, found.direction) == (False, 'command')

    def test_a_template_has_version_1_and_an_area_scope_by_default(self):
        found = FunctionTemplate('t', 'Test', 1, (1,), 10, (role(),))

        assert (found.version, found.default_scope) == (1, 'area')

    def test_a_template_cannot_be_changed(self):
        found = templates()['switch']

        with pytest.raises(dataclasses.FrozenInstanceError):
            found.name = 'Other'


class TestBlockSize:
    @pytest.mark.parametrize('size', (10, 20, 30, 240))
    def test_blocks_of_ten_and_more_in_steps_of_ten_are_accepted(self, size):
        assert template(size=size).block_size == size

    @pytest.mark.parametrize('size', (0, 5, 9, 11, 15, 25, -10))
    def test_smaller_blocks_and_odd_sizes_are_refused(self, size):
        with refused() as caught:
            template(size=size)

        assert caught.value.args[0].source.startswith('Reserved blocks')


class TestRoleAssignment:
    def test_the_last_offset_of_the_block_is_accepted(self):
        assert template((role('a', 0), role('b', 9, required=False)), size=10)

    def test_the_first_offset_of_the_block_is_accepted(self):
        assert template((role('a', 0),))

    @pytest.mark.parametrize('offset', (10, 11, -1))
    def test_an_offset_outside_the_block_is_refused(self, offset):
        with refused() as caught:
            template((role('a', offset),))

        assert caught.value.args[0].source.startswith('Invalid role assignment')

    def test_the_offset_of_the_last_address_depends_on_the_block_size(self):
        assert template((role('a', 0), role('b', 19, required=False)), size=20)

    def test_two_roles_may_not_share_an_id(self):
        with refused() as caught:
            template((role('a', 0), role('a', 1, required=False)))

        assert caught.value.args[0].source.startswith('Invalid role assignment')

    def test_two_roles_may_not_share_an_offset(self):
        with refused() as caught:
            template((role('a', 0), role('b', 0, required=False)))

        assert caught.value.args[0].source.startswith('Invalid role assignment')

    def test_roles_with_different_ids_and_offsets_are_accepted(self):
        assert len(template((role('a', 0), role('b', 1, required=False), role('c', 2, required=False))).roles) == 3


class TestScopeTradeAndRoles:
    @pytest.mark.parametrize('scope', ('area', 'central'))
    def test_both_scopes_are_accepted(self, scope):
        assert template(scope=scope).default_scope == scope

    @pytest.mark.parametrize('scope', ('room', '', 'Area'))
    def test_another_scope_is_refused(self, scope):
        with refused() as caught:
            template(scope=scope)

        assert caught.value.args[0].source.startswith('Invalid scope')

    def test_the_trade_must_be_one_of_the_allowed_trades(self):
        assert template(trade=4, allowed=(1, 4)).trade == 4
        with refused() as caught:
            template(trade=2, allowed=(1, 4))

        assert caught.value.args[0].source.startswith('Invalid scope')

    def test_a_template_without_roles_is_refused(self):
        with refused() as caught:
            template(())

        assert caught.value.args[0].source.startswith('Invalid scope')

    def test_a_template_needs_a_required_role(self):
        with refused() as caught:
            template((role('a', 0, required=False),))

        assert caught.value.args[0].source.startswith('Invalid scope')

    def test_one_required_role_among_optional_roles_is_enough(self):
        assert template((role('a', 0, required=False), role('b', 1))).roles

    @pytest.mark.parametrize('direction', ('command', 'status'))
    def test_both_directions_are_accepted(self, direction):
        assert template((role(direction=direction),)).roles[0].direction == direction

    @pytest.mark.parametrize('direction', ('both', '', 'Command'))
    def test_another_direction_is_refused(self, direction):
        with refused() as caught:
            template((role(direction=direction),))

        assert caught.value.args[0].source.startswith('Invalid scope')

    def test_a_wrong_direction_of_an_optional_role_is_refused_too(self):
        with refused():
            template((role('a', 0), role('b', 1, required=False, direction='both')))


class TestTemplateCatalog:
    def test_the_catalog_lists_every_template_in_order(self):
        assert [entry['id'] for entry in template_catalog()] == list(ORDER)

    def test_an_entry_holds_the_fields_of_the_template_as_plain_data(self):
        entry = next(e for e in template_catalog() if e['id'] == 'central')

        assert set(entry) == {'id', 'name', 'trade', 'allowed_trades', 'block_size', 'roles', 'version',
                              'default_scope'}
        assert entry['allowed_trades'] == [0, 1, 2, 3, 4, 9]
        assert (entry['trade'], entry['block_size'], entry['version'], entry['default_scope']) == (0, 10, 1, 'central')

    def test_a_role_entry_holds_all_role_fields(self):
        entry = next(e for e in template_catalog() if e['id'] == 'switch')

        assert [set(r) for r in entry['roles']] == [{'id', 'label', 'offset', 'dpt', 'required', 'direction'}] * 2
        assert entry['roles'][1]['id'] == 'switch_status'
        assert (entry['roles'][1]['offset'], entry['roles'][1]['dpt'], entry['roles'][1]['required'],
                entry['roles'][1]['direction']) == (1, '1.001', False, 'status')

    def test_the_catalog_follows_the_language(self):
        with using_language('de'):
            german = template_catalog()

        assert german[0]['name'] != template_catalog()[0]['name']
        assert translated(german[0]['name'])

    def test_changing_the_catalog_does_not_change_the_templates(self):
        template_catalog()[0]['roles'].clear()
        template_catalog()[0]['allowed_trades'].append(99)

        assert len(templates()['switch'].roles) == 2
        assert templates()['switch'].allowed_trades == (1, 4)
