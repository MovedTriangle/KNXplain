"""The communication objects of a device: entries from the product, active references and the reconciliation."""
import copy
from types import MappingProxyType

import pytest

from configuration.activation_xml import choose, extra_object_ref, obj, oid, otherwise, selectors, when
from configuration.conftest import APP, translated
from devices.profile_data import SELECTOR, device_raw, object_app
from knxplain.devices.objects import (_one_per_number, active_refs, dpt_dict, fallback_refs, local_key, object_entry,
                                      reconcile_objects)
from knxplain.products.application import ObjectRef

DEVICE = 'd' * 32
CREATED = 'Object {number} ({name}) is now active and was created'
KEPT = 'Object {number} is no longer active by its parameters, but stays because of links or changed flags'
REMOVED = 'Object {number} is no longer active and was removed'


def object_ref(**changes):
    values = dict(ref_id=f'{APP}_O-4_R-1', number=4, text='Text', function_text='Function',
                  datapoint_types=('1.001', '5'), sends=True, receives=False, object_size='1 Bit', priority='Low',
                  default_flags={})
    return ObjectRef(**{**values, **changes})


class TestDptDict:
    @pytest.mark.parametrize('label, main, sub', [
        ('1.001', 1, 1), ('5', 5, None), ('9.030', 9, 30), ('232.600', 232, 600), ('1.000', 1, 0), ('20', 20, None),
    ])
    def test_a_label_is_split_into_main_and_sub_number(self, label, main, sub):
        assert dpt_dict(label) == {'main': main, 'sub': sub}

    @pytest.mark.parametrize('label', ['', 'x', 'a.001', '1.x', '.'])
    def test_a_label_without_numbers_is_refused(self, label):
        with pytest.raises(ValueError):
            dpt_dict(label)


class TestObjectEntry:
    def test_the_entry_holds_the_texts_numbers_and_types_of_the_reference(self):
        entry = object_entry(DEVICE, object_ref())
        assert (entry['number'], entry['text'], entry['function_text'], entry['device_id']) == (
            4, 'Text', 'Function', DEVICE)
        assert entry['dpts'] == [{'main': 1, 'sub': 1}, {'main': 5, 'sub': None}]

    @pytest.mark.parametrize('sends, receives', [(True, False), (False, True), (True, True), (False, False)])
    def test_the_defaults_suggest_write_for_a_receiver_and_transmit_for_a_sender(self, sends, receives):
        flags = object_entry(DEVICE, object_ref(sends=sends, receives=receives))['flags']
        assert flags == {'read': False, 'write': receives, 'communication': True, 'update': False,
                         'read_on_init': False, 'transmit': sends}

    def test_without_types_there_are_no_dpts(self):
        assert object_entry(DEVICE, object_ref(datapoint_types=()))['dpts'] == []

    def test_an_entry_has_no_links_unless_they_are_given(self):
        assert object_entry(DEVICE, object_ref())['group_address_links'] == []
        assert object_entry(DEVICE, object_ref(), None)['group_address_links'] == []

    def test_the_given_links_are_copied(self):
        links = ['1/0/1', '1/0/2']
        entry = object_entry(DEVICE, object_ref(), links)
        links.append('1/0/3')
        assert entry['group_address_links'] == ['1/0/1', '1/0/2']

    def test_two_entries_do_not_share_their_flags_or_links(self):
        first, second = object_entry(DEVICE, object_ref()), object_entry(DEVICE, object_ref())
        first['flags']['read'] = True
        first['group_address_links'].append('1/0/1')
        assert second['flags']['read'] is False and second['group_address_links'] == []

    def test_the_entry_has_exactly_the_fields_of_a_project_object(self):
        assert set(object_entry(DEVICE, object_ref())) == {
            'number', 'text', 'function_text', 'dpts', 'flags', 'device_id', 'group_address_links'}

    def test_an_entry_from_a_real_application_reads_its_attributes(self):
        app = object_app({2: 'FunctionText="Switch" DatapointType="DPST-1-1 DPST-5-1"'})
        entry = object_entry(DEVICE, app.object_ref(oid(2)))
        assert (entry['number'], entry['function_text']) == (2, 'Switch')
        assert entry['dpts'] == [{'main': 1, 'sub': 1}, {'main': 5, 'sub': 1}]


class TestLocalKey:
    def test_the_key_is_the_reference_without_the_application_prefix(self):
        app = object_app()
        assert local_key(app, app.object_ref(oid(2))) == 'O-2_R-1'


