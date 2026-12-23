"""Module load procedures: one copy per module instance, shifted by an explicit relocation offset."""
import pytest

from configuration.activation_xml import (APP, MD, MODULE, choose, instance, md_id, module_definition, module_ref,
                                          parameter, reference, rid, rr, static_of, when, with_modules)
from downloads.plan_products import ctrl, load_procedures, procedure
from knxplain.downloads.modules import templates
from knxplain.transport.apdu import APDUError

MARKER = '__module__:' + MODULE
OFFSET_KEYS = ('Address', 'Offset', 'InitPtr', 'SavePtr', 'SerialPtr')


def module_app(*procedures, instances=(MODULE,), dynamic=None, static='', definition_static=None):
    """A product with one module definition whose Static section holds `procedures`, and its instances."""
    body = load_procedures(*procedures) if procedures else ''
    definition = module_definition(static=body if definition_static is None else definition_static)
    shown = ''.join(module_ref(instance=i) for i in instances) if dynamic is None else dynamic
    return with_modules(definition, static=static, dynamic=shown)


def with_context(offsets, extra=None):
    return {'load_context': {'module_load_context': {m: {'offset': o} for m, o in offsets.items()}, **(extra or {})}}


def ctx(offset=0, marker=MARKER):
    return with_context({marker: offset})


def write(**values):
    return ctrl('WriteMem', **values)


def local(node, name):
    """The first element named `name` in the subtree of `node` (the product has a default namespace)."""
    return next(e for e in node.iter() if e.tag.rsplit('}', 1)[-1] == name)


def only(result):
    """The single template `(node, marker, offset)` of a module with one procedure and one instance."""
    (entries,) = result.values()
    (entry,) = entries
    return entry


class TestWithoutModuleProcedures:
    def test_a_product_without_modules_has_no_templates(self):
        assert templates(with_modules(), {}, {}) == ({}, [])

    def test_modules_without_load_procedures_have_no_templates_and_no_blockers(self):
        app = module_app(definition_static='')

        assert templates(app, ctx(), {}) == ({}, [])

    def test_the_context_of_such_modules_is_not_even_read(self):
        assert templates(module_app(), {'load_context': {'module_load_context': 'not a mapping'}}, {}) == ({}, [])

    def test_a_module_instance_whose_definition_has_no_procedures_needs_no_context(self):
        other = module_definition(definition=f'{APP}_MD-2', static='')
        app = with_modules(module_definition(static=load_procedures(procedure(write(Address='1')))), other,
                           dynamic=module_ref(f'{APP}_MD-2_M-1', f'{APP}_MD-2'))

        assert templates(app, {}, {}) == ({}, [])


