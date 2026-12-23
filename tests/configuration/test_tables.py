"""Rebuild of the communication tables from a reading, with the formatter of the mask.

The decoder of a reading is replaced by `activation_of` (the real activation resolution over given device values),
except in `TestActivation`. The byte layouts of the formatters are tested in `test_memory_formats.py` and
`test_property_formats.py`. `rebuild` calls the public `apply_table_configuration`, whose wrapper keeps the translated
refusal text of its cause. The wrapper has its own tests.
"""
import copy
from collections import namedtuple
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from configuration.activation_xml import choose, extra_object_ref, memory, obj, oid, otherwise, parameter, reference
from configuration.activation_xml import rid, selectors, static_of, when
from configuration.conftest import ALL_ON, APP, SEGMENT, flags, make_app, refused, translated
from configuration.table_snapshots import (B_DESCRIPTORS, B_LINKS, G1, G2, G3, OWN, SOURCE, absolute_block,
                                           activation_of, block_bytes, hexed, memory_reading, property_reading,
                                           relative_segment, split_reading, system_b_reading)
from knxplain import i18n
from knxplain.configuration import tables
from knxplain.configuration.activation_resolution import CONFLICT, DEFAULT, DEVICE, LINK, REQUEST, Activation
from knxplain.configuration.table_formats import TableBytes, TableCapacityError, formatter_for
from knxplain.configuration.tables import (CommunicationSecurityError, TableConfigurationError,
                                           apply_table_configuration, refuse_secure_group_links,
                                           refuse_unsupported_communication, secure_group_addresses,
                                           unsupported_communication_features)

SWITCH = obj(1) + choose(1, when(1, obj(2)), otherwise(obj(3)))
MEMORY_SELECTOR = static_of(['E'], [parameter(1, 'E', inner=memory(offset=1))], [reference(1)])
PLAIN_SELECTOR = selectors(1, kind='B')
# Selector 0 activates the objects 1 and 3, selector 1 the objects 1 and 2 (object 1 is always active).
OFF, ON = {rid(1): '0'}, {rid(1): '1'}
EVERYTHING = flags(*ALL_ON)
Rebuilt = namedtuple('Rebuilt', 'segments table_segments tables group overlays changes')


@pytest.fixture
def activation(monkeypatch):
    """Install the activation of `app` from the device values `known` (default: selector 0)."""
    def install(app, known=OFF):
        fake = activation_of(app, known)
        install.calls = []

        def recording(*args):
            install.calls.append(args)
            return fake(*args)
        monkeypatch.setattr(tables, '_activation', recording)
    return install


def secure_app(**parts):
    return make_app(program='IsSecureEnabled="true"', **parts)


def security(state):
    return {'security_mode': {'state': state}}


def system_b(selector=MEMORY_SELECTOR, dynamic=SWITCH, mask='MV-07B0', objects=(1, 2, 3), **parts):
    parts.setdefault('tables', '')
    return make_app(mask, objects, static=selector, dynamic=dynamic, **parts)


def rebuild(app, snapshot, segments, links, changes=None, values=OFF):
    configuration = {'links': [list(link) for link in links], 'flags': changes or {}}
    return Rebuilt(*tables.apply_table_configuration(app, snapshot, segments, configuration, values))