class TestActiveRefs:
    def test_without_values_the_references_that_the_product_shows_by_default_are_active(self):
        assert sorted(active_refs(object_app())) == [1, 2]

    def test_the_references_are_returned_by_object_number(self):
        refs = active_refs(object_app())
        assert refs[2].ref_id == oid(2) and refs[1].number == 1

    def test_a_value_activates_the_object_of_its_branch(self):
        assert sorted(active_refs(object_app(), {SELECTOR: '2'})) == [1, 3]

    def test_a_value_that_no_branch_names_leaves_only_the_fixed_objects(self):
        assert sorted(active_refs(object_app(), {SELECTOR: '0'})) == [1]

    def test_an_empty_set_of_values_uses_the_defaults_of_the_product(self):
        assert sorted(active_refs(object_app(), {})) == [1, 2]

    def test_any_mapping_of_values_is_accepted_and_not_changed(self):
        values = MappingProxyType({SELECTOR: '2'})
        assert sorted(active_refs(object_app(), values)) == [1, 3]
        assert values == {SELECTOR: '2'}

    def test_a_dictionary_of_values_is_not_changed(self):
        values = {SELECTOR: '2'}
        active_refs(object_app(), values)
        assert values == {SELECTOR: '2'}

    UNDECIDED = dict(static=selectors(1), dynamic=obj(1) + choose(1, when('1', obj(2)), when('2', obj(3)),
                                                                    otherwise()))

    def test_without_a_decision_only_the_certain_objects_are_active(self):
        assert sorted(active_refs(object_app(**self.UNDECIDED), {})) == [1]

    @pytest.mark.parametrize('links, active', [((3,), [1, 3]), ((2,), [1, 2]), ((1,), [1]), ((), [1])],
                             ids=['object_3', 'object_2', 'object_1', 'no_links'])
    def test_the_linked_objects_of_a_reading_narrow_an_undecided_selector(self, links, active):
        assert sorted(active_refs(object_app(**self.UNDECIDED), {}, set(links))) == active

    def test_one_reference_per_number_the_first_by_id(self):
        app = object_app(objects=(1,), refs=extra_object_ref(1, 2), static=selectors(1, values={1: '1'}),
                         dynamic=obj(1, 2) + obj(1, 1))
        assert active_refs(app)[1].ref_id == oid(1, 1)
        assert active_refs(app, {SELECTOR: '1'})[1].ref_id == oid(1, 1)

    def test_a_reference_without_an_object_number_is_not_returned(self):
        app = object_app(objects=(1, 2), unnumbered=(2,), static=selectors(1), dynamic=obj(1) + obj(2))
        assert sorted(active_refs(app)) == [1] and sorted(active_refs(app, {})) == [1]

    def test_an_unknown_reference_id_is_skipped(self):
        assert _one_per_number(object_app(), {oid(1), 'no-such-reference'}).keys() == {1}


class TestFallbackRefs:
    def test_every_object_number_has_a_reference_also_when_it_is_not_active(self):
        assert sorted(fallback_refs(object_app())) == [1, 2, 3]

    def test_the_reference_of_a_number_is_the_one_with_that_number(self):
        refs = fallback_refs(object_app())
        assert {number: ref.ref_id for number, ref in refs.items()} == {1: oid(1), 2: oid(2), 3: oid(3)}

    def test_a_reference_that_is_active_by_default_comes_before_a_lower_one_that_is_not(self):
        app = object_app(objects=(1,), refs=extra_object_ref(1, 2), static=selectors(1, values={1: '1'}),
                         dynamic=choose(1, when('1', obj(1, 2)), otherwise(obj(1, 1))))
        assert fallback_refs(app)[1].ref_id == oid(1, 2)

    def test_without_an_active_reference_the_lowest_id_wins(self):
        app = object_app(objects=(1,), refs=extra_object_ref(1, 2), static=selectors(1, values={1: '1'}),
                         dynamic='')
        assert fallback_refs(app)[1].ref_id == oid(1, 1)

    def test_a_reference_without_an_object_number_is_not_returned(self):
        app = object_app(objects=(1, 2), unnumbered=(2,), static=selectors(1), dynamic=obj(1))
        assert sorted(fallback_refs(app)) == [1]


def with_entry(raw, identifier, local, entry):
    raw['communication_objects'][f'{identifier}/{local}'] = entry
    raw['devices'][identifier]['communication_object_ids'].append(f'{identifier}/{local}')