class TestRelocation:
    @pytest.mark.parametrize('key', OFFSET_KEYS)
    def test_each_address_attribute_moves_by_the_offset_of_the_instance(self, key):
        app = module_app(procedure(write(**{key: '100', 'Size': '4'})))

        node, marker, offset = only(templates(app, ctx(0x20), {})[0])

        assert marker == MARKER
        assert offset == 0x20
        assert local(node, 'LdCtrlWriteMem').attrib == {key: str(100 + 0x20), 'Size': '4'}

    def test_other_attributes_stay_as_they_are(self):
        app = module_app(procedure(write(Address='100', Size='4', Verify='true', LsmIdx='3', ObjIdx='2')))

        node, _, _ = only(templates(app, ctx(5), {})[0])

        assert local(node, 'LdCtrlWriteMem').attrib == {'Address': '105', 'Size': '4', 'Verify': 'true',
                                                         'LsmIdx': '3', 'ObjIdx': '2'}

    def test_every_control_of_the_procedure_is_moved(self):
        app = module_app(procedure(write(Address='1'), ctrl('LoadImageMem', Address='10', Offset='20'),
                                   ctrl('WriteRelMem', Offset='30')))

        node, _, _ = only(templates(app, ctx(1), {})[0])

        assert [dict(c.attrib) for c in node] == [{'Address': '2'}, {'Address': '11', 'Offset': '21'},
                                                  {'Offset': '31'}]

    def test_nested_controls_are_moved_too(self):
        app = module_app(procedure(ctrl('WriteProp', ctrl('Inner', Offset='4'), Offset='3')))

        node, _, _ = only(templates(app, ctx(10), {})[0])

        assert local(node, 'LdCtrlInner').get('Offset') == '14'
        assert local(node, 'LdCtrlWriteProp').get('Offset') == '13'

    def test_the_offset_zero_keeps_the_values(self):
        node, _, offset = only(templates(module_app(procedure(write(Address='7'))), ctx(0), {})[0])

        assert (local(node, 'LdCtrlWriteMem').get('Address'), offset) == ('7', 0)

    def test_the_product_itself_is_not_changed(self):
        app = module_app(procedure(write(Address='100')))

        templates(app, ctx(9), {})
        templates(app, ctx(9), {})

        original = [e for e in app.program.iter() if e.tag.endswith('LdCtrlWriteMem')]
        assert [e.get('Address') for e in original] == ['100']

    def test_the_highest_offset_of_65535_is_accepted(self):
        node, _, offset = only(templates(module_app(procedure(write(Address='0'))), ctx(65535), {})[0])

        assert (offset, local(node, 'LdCtrlWriteMem').get('Address')) == (65535, '65535')

    def test_a_shifted_address_of_one_million_is_refused(self):
        app = module_app(procedure(write(Address=str((1 << 20) - 5))))

        with pytest.raises(APDUError):
            templates(app, ctx(5), {})

    def test_a_shifted_address_just_below_one_million_is_accepted(self):
        app = module_app(procedure(write(Address=str((1 << 20) - 6))))

        node, _, _ = only(templates(app, ctx(5), {})[0])

        assert local(node, 'LdCtrlWriteMem').get('Address') == str((1 << 20) - 1)

    def test_an_address_over_the_bound_is_refused_even_without_an_offset(self):
        app = module_app(procedure(write(Address=str(1 << 20))))

        with pytest.raises(APDUError):
            templates(app, ctx(0), {})


class TestSelectorsOfTheProcedure:
    @pytest.mark.parametrize('tag', ['choose', 'Choose'])
    def test_the_selector_of_a_choose_is_renamed_to_the_instance(self, tag):
        selector = md_id(MD, 'R-1')
        branch = f'<{tag} ParamRefId="{selector}">{when("1")}</{tag}>'

        node, _, _ = only(templates(module_app(procedure(branch)), ctx(), {})[0])

        assert local(node, tag).get('ParamRefId') == instance(MODULE, 'R-1')

    def test_the_old_attribute_name_is_renamed_too_and_no_new_attribute_is_added(self):
        branch = f'<choose RefId="{md_id(MD, "R-2")}">{when("1")}</choose>'

        node, _, _ = only(templates(module_app(procedure(branch)), ctx(), {})[0])

        assert local(node, 'choose').attrib == {'RefId': instance(MODULE, 'R-2')}

    def test_a_choose_with_both_attributes_renames_only_the_parameter_reference(self):
        branch = f'<choose ParamRefId="{md_id(MD, "R-1")}" RefId="{md_id(MD, "R-9")}">{when("1")}</choose>'

        node, _, _ = only(templates(module_app(procedure(branch)), ctx(), {})[0])

        assert local(node, 'choose').attrib == {'ParamRefId': instance(MODULE, 'R-1'), 'RefId': md_id(MD, 'R-9')}

    def test_each_instance_gets_its_own_selector(self):
        second = f'{APP}_MD-1_M-2'
        branch = f'<choose ParamRefId="{md_id(MD, "R-1")}">{when("1")}</choose>'
        app = module_app(procedure(branch), instances=(MODULE, second))

        entries = templates(app, with_context({MARKER: 0, '__module__:' + second: 0}), {})[0][None]

        assert [local(e[0], 'choose').get('ParamRefId') for e in entries] == [
            instance(MODULE, 'R-1'), instance(second, 'R-1')]


