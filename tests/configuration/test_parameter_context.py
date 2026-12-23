"""Parameter fields per scope (main program and module instances), their storage layout and the activation walk."""
import pytest

from knxplain import i18n
from configuration.activation_xml import (
    MD, MODULE, assign, block, choose, instance, module_definition, module_ref, memory, obj, otherwise, parameter,
    reference, rid, rr, selectors, static_of, when, with_modules,
)
from configuration.conftest import APP, SEGMENT, make_app, refused
from knxplain.configuration.parameter_context import activation, contexts


def fields_of(static, dynamic=''):
    return contexts(make_app(static=static, dynamic=dynamic))[0]['fields']


def layout(type_body, inner, **attributes):
    """The single field of parameter 1 with an ad hoc type body, so that any SizeInBit can be tried."""
    static = (f'<ParameterTypes><ParameterType Id="{APP}_PT-X">{type_body}</ParameterType></ParameterTypes>'
              f'<Parameters>{parameter(1, "X", inner=inner, **attributes)}</Parameters>'
              f'<ParameterRefs>{reference(1)}</ParameterRefs>')
    return fields_of(static)[0]


def explained(field):
    """The layout error of a field is a text with a German catalogue entry (the user sees it as a detail)."""
    return field['layout_error'] != 'None' and field['layout_error'] in i18n.catalog('de')


def number(bits):
    return f'<TypeNumber Type="unsignedInt" SizeInBit="{bits}"/>'


def states(result):
    return {ref: state['active'] for ref, state in result.items()}


def active(static, dynamic, known=None):
    app = make_app(static=static, dynamic=dynamic)
    return activation(app, contexts(app), known or {})


class TestFieldAttributes:
    """What a field says about its parameter reference."""

    def test_program_without_parameters_has_one_empty_main_scope(self):
        result = contexts(make_app())

        assert len(result) == 1
        assert result[0]['fields'] == []
        assert result[0]['parent'] is None
        assert result[0]['marker'] is None
        assert result[0]['modules'] == {}

    def test_fields_follow_the_parameter_references(self):
        static = static_of(['E'], [parameter(1), parameter(2)], [reference(2), reference(1)])

        result = fields_of(static)

        assert [f['id'] for f in result] == [rid(2), rid(1)]
        assert result[0]['parameter'].get('Id') == f'{APP}_P-2'
        assert result[0]['reference'].get('Id') == rid(2)

    def test_reference_without_declared_parameter_is_refused(self):
        static = static_of(['E'], [parameter(1)], [reference(1, parameter_id='unknown')])

        with refused():
            contexts(make_app(static=static))

    def test_parameters_are_found_below_other_elements(self):
        static = (f'<ParameterTypes/><Parameters><Group>{parameter(1)}</Group></Parameters>'
                  f'<ParameterRefs>{reference(1)}</ParameterRefs>')

        assert len(fields_of(static)) == 1

    def test_enumeration_type_is_resolved_with_its_info(self):
        field = fields_of(selectors(1))[0]

        assert field['type'].tag.endswith('TypeRestriction')
        assert field['info']['kind'] == 'enum'
        assert [o['value'] for o in field['info']['options']] == ['0', '1', '2']

    def test_type_of_a_module_scope_is_local_and_global_types_stay_visible(self):
        local = (f'<ParameterTypes><ParameterType Id="{MD}_PT-L"><TypeNumber Type="unsignedInt" SizeInBit="4" '
                 f'minInclusive="0" maxInclusive="3"/></ParameterType></ParameterTypes>')
        params = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{MD}_PT-L"/>'
                  f'<Parameter Id="{MD}_P-2" ParameterType="{APP}_PT-E"/></Parameters>'
                  f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/>'
                  f'<ParameterRef Id="{MD}_R-2" RefId="{MD}_P-2"/></ParameterRefs>')
        app = with_modules(module_definition(local + params), static=selectors(1), dynamic=module_ref())

        main, module = contexts(app)

        assert [f['info']['kind'] for f in module['fields']] == ['integer', 'enum']
        assert [f['info']['kind'] for f in main['fields']] == ['enum']

    def test_missing_type_gives_no_type_and_unsupported_info(self):
        static = static_of(['E'], [parameter(1, 'Missing')], [reference(1)])

        field = fields_of(static)[0]

        assert field['type'] is None
        assert field['info']['kind'] == 'unsupported'

    def test_type_with_two_children_has_no_single_kind(self):
        static = (f'<ParameterTypes><ParameterType Id="{APP}_PT-X"><TypeNone/><TypeNone/></ParameterType>'
                  f'</ParameterTypes><Parameters>{parameter(1, "X")}</Parameters>'
                  f'<ParameterRefs>{reference(1)}</ParameterRefs>')

        field = fields_of(static)[0]

        assert field['type'] is None
        assert field['fixed_selector'] is False

    @pytest.mark.parametrize(('parameter_value', 'reference_value', 'expected'), [
        (None, None, None),
        ('0', None, '0'),
        (None, '2', '2'),
        ('0', '1', '1'),
    ])
    def test_reference_default_is_the_reference_value_over_the_parameter_value(
            self, parameter_value, reference_value, expected):
        static = static_of(['E'], [parameter(1, value=parameter_value)], [reference(1, value=reference_value)])

        field = fields_of(static)[0]

        assert field['reference_default'] == expected
        assert field['default'] == parameter_value

    @pytest.mark.parametrize(('parameter_access', 'reference_access', 'invisible'), [
        (None, None, False),
        (None, 'None', True),
        ('None', None, True),
        ('None', 'ReadWrite', False),
        ('ReadWrite', 'None', True),
        (None, 'Read', False),
    ])
    def test_access_none_makes_a_parameter_invisible(self, parameter_access, reference_access, invisible):
        static = static_of(['E'], [parameter(1, Access=parameter_access)], [reference(1, access=reference_access)])

        assert fields_of(static)[0]['invisible'] is invisible

    @pytest.mark.parametrize(('kind', 'inner', 'fixed', 'backed'), [
        ('None', '', True, False),
        ('None', memory(), False, True),
        ('None', '<Property ObjectIndex="1" PropertyId="2"/>', False, True),
        ('E', '', False, False),
        ('E', memory(), False, True),
        ('Missing', '', False, False),
    ])
    def test_fixed_selector_and_memory_backing(self, kind, inner, fixed, backed):
        static = static_of(['None', 'E'], [parameter(1, kind, inner=inner)], [reference(1)])

        field = fields_of(static)[0]

        assert field['fixed_selector'] is fixed
        assert field['memory_backed'] is backed

    @pytest.mark.parametrize(('given', 'expected'), [('true', True), ('false', False), (None, False), ('1', False)])
    def test_default_union_parameter_flag(self, given, expected):
        static = static_of(['E'], [parameter(1, DefaultUnionParameter=given)], [reference(1)])

        assert fields_of(static)[0]['default_union'] is expected