def reread(app, result):
    """The associations of a rebuilt System B result, read back with the formatter of the mask."""
    def part(body, width):
        return (len(body) // width).to_bytes(2, 'big') + body
    group = result.group
    raw = TableBytes(part(bytes.fromhex(result.tables['address_hex']), 2),
                     part(bytes.fromhex(result.tables['association_hex']), 2),
                     part(bytes.fromhex(group['data_hex']), 2))
    return formatter_for(app).parse(app, raw)


class TestUnsupportedCommunicationFeatures:
    def test_a_plain_application_has_no_unsupported_feature(self):
        assert unsupported_communication_features(make_app()) == []

    @pytest.mark.parametrize('snapshot', [None, {}, {'security_mode': None}, security('on'), security('unknown'),
                                          security('off ')])
    def test_a_secure_product_is_unsupported_unless_the_reading_proves_security_off(self, snapshot):
        assert unsupported_communication_features(secure_app(), snapshot) == ['KNX Data Secure']

    def test_security_off_in_the_reading_makes_a_secure_product_supported(self):
        assert unsupported_communication_features(secure_app(), security('off')) == []

    def test_the_security_state_does_not_matter_for_a_product_without_secure(self):
        assert unsupported_communication_features(make_app(), security('on')) == []

    @pytest.mark.parametrize('mask', ['MV-0020', 'MV-27B0'])
    def test_an_rf_multi_product_is_unsupported_on_every_medium(self, mask):
        app = make_app(mask)
        app.rf_multi_device = True

        assert unsupported_communication_features(app) == ['KNX RF Multi']

    def test_an_rf_medium_without_product_information_is_unsupported(self):
        app = make_app('MV-27B0')

        reasons = unsupported_communication_features(app)

        assert len(reasons) == 1 and translated(reasons[0])

    @pytest.mark.parametrize(('mask', 'rf_multi'), [('MV-27B0', False), ('MV-0020', None), ('MV-9999', None)])
    def test_no_rf_multi_is_assumed_without_proof(self, mask, rf_multi):
        app = make_app(mask)
        app.rf_multi_device = rf_multi

        assert unsupported_communication_features(app) == []

    def test_a_mask_without_medium_is_no_rf_medium(self):
        app = make_app()
        app.mask_definition = ElementTree.fromstring('<MaskVersion/>')

        assert unsupported_communication_features(app) == []

    def test_secure_is_named_before_rf_multi(self):
        app = secure_app()
        app.rf_multi_device = True

        assert unsupported_communication_features(app) == ['KNX Data Secure', 'KNX RF Multi']


def refusal_values(app, snapshot=None):
    with refused(CommunicationSecurityError) as caught:
        refuse_unsupported_communication(app, snapshot)
    return caught.value.args[0].values


class TestRefuseUnsupportedCommunication:
    def test_a_supported_application_is_not_refused(self):
        assert refuse_unsupported_communication(make_app()) is None

    def test_a_secure_product_with_security_off_is_not_refused(self):
        assert refuse_unsupported_communication(secure_app(), security('off')) is None

    def test_the_refusal_is_a_table_configuration_error_with_a_code(self):
        with refused(CommunicationSecurityError) as caught:
            refuse_unsupported_communication(secure_app())

        assert isinstance(caught.value, TableConfigurationError)
        assert caught.value.code == 'communication_security_not_supported'

    def test_one_reason_uses_the_singular_text_for_both_names(self):
        values = refusal_values(secure_app())

        assert (values['unsupported'].values['first'], values['unsupported'].values['second']) == ('KNX Data Secure',
                                                                                                    'KNX Data Secure')
        assert translated(values['unsupported'])

    def test_two_reasons_use_the_plural_text_with_both_names(self):
        app = secure_app()
        app.rf_multi_device = True

        unsupported = refusal_values(app)['unsupported']
        single = refusal_values(secure_app())['unsupported']

        assert (unsupported.values['first'], unsupported.values['second']) == ('KNX Data Secure', 'KNX RF Multi')
        assert translated(unsupported) and unsupported.values['count'] == 2 and single.values['count'] == 1
        assert unsupported.source != single.source

    def test_an_rf_multi_product_gets_no_security_detail(self):
        app = make_app()
        app.rf_multi_device = True

        values = refusal_values(app)

        assert values['detail'] == '' and values['unsupported'].values['first'] == 'KNX RF Multi'

    @pytest.mark.parametrize('snapshot', [None, {}, security('unknown')])
    def test_a_secure_product_without_proof_gets_the_unknown_state_detail(self, snapshot):
        detail = tables._security_detail(snapshot)

        assert translated(detail) and 'unknown' in detail.source

    def test_a_switched_on_security_mode_gets_its_own_detail(self):
        detail = tables._security_detail(security('on'))

        assert translated(detail) and 'unknown' not in detail.source and 'active' in detail.source

    def test_the_refusal_names_the_detail_of_the_security_state_of_the_reading(self):
        on = refusal_values(secure_app(), security('on'))['detail']
        unknown = refusal_values(secure_app(), security('unknown'))['detail']

        with i18n.using_language('de'):
            expected = ' ' + str(tables._security_detail(security('on')))
        assert on != unknown and on == expected

    @pytest.mark.parametrize('state', ['on', 'unknown'])
    def test_the_detail_is_separated_by_a_space_and_translated(self, state):
        with i18n.using_language('de'):
            detail = refusal_values(secure_app(), security(state))['detail']

        assert detail.startswith(' ') and detail.strip() in set(i18n.catalog('de').values())


class TestSecureGroupAddresses:
    def test_only_groups_marked_data_secure_are_returned(self):
        groups = {G1: {'data_secure': True}, G2: {'data_secure': False}, G3: {}, '1/0/4': {'secure': True}}

        assert secure_group_addresses(groups) == {G1}

    def test_no_group_addresses_have_no_secure_group(self):
        assert secure_group_addresses({}) == set()


class TestRefuseSecureGroupLinks:
    def test_a_device_without_secure_may_link_secure_groups(self):
        assert refuse_secure_group_links(make_app(), [(1, G1)], {G1}) is None

    def test_a_secure_device_linked_to_non_secure_groups_is_not_refused(self):
        assert refuse_secure_group_links(secure_app(), [(1, G1), (2, G2)], {G3}) is None

    def test_a_secure_device_without_links_is_not_refused(self):
        assert refuse_secure_group_links(secure_app(), [], {G1}) is None

    def test_the_marked_groups_are_named_once_in_order(self):
        links = [(1, G2), (2, G2), (3, G1), (1, G3)]

        with refused(CommunicationSecurityError) as caught:
            refuse_secure_group_links(secure_app(), links, {G1, G2})

        assert caught.value.args[0].values == {'addresses': f'{G1}, {G2}'}
        assert isinstance(caught.value, TableConfigurationError)

    def test_the_group_of_the_link_counts_not_the_object_number(self):
        with refused(CommunicationSecurityError):
            refuse_secure_group_links(secure_app(), [(5, G1)], {G1, 5})

        assert refuse_secure_group_links(secure_app(), [(5, G1)], {5}) is None


class TestApplyTableConfigurationWrapper:
    def test_secure_is_refused_before_the_configuration_is_read(self):
        with pytest.raises(CommunicationSecurityError):
            apply_table_configuration(secure_app(), {}, [], 'garbage', {})

    def test_an_rf_multi_product_is_refused_before_the_configuration_is_read(self):
        app = make_app()
        app.rf_multi_device = True

        with pytest.raises(CommunicationSecurityError):
            apply_table_configuration(app, {}, [], 'garbage', {})

    def test_the_result_of_the_rebuild_is_returned(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        configuration = {'links': [list(link) for link in B_LINKS], 'flags': {}}

        result = apply_table_configuration(app, snapshot, segments, configuration, OFF)

        assert len(result) == 6 and result[2]['links'] == [list(link) for link in B_LINKS]

    def test_a_refusal_becomes_a_table_configuration_error_with_its_cause(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        with refused(TableConfigurationError) as caught:
            apply_table_configuration(app, snapshot, segments, {'links': []}, OFF)

        assert isinstance(caught.value.__cause__, ValueError) and translated(caught.value.__cause__.args[0])
        assert caught.value.args[0] is caught.value.__cause__.args[0]

    def test_a_mask_without_formatter_is_a_table_configuration_error(self):
        app = make_app('MV-091A')

        with refused(TableConfigurationError):
            apply_table_configuration(app, {}, [], {'links': [], 'flags': {}}, {})

    def test_a_capacity_error_keeps_its_class_and_text(self, activation):
        app = system_b(tables='<AddressTable CodeSegment="x" MaxEntries="2"/>')
        activation(app)
        snapshot, segments = system_b_reading()
        links = [(1, G1), (1, G2), (1, G3), (3, G2)]

        with refused(TableCapacityError) as caught:
            apply_table_configuration(app, snapshot, segments, {'links': [list(x) for x in links], 'flags': {}}, OFF)

        assert not isinstance(caught.value, TableConfigurationError)


class TestConfigurationShape:
    @pytest.fixture
    def device(self, activation):
        app = system_b()
        activation(app)
        return (app, *system_b_reading())

    @pytest.mark.parametrize('configuration', [
        lambda: [], lambda: None, lambda: ('links', 'flags'), lambda: {'links': []}, lambda: {'flags': {}},
        lambda: {'links': [], 'flags': {}, 'extra': 1}, lambda: {}])
    def test_a_configuration_needs_exactly_links_and_flags(self, device, configuration):
        app, snapshot, segments = device

        with refused():
            tables._apply_configuration(app, snapshot, segments, configuration(), OFF)

    def test_a_subclass_of_dict_is_no_configuration(self, device):
        from collections import OrderedDict
        app, snapshot, segments = device

        with refused():
            tables._apply_configuration(app, snapshot, segments, OrderedDict(links=[], flags={}), OFF)

    @pytest.mark.parametrize('configuration', [lambda: {'links': (), 'flags': {}}, lambda: {'links': [], 'flags': []},
                                               lambda: {'links': {}, 'flags': {}}])
    def test_links_must_be_a_list_and_flags_a_dict(self, device, configuration):
        app, snapshot, segments = device

        with refused():
            tables._apply_configuration(app, snapshot, segments, configuration(), OFF)

    def source_of(self, device, configuration):
        app, snapshot, segments = device
        with refused() as caught:
            tables._apply_configuration(app, snapshot, segments, configuration, OFF)
        return caught.value.args[0].source

    def test_4096_links_exceed_the_budget_but_4095_do_not(self, device):
        def rows(count):
            return {'links': [[9, G1]] * count, 'flags': {}}

        assert self.source_of(device, rows(4096)) != self.source_of(device, rows(4095))

    def test_4096_flags_exceed_the_budget_but_4095_do_not(self, device):
        def rows(count):
            return {'links': [], 'flags': {str(n): {} for n in range(count)}}

        assert self.source_of(device, rows(4096)) != self.source_of(device, rows(4095))

    def test_the_budget_of_links_and_flags_has_one_text(self, device):
        assert (self.source_of(device, {'links': [[9, G1]] * 4096, 'flags': {}})
                == self.source_of(device, {'links': [], 'flags': {str(n): {} for n in range(4096)}}))

    def test_a_mask_without_formatter_is_refused(self):
        app = make_app('MV-091A')

        with refused():
            tables._apply_configuration(app, {}, [], {'links': [], 'flags': {}}, {})


class TestFlagChanges:
    def test_a_valid_change_is_keyed_by_the_object_number(self):
        assert tables._flag_changes({'2': EVERYTHING}, range(1, 4), set()) == {2: EVERYTHING}

    def test_no_flags_give_no_change(self):
        assert tables._flag_changes({}, range(1, 4), set()) == {}

    @pytest.mark.parametrize('key', [2, 2.0, None, '', '02', ' 2', '2 ', '+2', '-2', '²', '٢', '2.0', '1e0', '4', '0',
                                     'x'])
    def test_the_target_must_be_a_canonical_object_number_of_the_application(self, key):
        with refused():
            tables._flag_changes({key: EVERYTHING}, range(1, 4), set())

    @pytest.mark.parametrize(('key', 'accepted'), [('1', True), ('3', True), ('0', False), ('4', False)])
    def test_the_range_of_object_numbers_is_closed_at_both_ends(self, key, accepted):
        def change():
            return tables._flag_changes({key: EVERYTHING}, range(1, 4), set())

        if accepted:
            assert change() == {int(key): EVERYTHING}
        else:
            with refused():
                change()

    def test_object_zero_is_a_valid_target_of_a_memory_format(self):
        assert tables._flag_changes({'0': EVERYTHING}, range(0, 3), set()) == {0: EVERYTHING}

    def test_an_undecided_object_needs_its_activation_context(self):
        with refused():
            tables._flag_changes({'2': EVERYTHING}, range(1, 4), {2})

    def test_other_undecided_objects_do_not_matter(self):
        assert tables._flag_changes({'2': EVERYTHING}, range(1, 4), {1, 3}) == {2: EVERYTHING}

    @pytest.mark.parametrize('requested', [
        lambda: None, lambda: [], lambda: dict(EVERYTHING, extra=True), lambda: {'communication': True},
        lambda: {k: 1 for k in EVERYTHING}, lambda: {k: 'true' for k in EVERYTHING},
        lambda: {k: None for k in EVERYTHING},
        lambda: {}, lambda: {**{k: True for k in list(EVERYTHING)[:5]}, 'bogus': True}])
    def test_the_six_flags_must_be_explicit_booleans(self, requested):
        with refused():
            tables._flag_changes({'2': requested()}, range(1, 4), set())

    def test_a_single_wrong_flag_value_is_enough_to_refuse(self):
        wrong = dict(EVERYTHING, update=0)

        with refused():
            tables._flag_changes({'2': wrong}, range(1, 4), set())

    def test_the_object_check_comes_before_the_flag_check(self):
        with refused() as caught:
            tables._flag_changes({'9': None}, range(1, 4), set())

        assert 'object' in caught.value.args[0].source

    def test_the_context_check_comes_before_the_flag_check(self):
        with refused() as caught:
            tables._flag_changes({'2': None}, range(1, 4), {2})

        assert 'context' in caught.value.args[0].source


class TestLinkPairs:
    def pairs(self, links, numbers=range(1, 4), active=frozenset({1, 2, 3}), unknown=frozenset(), previous=frozenset()):
        return tables._link_pairs(links, numbers, active, unknown, previous)

    def test_valid_links_become_object_and_raw_address_in_order(self):
        assert self.pairs([[2, G3], [1, G1]]) == [(2, 0x0803), (1, 0x0801)]

    def test_no_links_give_no_pairs(self):
        assert self.pairs([]) == []

    @pytest.mark.parametrize('row', [
        lambda: (1, G1), lambda: [1], lambda: [1, G1, 1], lambda: [], lambda: ['1', G1], lambda: [True, G1],
        lambda: [1.0, G1], lambda: [0, G1], lambda: [4, G1], lambda: [-1, G1]])
    def test_a_link_is_a_pair_of_an_object_number_of_the_application_and_a_group(self, row):
        with refused():
            self.pairs([row()])

    @pytest.mark.parametrize(('number', 'accepted'), [(1, True), (3, True), (0, False), (4, False)])
    def test_the_object_numbers_of_the_format_are_the_valid_ones(self, number, accepted):
        def pair():
            return self.pairs([[number, G1]], active={0, 1, 2, 3, 4})

        if accepted:
            assert pair() == [(number, 0x0801)]
        else:
            with refused():
                pair()

    def test_the_first_object_of_a_memory_format_is_zero(self):
        assert self.pairs([[0, G1]], numbers=range(0, 3), active={0}) == [(0, 0x0801)]

    def test_an_inactive_object_takes_no_link(self):
        with refused():
            self.pairs([[2, G1]], active={1, 3})

    def test_a_new_link_of_an_undecided_object_is_refused(self):
        with refused():
            self.pairs([[2, G1]], active={1, 3}, unknown={2})

    def test_a_captured_link_of_an_undecided_object_is_kept(self):
        assert self.pairs([[2, G1]], active={1, 3}, unknown={2}, previous={(2, G1)}) == [(2, 0x0801)]

    def test_a_captured_link_of_another_object_does_not_unlock_the_object(self):
        with refused():
            self.pairs([[2, G1]], active={1, 3}, unknown={2}, previous={(1, G1), (2, G2)})

    def test_a_captured_link_of_an_inactive_object_is_still_refused(self):
        with refused():
            self.pairs([[2, G1]], active={1, 3}, previous={(2, G1)})

    @pytest.mark.parametrize('group', ['0/0/0', '01/0/1', '1/00/1', '1/0/01', '32/0/1', '1/8/1', '1/0/256', ' 1/0/1'])
    def test_a_group_address_must_be_canonical_and_not_zero(self, group):
        with refused():
            self.pairs([[1, group]])

    @pytest.mark.parametrize('group', ['1/2', '1/2/3/4', 'a/b/c', '', '1//2', '1/-0/2'])
    def test_a_group_address_of_another_form_is_refused_with_a_translated_text(self, group):
        with refused():
            self.pairs([[1, group]])

    @pytest.mark.parametrize('group', [5, None, 1.5, True, ('1', '0', '1')], ids=repr)
    def test_a_group_address_that_is_no_text_is_refused_as_noncanonical(self, group):
        with refused() as caught:
            self.pairs([[1, group]])

        assert caught.value.args[0].source == 'Noncanonical group address'

    def test_group_address_zero_is_refused_with_a_translated_text(self):
        with refused():
            self.pairs([[1, '0/0/0']])

    def test_a_noncanonical_spelling_is_refused_with_a_translated_text(self):
        with refused():
            self.pairs([[1, '1/0/01']])

    @pytest.mark.parametrize('group', ['0/0/1', '31/7/255'])
    def test_the_outermost_group_addresses_are_accepted(self, group):
        assert len(self.pairs([[1, group]])) == 1

    def test_the_same_link_twice_is_refused(self):
        with refused():
            self.pairs([[1, G1], [2, G1], [1, G1]])

    def test_the_same_group_on_two_objects_and_two_groups_on_one_object_are_no_duplicates(self):
        assert self.pairs([[1, G1], [2, G1], [1, G2]]) == [(1, 0x0801), (2, 0x0801), (1, 0x0802)]


class TestRequireExplicitFlags:
    def captured(self, communication):
        objects = [SimpleNamespace(flags={'communication': value}) for value in communication]
        return SimpleNamespace(objects=objects)

    def test_a_newly_active_object_without_captured_communication_flag_needs_flags(self):
        with refused():
            tables._require_explicit_flags(self.captured([False, False, False]), {1, 2}, {1}, {})

    def test_explicit_flags_for_the_object_allow_it(self):
        tables._require_explicit_flags(self.captured([False, False, False]), {1, 2}, {1}, {2: EVERYTHING})

    def test_a_captured_communication_flag_allows_it(self):
        tables._require_explicit_flags(self.captured([False, False, True]), {1, 2}, {1}, {})

    def test_an_object_that_was_active_before_needs_no_flags(self):
        tables._require_explicit_flags(self.captured([False, False, False]), {1, 2}, {1, 2}, {})

    def test_an_object_beyond_the_captured_table_needs_no_flags(self):
        tables._require_explicit_flags(self.captured([False, False]), {2}, set(), {})

    def test_the_last_captured_object_is_checked(self):
        with refused():
            tables._require_explicit_flags(self.captured([False, False]), {1}, set(), {})

    def test_every_object_is_checked_not_only_the_first(self):
        with refused():
            tables._require_explicit_flags(self.captured([False, True, False, False]), {1, 3}, set(), {1: EVERYTHING})


class TestSmallHelpers:
    def test_the_last_object_number_ends_the_written_table(self):
        assert tables._object_count(make_app(objects=(1, 5, 3))) == 5

    def test_an_application_without_objects_has_the_count_zero(self):
        assert tables._object_count(make_app()) == 0

    def test_references_without_a_number_do_not_count(self):
        app = SimpleNamespace(object_refs=lambda: {'a': SimpleNamespace(number=None), 'b': SimpleNamespace(number=2)})

        assert tables._object_count(app) == 2

    def test_only_active_references_with_a_number_are_active_refs(self):
        refs = {'a': SimpleNamespace(number=1), 'b': SimpleNamespace(number=2), 'c': SimpleNamespace(number=None),
                'd': SimpleNamespace(number=4), 'e': SimpleNamespace(number=5)}
        app = SimpleNamespace(object_ref=refs.get)
        resolved = SimpleNamespace(refs={'a': True, 'b': False, 'c': True, 'd': None, 'e': True})

        assert tables._active_refs(app, resolved) == {1: 'a', 5: 'e'}

    @pytest.mark.parametrize(('number', 'active'), [(1, True), (2, False), (3, False)])
    def test_a_captured_object_is_active_when_the_device_shows_it_active(self, number, active):
        captured = SimpleNamespace(objects=[SimpleNamespace(active=False), SimpleNamespace(active=True),
                                            SimpleNamespace(active=False)])

        assert tables._captured_active(captured, number) is active

    def test_an_object_beyond_the_captured_table_is_not_active(self):
        captured = SimpleNamespace(objects=[SimpleNamespace(active=True)])

        assert tables._captured_active(captured, 1) is False

    def test_a_linked_undecided_object_that_the_capture_shows_active_takes_flag_changes(self):
        captured = SimpleNamespace(objects=[SimpleNamespace(active=True)] * 5)
        snapshot = {'tables': {'links': [[1, G1], [2, G1], [4, G1]]}}

        assert tables._linked_active(snapshot, captured, {2, 3, 4, 7}) == {2, 4}

    def test_a_linked_undecided_object_that_the_capture_shows_inactive_stays_locked(self):
        captured = SimpleNamespace(objects=[SimpleNamespace(active=False), SimpleNamespace(active=False),
                                            SimpleNamespace(active=True)])

        assert tables._linked_active({'tables': {'links': [[1, G1], [2, G1]]}}, captured, {1, 2}) == {2}

    def test_without_links_nothing_is_unlocked(self):
        captured = SimpleNamespace(objects=[SimpleNamespace(active=True)] * 3)

        assert tables._linked_active({'tables': {}}, captured, {1, 2}) == set()

    def test_the_change_record_copies_links_and_flags(self):
        configuration = {'links': [[1, G1]], 'flags': {'1': dict(EVERYTHING)}}

        record = tables._record(configuration, {3, 1})
        configuration['links'][0][1] = G2
        configuration['flags']['1']['read'] = False

        assert record == {'kind': 'communication_table_rebuild', 'target': ['tables', 1, 2, 3], 'links': [[1, G1]],
                          'flags': {'1': EVERYTHING}, 'active_objects': [1, 3]}

    def test_the_change_record_names_warnings_only_when_there_are_some(self):
        record = tables._record({'links': [], 'flags': {}}, set(), ['w', 'x'])

        assert record['warnings'] == ['w', 'x'] and 'warnings' not in tables._record({'links': [], 'flags': {}}, set())

    def test_a_promotion_moves_the_sending_state_to_the_first_kept_link_of_the_object(self):
        sending = {(0x801, 1): True, (0x802, 1): False, (0x803, 1): False, (0x802, 2): True}
        pairs = [(1, 0x802), (1, 0x803), (2, 0x802)]

        assert tables._promoted(sending, pairs) == {(0x801, 1): True, (0x802, 1): True, (0x803, 1): False,
                                                    (0x802, 2): True}

    def test_the_first_kept_link_is_taken_in_table_order(self):
        sending = {(0x801, 1): True, (0x803, 1): False, (0x802, 1): False}

        assert tables._promoted(sending, [(1, 0x802), (1, 0x803)])[(0x803, 1)] is True

    def test_a_link_of_another_object_on_the_same_address_is_no_promotion_candidate(self):
        sending = {(0x801, 1): True, (0x802, 2): False}

        assert tables._promoted(sending, [(2, 0x802)]) == {(0x801, 1): True, (0x802, 2): False}

    def test_an_object_without_kept_link_promotes_nothing(self):
        sending = {(0x801, 1): True, (0x802, 1): False}

        assert tables._promoted(sending, [(2, 0x802)]) == sending

    def test_a_sending_link_that_stays_promotes_nothing(self):
        sending = {(0x801, 1): True, (0x802, 1): False}

        assert tables._promoted(sending, [(1, 0x801), (1, 0x802)]) == sending

    def test_a_non_sending_link_that_goes_promotes_nothing(self):
        sending = {(0x801, 1): True, (0x802, 1): False}

        assert tables._promoted(sending, [(1, 0x801)]) == sending

    def test_the_promotion_does_not_change_its_input(self):
        sending = {(0x801, 1): True, (0x802, 1): False}

        tables._promoted(sending, [(1, 0x802)])

        assert sending == {(0x801, 1): True, (0x802, 1): False}

    @pytest.mark.parametrize(('index', 'known'), [(0, True), (1, True), (2, False), (-1, False)])
    def test_only_associations_with_an_address_of_the_table_count_as_captured_sending(self, index, known):
        captured = SimpleNamespace(addresses=(0x801, 0x802), associations=((index, 4, True),))

        assert tables._captured_sending(captured) == ({(captured.addresses[index], 4): True} if known else {})

    def test_the_sending_state_of_an_address_object_pair_is_the_or_of_its_entries(self):
        captured = SimpleNamespace(addresses=(0x801,), associations=((0, 1, False), (0, 1, True), (0, 2, False),
                                                                      (0, 2, False)))

        assert tables._captured_sending(captured) == {(0x801, 1): True, (0x801, 2): False}


class TestSystemBRebuild:
    def test_a_new_listener_link_is_added_behind_the_sending_entries(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, [*B_LINKS, (1, G3)])

        assert result.tables['address_hex'] == hexed('0801', '0802', '0803').hex()
        assert result.tables['association_hex'] == hexed('0101', '0203', '0201', '0301').hex()
        assert result.tables['links'] == [[1, G1], [1, G2], [1, G3], [3, G2]]
        assert [s['data_hex'] for s in result.segments] == [
            hexed('0003', '0801', '0802', '0803').hex(), hexed('0004', '0101', '0203', '0201', '0301').hex(),
            hexed('0003', '9f00', '0000', 'df00', 'ffff').hex()]

    def test_objects_take_priority_and_size_from_the_product_and_flags_from_the_capture(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, B_LINKS)

        assert result.group['data_hex'] == hexed('9f00', '0000', 'df00').hex()

    def test_the_group_object_table_gets_count_data_and_checksum(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        group = rebuild(app, snapshot, segments, B_LINKS).group

        assert group['count'] == 3 and group['data_hex'] == hexed('9f00', '0000', 'df00').hex()
        assert group['sha256'] == tables.hashlib.sha256(bytes.fromhex(group['data_hex'])).hexdigest()
        assert (group['object_index'], group['property_id']) == (3, 23)

    def test_the_captured_sending_state_of_kept_links_stays(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        read = reread(app, rebuild(app, snapshot, segments, [*B_LINKS, (1, G3)]))

        assert read.associations == ((0, 1, True), (1, 3, True), (1, 1, False), (2, 1, False))

    def test_removing_the_sending_link_promotes_the_first_kept_link(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, [(1, G2), (3, G2)])

        assert reread(app, result).associations == ((0, 1, True), (0, 3, True))
        assert result.tables['address_hex'] == '0802'

    def test_a_new_link_of_an_active_object_without_sending_link_sends(self, activation):
        app = system_b()
        activation(app, ON)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, [(1, G1), (2, G3)], {'2': EVERYTHING}, ON)

        assert reread(app, result).associations == ((0, 1, True), (1, 2, True))

    def test_a_requested_activation_changes_the_active_objects_and_their_descriptors(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, [(1, G1), (2, G3)], {'2': EVERYTHING}, ON)

        assert result.changes[0]['active_objects'] == [1, 2]
        assert result.group['data_hex'] == hexed('9f00', 'ff00', 'd808').hex()

    def test_the_links_of_a_deactivated_object_must_go(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        with refused():
            rebuild(app, snapshot, segments, [(1, G1), (3, G2), (2, G3)], {'2': EVERYTHING}, ON)

    def test_a_requested_activation_needs_explicit_flags_for_an_object_that_was_off(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        with refused():
            rebuild(app, snapshot, segments, [(1, G1)], {}, ON)

    def test_an_object_without_a_link_of_the_project_is_dropped_from_the_tables(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, [(1, G1)])

        assert result.tables['links'] == [[1, G1]] and result.tables['address_hex'] == '0801'

    def test_a_flag_change_of_an_active_object_is_written(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        wanted = dict(EVERYTHING, update=False)

        result = rebuild(app, snapshot, segments, B_LINKS, {'1': wanted})

        assert result.group['data_hex'].startswith('7f00')
        assert result.changes[0]['flags'] == {'1': wanted}

    def test_the_change_record_holds_links_flags_and_active_objects(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        record = rebuild(app, snapshot, segments, B_LINKS).changes

        assert record == [{'kind': 'communication_table_rebuild', 'target': ['tables', 1, 2, 3],
                           'links': [list(link) for link in B_LINKS], 'flags': {}, 'active_objects': [1, 3]}]

    def test_the_capture_and_the_given_segments_stay_unchanged(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        before = copy.deepcopy((snapshot, segments))

        rebuild(app, snapshot, segments, [(1, G1), (3, G2), (1, G3)])

        assert (snapshot, segments) == before

    def test_the_table_segments_are_copied_from_the_reading(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        snapshot['table_segments'] = [{'id': 'x', 'data_hex': '00'}]

        result = rebuild(app, snapshot, segments, B_LINKS)

        assert result.table_segments == snapshot['table_segments']
        assert result.table_segments[0] is not snapshot['table_segments'][0]

    def test_the_overlays_hold_each_table_with_a_full_write_mask(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, [*B_LINKS, (1, G3)])

        assert [(o['object_index'], o['size']) for o in result.overlays] == [(1, 8), (2, 10), (3, 10)]
        for overlay, segment in zip(result.overlays, result.segments):
            assert overlay['data_hex'] == segment['data_hex'] and overlay['sha256'] == segment['sha256']
            assert overlay['write_mask_hex'] == 'ff' * overlay['size']
            assert overlay['source'] == 'explicit_communication_configuration'

    def test_only_the_data_of_the_relative_segments_of_the_tables_is_replaced(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        other = {'id': 'other', 'kind': 'relative', 'object_index': 4, 'offset': 0, 'size': 1, 'data_hex': '07'}
        absolute = {'id': 'abs', 'kind': 'absolute', 'object_index': 1, 'size': 1, 'data_hex': '07'}

        result = rebuild(app, snapshot, [*segments, other, absolute], B_LINKS)

        assert result.segments[3:] == [other, absolute]
        assert [set(s) for s in result.segments[:3]] == [set(s) for s in segments[:3]]

    def test_without_captured_relative_segments_the_overlays_still_hold_the_tables(self, activation):
        app = system_b()
        activation(app)
        snapshot, _ = system_b_reading()

        result = rebuild(app, snapshot, [], [*B_LINKS, (1, G3)])

        assert result.segments == []
        assert [o['data_hex'] for o in result.overlays] == [hexed('0003', '0801', '0802', '0803').hex(),
                                                            hexed('0004', '0101', '0203', '0201', '0301').hex(),
                                                            hexed('0003', '9f00', '0000', 'df00').hex()]

    def test_the_new_tables_are_written_into_the_free_allocation_and_the_rest_stays(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(free=b'\xff' * 6)

        result = rebuild(app, snapshot, segments, [*B_LINKS, (1, G3)])

        assert result.segments[0]['data_hex'] == hexed('0003', '0801', '0802', '0803', 'ffff', 'ffff').hex()
        assert result.segments[1]['data_hex'] == hexed('0004', '0101', '0203', '0201', '0301', 'ffff', 'ffff').hex()

    def test_a_table_that_needs_more_than_the_allocation_grows_it(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(free=b'')

        result = rebuild(app, snapshot, segments, [*B_LINKS, (1, G3), (3, G3)])

        assert result.segments[1]['data_hex'] == hexed('0005', '0101', '0203', '0201', '0301', '0303').hex()

    def test_more_objects_than_captured_extend_the_group_object_table(self, activation):
        app = system_b(objects=(1, 2, 3, 4))
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, B_LINKS)

        assert result.group['count'] == 4 and len(bytes.fromhex(result.group['data_hex'])) == 8

    def test_fewer_objects_than_captured_shorten_the_group_object_table(self, activation):
        app = system_b(objects=(1, 2))
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, [(1, G1)])

        assert result.group['count'] == 2 and len(bytes.fromhex(result.group['data_hex'])) == 4

    def test_a_longer_object_table_overlays_the_old_allocation(self, activation):
        app = system_b(objects=(1, 2, 3, 4))
        activation(app)
        snapshot, segments = system_b_reading(free=b'\xff' * 4)

        result = rebuild(app, snapshot, segments, B_LINKS)

        assert result.segments[2]['data_hex'].startswith(hexed('0004', '9f00', '0000', 'df00').hex())
        assert result.segments[2]['size'] == 12

    def test_four_byte_associations_are_written_as_words(self, activation):
        app = system_b()
        activation(app)
        association = hexed('0001', '0001', '0002', '0003', '0002', '0001')
        snapshot, segments = system_b_reading(association=association, layout='property')

        result = rebuild(app, snapshot, segments, [*B_LINKS, (1, G3)])

        assert result.tables['association_hex'] == hexed('0001', '0001', '0002', '0003', '0002', '0001', '0003',
                                                         '0001').hex()
        assert result.tables['layout'] == 'property'

    def test_an_association_that_does_not_fit_two_bytes_is_refused(self, activation):
        app = system_b(tables='')
        activation(app)
        snapshot, segments = system_b_reading()
        links = [(1, f'1/0/{n}') for n in range(1, 256)] + [(3, '1/1/0')]

        with refused(TableCapacityError):
            rebuild(app, snapshot, segments, links)

    def test_more_addresses_than_the_application_holds_are_refused(self, activation):
        app = system_b(tables='<AddressTable CodeSegment="x" MaxEntries="2"/>')
        activation(app)
        snapshot, segments = system_b_reading()

        with refused(TableCapacityError):
            rebuild(app, snapshot, segments, [*B_LINKS, (1, G3)])

    def test_the_size_warning_of_the_formatter_reaches_the_change_record(self, activation):
        app = make_app('MV-07B0', ((1, '15 Bytes'), 2, 3), static=MEMORY_SELECTOR, dynamic=SWITCH, tables='')
        activation(app)
        snapshot, segments = system_b_reading()

        record = rebuild(app, snapshot, segments, B_LINKS).changes[0]

        assert len(record['warnings']) == 1 and translated(record['warnings'][0])

    def test_without_a_warning_the_record_has_no_warning_key(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        assert 'warnings' not in rebuild(app, snapshot, segments, B_LINKS).changes[0]


def plain_device(descriptors=B_DESCRIPTORS, **parts):
    """System B with a selector that no memory location holds: link evidence has to decide the objects."""
    app = system_b(selector=PLAIN_SELECTOR, **parts)
    return app, *system_b_reading(descriptors=descriptors)


class TestUndecidedObjects:
    """An object that the link evidence decides against the captured object table stays as the device holds it."""

    def test_an_inferred_active_object_that_contradicts_the_captured_table_keeps_its_descriptor(self, activation):
        app, snapshot, segments = plain_device()
        activation(app, {})

        result = rebuild(app, snapshot, segments, B_LINKS, values={})

        assert result.changes[0]['active_objects'] == [1]
        assert result.group['data_hex'] == hexed('9f00', '0000', 'dc08').hex()

    def test_an_inferred_active_object_that_matches_the_captured_table_is_decided(self, activation):
        app, snapshot, segments = plain_device(descriptors=hexed('9f00', '0000', 'df00'))
        activation(app, {})

        result = rebuild(app, snapshot, segments, B_LINKS, values={})

        assert result.changes[0]['active_objects'] == [1, 3]

    @pytest.mark.parametrize('descriptor', ['dc00', 'df08', 'dc08'])
    def test_a_different_priority_or_size_of_the_captured_object_contradicts_the_inference(self, activation,
                                                                                       descriptor):
        app, snapshot, segments = plain_device(descriptors=hexed('9f00', '0000', descriptor))
        activation(app, {})

        assert rebuild(app, snapshot, segments, B_LINKS, values={}).changes[0]['active_objects'] == [1]

    def test_the_flags_of_a_linked_undecided_object_may_change(self, activation):
        app, snapshot, segments = plain_device()
        activation(app, {})

        result = rebuild(app, snapshot, segments, B_LINKS, {'3': dict(EVERYTHING, update=False)}, {})

        assert result.group['data_hex'] == hexed('9f00', '0000', '7c08').hex()

    def test_the_flags_of_an_undecided_object_without_a_link_are_refused(self, activation):
        app, snapshot, segments = plain_device(descriptors=hexed('9f00', 'dc08', '0000'))
        activation(app, {})
        snapshot['tables'].update(address_hex='0801', association_hex='0101', links=[[1, G1]])

        with refused():
            rebuild(app, snapshot, segments, [(1, G1)], {'2': EVERYTHING}, {})

    def test_the_captured_links_of_an_undecided_object_are_kept(self, activation):
        app, snapshot, segments = plain_device()
        activation(app, {})

        result = rebuild(app, snapshot, segments, B_LINKS, values={})

        assert result.tables['links'] == [[1, G1], [1, G2], [3, G2]]

    def test_a_new_link_of_an_undecided_object_is_refused(self, activation):
        app, snapshot, segments = plain_device()
        activation(app, {})

        with refused():
            rebuild(app, snapshot, segments, [*B_LINKS, (3, G1)], values={})

    def test_an_inferred_inactive_object_that_the_capture_shows_active_stays_undecided(self, activation):
        app, snapshot, segments = plain_device(descriptors=hexed('9f00', 'dc08', 'df00'))
        activation(app, {})

        with refused():
            rebuild(app, snapshot, segments, B_LINKS, {'2': EVERYTHING}, {})

    def test_an_inferred_inactive_object_that_the_capture_shows_inactive_is_decided(self, activation):
        app, snapshot, segments = plain_device(descriptors=hexed('9f00', '0000', 'df00'))
        activation(app, {})

        result = rebuild(app, snapshot, segments, B_LINKS, {'2': EVERYTHING}, {})

        assert result.changes[0]['active_objects'] == [1, 3]

    def test_a_decided_inactive_object_takes_no_link(self, activation):
        app, snapshot, segments = plain_device(descriptors=hexed('9f00', '0000', 'df00'))
        activation(app, {})

        with refused():
            rebuild(app, snapshot, segments, [*B_LINKS, (2, G3)], values={})


class TestFreshLinks:
    """A mask that resets unlinked objects clears their communication flag: the first link gets the default back."""

    @staticmethod
    def device(objects=(1, 2, 3)):
        app = system_b(objects=objects)
        snapshot, segments = system_b_reading(address=hexed('0802'), association=hexed('0103'),
                                              descriptors=hexed('0000', '0000', 'dc08'), links=((3, G2),))
        return app, snapshot, segments

    def test_the_first_link_of_an_object_restores_the_communication_default_of_the_product(self, activation):
        app, snapshot, segments = self.device()
        activation(app)

        result = rebuild(app, snapshot, segments, [(1, G1), (3, G2)])

        assert result.group['data_hex'] == hexed('0700', '0000', 'df00').hex()

    def test_an_object_without_a_link_keeps_the_cleared_communication_flag(self, activation):
        app, snapshot, segments = self.device()
        activation(app)

        result = rebuild(app, snapshot, segments, [(3, G2)])

        assert result.group['data_hex'] == hexed('0300', '0000', 'df00').hex()

    def test_an_explicit_flag_change_wins_over_the_default(self, activation):
        app, snapshot, segments = self.device()
        activation(app)

        result = rebuild(app, snapshot, segments, [(1, G1), (3, G2)], {'1': flags('write')})

        assert result.group['data_hex'] == hexed('1300', '0000', 'df00').hex()

    def test_a_product_default_without_communication_flag_stays_off(self, activation):
        app = system_b(objects=((1, '1 Bit', 'Low', ('write',)), 2, 3))
        _, snapshot, segments = self.device()
        activation(app)

        result = rebuild(app, snapshot, segments, [(1, G1), (3, G2)])

        assert result.group['data_hex'] == hexed('0300', '0000', 'df00').hex()

    def test_a_captured_communication_flag_is_not_touched(self, activation):
        app, snapshot, segments = self.device()
        activation(app)
        snapshot, segments = system_b_reading(address=hexed('0802'), association=hexed('0103'),
                                              descriptors=hexed('1000', '0000', 'dc08'), links=((3, G2),))

        result = rebuild(app, snapshot, segments, [(1, G1), (3, G2)])

        assert result.group['data_hex'] == hexed('1700', '0000', 'df00').hex()

    def test_a_link_that_the_capture_holds_is_no_new_link(self, activation):
        app, _, _ = self.device()
        activation(app)
        snapshot, segments = system_b_reading(address=hexed('0801', '0802'), association=hexed('0101', '0203'),
                                              descriptors=hexed('0000', '0000', 'dc08'), links=((1, G1), (3, G2)))

        result = rebuild(app, snapshot, segments, [(1, G1), (3, G2)])

        assert result.group['data_hex'].startswith('0300')

    def test_a_mask_with_the_ex_factory_image_is_not_supported(self, activation):
        app, snapshot, segments = self.device()
        app.has_ex_factory_image = True
        activation(app)

        with refused():
            rebuild(app, snapshot, segments, [(3, G2)])

    @pytest.mark.parametrize(('number', 'communication'), [(1, True), (2, False)])
    def test_only_objects_with_an_active_reference_get_the_default_back(self, number, communication):
        app = make_app(objects=(1, 2))
        flags_ = {1: {**flags(), 'communication': False}, 2: {**flags(), 'communication': False}}

        tables._enable_new_link(app, flags_, number, {1: oid(1)})

        assert flags_[number]['communication'] is communication

    def test_an_object_that_the_flags_do_not_hold_is_left_alone(self):
        app = make_app(objects=(1, 2))
        flags_ = {2: flags()}

        tables._enable_new_link(app, flags_, 1, {1: oid(1)})

        assert flags_ == {2: flags()}

    def test_the_other_flags_of_the_object_stay(self):
        app = make_app(objects=(1,))
        flags_ = {1: flags('read')}

        tables._enable_new_link(app, flags_, 1, {1: oid(1)})

        assert flags_[1] == flags('read', 'communication')


class TestCapturedAcknowledge:
    def device(self, **extra):
        return system_b(mask='MV-17B0'), *system_b_reading(**extra)

    def test_a_group_responder_stays_only_for_an_address_that_stays(self, activation):
        app, snapshot, segments = self.device(acknowledge_hex='03')
        activation(app)

        result = rebuild(app, snapshot, segments, [(1, G2), (3, G2), (1, G3)])

        assert result.tables['acknowledge_hex'] == '01'
        assert reread(app, result).addresses == (0x0802, 0x0803)

    def test_a_new_address_is_no_group_responder(self, activation):
        app, snapshot, segments = self.device(acknowledge_hex='03')
        activation(app)

        result = rebuild(app, snapshot, segments, [*B_LINKS, (1, G3)])

        assert result.tables['acknowledge_hex'] == '03'

    def test_a_reading_without_the_acknowledge_table_gets_none(self, activation):
        app, snapshot, segments = self.device()
        activation(app)

        assert 'acknowledge_hex' not in rebuild(app, snapshot, segments, B_LINKS).tables

    def test_a_mask_without_acknowledge_table_gets_none(self, activation):
        app = system_b()
        snapshot, segments = system_b_reading(acknowledge_hex='03')
        activation(app)

        assert rebuild(app, snapshot, segments, B_LINKS).tables['acknowledge_hex'] == ''


class TestCapturedTables:
    @pytest.mark.parametrize('damage', [
        lambda s: s.pop('tables'), lambda s: s.update(tables=None), lambda s: s['tables'].update(layout='memory'),
        lambda s: s.pop('group_object_table'),
        lambda s: s.update(group_object_table=None), lambda s: s['group_object_table'].update(count=2),
        lambda s: s['group_object_table'].update(count=4), lambda s: s['group_object_table'].update(count=0)])
    def test_a_reading_without_usable_property_tables_is_refused(self, activation, damage):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        damage(snapshot)

        with refused():
            rebuild(app, snapshot, segments, B_LINKS)

    def test_a_captured_group_object_table_of_one_descriptor_is_valid(self, activation):
        app = system_b(objects=(1,))
        activation(app)
        snapshot, segments = system_b_reading(address=b'', association=b'', descriptors=hexed('0000'), links=())

        assert rebuild(app, snapshot, segments, []).group['count'] == 1

    def test_an_application_without_numbered_objects_rebuilds_an_empty_object_table(self, activation):
        app = system_b(objects=())
        activation(app)
        snapshot, segments = system_b_reading(address=b'', association=b'', descriptors=b'', links=())

        result = rebuild(app, snapshot, segments, [])

        assert result.group['count'] == 0 and result.group['data_hex'] == ''

    def test_a_reading_without_a_table_layout_is_refused_as_an_unsupported_format(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        del snapshot['tables']['layout']

        with refused() as caught:
            rebuild(app, snapshot, segments, B_LINKS)

        assert caught.value.args[0].source == 'Unsupported or missing communication table format'

    def test_captured_resources_that_contradict_the_captured_tables_are_refused(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        segments[0]['offset'] = 2

        with refused():
            rebuild(app, snapshot, segments, B_LINKS)

    def test_a_captured_relative_segment_that_disagrees_with_the_tables_is_refused(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        segments[1] = relative_segment(2, hexed('0101', '0203', '0202'), 3)

        with refused():
            rebuild(app, snapshot, segments, B_LINKS)

    def test_a_missing_allocation_of_a_table_is_refused(self, monkeypatch):
        fake = {'blockers': [], 'relative_segments': [{'object_index': 1}, {'object_index': 1}, {'object_index': 3}]}
        monkeypatch.setattr('knxplain.downloads.resources.build_resources', lambda app, image: fake)

        with refused():
            tables._baseline_segments(make_app(), [], {}, {}, {})

    def test_every_table_needs_exactly_one_segment(self, monkeypatch):
        fake = {'blockers': [], 'relative_segments': [{'object_index': n} for n in (1, 2, 3)]}
        monkeypatch.setattr('knxplain.downloads.resources.build_resources', lambda app, image: fake)

        assert tables._baseline_segments(make_app(), [], {}, {}, {}) == {n: {'object_index': n} for n in (1, 2, 3)}

    def test_the_resources_are_built_from_segments_tables_group_and_reading(self, monkeypatch):
        seen = {}

        def fake(app, image):
            seen.update(image)
            return {'blockers': [], 'relative_segments': [{'object_index': n} for n in (1, 2, 3)]}
        monkeypatch.setattr('knxplain.downloads.resources.build_resources', fake)

        tables._baseline_segments(make_app(), ['s'], {'t': 1}, {'g': 2}, {'r': 3})

        assert seen == {'segments': ['s'], 'tables': {'t': 1}, 'group_object_table': {'g': 2},
                        'source_snapshot': {'r': 3}}

    def test_a_blocker_of_the_resources_is_refused(self, monkeypatch):
        fake = {'blockers': [{'code': 'x'}], 'relative_segments': [{'object_index': n} for n in (1, 2, 3)]}
        monkeypatch.setattr('knxplain.downloads.resources.build_resources', lambda app, image: fake)

        with refused():
            tables._baseline_segments(make_app(), [], {}, {}, {})


class TestOverlays:
    OLD = {'id': 'x', 'object_index': 2, 'kind': 'relative', 'offset': 0, 'size': 9, 'data_hex': '00', 'sha256': 'z',
           'write_mask_hex': '00'}

    def test_an_overlay_keeps_the_allocation_and_replaces_data_size_and_checksum(self):
        overlay = tables._overlay(self.OLD, b'\x01\x02')

        assert overlay == {**self.OLD, 'size': 2, 'data_hex': '0102', 'sha256': tables.hashlib.sha256(b'\x01\x02')
                           .hexdigest(), 'source': 'explicit_communication_configuration', 'write_mask_hex': 'ffff'}

    def test_an_allocation_of_65536_bytes_is_the_largest(self):
        assert tables._overlay(self.OLD, bytes(65536))['size'] == 65536

    def test_a_larger_allocation_is_refused(self):
        with refused():
            tables._overlay(self.OLD, bytes(65537))

    def test_the_replacement_changes_data_size_and_checksum_of_the_relative_segments_of_that_object_only(self):
        segments = [{'object_index': 1, 'kind': 'relative', 'size': 1, 'data_hex': '00', 'sha256': 'a', 'keep': 1},
                    {'object_index': 2, 'kind': 'relative', 'size': 1, 'data_hex': '00', 'sha256': 'a', 'keep': 2},
                    {'object_index': 1, 'kind': 'absolute', 'size': 1, 'data_hex': '00', 'sha256': 'a'},
                    {'kind': 'relative', 'size': 1, 'data_hex': '00', 'sha256': 'a'},
                    {'object_index': 3, 'kind': 'relative', 'size': 1, 'data_hex': '00', 'sha256': 'a'}]
        overlays = [{'object_index': 1, 'size': 2, 'data_hex': '0102', 'sha256': 'b', 'source': 's'},
                    {'object_index': 2, 'size': 3, 'data_hex': '010203', 'sha256': 'c', 'source': 's'}]

        result = tables._apply_overlays(segments, overlays)

        assert result[0] == {'object_index': 1, 'kind': 'relative', 'size': 2, 'data_hex': '0102', 'sha256': 'b',
                             'keep': 1}
        assert result[1]['size'] == 3 and result[1]['keep'] == 2
        assert result[2:] == segments[2:]
        assert segments[0]['size'] == 1


EVERY_OBJECT = obj(0) + obj(1) + obj(2)
DYNAMIC = 'DynamicTableManagement="true"'
NEW_LINKS = [(0, G1), (2, G2), (1, G3)]


def memory_app(mask='MV-0020', objects=(0, 1, 2), dynamic=EVERY_OBJECT, **parts):
    return make_app(mask, objects, dynamic=dynamic, **parts)


def at(result, address, size):
    return block_bytes(result.table_segments + result.segments, address, size)


def zeroed(block):
    """Offsets of the bytes that a block does not write (write mask 0); None without a write mask."""
    if 'write_mask_hex' not in block:
        return None
    return {i for i, byte in enumerate(bytes.fromhex(block['write_mask_hex'])) if byte == 0}


class TestMemoryRebuild:
    @pytest.fixture
    def device(self, activation):
        app = memory_app()
        activation(app, {})
        return (app, *memory_reading())

    def test_a_new_link_extends_the_address_table_and_takes_the_reserved_slot_of_its_object(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert at(result, 0x116, 9) == hexed('04', OWN, '0801', '0802', '0803')
        assert at(result, 0x150, 7) == hexed('03', '0100', '0301', '0202')

    def test_the_object_table_gets_flags_priority_and_size(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert at(result, 0x180, 11) == hexed('03', 'aa', '10', '9f', '00', '11', '07', '00', '12', 'df', '00')

    def test_the_tables_of_the_result_describe_the_rebuilt_memory(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert result.tables == {'layout': 'memory', 'address_location': 0x116, 'association_location': 0x150,
                                 'address_hex': hexed('04', OWN, '0801', '0802', '0803').hex(),
                                 'association_hex': hexed('03', '0100', '0301', '0202').hex(),
                                 'links': [[0, G1], [1, G3], [2, G2]]}

    def test_the_memory_outside_the_tables_stays_as_captured(self, device):
        app, snapshot, segments = device

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        old, new = bytes.fromhex(segments[0]['data_hex']), bytes.fromhex(result.segments[0]['data_hex'])
        changed = {0x100 + i for i, (a, b) in enumerate(zip(old, new)) if a != b}
        assert changed <= {0x111} | set(range(0x116, 0x116 + 11)) | set(range(0x150, 0x150 + 7)) | set(
            range(0x180, 0x180 + 11))

    def test_the_block_gets_its_new_checksum_and_size_stays(self, device):
        result = rebuild(*device, NEW_LINKS, values={})
        block = result.segments[0]

        assert block['size'] == 256 and len(bytes.fromhex(block['data_hex'])) == 256

    def test_the_bytes_behind_the_new_tables_are_not_written(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert zeroed(result.segments[0]) == set(range(0x1F, 0x29)) | set(range(0x57, 0x61))

    def test_a_full_table_leaves_no_invalid_bytes(self, activation):
        app = memory_app(tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="3"/>'
                                f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" MaxEntries="3"/>')
        activation(app, {})
        snapshot, segments = memory_reading()

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert zeroed(result.segments[0]) is None

    def test_a_table_below_its_capacity_leaves_the_rest_invalid(self, activation):
        app = memory_app(tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="4"/>'
                                f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" MaxEntries="4"/>')
        activation(app, {})
        snapshot, segments = memory_reading()

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert zeroed(result.segments[0]) == {0x1F, 0x20, 0x57, 0x58}

    @pytest.mark.parametrize('tables_xml', [
        lambda: f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80" MaxEntries="8"/>',
        lambda: f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="8"/>'
                f'<AssociationTable CodeSegment="{SEGMENT}" Offset="80"/>'])
    def test_a_table_without_declared_capacity_invalidates_only_the_other_one(self, activation, tables_xml):
        app = memory_app(tables=tables_xml())
        activation(app, {})
        snapshot, segments = memory_reading()

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        zero = zeroed(result.segments[0])
        assert zero is not None and (len(zero) == 10)

    def test_the_association_pointer_names_the_association_table(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert at(result, 0x111, 1) == b'\x50'

    def test_the_group_object_table_of_the_reading_is_handed_on_as_a_copy(self, device):
        app, snapshot, segments = device
        snapshot['group_object_table'] = {'count': 3}

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert result.group == {'count': 3} and result.group is not snapshot['group_object_table']

    def test_memory_formats_have_no_overlays_and_one_change_record(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert result.overlays == []
        assert result.changes == [{'kind': 'communication_table_rebuild', 'target': ['tables', 1, 2, 3],
                                   'links': [list(link) for link in NEW_LINKS], 'flags': {},
                                   'active_objects': [0, 1, 2]}]

    def test_the_capture_and_the_given_segments_stay_unchanged(self, device):
        app, snapshot, segments = device
        before = copy.deepcopy((snapshot, segments))

        rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert (snapshot, segments) == before

    def test_a_reading_without_table_segments_key_has_none(self, device):
        app, snapshot, segments = device
        del snapshot['table_segments']

        assert rebuild(app, snapshot, segments, NEW_LINKS, values={}).table_segments == []

    def test_the_flags_of_an_object_may_be_changed(self, device):
        result = rebuild(*device, NEW_LINKS, {'1': EVERYTHING}, {})

        assert at(result, 0x180 + 2 + 3, 3) == hexed('11', 'df', '00')

    def test_object_zero_is_a_valid_target_of_flags_and_links(self, device):
        result = rebuild(*device, NEW_LINKS, {'0': flags('read', 'communication')}, {})

        assert at(result, 0x180 + 2, 3)[1:2] == b'\x0f'

    def test_more_group_addresses_than_the_application_holds_are_refused(self, activation):
        app = memory_app(tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="2"/>')
        activation(app, {})
        snapshot, segments = memory_reading()

        with refused(TableCapacityError):
            rebuild(app, snapshot, segments, NEW_LINKS, values={})

    def test_tables_that_do_not_fit_into_the_read_range_are_refused(self, activation):
        app = memory_app()
        activation(app, {})
        snapshot, segments = memory_reading(association_at=0x116 + 7)

        with refused(TableCapacityError):
            rebuild(app, snapshot, segments, NEW_LINKS, values={})

    @pytest.mark.parametrize('damage', [lambda s: s.pop('tables'), lambda s: s.update(tables=None),
                                        lambda s: s['tables'].update(layout='property')])
    def test_a_reading_without_memory_tables_is_refused(self, device, damage):
        app, snapshot, segments = device
        damage(snapshot)

        with refused():
            rebuild(app, snapshot, segments, NEW_LINKS, values={})

    def test_a_table_outside_every_read_block_is_refused(self, device):
        app, snapshot, segments = device
        snapshot['tables']['association_location'] = 0x400

        with refused():
            rebuild(app, snapshot, segments, NEW_LINKS, values={})

    def test_an_object_table_outside_every_read_block_is_refused(self, activation):
        app = memory_app(object_table=f'CodeSegment="{SEGMENT}" Offset="250"')
        activation(app, {})
        snapshot, segments = memory_reading()
        snapshot['segments'][0]['size'] = 128
        segments[0]['size'] = 128

        with refused():
            rebuild(app, snapshot, segments, NEW_LINKS, values={})

    def test_objects_beyond_the_captured_table_are_refused(self, activation):
        app = memory_app(objects=(0, 1, 2, 3), dynamic=EVERY_OBJECT + obj(3))
        activation(app, {})
        snapshot, segments = memory_reading()

        with refused():
            rebuild(app, snapshot, segments, NEW_LINKS, values={})

    def test_a_mask_without_association_pointer_leaves_byte_0x111_alone(self, activation):
        code = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                f'<AbsoluteSegment Id="{APP}_AS-B" Address="768" Size="64"/>')
        app = memory_app(code=code, tables=f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="8"/>'
                                           f'<AssociationTable CodeSegment="{APP}_AS-B" Offset="0" MaxEntries="8"/>')
        activation(app, {})
        snapshot, _ = memory_reading()
        snapshot['segments'].append(absolute_block(0x300, 64, {0x300: hexed('03', '0100', 'fe01', '0202')}))
        snapshot['tables']['association_location'] = 0x300

        result = rebuild(app, snapshot, copy.deepcopy(snapshot['segments']), NEW_LINKS, values={})

        assert at(result, 0x111, 1) == b'\xff' and at(result, 0x300, 7) == hexed('03', '0100', '0301', '0202')
        assert result.tables['association_location'] == 0x300


class TestMemoryRebuildOfTableSegments:
    """The address and association table in segments of their own that the reading holds apart."""

    @pytest.fixture
    def device(self, activation):
        app = memory_app()
        activation(app, {})
        return (app, *split_reading())

    def test_a_table_that_fills_its_segment_is_replaced_in_it(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert [(s['id'], s['address'], s['size']) for s in result.table_segments] == [('table-1', 0x116, 58),
                                                                                       ('table-2', 0x150, 48)]
        assert at(result, 0x116, 9) == hexed('04', OWN, '0801', '0802', '0803')
        assert at(result, 0x150, 7) == hexed('03', '0100', '0301', '0202')

    def test_a_table_segment_gets_its_checksum_for_the_new_bytes(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        for block in result.table_segments:
            assert block['sha256'] == tables.hashlib.sha256(bytes.fromhex(block['data_hex'])).hexdigest()

    def test_a_table_segment_with_a_candidate_checksum_gets_it_updated(self, device):
        app, snapshot, segments = device
        snapshot['table_segments'][0]['candidate_crc16_ccitt_false'] = '0000'

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert result.table_segments[0]['candidate_crc16_ccitt_false'] != '0000'
        assert 'candidate_crc16_ccitt_false' not in result.table_segments[1]

    def test_the_association_pointer_goes_to_the_image_segment(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert at(result, 0x111, 1) == b'\x50'
        assert 'data_hex' in result.segments[1] and result.segments[1]['address'] == 0x100

    def test_the_object_table_is_written_in_its_block_in_place(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert at(result, 0x180, 11) == hexed('03', 'aa', '10', '9f', '00', '11', '07', '00', '12', 'df', '00')
        assert result.segments[0]['size'] == 0x40

    def test_the_bytes_behind_the_new_tables_are_not_written_in_either_segment(self, device):
        result = rebuild(*device, NEW_LINKS, values={})

        assert zeroed(result.table_segments[0]) == set(range(9, 19))
        assert zeroed(result.table_segments[1]) == set(range(7, 17))
        assert zeroed(result.segments[0]) is None

    def test_the_reading_is_not_changed(self, device):
        app, snapshot, segments = device
        before = copy.deepcopy(snapshot)

        rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert snapshot == before


class TestDynamicTableManagement:
    @pytest.fixture
    def dynamic(self, activation):
        def build(mask):
            app = memory_app(mask, program=DYNAMIC)
            activation(app, {})
            return (app, *split_reading())
        return build

    def test_the_association_table_moves_behind_the_address_table(self, dynamic):
        result = rebuild(*dynamic('MV-0020'), NEW_LINKS, values={})

        assert [(s['address'], s['size']) for s in result.table_segments] == [(0x116, 9), (0x116 + 9, 97)]
        assert at(result, 0x116 + 9, 7) == hexed('03', '0100', '0301', '0202')
        assert result.tables['association_location'] == 0x116 + 9 and result.tables['address_location'] == 0x116

    def test_the_association_pointer_follows_the_moved_table(self, dynamic):
        result = rebuild(*dynamic('MV-0020'), NEW_LINKS, values={})

        assert at(result, 0x111, 1) == bytes((0x116 + 9 & 0xFF,))

    def test_the_formatter_of_system_2_invalidates_nothing(self, dynamic):
        result = rebuild(*dynamic('MV-0020'), NEW_LINKS, values={})

        assert all(zeroed(block) is None for block in result.table_segments + result.segments)

    def test_system_1_invalidates_the_bytes_between_the_new_and_the_nominal_end_of_the_association_table(self, dynamic):
        result = rebuild(*dynamic('MV-0010'), NEW_LINKS, values={})

        assert zeroed(result.table_segments[1]) == set(range(7, 66))
        assert zeroed(result.table_segments[0]) is None

    def test_the_new_tables_of_the_moved_association_table_decode_to_the_links(self, dynamic):
        result = rebuild(*dynamic('MV-0020'), NEW_LINKS, values={})

        assert result.tables['links'] == [[0, G1], [1, G3], [2, G2]]

    def test_an_association_table_that_does_not_lie_behind_the_address_table_is_refused(self, activation):
        app = memory_app(program=DYNAMIC)
        activation(app, {})
        snapshot, segments = split_reading(address_size=50)

        with refused():
            rebuild(app, snapshot, segments, NEW_LINKS, values={})


class TestSystem1Memory:
    def test_a_system_1_pl_device_keeps_its_group_responders_in_bit_15(self, activation):
        app = memory_app('MV-1011')
        activation(app, {})
        snapshot, segments = memory_reading(address=hexed('03', OWN, '8801', '0802'))

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert at(result, 0x116, 9) == hexed('04', OWN, '8801', '0802', '0803')
        assert result.tables['address_hex'] == hexed('04', OWN, '8801', '0802', '0803').hex()
        assert result.tables['links'] == [[0, G1], [1, G3], [2, G2]]

    def test_an_address_that_goes_loses_its_responder_bit_with_it(self, activation):
        app = memory_app('MV-1011')
        activation(app, {})
        snapshot, segments = memory_reading(address=hexed('03', OWN, '8801', '0802'))

        result = rebuild(app, snapshot, segments, [(0, G2), (2, G2)], values={})

        assert at(result, 0x116, 5) == hexed('02', OWN, '0802')

    def test_system_1_writes_the_association_pointer_and_its_configuration_bits(self, activation):
        app = memory_app('MV-0010')
        activation(app, {})
        snapshot, segments = memory_reading()

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert at(result, 0x111, 1) == b'\x50'
        assert at(result, 0x180 + 2, 3)[1:2] == b'\xdf'

    def test_a_group_address_of_a_high_main_group_is_refused_on_pl(self, activation):
        app = memory_app('MV-1011')
        activation(app, {})
        snapshot, segments = memory_reading()

        with refused():
            rebuild(app, snapshot, segments, [*NEW_LINKS, (1, '16/0/1')], values={})


def block(address, size, **extra):
    return {'address': address, 'size': size, 'data_hex': 'ab' * size, 'sha256': 'x', **extra}


def written(address=b'\x04', association=b'\x03', objects=b'', locations=(0x116, 0x150, 0x180)):
    return SimpleNamespace(address=address, association=association, objects=objects,
                           locations=dict(zip(('address', 'association', 'objects'), locations)))


def sized(app_program=None, **counts):
    """A stand-in for the application: the program attributes and the table capacities."""
    return SimpleNamespace(program=app_program or {}, **counts)


class TestCoveringBlock:
    @pytest.mark.parametrize(('location', 'offset'), [(0x200, 0), (0x201, 1), (0x20F, 15)])
    def test_the_block_that_holds_the_address_and_the_offset_in_it(self, location, offset):
        blocks = [block(0x100, 16), block(0x200, 16)]

        found = tables._covering(blocks, location)

        assert found == (blocks[1], offset) and found[0] is blocks[1]

    @pytest.mark.parametrize('location', [0xFF, 0x110, 0x1FF, 0x210])
    def test_an_address_outside_every_block_is_refused(self, location):
        with refused():
            tables._covering([block(0x100, 16), block(0x200, 16)], location)

    def test_two_blocks_that_hold_the_address_are_refused(self):
        with refused():
            tables._covering([block(0x100, 16), block(0x108, 16)], 0x10A)

    def test_the_refusal_names_the_address_in_hex(self):
        with refused() as caught:
            tables._covering([], 0x1F4)

        assert caught.value.args[0].values == {'address': '1F4'}

    def test_no_blocks_hold_no_address(self):
        with refused():
            tables._covering([], 0)


class TestPlaces:
    def test_a_table_ends_where_the_next_table_of_its_block_starts(self):
        one = block(0x100, 0x100)

        places = tables._places([one], {'address': 0x116, 'association': 0x150, 'objects': 0x180})

        assert places == {'address': (one, 0x16, 0x50), 'association': (one, 0x50, 0x80), 'objects': (one, 0x80, 0x100)}

    def test_the_order_of_the_locations_does_not_matter(self):
        one = block(0x100, 0x100)

        places = tables._places([one], {'objects': 0x180, 'address': 0x116, 'association': 0x150})

        assert (places['address'][2], places['association'][2], places['objects'][2]) == (0x50, 0x80, 0x100)

    def test_tables_in_different_blocks_end_at_their_block(self):
        first, second = block(0x100, 0x40), block(0x200, 0x40)

        places = tables._places([first, second], {'address': 0x110, 'association': 0x210})

        assert places == {'address': (first, 0x10, 0x40), 'association': (second, 0x10, 0x40)}

    def test_two_tables_at_the_same_place_both_end_at_the_block(self):
        one = block(0x100, 0x40)

        places = tables._places([one], {'address': 0x110, 'association': 0x110})

        assert places['address'][2] == places['association'][2] == 0x40

    def test_the_nearest_later_table_ends_a_table(self):
        one = block(0x100, 0x100)

        places = tables._places([one], {'address': 0x110, 'association': 0x180, 'objects': 0x140})

        assert places['address'][2] == 0x40

    def test_a_table_before_it_does_not_end_it(self):
        one = block(0x100, 0x100)

        assert tables._places([one], {'address': 0x180, 'objects': 0x110})['address'][2] == 0x100

    def test_a_table_without_block_is_refused(self):
        with refused():
            tables._places([block(0x100, 0x10)], {'address': 0x400})

    def test_the_slice_of_a_table_is_its_part_of_the_block(self):
        assert tables._slice({'data_hex': '00112233'}, 1, 3) == b'\x11\x22'


class TestOverlapAndAllocation:
    def test_tables_that_touch_do_not_overlap(self):
        tables._check_overlap(written(address=bytes(0x3A), association=bytes(0x30), objects=bytes(4)))

    def test_a_table_that_reaches_into_the_next_one_is_refused(self):
        with refused(TableCapacityError):
            tables._check_overlap(written(address=bytes(0x3B), association=bytes(0x30)))

    def test_the_association_table_may_not_reach_into_the_object_table(self):
        with refused(TableCapacityError):
            tables._check_overlap(written(address=bytes(0x3A), association=bytes(0x31)))

    def test_the_tables_are_checked_in_memory_order(self):
        with refused(TableCapacityError):
            tables._check_overlap(written(address=bytes(4), association=bytes(4), objects=bytes(0x20),
                                          locations=(0x200, 0x300, 0x2F0)))

    def test_the_last_table_may_reach_as_far_as_it_wants(self):
        tables._check_overlap(written(address=bytes(0x3A), association=bytes(0x30), objects=bytes(0x1000)))

    def base(self, address=8, association=8, objects=8):
        return SimpleNamespace(address=bytes(address), association=bytes(association), objects=bytes(objects))

    def test_tables_of_the_captured_size_fit(self):
        tables._check_allocation(sized(), self.base(), self.base())

    @pytest.mark.parametrize('grown', ['address', 'association', 'objects'])
    def test_a_table_that_outgrows_its_captured_range_is_refused(self, grown):
        new = self.base(**{grown: 9})

        with refused(TableCapacityError):
            tables._check_allocation(sized(), self.base(), new)

    def test_without_dynamic_management_every_table_has_its_own_range(self):
        with refused(TableCapacityError):
            tables._check_allocation(sized(), self.base(), self.base(address=9, association=7))

    def test_with_dynamic_management_both_tables_share_one_range(self):
        dynamic = sized({'DynamicTableManagement': 'true'})

        tables._check_allocation(dynamic, self.base(), self.base(address=9, association=7))

    def test_with_dynamic_management_the_shared_range_is_the_limit(self):
        dynamic = sized({'DynamicTableManagement': 'true'})

        with refused(TableCapacityError):
            tables._check_allocation(dynamic, self.base(), self.base(address=9, association=8))

    def test_with_dynamic_management_the_object_table_has_its_own_range(self):
        dynamic = sized({'DynamicTableManagement': 'true'})

        with refused(TableCapacityError):
            tables._check_allocation(dynamic, self.base(), self.base(objects=9))

    def test_a_table_that_shrinks_gives_no_room_to_another_one(self):
        with refused(TableCapacityError):
            tables._check_allocation(sized(), self.base(), self.base(address=1, association=9))


class TestStoreAndWrite:
    def test_a_stored_block_gets_size_data_and_checksum(self):
        one = block(0x100, 2)

        tables._store(one, b'\x01\x02\x03')

        assert one == {'address': 0x100, 'size': 3, 'data_hex': '010203', 'sha256': tables.hashlib.sha256(
            b'\x01\x02\x03').hexdigest()}

    def test_a_candidate_checksum_of_the_block_is_recomputed_with_four_digits(self):
        one = block(0x100, 2, candidate_crc16_ccitt_false='ffff')

        tables._store(one, b'\x00\x01\x78')

        assert one['candidate_crc16_ccitt_false'] == '0032'

    def test_a_block_without_candidate_checksum_gets_none(self):
        one = block(0x100, 2)

        tables._store(one, b'\x01')

        assert 'candidate_crc16_ccitt_false' not in one

    def test_a_table_segment_that_holds_only_the_table_is_replaced_and_moved(self):
        one = block(0x116, 4, object_index=1)

        tables._write(one, 0, 4, b'\x01\x02', -0x10)

        assert (one['address'], one['size'], one['data_hex']) == (0x106, 2, '0102')

    def test_a_table_segment_may_grow(self):
        one = block(0x116, 2, object_index=1)

        tables._write(one, 0, 2, b'\x01\x02\x03', 0)

        assert (one['address'], one['size'], one['data_hex']) == (0x116, 3, '010203')

    @pytest.mark.parametrize(('start', 'end'), [(1, 4), (0, 3)])
    def test_a_table_that_fills_only_a_part_of_the_segment_is_written_in_place(self, start, end):
        one = block(0x116, 4, object_index=1)

        tables._write(one, start, end, b'\x01\x02', 0)

        raw = bytearray(b'\xab' * 4)
        raw[start:start + 2] = b'\x01\x02'
        assert one['data_hex'] == raw.hex() and one['size'] == 4 and one['address'] == 0x116

    def test_a_block_that_is_no_table_segment_is_written_in_place(self):
        one = block(0x100, 4)

        tables._write(one, 0, 4, b'\x01', 0)

        assert one['data_hex'] == '01ababab' and one['size'] == 4

    def test_a_table_in_place_keeps_the_bytes_behind_it(self):
        one = block(0x100, 6)

        tables._write(one, 2, 5, b'\x01\x02', 0)

        assert one['data_hex'] == 'abab0102abab'

    def test_a_table_in_place_may_fill_its_range_exactly(self):
        one = block(0x100, 6)

        tables._write(one, 2, 5, b'\x01\x02\x03', 0)

        assert one['data_hex'] == 'abab010203ab'

    def test_a_table_in_place_that_outgrows_its_range_is_refused(self):
        with refused(TableCapacityError):
            tables._write(block(0x100, 6), 2, 5, b'\x01\x02\x03\x04', 0)

    @pytest.mark.parametrize('moved', [1, -1])
    def test_a_table_in_place_cannot_move(self, moved):
        with refused(TableCapacityError):
            tables._write(block(0x100, 6), 2, 5, b'\x01', moved)

    def test_a_table_in_place_updates_the_candidate_checksum(self):
        one = block(0x100, 6, candidate_crc16_ccitt_false='0000')

        tables._write(one, 2, 5, b'\x01', 0)

        assert one['candidate_crc16_ccitt_false'] != '0000'

    def test_a_table_segment_that_holds_a_part_of_a_block_with_object_index_in_place_cannot_move(self):
        with refused(TableCapacityError):
            tables._write(block(0x100, 6, object_index=2), 0, 5, b'\x01', 1)


class TestAssociationPointer:
    def test_the_low_byte_of_the_location_is_written_to_byte_0x111(self):
        segments = [block(0x100, 0x20, data_hex='00' * 0x20)]

        tables._write_association_pointer(segments, 0x1AB)

        assert segments[0]['data_hex'] == '00' * 0x11 + 'ab' + '00' * 14

    def test_only_that_byte_changes(self):
        segments = [block(0x100, 0x20)]

        tables._write_association_pointer(segments, 0x150)

        assert segments[0]['data_hex'] == 'ab' * 0x11 + '50' + 'ab' * 14

    def test_the_checksum_follows_the_data(self):
        segments = [block(0x100, 0x20)]

        tables._write_association_pointer(segments, 0x150)

        assert segments[0]['sha256'] == tables.hashlib.sha256(bytes.fromhex(segments[0]['data_hex'])).hexdigest()

    def test_the_block_that_starts_behind_the_pointer_is_no_pointer_block(self):
        with refused():
            tables._write_association_pointer([block(0x112, 0x20)], 0x150)

    def test_a_block_that_ends_at_the_pointer_is_no_pointer_block(self):
        with refused():
            tables._write_association_pointer([block(0x100, 0x11)], 0x150)

    def test_the_block_that_starts_at_the_pointer_holds_it_at_offset_zero(self):
        segments = [block(0x111, 2)]

        tables._write_association_pointer(segments, 0x150)

        assert segments[0]['data_hex'] == '50ab'

    def test_a_pointer_in_two_blocks_is_refused(self):
        with refused():
            tables._write_association_pointer([block(0x100, 0x20), block(0x110, 0x20)], 0x150)


class TestInvalidatedRanges:
    def app(self, mask='MV-0020', program='', address_max=8, association_max=8, association_offset=80):
        address = '' if address_max is None else (
            f'<AddressTable CodeSegment="{SEGMENT}" Offset="22" MaxEntries="{address_max}"/>')
        limit = '' if association_max is None else f' MaxEntries="{association_max}"'
        return make_app(mask, program=program, tables=address + (
            f'<AssociationTable CodeSegment="{SEGMENT}" Offset="{association_offset}"{limit}/>'))

    def test_the_bytes_behind_the_new_tables_up_to_their_capacity_are_invalid(self):
        ranges = tables._invalidated_ranges(self.app(), written(address=b'\x04', association=b'\x03'))

        assert ranges == [(0x116 + 3 + 6, 0x116 + 3 + 16), (0x150 + 1 + 6, 0x150 + 1 + 16)]

    @pytest.mark.parametrize(('own_and_groups', 'kept'), [(8, True), (9, False), (10, False)])
    def test_a_full_or_overfull_address_table_has_no_invalid_range(self, own_and_groups, kept):
        ranges = tables._invalidated_ranges(self.app(), written(address=bytes((own_and_groups,)), association=b'\x08'))

        assert len(ranges) == int(kept)

    @pytest.mark.parametrize(('entries', 'kept'), [(7, True), (8, False), (9, False)])
    def test_a_full_or_overfull_association_table_has_no_invalid_range(self, entries, kept):
        ranges = tables._invalidated_ranges(self.app(), written(address=b'\x09', association=bytes((entries,))))

        assert ranges == ([(0x150 + 1 + 2 * entries, 0x150 + 17)] if kept else [])

    def test_without_address_capacity_only_the_association_table_is_invalidated(self):
        ranges = tables._invalidated_ranges(self.app(address_max=None), written())

        assert ranges == [(0x150 + 1 + 6, 0x150 + 17)]

    def test_without_association_capacity_only_the_address_table_is_invalidated(self):
        ranges = tables._invalidated_ranges(self.app(association_max=None), written())

        assert ranges == [(0x116 + 3 + 6, 0x116 + 19)]

    def test_dynamic_management_takes_the_range_of_system_1_instead(self):
        app = self.app('MV-0010', DYNAMIC)

        ranges = tables._invalidated_ranges(app, written(association=b'\x03', locations=(0x116, 0x11F, 0x180)))

        assert ranges == [(0x11F + 1 + 6, 0x150 + 17)]

    def test_dynamic_management_of_another_formatter_invalidates_nothing(self):
        app = self.app('MV-0020', DYNAMIC)

        assert tables._invalidated_ranges(app, written(association=b'\x03', locations=(0x116, 0x11F, 0x180))) == []

    def dynamic(self, association=b'\x03', association_offset=80, association_max=8, mask='MV-0010'):
        app = self.app(mask, DYNAMIC, association_max=association_max, association_offset=association_offset)
        return tables._dynamic_invalidated_range(app, written(association=association,
                                                              locations=(0x116, 0x11F, 0x180)))

    def test_the_bytes_behind_the_association_table_up_to_its_nominal_end_are_invalid(self):
        assert self.dynamic() == [(0x11F + 7, 0x150 + 17)]

    @pytest.mark.parametrize(('offset', 'invalid'), [(0x119 - 0x100, False), (0x11A - 0x100, True)])
    def test_a_nominal_table_up_to_0x119_is_not_moved_by_system_1(self, offset, invalid):
        assert bool(self.dynamic(association_offset=offset)) is invalid

    def test_without_association_capacity_nothing_is_invalid(self):
        assert self.dynamic(association_max=None) == []

    @pytest.mark.parametrize(('entries', 'invalid'), [(40, True), (41, False), (42, False)])
    def test_a_range_that_is_empty_or_negative_is_dropped(self, entries, invalid):
        app = self.app('MV-0010', DYNAMIC, association_max=0x20, association_offset=0x31)

        result = tables._dynamic_invalidated_range(app, written(association=bytes((entries,)),
                                                                locations=(0x116, 0x11F, 0x180)))

        assert result == ([(0x11F + 1 + 80, 0x131 + 1 + 0x40)] if invalid else [])

    def test_system_2_invalidates_nothing(self):
        assert self.dynamic(mask='MV-0020') == []


class TestExclude:
    def mask(self, one):
        return bytes.fromhex(one['write_mask_hex'])

    def test_the_bytes_of_the_range_get_write_mask_zero(self):
        one = block(0x100, 8)

        tables._exclude([one], 0x102, 0x105)

        assert self.mask(one) == bytes.fromhex('ffff000000ffffff')

    def test_an_existing_mask_is_kept_outside_the_range(self):
        one = block(0x100, 4, write_mask_hex='0f0f0f0f')

        tables._exclude([one], 0x101, 0x102)

        assert one['write_mask_hex'] == '0f000f0f'

    def test_a_range_beyond_the_block_is_cut_at_both_ends(self):
        one = block(0x100, 4)

        tables._exclude([one], 0x0FE, 0x102)
        tables._exclude([one], 0x103, 0x110)

        assert self.mask(one) == bytes((0, 0, 255, 0))

    def test_a_range_that_only_touches_the_block_changes_nothing(self):
        one = block(0x100, 4)

        tables._exclude([one], 0x104, 0x108)
        tables._exclude([one], 0x0F0, 0x100)

        assert 'write_mask_hex' not in one

    def test_an_empty_range_changes_nothing(self):
        one = block(0x100, 4)

        tables._exclude([one], 0x102, 0x102)

        assert 'write_mask_hex' not in one

    def test_a_range_across_blocks_is_cut_in_each_of_them(self):
        first, second, other = block(0x100, 4), block(0x104, 4), block(0x200, 4)

        tables._exclude([first, second, other], 0x102, 0x106)

        assert self.mask(first) == bytes((255, 255, 0, 0)) and self.mask(second) == bytes((0, 0, 255, 255))
        assert 'write_mask_hex' not in other

    def test_the_whole_block_may_be_excluded(self):
        one = block(0x100, 3)

        tables._exclude([one], 0x100, 0x103)

        assert one['write_mask_hex'] == '000000'

    def test_the_last_byte_of_a_block_is_part_of_it(self):
        one = block(0x100, 3)

        tables._exclude([one], 0x102, 0x103)

        assert one['write_mask_hex'] == 'ffff00'


class TestMemoryTablesOfTheResult:
    def update(self, address, association, pl=False, locations=(0x116, 0x150)):
        result = {'layout': 'memory', 'keep': 1, 'links': []}
        tables._update_memory_tables(result, SimpleNamespace(address=address, association=association,
                                                             locations={'address': locations[0],
                                                                        'association': locations[1]}), pl)
        return result

    def test_the_tables_hold_only_the_counted_entries_and_their_places(self):
        result = self.update(hexed('02', OWN, '0801', 'ffff'), hexed('02', '0100', '0101', 'ffff'), locations=(1, 2))

        assert result == {'layout': 'memory', 'keep': 1, 'address_hex': hexed('02', OWN, '0801').hex(),
                          'association_hex': hexed('02', '0100', '0101').hex(), 'address_location': 1,
                          'association_location': 2, 'links': [[0, G1], [1, G1]]}

    def test_the_links_are_sorted_by_object_and_group(self):
        result = self.update(hexed('03', OWN, '0802', '0801'), hexed('03', '0200', '0100', '0101'))

        assert result['links'] == [[0, G1], [0, G2], [1, G2]]

    @pytest.mark.parametrize(('pl', 'group'), [(True, G1), (False, '17/0/1')])
    def test_the_responder_bit_of_a_pl_table_is_no_part_of_the_group_address(self, pl, group):
        result = self.update(hexed('02', OWN, '8801'), hexed('01', '0100'), pl)

        assert result['links'] == [[0, group]]


class TestMemoryTableRanges:
    def test_every_table_has_the_range_up_to_the_next_table_of_its_block(self):
        snapshot, _ = memory_reading()

        assert tables.memory_table_ranges(memory_app(), snapshot) == [(0x116, 0x150), (0x150, 0x180), (0x180, 0x200)]

    @pytest.mark.parametrize(('objects', 'ranges'), [
        ((1,), [(0x116, 0x150)]), ((2,), [(0x150, 0x180)]), ((3,), [(0x180, 0x200)]), ((1, 3), [(0x116, 0x150),
                                                                                                  (0x180, 0x200)]),
        ((), []), ((4, 0), []), ((2, 3), [(0x150, 0x180), (0x180, 0x200)])])
    def test_only_the_named_tables_have_a_range(self, objects, ranges):
        snapshot, _ = memory_reading()

        assert tables.memory_table_ranges(memory_app(), snapshot, objects) == ranges

    def test_the_ranges_are_absolute_addresses_of_the_blocks_they_lie_in(self):
        snapshot, _ = split_reading()

        assert tables.memory_table_ranges(memory_app(), snapshot) == [(0x116, 0x116 + 58), (0x150, 0x180),
                                                                      (0x180, 0x1C0)]

    @pytest.mark.parametrize('snapshot', [lambda: {}, lambda: {'tables': None}, lambda: {'tables': {}},
                                          lambda: {'tables': {'layout': 'property'}}])
    def test_a_reading_without_memory_tables_has_no_range(self, snapshot):
        assert tables.memory_table_ranges(memory_app(), snapshot()) == []

    def test_a_property_format_has_no_range(self):
        snapshot, _ = system_b_reading()

        assert tables.memory_table_ranges(system_b(), snapshot) == []

    def test_a_table_outside_every_block_is_refused(self):
        snapshot, _ = memory_reading()
        snapshot['tables']['address_location'] = 0x500

        with refused():
            tables.memory_table_ranges(memory_app(), snapshot)

    def test_the_default_asks_for_all_three_tables(self):
        snapshot, _ = memory_reading()

        assert len(tables.memory_table_ranges(memory_app(), snapshot)) == 3


SYSTEM300 = 'MV-0300-01000001000000000000'


class TestSystem300Rebuild:
    @pytest.fixture
    def device(self, activation):
        app = system_b(mask=SYSTEM300)
        activation(app)
        return app, property_reading()

    def test_the_tables_are_rebuilt_as_element_data_of_the_properties(self, device):
        app, snapshot = device

        result = rebuild(app, snapshot, [], [*B_LINKS, (1, G3)])

        assert result.tables['address_hex'] == hexed('0801', '0802', '0803').hex()
        assert result.tables['association_hex'] == hexed('0101', '0203', '0201', '0301').hex()
        assert result.tables['links'] == [[1, G1], [1, G2], [1, G3], [3, G2]]
        assert result.tables['layout'] == 'property_compact'

    def test_the_object_entries_keep_reserved_and_type_bytes_and_get_flags_and_priority(self, device):
        app, snapshot = device

        result = rebuild(app, snapshot, [], B_LINKS)

        assert result.group['data_hex'] == hexed('009f', '0001', '0001', '0013', '0000', '0000', '00df', '0009',
                                                 '0001').hex()

    def test_the_group_object_table_gets_the_element_count_and_a_checksum(self, device):
        app, snapshot = device

        group = rebuild(app, snapshot, [], B_LINKS).group

        assert group['count'] == 3
        assert group['sha256'] == tables.hashlib.sha256(bytes.fromhex(group['data_hex'])).hexdigest()

    def test_flags_of_an_active_object_are_written_without_the_segment_bit(self, device):
        app, snapshot = device

        result = rebuild(app, snapshot, [], B_LINKS, {'1': EVERYTHING})

        assert bytes.fromhex(result.group['data_hex'])[1] == 0xDF

    def test_the_segments_and_table_segments_are_handed_on_as_copies(self, device):
        app, snapshot = device
        snapshot['table_segments'] = [{'id': 't'}]
        segments = [{'id': 's', 'data_hex': '00'}]

        result = rebuild(app, snapshot, segments, B_LINKS)

        assert result.segments == segments and result.segments is not segments
        assert result.segments[0] is not segments[0]
        assert result.table_segments == [{'id': 't'}] and result.table_segments[0] is not snapshot['table_segments'][0]
        assert result.overlays == []

    def test_a_reading_without_table_segments_key_has_none(self, device):
        app, snapshot = device

        assert rebuild(app, snapshot, [], B_LINKS).table_segments == []

    def test_the_change_record_names_the_active_objects(self, device):
        app, snapshot = device

        assert rebuild(app, snapshot, [], B_LINKS).changes == [
            {'kind': 'communication_table_rebuild', 'target': ['tables', 1, 2, 3],
             'links': [list(link) for link in B_LINKS], 'flags': {}, 'active_objects': [1, 3]}]

    def test_the_reading_stays_unchanged(self, device):
        app, snapshot = device
        before = copy.deepcopy(snapshot)

        rebuild(app, snapshot, [], [*B_LINKS, (1, G3)])

        assert snapshot == before

    def test_four_byte_associations_are_written_as_words(self, activation):
        app = system_b(mask=SYSTEM300)
        activation(app)
        association = hexed('0001', '0001', '0002', '0003', '0002', '0001')
        snapshot = property_reading(association=association, layout='property')

        result = rebuild(app, snapshot, [], [*B_LINKS, (1, G3)])

        assert result.tables['association_hex'].endswith(hexed('0003', '0001').hex())

    @pytest.mark.parametrize('damage', [
        lambda s: s.pop('tables'), lambda s: s.update(tables=None), lambda s: s['tables'].update(layout='memory'),
        lambda s: s.pop('group_object_table'), lambda s: s.update(group_object_table=None),
        lambda s: s.pop('table_properties'), lambda s: s.update(table_properties=[])])
    def test_a_reading_without_the_property_tables_is_refused(self, device, damage):
        app, snapshot = device
        damage(snapshot)

        with refused():
            rebuild(app, snapshot, [], B_LINKS)

    def test_objects_that_the_captured_table_lacks_are_refused(self, activation):
        app = system_b(mask=SYSTEM300, objects=(1, 2, 3, 4))
        activation(app)

        with refused():
            rebuild(app, property_reading(), [], B_LINKS)


class TestCapturedObjects:
    @pytest.mark.parametrize(('make', 'app'), [
        (lambda: system_b_reading()[0], lambda: system_b()),
        (lambda: system_b_reading(layout='property', association=hexed('0001', '0001', '0002', '0003', '0002',
                                                                       '0001'))[0], lambda: system_b())])
    def test_system_b_flags_and_sizes_come_from_the_descriptors(self, make, app):
        flags_ = tables.captured_object_flags(app(), make())
        sizes = tables.captured_object_sizes(app(), make())

        assert set(flags_) == {0, 1, 2, 3} and sizes == {0: 0, 1: 0, 2: 0, 3: 8}
        assert flags_[0] == flags() and flags_[2] == flags()
        assert flags_[1] == flags('update', 'write', 'read', 'communication')
        assert flags_[3] == flags('update', 'transmit', 'write', 'read', 'communication')

    def test_memory_flags_and_sizes_come_from_the_object_table_of_the_reading(self):
        snapshot, _ = memory_reading()
        app = memory_app()

        assert tables.captured_object_flags(app, snapshot) == {
            0: flags('update', 'write', 'read', 'communication'), 1: flags(),
            2: flags('update', 'transmit', 'write', 'read', 'communication')}
        assert tables.captured_object_sizes(app, snapshot) == {0: 0, 1: 0, 2: 8}

    def test_system_300_flags_come_from_the_flag_byte_of_the_entries(self):
        app = system_b(mask=SYSTEM300)

        assert tables.captured_object_flags(app, property_reading())[3] == flags('update', 'transmit', 'write', 'read',
                                                                                'communication')
        assert tables.captured_object_sizes(app, property_reading()) == {0: 0, 1: 0, 2: 0, 3: 0}

    def test_the_four_byte_association_layout_is_read_with_words(self):
        association = hexed('0001', '0001', '0002', '0002', '0001', '0002')
        snapshot, _ = system_b_reading(association=association, layout='property')

        assert tables.captured_object_sizes(system_b(), snapshot) is not None

    def test_the_two_byte_association_layout_is_read_with_bytes(self):
        association = hexed('0101', '0202', '0102')
        snapshot, _ = system_b_reading(association=association, layout='property_compact')

        assert tables.captured_object_sizes(system_b(), snapshot) is not None

    @pytest.mark.parametrize('snapshot', [
        lambda: None, lambda: {}, lambda: {'tables': None}, lambda: {'tables': {'layout': 'memory'}},
        lambda: {'tables': {'layout': 'property'}, 'group_object_table': None}])
    def test_a_reading_without_usable_tables_says_nothing(self, snapshot):
        for app in (system_b(), memory_app(), system_b(mask=SYSTEM300)):
            assert tables.captured_object_flags(app, snapshot()) is None
            assert tables.captured_object_sizes(app, snapshot()) is None

    def test_a_mask_without_formatter_says_nothing(self):
        snapshot, _ = system_b_reading()

        assert tables.captured_object_flags(make_app('MV-091A'), snapshot) is None
        assert tables.captured_object_sizes(make_app('MV-091A'), snapshot) is None

    def test_tables_that_the_formatter_cannot_parse_say_nothing(self):
        snapshot, _ = system_b_reading(association=hexed('0101', '0201', '0203'))

        assert tables.captured_object_flags(system_b(), snapshot) is None

    def test_a_memory_reading_without_the_block_of_a_table_says_nothing(self):
        snapshot, _ = memory_reading()
        snapshot['segments'] = []

        assert tables.captured_object_flags(memory_app(), snapshot) is None

    def test_the_captured_group_objects_are_read_not_the_project(self):
        snapshot, _ = system_b_reading()

        assert tables._captured_objects(system_b(), snapshot)[3].size_code == 8


class TestSnapshotBytes:
    GROUP = {'count': 2, 'data_hex': '9c00dc08'}

    @pytest.mark.parametrize(('width', 'association_count'), [(2, 2), (4, 1)])
    def test_every_table_starts_with_its_element_count_as_a_word(self, width, association_count):
        tables_ = {'address_hex': '08010802', 'association_hex': '01010203'}

        raw = tables._snapshot_bytes(tables_, self.GROUP, width)

        assert raw.address == hexed('0002', '0801', '0802')
        assert raw.association == association_count.to_bytes(2, 'big') + bytes.fromhex('01010203')
        assert raw.objects == hexed('0002', '9c00', 'dc08')

    def test_the_acknowledge_table_is_handed_on_or_empty(self):
        with_ack = {'address_hex': '', 'association_hex': '', 'acknowledge_hex': '0301'}

        assert tables._snapshot_bytes(with_ack, self.GROUP, 2).acknowledge == b'\x03\x01'
        assert tables._snapshot_bytes({'address_hex': '', 'association_hex': ''}, self.GROUP, 2).acknowledge == b''

    def test_empty_tables_have_the_count_zero(self):
        raw = tables._snapshot_bytes({'address_hex': '', 'association_hex': ''}, {'count': 0, 'data_hex': ''}, 2)

        assert (raw.address, raw.association, raw.objects) == (b'\0\0', b'\0\0', b'\0\0')


def activation_object(number, active=False, priority=3, size_code=0):
    return SimpleNamespace(number=number, active=active, priority=priority, size_code=size_code)


class TestInferredActivation:
    """What link evidence or a manufacturer default decides against the captured object table: the device wins."""
    REFS = {'r1': SimpleNamespace(number=1, priority='Low', object_size='1 Bit'),
            'r2': SimpleNamespace(number=2, priority='High', object_size='1 Byte'),
            'r3': SimpleNamespace(number=3, priority='Low', object_size='1 Bit')}

    def before(self, sources, states=None):
        numbers = states or {n: True for n in sources}
        refs = {f'r{n}': state for n, state in numbers.items()}
        return Activation(refs=refs, numbers=numbers, sources=dict(sources), conflicts={}, assigned={},
                          open_numbers=frozenset())

    def contradicted(self, sources, captured, states=None):
        app = SimpleNamespace(object_ref=self.REFS.get)
        return tables._contradicted_inferences(app, SimpleNamespace(objects=captured), self.before(sources, states))

    @pytest.mark.parametrize('source', [LINK, DEFAULT])
    def test_an_inferred_active_object_that_matches_priority_and_size_is_kept(self, source):
        captured = [activation_object(0), activation_object(1, True, 3, 0)]

        assert self.contradicted({1: source}, captured) == set()

    @pytest.mark.parametrize(('priority', 'size'), [(2, 0), (3, 1), (0, 0), (1, 7)])
    def test_an_inferred_active_object_with_another_priority_or_size_is_contradicted(self, priority, size):
        captured = [activation_object(0), activation_object(1, True, priority, size)]

        assert self.contradicted({1: LINK}, captured) == {1}

    def test_the_priority_and_size_of_the_object_reference_decide(self):
        captured = [activation_object(0), activation_object(1), activation_object(2, True, 1, 7)]

        assert self.contradicted({2: DEFAULT}, captured) == set()

    @pytest.mark.parametrize('source', [DEVICE, CONFLICT, REQUEST])
    def test_a_decision_that_the_device_or_the_request_made_is_never_contradicted(self, source):
        captured = [activation_object(0), activation_object(1, True, 0, 9)]

        assert self.contradicted({1: source}, captured) == set()

    def test_an_inferred_inactive_object_is_contradicted_when_the_capture_shows_it_active(self):
        captured = [activation_object(0), activation_object(1, True)]

        assert self.contradicted({1: LINK}, captured, {1: False}) == {1}

    def test_an_inferred_inactive_object_that_the_capture_shows_inactive_is_kept(self):
        captured = [activation_object(0), activation_object(1, False, 0, 9)]

        assert self.contradicted({1: LINK}, captured, {1: False}) == set()

    def test_an_inferred_active_object_without_active_reference_is_contradicted(self):
        captured = [activation_object(0), activation_object(1, True)]
        before = Activation(refs={'r1': False}, numbers={1: True}, sources={1: LINK}, conflicts={}, assigned={},
                            open_numbers=frozenset())
        app = SimpleNamespace(object_ref=self.REFS.get)

        assert tables._contradicted_inferences(app, SimpleNamespace(objects=captured), before) == {1}

    @pytest.mark.parametrize(('number', 'result'), [(1, {1}), (2, set()), (3, set())])
    def test_an_object_beyond_the_captured_table_is_not_contradicted(self, number, result):
        captured = [activation_object(0), activation_object(1, True, 0, 5)]

        assert self.contradicted({number: LINK}, captured, {number: number == 1}) == result

    def test_every_inferred_object_is_checked(self):
        captured = [activation_object(0), activation_object(1, True, 0, 0), activation_object(2, True, 3, 0),
                    activation_object(3, True, 0, 0)]

        assert self.contradicted({1: LINK, 2: DEFAULT, 3: LINK}, captured) == {1, 2, 3}

    def resolved(self, sources, open_numbers=frozenset()):
        refs = {'r1': True, 'r2': False, 'r3': None}
        return Activation(refs=refs, numbers={1: True, 2: False, 3: None}, sources=dict(sources),
                          conflicts={3: 'c'}, assigned={'p': '1'}, open_numbers=frozenset(open_numbers),
                          defaulted=frozenset({'p'}))

    APP = SimpleNamespace(object_ref=lambda ref: SimpleNamespace(number=int(ref[1:])))

    def test_without_contradicted_numbers_the_activation_stays_as_it_is(self):
        resolved = self.resolved({1: LINK})

        assert tables._without_inferences(self.APP, resolved, set()) is resolved

    def test_a_contradicted_number_that_the_device_decided_stays_decided(self):
        resolved = self.resolved({1: DEVICE})

        assert tables._without_inferences(self.APP, resolved, {1}) is resolved

    @pytest.mark.parametrize('source', [LINK, DEFAULT])
    def test_a_contradicted_inferred_number_is_left_open(self, source):
        resolved = self.resolved({1: source, 2: DEVICE}, open_numbers={1, 3})

        result = tables._without_inferences(self.APP, resolved, {1})

        assert result.refs == {'r1': None, 'r2': False, 'r3': None}
        assert result.numbers == {1: None, 2: False, 3: None}
        assert result.sources == {2: DEVICE} and result.open_numbers == frozenset({3})

    def test_the_other_fields_of_the_activation_stay(self):
        resolved = self.resolved({1: LINK})

        result = tables._without_inferences(self.APP, resolved, {1})

        assert (result.conflicts, result.assigned, result.defaulted) == (resolved.conflicts, resolved.assigned,
                                                                         resolved.defaulted)

    def test_only_the_inferred_ones_of_several_numbers_are_left_open(self):
        resolved = self.resolved({1: LINK, 2: DEVICE, 3: DEFAULT})

        result = tables._without_inferences(self.APP, resolved, {1, 2, 3})

        assert result.numbers == {1: None, 2: False, 3: None} and result.sources == {2: DEVICE}
        assert result.refs['r2'] is False

    def test_the_given_activation_is_not_changed(self):
        resolved = self.resolved({1: LINK})

        tables._without_inferences(self.APP, resolved, {1})

        assert resolved.refs['r1'] is True and resolved.numbers[1] is True and 1 in resolved.sources


class TestActivation:
    @pytest.fixture
    def decoded(self, monkeypatch):
        calls = []

        def install(values):
            def decode(app, snapshot, **options):
                calls.append((app, snapshot, options))
                return {'values': values, 'other': 'x'}
            monkeypatch.setattr('knxplain.configuration.decoding.decode_snapshot', decode)
            return calls
        return install

    def test_the_reading_is_decoded_for_its_own_device_and_product(self, decoded):
        calls = decoded({})
        app = system_b(selector=PLAIN_SELECTOR)
        snapshot = {'address': '1.1.9', 'source_sha256': SOURCE, 'tables': {}}

        tables._activation(app, snapshot, {})

        assert calls == [(app, snapshot, {'address': '1.1.9', 'product_sha256': SOURCE})]

    def test_the_captured_links_are_the_evidence_of_the_device_state(self, decoded):
        decoded({})
        app = system_b(selector=PLAIN_SELECTOR)
        snapshot = {'address': 'a', 'source_sha256': 's', 'tables': {'links': [[3, G2], [3, G1]]}}

        requested, before = tables._activation(app, snapshot, {})

        assert before.numbers == {1: True, 2: False, 3: True} and before.sources[3] == LINK
        assert requested.numbers == before.numbers

    def test_a_reading_without_links_gives_no_evidence(self, decoded):
        decoded({})
        app = system_b(selector=PLAIN_SELECTOR)

        _, before = tables._activation(app, {'address': 'a', 'source_sha256': 's', 'tables': {}}, {})

        assert before.numbers[3] is None

    def test_the_decoded_values_decide_the_device_state(self, decoded):
        decoded(OFF)
        app = system_b()

        _, before = tables._activation(app, {'address': 'a', 'source_sha256': 's', 'tables': {}}, {})

        assert before.numbers == {1: True, 2: False, 3: True}

    def test_the_requested_values_apply_over_the_device_state(self, decoded):
        decoded(OFF)
        app = system_b()

        requested, before = tables._activation(app, {'address': 'a', 'source_sha256': 's', 'tables': {}}, ON)

        assert requested.numbers == {1: True, 2: True, 3: False}
        assert before.numbers == {1: True, 2: False, 3: True}

    def test_the_notes_name_the_conflicts_of_the_device_in_order_of_the_object_number(self, monkeypatch):
        monkeypatch.setattr('knxplain.configuration.activation_resolution.default_notes',
                            lambda app, before, requested, values: ['default'])
        requested = SimpleNamespace(conflicts={5: 'five', 2: 'two'})

        assert tables.activation_notes(None, None, requested, {}) == ['two', 'five', 'default']

    def test_the_notes_ask_for_the_default_notes_with_all_arguments(self, monkeypatch):
        seen = []
        monkeypatch.setattr('knxplain.configuration.activation_resolution.default_notes',
                            lambda *args: seen.append(args) or [])

        tables.activation_notes('app', 'before', SimpleNamespace(conflicts={}), 'values')

        assert seen[0][0] == 'app' and seen[0][1] == 'before' and seen[0][3] == 'values'

    def test_a_conflict_of_the_device_reaches_the_change_record_as_a_note(self, activation):
        app = system_b()
        snapshot, segments = system_b_reading()
        activation(app, ON)

        record = rebuild(app, snapshot, segments, [(1, G1), (3, G2)], values=ON).changes[0]

        assert len(record['warnings']) == 1 and translated(record['warnings'][0])
        assert record['active_objects'] == [1, 2]


class TestLinkAdditions:
    ADDRESS = hexed('0801', '0802')
    ASSOCIATION = hexed('0001', '0001', '0002', '0001', '0002', '0003')

    @pytest.fixture
    def device(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(address=self.ADDRESS, association=self.ASSOCIATION, layout='property',
                                              free=b'\xff' * 16)
        return app, snapshot, segments

    def add(self, device, additions, values=OFF):
        return tables.apply_link_additions(device[0], device[1], device[2], additions, values)

    def test_a_new_link_extends_both_tables_in_their_allocations(self, device):
        segments, _, _ = self.add(device, [[1, G3]])

        assert segments[0]['data_hex'] == hexed('0003', '0801', '0802', '0803', *['ffff'] * 7).hex()
        assert segments[1]['data_hex'] == hexed('0004', '0001', '0001', '0002', '0001', '0003', '0001', '0002',
                                                '0003', *['ffff'] * 6).hex()

    def test_the_checksums_of_the_tables_follow_the_new_bytes(self, device):
        segments, _, _ = self.add(device, [[1, G3]])

        for segment in segments[:2]:
            raw = bytes.fromhex(segment['data_hex'])
            assert segment['sha256'] == tables.hashlib.sha256(raw).hexdigest()
            assert segment['candidate_crc16_ccitt_false'] == f'{tables.binascii.crc_hqx(raw, 0xffff):04x}'
            assert segment['size'] == len(raw)

    def test_the_group_object_table_is_not_touched(self, device):
        segments, _, _ = self.add(device, [[1, G3]])

        assert segments[2] == device[2][2]

    def test_the_tables_of_the_reading_get_the_new_links_sorted(self, device):
        _, result, _ = self.add(device, [[1, G3], [3, G1]])

        assert result['address_hex'] == hexed('0801', '0802', '0803').hex()
        assert result['links'] == [[1, G1], [1, G2], [1, G3], [3, G1], [3, G2]]
        assert result['layout'] == 'property'

    def test_the_association_entries_are_kept_and_the_new_ones_follow_their_object(self, device):
        _, result, _ = self.add(device, [[1, G3], [3, G1]])

        assert result['association_hex'] == hexed('0001', '0001', '0002', '0001', '0003', '0001', '0002', '0003',
                                                  '0001', '0003').hex()

    def test_every_addition_is_one_change_record(self, device):
        _, _, changes = self.add(device, [[1, G3], [3, G1]])

        assert changes == [{'kind': 'group_link_addition', 'object_number': 1, 'group_address': G3,
                            'target': ['tables', 1, 2]},
                           {'kind': 'group_link_addition', 'object_number': 3, 'group_address': G1,
                            'target': ['tables', 1, 2]}]

    def test_the_given_segments_and_the_reading_are_not_changed(self, device):
        before = copy.deepcopy(device[1:])

        self.add(device, [[1, G3]])

        assert device[1:] == before

    def test_up_to_256_additions_are_accepted(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(address=self.ADDRESS, association=self.ASSOCIATION, layout='property',
                                              free=b'\xff' * 4000)
        additions = [[1, f'2/0/{n}'] for n in range(1, 256)] + [[1, '2/1/0']]

        _, result, changes = tables.apply_link_additions(app, snapshot, segments, additions, OFF)

        assert len(additions) == 256 and len(changes) == 256 and len(result['links']) == 259

    def test_257_additions_are_refused(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(address=self.ADDRESS, association=self.ASSOCIATION, layout='property',
                                              free=b'\xff' * 4000)
        additions = [[1, f'2/0/{n}'] for n in range(1, 256)] + [[1, '2/1/0'], [1, '2/1/1']]

        with refused():
            tables.apply_link_additions(app, snapshot, segments, additions, OFF)

    @pytest.mark.parametrize('additions', [lambda: (), lambda: [], lambda: None, lambda: 'x', lambda: {}])
    def test_the_additions_are_a_nonempty_list(self, device, additions):
        with refused():
            self.add(device, additions())

    def test_a_secure_product_is_refused_first(self, activation):
        app = secure_app()

        with pytest.raises(CommunicationSecurityError):
            tables.apply_link_additions(app, {}, [], 'garbage', {})

    def test_a_reading_without_tables_is_refused(self, device):
        device[1]['tables'] = None

        with refused():
            self.add(device, [[1, G3]])

    def test_a_reading_without_tables_key_is_refused(self, device):
        del device[1]['tables']

        with refused():
            self.add(device, [[1, G3]])

    @pytest.mark.parametrize('row', [
        lambda: (1, G3), lambda: [1], lambda: [1, G3, 1], lambda: ['1', G3], lambda: [True, G3], lambda: [1, 5],
        lambda: [1, None], lambda: [2, G3], lambda: [4, G3], lambda: [0, G3], lambda: [9, G3]])
    def test_a_link_addition_is_an_active_object_and_a_group_text(self, device, row):
        with refused():
            self.add(device, [row()])

    @pytest.mark.parametrize('group', ['0/0/0', '01/0/3', '1/0/03', '32/0/1', '1/8/1', '1/0/256'])
    def test_the_group_address_must_be_canonical_and_not_zero(self, device, group):
        with pytest.raises(ValueError):
            self.add(device, [[1, group]])

    @pytest.mark.parametrize('group', ['0/0/0', '01/0/3'])
    def test_a_noncanonical_group_address_is_refused_with_a_translated_text(self, device, group):
        with refused():
            self.add(device, [[1, group]])

    def test_an_active_object_beyond_the_captured_object_table_is_refused(self, activation):
        app = system_b(objects=(1, 2, 3, 4), dynamic=SWITCH + obj(4))
        activation(app)
        snapshot, segments = system_b_reading(free=b'\xff' * 16)

        with refused():
            tables.apply_link_additions(app, snapshot, segments, [[4, G3]], OFF)

    def test_the_last_captured_object_may_get_a_link(self, device):
        _, _, changes = self.add(device, [[3, G3]])

        assert changes[0]['object_number'] == 3

    def test_a_reading_without_group_object_table_has_no_object_to_link(self, device):
        device[1]['group_object_table'] = None

        with refused():
            self.add(device, [[1, G3]])

    @pytest.mark.parametrize('layout', ['property_compact', 'memory'])
    def test_only_the_property_layout_with_four_byte_entries_is_supported(self, device, layout):
        device[1]['tables']['layout'] = layout

        with refused():
            self.add(device, [[1, G3]])

    @pytest.mark.parametrize('additions', [lambda: [[1, G3], [1, G3]], lambda: [[1, G1]], lambda: [[3, G2]],
                                           lambda: [[1, G3], [3, G2]]])
    def test_a_repeated_or_already_existing_link_is_refused(self, device, additions):
        with refused():
            self.add(device, additions())

    def test_the_same_group_for_another_object_is_no_duplicate(self, device):
        _, result, _ = self.add(device, [[3, G1]])

        assert [3, G1] in result['links']

    @pytest.mark.parametrize('damage', [
        lambda s: s.pop(0), lambda s: s[0].update(offset=2), lambda s: s[0].update(kind='absolute'),
        lambda s: s.append(dict(s[0])), lambda s: s[0].update(object_index=4)])
    def test_every_table_needs_one_complete_relative_allocation_at_offset_zero(self, device, damage):
        damage(device[2])

        with refused():
            self.add(device, [[1, G3]])

    def test_the_association_table_needs_its_own_allocation(self, device):
        device[2].pop(1)

        with refused():
            self.add(device, [[1, G3]])

    def test_the_allocation_must_start_with_the_captured_count_and_elements(self, device):
        device[2][0] = relative_segment(1, hexed('0801', '0803'), 2, b'\xff' * 16)

        with refused():
            self.add(device, [[1, G3]])

    def test_the_allocation_of_the_association_table_must_agree_with_the_capture_too(self, device):
        device[2][1] = relative_segment(2, hexed('0001', '0001', '0002', '0001', '0002', '0004'), 3, b'\xff' * 16)

        with refused():
            self.add(device, [[1, G3]])

    def test_a_table_that_outgrows_its_allocation_is_refused(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(address=self.ADDRESS, association=self.ASSOCIATION, layout='property',
                                              free=b'')

        with refused():
            tables.apply_link_additions(app, snapshot, segments, [[1, G3]], OFF)

    @pytest.mark.parametrize(('free', 'accepted'), [(4, True), (3, False)])
    def test_a_table_that_fills_its_allocation_exactly_is_accepted(self, activation, free, accepted):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(address=self.ADDRESS, association=self.ASSOCIATION, layout='property')
        segments[0] = relative_segment(1, self.ADDRESS, 2, b'\xff' * 2)
        segments[1] = relative_segment(2, self.ASSOCIATION, 3, b'\xff' * free)

        if accepted:
            result = tables.apply_link_additions(app, snapshot, segments, [[1, G3]], OFF)[0]
            assert len(result[1]['data_hex']) == 2 * 18
        else:
            with refused():
                tables.apply_link_additions(app, snapshot, segments, [[1, G3]], OFF)

    def test_an_object_that_the_requested_activation_holds_active_takes_links(self, device):
        _, _, changes = self.add(device, [[2, G3]], ON)

        assert changes[0]['object_number'] == 2

    def test_an_object_that_the_requested_activation_switches_off_takes_no_link(self, device):
        with refused():
            self.add(device, [[3, G3]], ON)

    def test_an_undecided_object_takes_no_link(self, activation):
        app = system_b(selector=PLAIN_SELECTOR)
        activation(app, {})
        snapshot, segments = system_b_reading(address=self.ADDRESS, association=self.ASSOCIATION, layout='property',
                                              free=b'\xff' * 16)

        with refused():
            tables.apply_link_additions(app, snapshot, segments, [[2, G3]], {})


CONFLICT_DYNAMIC = obj(0) + choose(1, when(1, obj(1)), otherwise(obj(2)))


class TestCopiesOfTheReading:
    def test_system_b_hands_on_copies_of_the_nested_values(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(notes=['x'])
        snapshot['group_object_table']['more'] = ['y']

        result = rebuild(app, snapshot, segments, B_LINKS)

        assert result.tables['notes'] == ['x'] and result.group['more'] == ['y']
        assert result.tables['notes'] is not snapshot['tables']['notes']
        assert result.group['more'] is not snapshot['group_object_table']['more']

    def test_system_300_hands_on_copies_of_the_nested_values(self, activation):
        app = system_b(mask=SYSTEM300)
        activation(app)
        snapshot = property_reading()
        snapshot['tables']['notes'] = ['x']
        snapshot['group_object_table']['more'] = ['y']

        result = rebuild(app, snapshot, [], B_LINKS)

        assert result.tables['notes'] is not snapshot['tables']['notes'] and result.tables['notes'] == ['x']
        assert result.group['more'] is not snapshot['group_object_table']['more'] and result.group['more'] == ['y']

    def test_a_memory_format_hands_on_copies_of_the_nested_values(self, activation):
        app = memory_app()
        activation(app, {})
        snapshot, segments = memory_reading()
        snapshot['tables']['notes'] = ['x']
        snapshot['group_object_table'] = {'count': 3, 'more': ['y']}

        result = rebuild(app, snapshot, segments, NEW_LINKS, values={})

        assert result.tables['notes'] == ['x'] and result.tables['notes'] is not snapshot['tables']['notes']
        assert result.group['more'] is not snapshot['group_object_table']['more']

    def test_the_link_additions_hand_on_a_copy_of_the_tables(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(address=hexed('0801', '0802'), layout='property', notes=['x'],
                                              association=hexed('0001', '0001', '0002', '0001', '0002', '0003'),
                                              free=b'\xff' * 16)

        _, result, _ = tables.apply_link_additions(app, snapshot, segments, [[1, G3]], OFF)

        assert result['notes'] == ['x'] and result['notes'] is not snapshot['tables']['notes']

    def test_system_b_without_table_segments_key_has_none(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        assert 'table_segments' not in snapshot
        assert rebuild(app, snapshot, segments, B_LINKS).table_segments == []

    def test_a_reading_without_links_key_has_no_captured_links(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()
        del snapshot['tables']['links']

        assert rebuild(app, snapshot, segments, B_LINKS).tables['links'] == [list(link) for link in B_LINKS]


class TestWarningsOfEveryFormat:
    def test_a_conflict_of_the_device_is_a_warning_of_a_system_300_rebuild(self, activation):
        app = system_b(mask=SYSTEM300)
        activation(app, ON)

        record = rebuild(app, property_reading(), [], [(1, G1), (3, G2)], values=ON).changes[0]

        assert len(record['warnings']) == 1 and translated(record['warnings'][0])

    def test_a_conflict_of_the_device_is_a_warning_of_a_memory_rebuild(self, activation):
        app = memory_app(static=MEMORY_SELECTOR, dynamic=CONFLICT_DYNAMIC)
        activation(app, ON)
        snapshot, segments = memory_reading()

        record = rebuild(app, snapshot, segments, [(0, G1), (2, G2)], values=ON).changes[0]

        assert len(record['warnings']) == 1 and translated(record['warnings'][0])

    def test_system_300_writes_the_element_count_of_the_objects(self, activation):
        app = system_b(mask=SYSTEM300, objects=(1, 2), dynamic=obj(1) + obj(2))
        activation(app, {})

        group = rebuild(app, property_reading(), [], [(1, G1)], values={}).group

        assert group['count'] == 2 and len(bytes.fromhex(group['data_hex'])) == 12

    def test_a_preset_object_count_of_the_product_is_a_warning_of_a_memory_rebuild(self, activation):
        import base64
        data = base64.b64encode(bytes((5,))).decode()
        code = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                f'<AbsoluteSegment Id="X" Address="384" Size="1"><Data>{data}</Data></AbsoluteSegment>')
        app = memory_app(code=code)
        activation(app, {})
        snapshot, segments = memory_reading()

        record = rebuild(app, snapshot, segments, NEW_LINKS, values={}).changes[0]

        assert len(record['warnings']) == 1


class TestObjectNumbersOfTheFormat:
    @pytest.mark.parametrize('key', ['0', '4'])
    def test_system_b_objects_are_numbered_from_one_up_to_the_highest_number(self, activation, key):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        with refused():
            rebuild(app, snapshot, segments, B_LINKS, {key: EVERYTHING})

    @pytest.mark.parametrize(('key', 'accepted'), [('0', True), ('2', True), ('3', False)])
    def test_memory_objects_are_numbered_from_zero_up_to_the_highest_number(self, activation, key, accepted):
        app = memory_app()
        activation(app, {})
        snapshot, segments = memory_reading()

        def run():
            return rebuild(app, snapshot, segments, NEW_LINKS, {key: EVERYTHING}, {})

        if accepted:
            assert run().changes[0]['flags'] == {key: EVERYTHING}
        else:
            with refused():
                run()


class TestSendingStateOfKeptLinks:
    def test_the_captured_sending_link_stays_the_sending_link_whatever_the_link_order(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(association=hexed('0201', '0203', '0101'))

        result = rebuild(app, snapshot, segments, [(1, G1), (1, G2), (3, G2)])

        assert reread(app, result).associations == ((1, 1, True), (1, 3, True), (0, 1, False))

    def test_a_sending_link_that_stays_is_not_replaced_by_an_earlier_kept_link(self):
        sending = {(0x802, 1): False, (0x801, 1): True, (0x803, 1): False}

        assert tables._promoted(sending, [(1, 0x802), (1, 0x801)]) == sending

    def test_a_sending_state_of_two_entries_for_one_pair_is_kept_in_either_order(self):
        captured = SimpleNamespace(addresses=(0x801,), associations=((0, 1, True), (0, 1, False)))

        assert tables._captured_sending(captured) == {(0x801, 1): True}

    def test_the_active_reference_of_an_object_gives_its_size_not_the_last_reference(self, activation):
        app = system_b(refs=extra_object_ref(1, 2, '1 Byte'))
        activation(app)
        snapshot, segments = system_b_reading()

        result = rebuild(app, snapshot, segments, B_LINKS)

        assert result.group['data_hex'].startswith('9f00')


class TestWhatReachesTheActivation:
    def test_the_application_the_reading_and_the_values_reach_the_activation(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        rebuild(app, snapshot, segments, B_LINKS)

        assert activation.calls == [(app, snapshot, OFF)]

    def test_the_default_notes_get_the_application_and_the_values(self, activation, monkeypatch):
        seen = []
        monkeypatch.setattr('knxplain.configuration.activation_resolution.default_notes',
                            lambda *args: seen.append(args) or [])
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading()

        rebuild(app, snapshot, segments, B_LINKS)

        assert seen[0][0] is app and seen[0][3] == OFF

    def test_link_additions_ask_for_the_activation_of_the_application(self, activation):
        app = system_b()
        activation(app)
        snapshot, segments = system_b_reading(address=hexed('0801', '0802'), layout='property',
                                              association=hexed('0001', '0001', '0002', '0001', '0002', '0003'),
                                              free=b'\xff' * 16)

        tables.apply_link_additions(app, snapshot, segments, [[1, G3]], OFF)

        assert activation.calls[0][0] is app and activation.calls[0][2] == OFF


class TestSecureProductWithSecurityOff:
    def test_the_tables_of_a_secure_product_are_rebuilt_when_the_reading_proves_security_off(self, activation):
        app = system_b(program='IsSecureEnabled="true"')
        activation(app)
        snapshot, segments = system_b_reading()
        snapshot.update(security('off'))

        result = apply_table_configuration(app, snapshot, segments,
                                           {'links': [list(link) for link in B_LINKS], 'flags': {}}, OFF)

        assert result[2]['links'] == [list(link) for link in B_LINKS]

    def test_the_links_of_a_secure_product_are_added_when_the_reading_proves_security_off(self, activation):
        app = system_b(program='IsSecureEnabled="true"')
        activation(app)
        snapshot, segments = system_b_reading(address=hexed('0801', '0802'), layout='property',
                                              association=hexed('0001', '0001', '0002', '0001', '0002', '0003'),
                                              free=b'\xff' * 16)
        snapshot.update(security('off'))

        assert tables.apply_link_additions(app, snapshot, segments, [[1, G3]], OFF)[2][0]['group_address'] == G3

    def test_without_proof_of_security_off_the_links_are_not_added(self, activation):
        app = system_b(program='IsSecureEnabled="true"')
        activation(app)
        snapshot, segments = system_b_reading()

        with pytest.raises(CommunicationSecurityError):
            tables.apply_link_additions(app, snapshot, segments, [[1, G3]], OFF)


class TestCapturedBase:
    def test_a_memory_application_needs_a_memory_layout(self):
        snapshot, _ = memory_reading()
        snapshot['tables']['layout'] = 'property'
        app = memory_app()

        with refused():
            tables._captured_base(app, snapshot, formatter_for(app))

    @pytest.mark.parametrize('reading', [memory_reading, system_b_reading], ids=['memory', 'property'])
    def test_a_reading_without_a_table_layout_is_an_unsupported_format(self, reading):
        snapshot, _ = reading()
        del snapshot['tables']['layout']
        app = memory_app() if reading is memory_reading else system_b()

        with refused() as caught:
            tables._captured_base(app, snapshot, formatter_for(app))

        assert caught.value.args[0].source == 'Unsupported or missing communication table format'

    def test_the_tables_come_with_their_places_in_memory(self):
        snapshot, _ = memory_reading()
        app = memory_app()

        base = tables._captured_base(app, snapshot, formatter_for(app))

        assert base.locations == {'address': 0x116, 'association': 0x150, 'objects': 0x180}
        assert base.address.startswith(hexed('03', OWN, '0801', '0802')) and len(base.address) == 0x50 - 0x16

    def test_the_tables_may_lie_in_segments_of_their_own(self):
        snapshot, _ = split_reading()

        assert tables.captured_object_sizes(memory_app(), snapshot) == {0: 0, 1: 0, 2: 8}

    def test_a_reading_without_table_segments_key_is_read_from_its_segments(self):
        snapshot, _ = memory_reading()
        del snapshot['table_segments']

        assert tables.captured_object_sizes(memory_app(), snapshot) == {0: 0, 1: 0, 2: 8}
        assert len(tables.memory_table_ranges(memory_app(), snapshot)) == 3