class TestResult:
    def test_a_procedure_is_listed_under_its_merge_id(self):
        app = module_app(procedure(write(Address='1'), merge_id='slot'))

        assert list(templates(app, ctx(), {})[0]) == ['slot']

    def test_a_procedure_without_merge_id_is_listed_under_none(self):
        assert list(templates(module_app(procedure(write(Address='1'))), ctx(), {})[0]) == [None]

    def test_procedures_with_the_same_merge_id_of_two_instances_are_listed_in_order(self):
        second = f'{APP}_MD-1_M-2'
        app = module_app(procedure(write(Address='1'), merge_id='slot'), instances=(MODULE, second))

        entries = templates(app, with_context({MARKER: 10, '__module__:' + second: 20}), {})[0]['slot']

        assert [(marker, offset) for _, marker, offset in entries] == [(MARKER, 10), ('__module__:' + second, 20)]

    def test_two_procedures_of_one_module_are_listed_each_under_its_merge_id(self):
        app = module_app(procedure(write(Address='1'), merge_id='a'), procedure(write(Address='2'), merge_id='b'))

        result = templates(app, ctx(1), {})[0]

        assert {key: local(entries[0][0], 'LdCtrlWriteMem').get('Address') for key, entries in result.items()} == {
            'a': '2', 'b': '3'}

    def test_the_result_has_no_blockers_when_every_context_is_given(self):
        assert templates(module_app(procedure(write(Address='1'))), ctx(), {})[1] == []


class TestInstanceActivation:
    def selector_app(self):
        """The module shows only when the selector parameter (main level) has the value 0."""
        static = static_of(['E'], [parameter(1, 'E')], [reference(1)])
        dynamic = rr(1) + choose(1, when('0', module_ref()))
        return module_app(procedure(write(Address='1')), static=static, dynamic=dynamic)

    def test_a_module_that_a_known_value_shows_is_compiled(self):
        result, blockers = templates(self.selector_app(), ctx(4), {rid(1): '0'})

        assert only(result)[2] == 4
        assert blockers == []

    def test_a_module_that_a_known_value_hides_is_skipped_without_a_blocker(self):
        assert templates(self.selector_app(), ctx(4), {rid(1): '1'}) == ({}, [])

    def test_a_module_that_depends_on_an_unknown_value_blocks_even_with_a_context(self):
        result, blockers = templates(self.selector_app(), ctx(4), {})

        assert result == {}
        assert blockers == [{'code': 'module_load_context_missing', 'instance': MARKER}]

    def test_a_module_without_a_context_blocks(self):
        app = module_app(procedure(write(Address='1')))

        result, blockers = templates(app, with_context({}), {})

        assert result == {}
        assert blockers == [{'code': 'module_load_context_missing', 'instance': MARKER}]

    def test_an_instance_without_a_context_does_not_stop_the_later_instances(self):
        second = f'{APP}_MD-1_M-2'
        app = module_app(procedure(write(Address='1')), instances=(MODULE, second))

        result, blockers = templates(app, with_context({'__module__:' + second: 6}), {})

        assert only(result)[1:] == ('__module__:' + second, 6)
        assert blockers == [{'code': 'module_load_context_missing', 'instance': MARKER}]

    def test_a_hidden_module_does_not_stop_the_later_instances(self):
        second = f'{APP}_MD-1_M-2'
        static = static_of(['E'], [parameter(1, 'E')], [reference(1)])
        shown = rr(1) + choose(1, when('0', module_ref())) + module_ref(second)
        app = module_app(procedure(write(Address='1')), static=static, dynamic=shown)

        result, blockers = templates(app, with_context({'__module__:' + second: 3}), {rid(1): '1'})

        assert only(result)[1:] == ('__module__:' + second, 3)
        assert blockers == []

    def test_an_instance_without_procedures_does_not_stop_the_later_instances(self):
        other = module_definition(definition=f'{APP}_MD-2', static='')
        app = with_modules(other, module_definition(static=load_procedures(procedure(write(Address='1')))),
                           dynamic=module_ref(f'{APP}_MD-2_M-1', f'{APP}_MD-2') + module_ref())

        assert only(templates(app, with_context({MARKER: 4}), {})[0])[1:] == (MARKER, 4)

    @pytest.mark.parametrize('image', [{}, {'load_context': {}}])
    def test_an_image_without_any_load_context_blocks_the_modules(self, image):
        blockers = templates(module_app(procedure(write(Address='1'))), image, {})[1]

        assert blockers == [{'code': 'module_load_context_missing', 'instance': MARKER}]

    def test_the_instance_without_a_context_blocks_while_the_other_is_compiled(self):
        second = f'{APP}_MD-1_M-2'
        app = module_app(procedure(write(Address='1')), instances=(MODULE, second))

        result, blockers = templates(app, with_context({MARKER: 3}), {})

        assert only({'x': [only(result)]})[1:] == (MARKER, 3)
        assert blockers == [{'code': 'module_load_context_missing', 'instance': '__module__:' + second}]