class TestStorageLayout:
    """Bits, offsets and the layout error of a parameter with Memory or Property."""

    def test_memory_field_records_target_offset_bits_and_width(self):
        field = layout(number(8), memory(offset=10))

        assert (field['target'], field['offset'], field['bits'], field['bit_offset'], field['width']) == (
            ('segment', SEGMENT), 10, 8, 0, 1)
        assert 'layout_error' not in field

    def test_memory_without_offset_starts_at_offset_zero(self):
        field = layout(number(8), f'<Memory CodeSegment="{SEGMENT}" BitOffset="0"/>')

        assert (field['offset'], 'layout_error' in field) == (0, False)

    def test_property_field_records_object_index_and_property_id(self):
        field = layout(number(8), '<Property ObjectIndex="3" PropertyId="123" Offset="4"/>')

        assert field['target'] == ('property', 3, 123)
        assert field['offset'] == 4

    def test_field_without_storage_has_no_layout_keys(self):
        field = fields_of(selectors(1))[0]

        assert not {'offset', 'bits', 'bit_offset', 'width', 'target', 'layout_error'} & set(field)

    @pytest.mark.parametrize(('type_body', 'bits', 'width'), [
        ('<TypeFloat Encoding="DPT 9" minInclusive="-20" maxInclusive="40"/>', 16, 2),
        ('<TypeFloat Encoding="IEEE-754 Single" minInclusive="-20" maxInclusive="40"/>', 32, 4),
        ('<TypeColor SizeInBit="24"/>', 24, 3),
        ('<TypeColor/>', 24, 3),
        ('<TypeText SizeInBit="64"/>', 64, 8),
        (number(1), 1, 1),
        (number(8), 8, 1),
        (number(16), 16, 2),
    ])
    def test_size_of_a_field_by_type(self, type_body, bits, width):
        field = layout(type_body, memory())

        assert (field['bits'], field['width']) == (bits, width)

    @pytest.mark.parametrize(('bits', 'offset', 'bit', 'valid'), [
        (1, 0, 0, True),
        (1, 0, 7, True),
        (1, 0, 8, False),
        (1, 0, -1, False),
        (4, 0, 4, True),
        (4, 0, 5, False),
        (7, 0, 1, True),
        (7, 0, 2, False),
        (8, 0, 0, True),
        (8, 0, 1, False),
        (9, 0, 0, False),
        (16, 0, 0, True),
        (16, 0, 1, False),
        (0, 0, 0, False),
        (8, 0, 0, True),
        (8, -1, 0, False),
        (8, 65535, 0, True),
        (524288, 0, 0, True),
        (524296, 0, 0, False),
    ])
    def test_bit_layout_boundaries_are_recorded_in_the_field(self, bits, offset, bit, valid):
        field = layout(number(bits), memory(offset=offset, bit=bit))

        assert ('layout_error' not in field) is valid
        assert ('offset' in field) is valid
        assert valid or explained(field)

    def test_a_refused_layout_keeps_only_the_error_text(self):
        field = layout(number(8), memory(bit=1))

        assert explained(field)
        assert not {'offset', 'bits', 'bit_offset', 'width', 'target'} & set(field)

    def test_type_without_size_has_no_valid_layout(self):
        assert explained(layout('<TypeNone/>', memory()))

    def test_unknown_type_has_no_valid_layout(self):
        static = static_of(['E'], [parameter(1, 'Missing', inner=memory())], [reference(1)])

        assert explained(fields_of(static)[0])

    @pytest.mark.parametrize('inner', [
        '<Memory CodeSegment="s" Offset="x"/>',
        '<Memory CodeSegment="s" BitOffset="x"/>',
        '<Property PropertyId="2"/>',
        '<Property ObjectIndex="1"/>',
    ])
    def test_unreadable_location_numbers_are_recorded_as_layout_error(self, inner):
        assert 'layout_error' in layout(number(8), inner)

    def test_parameter_offset_is_ignored_without_union(self):
        field = layout(number(8), memory(offset=3), Offset='5', BitOffset='1')

        assert (field['offset'], field['bit_offset']) == (3, 0)