def reconcile(raw, app, values, links=None):
    return reconcile_objects(raw, DEVICE, app, values, links)


def kinds(messages):
    return [(message.source, message.values) for message in messages]


class TestReconcileNewObjects:
    def test_an_object_that_a_value_activates_is_created_with_the_defaults_of_the_product_and_no_links(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1'])
        new, messages = reconcile(raw, app, {SELECTOR: '1'})
        assert new['communication_objects'][f'{DEVICE}/O-2_R-1'] == object_entry(DEVICE, app.object_ref(oid(2)))
        assert new['devices'][DEVICE]['communication_object_ids'] == [f'{DEVICE}/O-1_R-1', f'{DEVICE}/O-2_R-1']
        assert kinds(messages) == [(CREATED, {'number': 2, 'name': 'Object 2'})]

    def test_the_messages_are_translated(self):
        app = object_app()
        _, messages = reconcile(device_raw(app, DEVICE, ['O-1_R-1']), app, {SELECTOR: '1'})
        assert messages and all(translated(message) for message in messages)

    def test_the_given_project_data_is_not_changed(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1', 'O-2_R-1'])
        before = copy.deepcopy(raw)
        reconcile(raw, app, {SELECTOR: '2'})
        assert raw == before

    def test_the_result_does_not_share_objects_with_the_given_data(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1'])
        new, _ = reconcile(raw, app, {SELECTOR: '1'})
        new['communication_objects'][f'{DEVICE}/O-1_R-1']['flags']['read'] = True
        assert raw['communication_objects'][f'{DEVICE}/O-1_R-1']['flags']['read'] is False

    def test_an_object_number_that_the_device_holds_gets_no_second_object(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1'])
        with_entry(raw, DEVICE, 'O-2_R-5', object_entry(DEVICE, app.object_ref(oid(2))))
        new, messages = reconcile(raw, app, {SELECTOR: '1'})
        assert sorted(new['communication_objects']) == [f'{DEVICE}/O-1_R-1', f'{DEVICE}/O-2_R-5'] and messages == []

    def test_nothing_changes_when_the_objects_match_the_values(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1', 'O-2_R-1'])
        new, messages = reconcile(raw, app, {SELECTOR: '1'})
        assert new == raw and messages == []

    def test_an_active_number_without_one_active_reference_gets_no_object(self):
        app = object_app(objects=(1,), refs=extra_object_ref(1, 2), static=selectors(1),
                         dynamic=choose(1, when('1', obj(1, 1)), otherwise(obj(1, 2))))
        raw = device_raw(object_app(objects=(1,)), DEVICE, [])
        new, messages = reconcile(raw, app, {})
        assert new['communication_objects'] == {} and messages == []

    def test_an_existing_object_of_an_open_number_stays(self):
        app = object_app(objects=(1,), refs=extra_object_ref(1, 2), static=selectors(1),
                         dynamic=choose(1, when('1', obj(1, 1)), otherwise(obj(1, 2))))
        raw = device_raw(app, DEVICE, ['O-1_R-1'])
        new, messages = reconcile(raw, app, {})
        assert new == raw and messages == []

    def test_the_linked_numbers_of_a_reading_decide_an_undecided_selector(self):
        app = object_app(static=selectors(1), dynamic=obj(1) + choose(1, when('1', obj(2)), when('2', obj(3)),
                                                                       otherwise()))
        raw = device_raw(app, DEVICE, ['O-1_R-1'])
        new, messages = reconcile(raw, app, {}, {3})
        assert f'{DEVICE}/O-3_R-1' in new['communication_objects']
        assert [m.values['number'] for m in messages] == [3]
        assert reconcile(raw, app, {}, None)[1] == []


class TestReconcileOldObjects:
    @staticmethod
    def raw_with_second_object(app, **kwargs):
        return device_raw(app, DEVICE, ['O-1_R-1', 'O-2_R-1'], **kwargs)

    def test_an_object_that_is_no_longer_active_is_removed_with_its_entry_in_the_device(self):
        app = object_app()
        new, messages = reconcile(self.raw_with_second_object(app), app, {SELECTOR: '0'})
        assert list(new['communication_objects']) == [f'{DEVICE}/O-1_R-1']
        assert new['devices'][DEVICE]['communication_object_ids'] == [f'{DEVICE}/O-1_R-1']
        assert kinds(messages) == [(REMOVED, {'number': 2})]

    def test_an_object_with_links_stays_and_is_reported(self):
        app = object_app()
        raw = self.raw_with_second_object(app, links={'O-2_R-1': ['1/0/1']})
        new, messages = reconcile(raw, app, {SELECTOR: '0'})
        assert new == raw
        assert kinds(messages) == [(KEPT, {'number': 2})]

    @pytest.mark.parametrize('flag', ['read', 'write', 'communication', 'update', 'read_on_init', 'transmit'])
    def test_an_object_with_a_flag_that_the_user_changed_stays_and_is_reported(self, flag):
        app = object_app()
        flags = copy.deepcopy(object_entry(DEVICE, app.object_ref(oid(2)))['flags'])
        flags[flag] = not flags[flag]
        raw = self.raw_with_second_object(app, flags={'O-2_R-1': flags})
        new, messages = reconcile(raw, app, {SELECTOR: '0'})
        assert new == raw and kinds(messages) == [(KEPT, {'number': 2})]

    def test_an_object_with_the_flags_of_the_product_and_no_links_is_removed(self):
        app = object_app()
        _, messages = reconcile(self.raw_with_second_object(app), app, {SELECTOR: '0'})
        assert [m.source for m in messages] == [REMOVED]

    def test_an_object_that_the_product_does_not_know_is_removed_when_it_has_no_links(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1'])
        stray = object_entry(DEVICE, app.object_ref(oid(2)))
        stray['number'], stray['flags']['read'] = 9, True
        with_entry(raw, DEVICE, 'O-9_R-1', stray)
        new, messages = reconcile(raw, app, {SELECTOR: '1'})
        assert f'{DEVICE}/O-9_R-1' not in new['communication_objects']
        assert new['devices'][DEVICE]['communication_object_ids'] == [f'{DEVICE}/O-1_R-1', f'{DEVICE}/O-2_R-1']
        assert kinds(messages) == [(CREATED, {'number': 2, 'name': 'Object 2'}), (REMOVED, {'number': 9})]

    def test_an_object_that_the_product_does_not_know_stays_when_it_has_links(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1'])
        stray = object_entry(DEVICE, app.object_ref(oid(2)), ['1/0/1'])
        stray['number'] = 9
        with_entry(raw, DEVICE, 'O-9_R-1', stray)
        new, messages = reconcile(raw, app, {SELECTOR: '0'})
        assert f'{DEVICE}/O-9_R-1' in new['communication_objects']
        assert kinds(messages) == [(KEPT, {'number': 9})]

    def test_several_objects_are_removed_in_the_order_of_the_device(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1', 'O-2_R-1', 'O-3_R-1'])
        new, messages = reconcile(raw, app, {SELECTOR: '0'})
        assert list(new['communication_objects']) == [f'{DEVICE}/O-1_R-1']
        assert kinds(messages) == [(REMOVED, {'number': 2}), (REMOVED, {'number': 3})]

    def test_an_object_that_stays_does_not_stop_the_removal_of_the_ones_after_it(self):
        app = object_app()
        raw = device_raw(app, DEVICE, ['O-1_R-1', 'O-2_R-1', 'O-3_R-1'], links={'O-2_R-1': ['1/0/1']})
        new, messages = reconcile(raw, app, {SELECTOR: '0'})
        assert list(new['communication_objects']) == [f'{DEVICE}/O-1_R-1', f'{DEVICE}/O-2_R-1']
        assert kinds(messages) == [(KEPT, {'number': 2}), (REMOVED, {'number': 3})]

    def test_created_objects_are_reported_before_removed_ones(self):
        app = object_app()
        new, messages = reconcile(self.raw_with_second_object(app), app, {SELECTOR: '2'})
        assert [m.source for m in messages] == [CREATED, REMOVED]
        assert new['devices'][DEVICE]['communication_object_ids'] == [f'{DEVICE}/O-1_R-1', f'{DEVICE}/O-3_R-1']

    def test_another_device_in_the_project_is_not_touched(self):
        app = object_app()
        raw = self.raw_with_second_object(app)
        other = 'e' * 32
        other_raw = device_raw(app, other, ['O-2_R-1'])
        raw['devices'][other] = other_raw['devices'][other]
        raw['communication_objects'].update(other_raw['communication_objects'])
        new, _ = reconcile(raw, app, {SELECTOR: '0'})
        assert new['devices'][other] == raw['devices'][other]
        assert f'{other}/O-2_R-1' in new['communication_objects']