class TestContextChecks:
    @pytest.mark.parametrize('context', [lambda: [], lambda: 'x', lambda: 0, lambda: (('a', 1),)])
    def test_a_module_context_that_is_no_mapping_is_refused(self, context):
        app = module_app(procedure(write(Address='1')))

        with pytest.raises(APDUError):
            templates(app, {'load_context': {'module_load_context': context()}}, {})

    def test_a_subclass_of_a_mapping_is_no_mapping(self):
        from collections import OrderedDict
        app = module_app(procedure(write(Address='1')))

        with pytest.raises(APDUError):
            templates(app, {'load_context': {'module_load_context': OrderedDict({MARKER: {'offset': 0}})}}, {})

    def test_an_instance_that_the_product_does_not_have_is_refused(self):
        app = module_app(procedure(write(Address='1')))

        with pytest.raises(APDUError):
            templates(app, with_context({MARKER: 0, '__module__:other': 0}), {})

    def test_the_context_of_an_instance_without_load_procedures_is_known_and_accepted(self):
        other = module_definition(definition=f'{APP}_MD-2', static='')
        app = with_modules(module_definition(static=load_procedures(procedure(write(Address='1')))), other,
                           dynamic=module_ref() + module_ref(f'{APP}_MD-2_M-1', f'{APP}_MD-2'))
        contexts = with_context({MARKER: 0, f'__module__:{APP}_MD-2_M-1': 0})

        assert only(templates(app, contexts, {})[0])[1] == MARKER

    def test_256_instances_are_within_the_bound_and_257_are_not(self):
        markers = [f'{APP}_MD-1_M-{i}' for i in range(257)]
        app = module_app(procedure(write(Address='1')), instances=markers)

        within = templates(app, with_context({f'__module__:{m}': 0 for m in markers[:256]}), {})
        assert len(within[0][None]) == 256 and len(within[1]) == 1
        with pytest.raises(APDUError):
            templates(app, with_context({f'__module__:{m}': 0 for m in markers}), {})

    @pytest.mark.parametrize('context', [
        lambda: {}, lambda: {'offset': 0, 'extra': 1}, lambda: {'size': 0}, lambda: {'offset': -1},
        lambda: {'offset': 65536}, lambda: {'offset': True}, lambda: {'offset': False}, lambda: {'offset': '5'},
        lambda: {'offset': 5.0}, lambda: {'offset': None}, lambda: [('offset', 5)], lambda: 'offset',
    ])
    def test_a_relocation_that_is_no_offset_in_range_is_refused(self, context):
        app = module_app(procedure(write(Address='1')))

        with pytest.raises(APDUError):
            templates(app, {'load_context': {'module_load_context': {MARKER: context()}}}, {})

    @pytest.mark.parametrize('context', [lambda: {}, lambda: {'offset': -1}, lambda: {'offset': 65536}])
    def test_a_bad_relocation_of_a_module_that_is_not_active_is_not_read(self, context):
        static = static_of(['E'], [parameter(1, 'E')], [reference(1)])
        shown = rr(1) + choose(1, when('0', module_ref()))
        app = module_app(procedure(write(Address='1')), static=static, dynamic=shown)

        result = templates(app, {'load_context': {'module_load_context': {MARKER: context()}}}, {rid(1): '1'})

        assert result == ({}, [])