class TestUnionInheritance:
    """A parameter inside a Union without own Memory stores in the Union."""

    @staticmethod
    def union_fields(union_attributes, location, *parameters):
        static = (f'<ParameterTypes><ParameterType Id="{APP}_PT-U4">{number(4)}</ParameterType>'
                  f'<ParameterType Id="{APP}_PT-U8">{number(8)}</ParameterType></ParameterTypes>'
                  f'<Parameters><Union {union_attributes}>{location}{"".join(parameters)}</Union></Parameters>'
                  f'<ParameterRefs>{"".join(reference(n) for n in range(1, len(parameters) + 1))}</ParameterRefs>')
        return fields_of(static)

    def test_offsets_of_union_and_parameter_add_up(self):
        [field] = self.union_fields('SizeInBit="64"', memory(offset=4, bit=2),
                                    parameter(1, 'U4', Offset='3', BitOffset='1'))

        assert (field['offset'], field['bit_offset'], field['bits']) == (7, 3, 4)
        assert field['target'] == ('segment', SEGMENT)
        assert field['memory_backed'] is True

    def test_union_property_location_is_inherited(self):
        [field] = self.union_fields('SizeInBit="16"', '<Property ObjectIndex="2" PropertyId="456" Offset="1"/>',
                                    parameter(1, 'U8', Offset='1'))

        assert field['target'] == ('property', 2, 456)
        assert field['offset'] == 2

    def test_parameter_with_own_memory_does_not_inherit(self):
        [field] = self.union_fields('SizeInBit="16"', memory(offset=4),
                                    parameter(1, 'U8', inner=memory(offset=9), Offset='1'))

        assert field['offset'] == 9
        assert field['union'] is None

    def test_parameter_below_another_element_of_the_union_is_in_the_union_too(self):
        static = (f'<ParameterTypes><ParameterType Id="{APP}_PT-U8">{number(8)}</ParameterType></ParameterTypes>'
                  f'<Parameters><Union SizeInBit="8">{memory(offset=6)}<Group>{parameter(1, "U8")}</Group></Union>'
                  f'</Parameters><ParameterRefs>{reference(1)}</ParameterRefs>')

        [field] = fields_of(static)

        assert field['union']
        assert field['offset'] == 6

    def test_union_parameters_share_one_union_id_and_unions_differ(self):
        static = (f'<ParameterTypes><ParameterType Id="{APP}_PT-U8">{number(8)}</ParameterType></ParameterTypes>'
                  f'<Parameters><Union SizeInBit="16">{memory()}{parameter(1, "U8")}{parameter(2, "U8", Offset="1")}'
                  f'</Union><Union SizeInBit="8">{memory(offset=9)}{parameter(3, "U8")}</Union></Parameters>'
                  f'<ParameterRefs>{reference(1)}{reference(2)}{reference(3)}</ParameterRefs>')

        one, two, three = fields_of(static)

        assert one['union'] and one['union'] == two['union']
        assert three['union'] and three['union'] != one['union']

    def test_union_ids_differ_between_scopes(self):
        local = (f'<Parameters><Union SizeInBit="8">{memory()}<Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-U8"/>'
                 f'</Union></Parameters><ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        main = (f'<ParameterTypes><ParameterType Id="{APP}_PT-U8">{number(8)}</ParameterType></ParameterTypes>'
                f'<Parameters><Union SizeInBit="8">{memory()}{parameter(1, "U8")}</Union></Parameters>'
                f'<ParameterRefs>{reference(1)}</ParameterRefs>')
        app = with_modules(module_definition(local), static=main, dynamic=module_ref())

        scopes = contexts(app)

        assert scopes[0]['fields'][0]['union'] != scopes[1]['fields'][0]['union']

    @pytest.mark.parametrize(('size', 'offset', 'bit', 'fits'), [
        (8, 0, 0, True),
        (7, 0, 0, False),
        (16, 1, 0, True),
        (15, 1, 0, False),
        (8, 0, 4, True),
        (7, 0, 4, False),
    ])
    def test_parameter_must_fit_into_the_union_size(self, size, offset, bit, fits):
        kind = 'U4' if bit else 'U8'
        [field] = self.union_fields(f'SizeInBit="{size}"', memory(), parameter(1, kind, Offset=offset, BitOffset=bit))

        assert ('layout_error' in field) is not fits

    def test_union_without_size_holds_nothing(self):
        [field] = self.union_fields('', memory(), parameter(1, 'U8'))

        assert explained(field)

    def test_exceeding_the_union_is_explained_with_a_translated_text(self):
        [field] = self.union_fields('SizeInBit="4"', memory(), parameter(1, 'U8'))

        assert explained(field)

    def test_union_check_uses_the_parameter_offset_not_the_union_location(self):
        [field] = self.union_fields('SizeInBit="8"', memory(offset=100, bit=0), parameter(1, 'U8'))

        assert 'layout_error' not in field

    def test_parameter_in_union_without_location_has_no_storage(self):
        [field] = self.union_fields('SizeInBit="8"', '', parameter(1, 'U8'))

        assert field['memory_backed'] is False
        assert field['union']
        assert 'offset' not in field


class TestModuleScopes:
    """Module instances: arguments, nesting and the refusals."""

    @staticmethod
    def module_app(local, dynamic=None, definition_dynamic='', **parts):
        parts.setdefault('static', static_of(['E', 'U8', 'U4'], [parameter(1)], [reference(1)]))
        return with_modules(module_definition(local, definition_dynamic), dynamic=dynamic or module_ref(), **parts)

    @staticmethod
    def located(inner='', kind='E'):
        return (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-{kind}">{inner}</Parameter></Parameters>'
                f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')

    def test_module_instance_scope_has_marker_parent_and_instance_ids(self):
        app = self.module_app(self.located())

        main, module = contexts(app)

        assert module['marker'] == f'__module__:{MODULE}'
        assert module['parent'] is main
        assert main['modules'] == {MODULE: module}
        assert module['fields'][0]['id'] == instance(MODULE, 'R-1')
        assert module['fields'][0]['module_marker'] == module['marker']
        assert main['fields'][0]['module_marker'] is None
        assert module['transform'](f'{MD}_R-9') == instance(MODULE, 'R-9')
        assert main['transform']('x') == 'x'

    def test_two_instances_of_one_definition_get_their_own_scopes(self):
        second = f'{MODULE}2'
        dynamic = module_ref() + module_ref(instance=second)
        app = self.module_app(self.located(), dynamic=dynamic)

        main, one, two = contexts(app)

        assert one['fields'][0]['id'] != two['fields'][0]['id']
        assert set(main['modules']) == {MODULE, second}

    def test_modules_below_other_elements_are_found(self):
        app = self.module_app(self.located(), dynamic=block(choose(1, otherwise(module_ref()))))

        assert len(contexts(app)) == 2

    def test_module_nested_in_a_module_definition(self):
        inner = f'{APP}_MD-2'
        inner_xml = module_definition(self.located().replace(MD, inner), definition=inner)
        outer_xml = module_definition(self.located(), module_ref(f'{MD}_M-2', inner), definition=MD)
        app = with_modules(outer_xml, inner_xml, static=selectors(1), dynamic=module_ref())

        main, outer, nested = contexts(app)

        assert nested['parent'] is outer
        assert nested['marker'] == f'__module__:{instance(MODULE, "M-2")}'
        assert nested['fields'][0]['id'] == instance(instance(MODULE, 'M-2'), 'R-1', definition=inner)

    @pytest.mark.parametrize(('arguments', 'expected'), [
        ({'A-1': '100'}, 104),
        ({'A-1': '0'}, 4),
        ({'A-1': '16777215'}, 16777219),
    ])
    def test_base_offset_argument_is_added_to_the_offset(self, arguments, expected):
        inner = memory(offset=4, BaseOffset=f'{MD}_A-1')
        app = self.module_app(self.located(inner, 'U8'), dynamic=module_ref(**arguments),
                              )

        field = contexts(app)[1]['fields'][0]

        assert field['offset'] == expected

    @pytest.mark.parametrize('value', ['16777216', '-1', 'x', '', '1.5'])
    def test_numeric_argument_outside_its_range_is_not_supplied(self, value):
        inner = memory(BaseOffset=f'{MD}_A-1')
        app = self.module_app(self.located(inner, 'U8'), dynamic=module_ref(**{'A-1': value}))

        assert 'layout_error' in contexts(app)[1]['fields'][0]

    def test_base_offset_without_a_supplied_argument_is_a_layout_error(self):
        inner = memory(BaseOffset=f'{MD}_A-1')
        app = self.module_app(self.located(inner, 'U8'))

        assert explained(contexts(app)[1]['fields'][0])

    def test_base_offset_naming_another_argument_is_a_layout_error(self):
        inner = memory(BaseOffset=f'{MD}_A-2')
        app = self.module_app(self.located(inner, 'U8'), dynamic=module_ref(**{'A-1': '5'}))

        assert 'layout_error' in contexts(app)[1]['fields'][0]

    def test_base_offset_in_the_main_program_is_a_layout_error(self):
        static = static_of(['U8'], [parameter(1, 'U8', inner=memory(BaseOffset='x'))], [reference(1)])

        assert explained(fields_of(static)[0])

    def test_numeric_argument_without_value_is_not_supplied(self):
        inner = memory(BaseOffset=f'{MD}_A-1')
        without_value = f'<Module Id="{MODULE}" RefId="{MD}"><NumericArg RefId="{MD}_A-1"/></Module>'
        app = self.module_app(self.located(inner, 'U8'), dynamic=without_value)

        assert 'layout_error' in contexts(app)[1]['fields'][0]

    def test_module_definition_without_dynamic_part_is_a_scope_without_content(self):
        definition = (f'<ModuleDef Id="{MD}" Name="m"><Arguments/><Static>{self.located()}</Static></ModuleDef>')
        app = with_modules(definition, static=selectors(1), dynamic=module_ref())

        scopes = contexts(app)

        assert len(scopes) == 2
        assert scopes[1]['dynamic'] is None
        assert activation(app, scopes, {})[scopes[1]['marker']]['active'] is True

    def test_text_argument_is_no_base_offset(self):
        inner = memory(BaseOffset=f'{MD}_A-1')
        text_ref = f'<Module Id="{MODULE}" RefId="{MD}"><TextArg RefId="{MD}_A-1" Value="5"/></Module>'
        app = self.module_app(self.located(inner, 'U8'), dynamic=text_ref)

        assert 'layout_error' in contexts(app)[1]['fields'][0]

    def test_unknown_module_definition_is_refused(self):
        app = self.module_app(self.located(), dynamic=module_ref(definition=f'{APP}_MD-9'))

        with refused():
            contexts(app)

    def test_duplicate_module_instance_is_refused(self):
        app = self.module_app(self.located(), dynamic=module_ref() + module_ref())

        with refused():
            contexts(app)

    @pytest.mark.parametrize(('depth', 'refused_depth'), [(16, False), (17, True)])
    def test_module_nesting_is_bounded(self, depth, refused_depth):
        definitions = [
            module_definition('', module_ref(f'{APP}_MD-{n}_M-1', f'{APP}_MD-{n + 1}') if n < depth else '',
                              definition=f'{APP}_MD-{n}')
            for n in range(1, depth + 1)]
        app = with_modules(*definitions, static=selectors(1), dynamic=module_ref(definition=f'{APP}_MD-1'))

        if refused_depth:
            with refused():
                contexts(app)
        else:
            assert len(contexts(app)) == depth + 1


class TestActivationWalk:
    """Per reference True/False/None for the references a program places."""

    def test_references_outside_choose_are_active_and_unplaced_ones_are_not(self):
        result = active(selectors(1, 2, 3), rr(1) + block(rr(2)))

        assert result == {rid(1): {'active': True, 'dependencies': []},
                          rid(2): {'active': True, 'dependencies': []},
                          rid(3): {'active': False, 'dependencies': []}}

    def test_program_without_dynamic_content_places_nothing(self):
        result = active(selectors(1), '')

        assert states(result) == {rid(1): False}

    def test_known_selector_value_picks_the_matching_branch(self):
        dynamic = choose(1, when(0, rr(2)), when(1, rr(3)), otherwise(rr(4)))

        result = active(selectors(1, 2, 3, 4), dynamic, {rid(1): '1'})

        assert states(result) == {rid(1): False, rid(2): False, rid(3): True, rid(4): False}

    def test_known_selector_value_without_matching_branch_places_nothing(self):
        result = active(selectors(1, 2), choose(1, when(0, rr(2))), {rid(1): '1'})

        assert states(result)[rid(2)] is False

    def test_known_selector_value_falls_back_to_the_default_branch(self):
        result = active(selectors(1, 2, 3), choose(1, when(0, rr(2)), otherwise(rr(3))), {rid(1): '5'})

        assert states(result) == {rid(1): False, rid(2): False, rid(3): True}

    def test_unknown_selector_makes_a_branch_reference_possible_and_names_the_selector(self):
        result = active(selectors(1, 2), choose(1, when(1, rr(2)), otherwise()))

        assert result[rid(2)] == {'active': None, 'dependencies': [rid(1)]}

    def test_reference_in_every_branch_including_default_is_certain(self):
        dynamic = choose(1, when(0, rr(2)), when(1, rr(2)), otherwise(rr(2)))

        assert active(selectors(1, 2), dynamic)[rid(2)] == {'active': True, 'dependencies': []}

    def test_choose_without_default_has_an_implicit_empty_branch(self):
        dynamic = choose(1, when(0, rr(2)), when(1, rr(2)))

        assert active(selectors(1, 2), dynamic)[rid(2)] == {'active': None, 'dependencies': [rid(1)]}

    def test_unknown_choose_without_branches_places_nothing(self):
        assert states(active(selectors(1, 2), choose(1) + rr(2)))[rid(2)] is True

    def test_nested_unknown_selectors_are_all_dependencies_in_sorted_order(self):
        dynamic = choose(3, when(1, choose(2, when(0, rr(1)))), otherwise())

        result = active(selectors(1, 2, 3), dynamic)

        assert result[rid(1)] == {'active': None, 'dependencies': sorted([rid(2), rid(3)])}

    def test_dependencies_of_branches_with_different_selectors_are_merged(self):
        dynamic = choose(3, when(0, choose(1, when(0, rr(4)), otherwise())), when(1, choose(2, when(0, rr(4)))),
                         otherwise())

        result = active(selectors(1, 2, 3, 4), dynamic)

        assert result[rid(4)] == {'active': None, 'dependencies': sorted([rid(1), rid(2), rid(3)])}

    def test_certain_reference_inside_nested_choose_in_all_branches(self):
        dynamic = choose(3, when(0, choose(2, otherwise(rr(1)))), otherwise(rr(1)))

        assert active(selectors(1, 2, 3), dynamic)[rid(1)] == {'active': True, 'dependencies': []}

    def test_second_placement_of_a_possible_reference_makes_it_certain(self):
        dynamic = choose(1, when(1, rr(2)), otherwise()) + rr(2)

        assert active(selectors(1, 2), dynamic)[rid(2)] == {'active': True, 'dependencies': []}

    def test_certain_placement_is_not_weakened_by_a_later_possible_one(self):
        dynamic = rr(2) + choose(1, when(1, rr(2)), otherwise())

        assert active(selectors(1, 2), dynamic)[rid(2)] == {'active': True, 'dependencies': []}

    def test_two_possible_placements_merge_their_dependencies(self):
        dynamic = choose(1, when(1, rr(3)), otherwise()) + choose(2, when(1, rr(3)), otherwise())

        assert active(selectors(1, 2, 3), dynamic)[rid(3)] == {'active': None, 'dependencies': sorted([rid(1), rid(2)])}

    def test_possible_placements_of_the_same_selector_keep_one_dependency(self):
        dynamic = choose(1, when(1, rr(2)), otherwise()) + choose(1, when(0, rr(2)), otherwise())

        assert active(selectors(1, 2), dynamic)[rid(2)] == {'active': None, 'dependencies': [rid(1)]}


class TestActivationAssign:
    """Assign changes the selector values for what follows."""

    def test_assigned_literal_selects_a_branch(self):
        dynamic = assign(1, value='1') + choose(1, when(1, rr(2)), otherwise(rr(3)))

        result = active(selectors(1, 2, 3), dynamic)

        assert states(result)[rid(2)] is True
        assert states(result)[rid(3)] is False

    def test_assign_overrides_a_known_value(self):
        dynamic = assign(1, value='1') + choose(1, when(1, rr(2)), otherwise(rr(3)))

        result = active(selectors(1, 2, 3), dynamic, {rid(1): '0'})

        assert states(result)[rid(2)] is True

    def test_assign_copies_the_current_value_of_its_source(self):
        dynamic = assign(1, source=2) + choose(1, when(1, rr(3)), otherwise())

        result = active(selectors(1, 2, 3), dynamic, {rid(2): '1'})

        assert states(result)[rid(3)] is True

    def test_assign_from_an_unknown_source_makes_the_target_unknown(self):
        dynamic = assign(1, source=2) + choose(1, when(1, rr(3)), otherwise())

        result = active(selectors(1, 2, 3), dynamic, {rid(1): '1'})

        assert result[rid(3)] == {'active': None, 'dependencies': [rid(1)]}

    def test_assign_without_value_makes_the_target_unknown(self):
        dynamic = assign(1) + choose(1, when(1, rr(2)), otherwise())

        result = active(selectors(1, 2), dynamic, {rid(1): '1'})

        assert result[rid(2)]['active'] is None

    def test_assign_in_a_branch_does_not_leak_out_of_the_choose(self):
        dynamic = (choose(2, when(0, assign(1, value='1')), otherwise()) + choose(1, when(1, rr(3)), otherwise()))

        result = active(selectors(1, 2, 3), dynamic, {rid(2): '0'})

        assert result[rid(3)] == {'active': None, 'dependencies': [rid(1)]}

    def test_assign_in_an_unknown_choose_branch_acts_inside_that_branch(self):
        dynamic = choose(2, when(0, assign(1, value='1'), choose(1, when(1, rr(3)), otherwise())), otherwise())

        result = active(selectors(1, 2, 3), dynamic)

        assert result[rid(3)] == {'active': None, 'dependencies': [rid(2)]}

    def test_assign_without_value_to_a_target_without_value_leaves_it_unknown(self):
        dynamic = assign(1) + choose(1, when(1, rr(2)), otherwise())

        result = active(selectors(1, 2), dynamic)

        assert result[rid(2)] == {'active': None, 'dependencies': [rid(1)]}

    def test_assign_in_a_nested_block_also_holds_after_the_block(self):
        dynamic = block(assign(1, value='1')) + choose(1, when(1, rr(2)), otherwise(rr(3)))

        assert states(active(selectors(1, 2, 3), dynamic))[rid(2)] is True

    def test_assign_does_not_change_the_given_known_values(self):
        known = {rid(1): '0'}
        active(selectors(1, 2), assign(1, value='1') + rr(2), known)

        assert known == {rid(1): '0'}


class TestActivationFixedSelectors:
    """A selector without memory and of type None has its reference value as device value."""

    @staticmethod
    def fixed_program(value='x'):
        return static_of(['None', 'E'], [parameter(1, 'None', value=value), parameter(2)], [reference(1), reference(2)])

    def test_fixed_selector_value_picks_the_branch(self):
        dynamic = choose(1, when('x', rr(2)), otherwise())

        assert states(active(self.fixed_program(), dynamic))[rid(2)] is True

    def test_known_value_overrides_the_fixed_selector_value(self):
        dynamic = choose(1, when('x', rr(2)), otherwise())

        assert states(active(self.fixed_program(), dynamic, {rid(1): 'y'}))[rid(2)] is False

    def test_selector_with_memory_is_not_fixed(self):
        static = static_of(['None', 'E'], [parameter(1, 'None', value='x', inner=memory()), parameter(2)],
                           [reference(1), reference(2)])

        result = active(static, choose(1, when('x', rr(2)), otherwise()))

        assert result[rid(2)]['active'] is None


class TestActivationModules:
    """Module instances are placed by their Module element and walk with their own selector values."""

    @staticmethod
    def module_program(definition_dynamic, dynamic, local_static=None, main=None):
        local = local_static or (
            f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E"/>'
            f'<Parameter Id="{MD}_P-2" ParameterType="{APP}_PT-E"/></Parameters><ParameterRefs>'
            f'<ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/><ParameterRef Id="{MD}_R-2" RefId="{MD}_P-2"/>'
            f'</ParameterRefs>')
        app = with_modules(module_definition(local, definition_dynamic), static=main or selectors(1, 2),
                           dynamic=dynamic)
        return app, contexts(app)

    @staticmethod
    def inner(key):
        return f'<ParameterRefRef RefId="{MD}_R-{key}"/>'

    def test_module_that_is_not_placed_has_an_inactive_marker(self):
        app, scopes = self.module_program(self.inner(1), choose(1, when(1, module_ref()), otherwise()))

        result = activation(app, scopes, {rid(1): '0'})

        assert result[scopes[1]['marker']] == {'active': False, 'dependencies': []}

    def test_module_places_its_marker_and_references(self):
        app, scopes = self.module_program(self.inner(1), module_ref())

        result = activation(app, scopes, {})

        assert result[scopes[1]['marker']] == {'active': True, 'dependencies': []}
        assert result[instance(MODULE, 'R-1')]['active'] is True
        assert result[instance(MODULE, 'R-2')]['active'] is False

    def test_module_in_an_unselected_branch_is_not_placed(self):
        app, scopes = self.module_program(self.inner(1), choose(1, when(1, module_ref()), otherwise()))

        result = activation(app, scopes, {rid(1): '0'})

        assert result[scopes[1]['marker']]['active'] is False
        assert result[instance(MODULE, 'R-1')]['active'] is False

    def test_module_in_an_undecided_branch_is_possible(self):
        app, scopes = self.module_program(self.inner(1), choose(1, when(1, module_ref()), otherwise()))

        result = activation(app, scopes, {})

        assert result[scopes[1]['marker']] == {'active': None, 'dependencies': [rid(1)]}
        assert result[instance(MODULE, 'R-1')]['active'] is None

    def test_module_selector_is_decided_by_the_instance_value(self):
        definition_dynamic = (f'<choose ParamRefId="{MD}_R-1"><when test="1">{self.inner(2)}</when>'
                              f'<when default="true"/></choose>')
        app, scopes = self.module_program(definition_dynamic, module_ref())

        decided = activation(app, scopes, {instance(MODULE, 'R-1'): '1'})
        undecided = activation(app, scopes, {})

        assert decided[instance(MODULE, 'R-2')]['active'] is True
        assert undecided[instance(MODULE, 'R-2')] == {'active': None, 'dependencies': [instance(MODULE, 'R-1')]}

    def test_module_walk_starts_with_the_values_of_the_caller(self):
        definition_dynamic = (f'<choose ParamRefId="{MD}_R-1"><when test="1">{self.inner(2)}</when>'
                              f'<when default="true"/></choose>')
        caller = f'<Assign TargetParamRefRef="{instance(MODULE, "R-1")}" Value="1"/>'
        app, scopes = self.module_program(definition_dynamic, caller + module_ref())

        result = activation(app, scopes, {})

        assert result[instance(MODULE, 'R-2')]['active'] is True

    def test_assign_inside_a_module_does_not_change_the_values_of_the_caller(self):
        definition_dynamic = f'<Assign TargetParamRefRef="{MD}_R-1" Value="1"/>'
        selector = instance(MODULE, 'R-1')
        dynamic = module_ref() + f'<choose ParamRefId="{selector}"><when test="1">{rr(2)}</when></choose>'
        app, scopes = self.module_program(definition_dynamic, dynamic)

        result = activation(app, scopes, {})

        assert result[rid(2)]['active'] is None

    def test_object_reference_is_not_a_parameter_activation(self):
        result = active(selectors(1), obj(1))

        assert states(result) == {rid(1): False}
