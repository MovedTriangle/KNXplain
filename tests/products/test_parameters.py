from xml.etree.ElementTree import Element, SubElement

import pytest

from products.conftest import APP, MODULE
from knxplain import i18n
from knxplain.i18n import Translated, using_language
from knxplain.products.parameters import (_type_info, describe_parameters, local_parameter_ids, node_id,
                                          unwritten_parameter_ids, validate_parameters)

MODE, DELAY, LABEL, TEMP, TIME = (f'{APP}_P-{n}_R-{n}' for n in range(1, 6))
MODULE_ENABLE = f'{MODULE}_MI-1_P-1_R-1'


def type_node(tag, children=(), **attributes):
    node = Element('ParameterType')
    definition = SubElement(node, tag, attributes)
    for child in children:
        SubElement(definition, child[0], child[1])
    return node


def rows(app, overrides=None, **kwargs):
    return {row['id']: row for row in describe_parameters(app, overrides, **kwargs)}


class TestTypes:
    @pytest.mark.parametrize('node, expected', [
        (type_node('TypeNumber', Type='unsignedInt', SizeInBit='8'), {'kind': 'integer', 'min': '0', 'max': '255'}),
        (type_node('TypeNumber', Type='signedInt', SizeInBit='8'), {'kind': 'integer', 'min': '-128', 'max': '127'}),
        (type_node('TypeNumber', Type='unsignedInt', SizeInBit='16', minInclusive='5', maxInclusive='70000'),
         {'kind': 'integer', 'min': '5', 'max': '65535'}),
        (type_node('TypeNumber', Type='signedInt', SizeInBit='64'),
         {'kind': 'integer', 'min': str(-(1 << 63)), 'max': str((1 << 63) - 1)}),
        (type_node('TypeRestriction', [('Enumeration', {'Value': '0', 'Text': 'Off'}), ('Enumeration', {'Value': '1'})],
                   Base='Value'),
         {'kind': 'enum', 'options': [{'value': '0', 'text': 'Off'}, {'value': '1', 'text': '1'}]}),
        (type_node('TypeFloat', Encoding='DPT 9'),
         {'kind': 'float', 'encoding': 'DPT 9', 'min': '-671088.64', 'max': '670433.28'}),
        (type_node('TypeFloat', Encoding='IEEE-754 Single', minInclusive='0', maxInclusive='1.5'),
         {'kind': 'float', 'encoding': 'IEEE-754 Single', 'min': '0', 'max': '1.5'}),
        (type_node('TypeTime', Unit='Seconds', SizeInBit='8'), {'kind': 'duration', 'unit': 's', 'min': '0',
                                                                 'max': '255'}),
        (type_node('TypeText', SizeInBit='8', Pattern='[A-Z]+'), {'kind': 'text', 'max_bytes': 1,
                                                                  'pattern': '[A-Z]+'}),
        (type_node('TypeText', SizeInBit=str(1048575 - 1048575 % 8)),
         {'kind': 'text', 'max_bytes': 1048575 // 8, 'pattern': None}),
    ])
    def test_supported_types_describe_their_range(self, node, expected):
        assert _type_info(node) == expected

    @pytest.mark.parametrize('node', [
        None, Element('ParameterType'),
        type_node('TypeNumber', Type='unsignedInt', SizeInBit='0'),
        type_node('TypeNumber', Type='unsignedInt', SizeInBit='65'),
        type_node('TypeNumber', Type='unsignedInt', SizeInBit='x'),
        type_node('TypeNumber', Type='float', SizeInBit='8'),
        type_node('TypeRestriction', Base='Value'),
        type_node('TypeRestriction', [('Enumeration', {'Value': '0'})], Base='BinaryValue'),
        type_node('TypeFloat', Encoding='DPT 14'),
        type_node('TypeFloat', Encoding='DPT 9', minInclusive='5', maxInclusive='1'),
        type_node('TypeFloat', Encoding='DPT 9', minInclusive='-inf'),
        type_node('TypeFloat', Encoding='DPT 9', minInclusive='abc'),
        type_node('TypeTime', Unit='Milliseconds', SizeInBit='8'),
        type_node('TypeTime', Unit='Seconds', SizeInBit='8', maxInclusive='256'),
        type_node('TypeTime', Unit='Seconds', SizeInBit='8', minInclusive='9', maxInclusive='8'),
        type_node('TypeTime', Unit='Seconds', SizeInBit='0'),
        type_node('TypeText', SizeInBit='12'), type_node('TypeText', SizeInBit='0'),
        type_node('TypeText', SizeInBit='1048576'), type_node('TypeText', SizeInBit='many'),
        type_node('TypeIPAddress'),
    ])
    def test_unknown_or_inconsistent_types_stay_unsupported(self, node):
        assert _type_info(node) == {'kind': 'unsupported'}


class TestDescription:
    def test_parameters_carry_value_type_group_and_edit_state(self, app):
        found = rows(app)
        mode = found[MODE]
        assert (mode['kind'], mode['value'], mode['default'], mode['visible'], mode['editable']) == ('enum', '0', '0',
                                                                                                  True, True)
        assert mode['group'] == 'Output A › General' and mode['group_labels'] == ['Output A', 'General']
        assert mode['group_ids'] == [f'{APP}_CH-1', f'{APP}_PB-1']
        assert found[TEMP]['editable'] is False  # Access="Read" on the reference
        assert found[TIME]['kind'] == 'duration' and found[LABEL]['kind'] == 'text'

    def test_hidden_branch_parameters_stay_described_but_invisible(self, app):
        assert rows(app)[DELAY]['visible'] is False
        shown = rows(app, {MODE: '1'})[DELAY]
        assert shown['visible'] is True and shown['group'] == 'Output A › General'

    def test_overrides_win_over_device_values_over_defaults(self, app):
        found = rows(app, {MODE: '1'}, baseline={MODE: '0', TIME: '120'})
        assert (found[MODE]['value'], found[MODE]['proposed'], found[MODE]['device_value']) == ('1', True, '0')
        assert (found[TIME]['value'], found[TIME]['proposed'], found[TIME]['device_value']) == ('120', False, '120')

    def test_device_values_steer_the_visibility(self, app):
        assert rows(app, baseline={MODE: '1'})[DELAY]['visible'] is True

    def test_module_parameters_are_grouped_by_their_module_and_named_by_arguments(self, app):
        enable = rows(app)[MODULE_ENABLE]
        assert (enable['group'], enable['group_ids'], enable['group_labels']) == ('Channel B', [MODULE], ['Channel B'])
        assert enable['text'] == 'Channel B active' and enable['visible'] is True

    def test_local_and_unwritten_fields(self, app):
        assert local_parameter_ids(app) == {LABEL}
        assert unwritten_parameter_ids(app) == {LABEL}
        assert rows(app)[TIME]['written'] is True   # no memory, but a calculation input
        assert rows(app)[DELAY]['written'] is True  # memory of its union

    def test_root_group_follows_the_language(self, app):
        with using_language('de'):
            label = rows(app)[DELAY]['group']
        assert isinstance(label, Translated) and label.source in i18n.catalog('de')

    def test_unnamed_groups_get_a_position_key_never_a_text(self):
        node = Element('ParameterBlock')
        assert node_id(node, (), {id(node): 7}, str) == 'pos:general/7'
        assert node_id(node, ('parent',), {}, str) == 'pos:parent/-1'
        named = Element('ParameterBlock', {'Id': 'X'})
        assert node_id(named, (), {}, lambda key: f'inst:{key}') == 'inst:X'


E = 'M-0001_A-0001-01-0000'
EDGE_XML = f'''<KNX xmlns="http://knx.org/xml/project/20"><ApplicationProgram Id="{E}" ApplicationNumber="1"
 ApplicationVersion="1" MaskVersion="MV-07B0" Name="Edge">
 <Static>
  <ParameterTypes>
   <ParameterType Id="{E}_PT-F"><TypeFloat Encoding="IEEE-754 Single" minInclusive="-1.5" maxInclusive="2.5"/>
   </ParameterType>
   <ParameterType Id="{E}_PT-C"><TypeText SizeInBit="32" Pattern="[A-Z]{{2}}[0-9]*"/></ParameterType>
   <ParameterType Id="{E}_PT-Bad"><TypeText SizeInBit="32" Pattern="("/></ParameterType>
   <ParameterType Id="{E}_PT-T"><TypeText SizeInBit="64"/></ParameterType>
   <ParameterType Id="{E}_PT-B"><TypeRestriction Base="Value"><Enumeration Value="0"/><Enumeration Value="1"/>
   </TypeRestriction></ParameterType>
  </ParameterTypes>
  <Parameters>
   <Parameter Id="{E}_P-F" Name="Factor" ParameterType="{E}_PT-F" Value="1"><Memory Offset="0"/></Parameter>
   <Parameter Id="{E}_P-C" Name="Code" ParameterType="{E}_PT-C" Text="Code" Value="AB"><Memory Offset="1"/>
   </Parameter>
   <Parameter Id="{E}_P-Bad" Name="Broken" ParameterType="{E}_PT-Bad" Text="Broken" Value="X"><Memory Offset="5"/>
   </Parameter>
   <Parameter Id="{E}_P-S" Name="Selector" ParameterType="{E}_PT-T" Text="Selector text" Value="a"/>
   <Parameter Id="{E}_P-P" Name="Prop" ParameterType="{E}_PT-B" Text="Via property" Value="0">
     <Property ObjectIndex="0" PropertyId="51" Offset="0"/></Parameter>
   <Parameter Id="{E}_P-A" Name="Assigned" ParameterType="{E}_PT-B" Text="Assigned" Value="0"/>
   <Parameter Id="{E}_P-H" Name="Hidden" ParameterType="{E}_PT-B" Text="Hidden" Value="0"/>
   <Parameter Id="{E}_P-R" Name="Calc right" ParameterType="{E}_PT-T" Text="Right side" Value="r"/>
  </Parameters>
  <ParameterRefs>
   <ParameterRef Id="{E}_P-X_R-1" RefId="{E}_P-Unknown"/>
   <ParameterRef Id="{E}_P-F_R-1" RefId="{E}_P-F"/>
   <ParameterRef Id="{E}_P-C_R-1" RefId="{E}_P-C"/>
   <ParameterRef Id="{E}_P-Bad_R-1" RefId="{E}_P-Bad"/>
   <ParameterRef Id="{E}_P-S_R-1" RefId="{E}_P-S" Text="Block title: {{{{0}}}}"/>
   <ParameterRef Id="{E}_P-P_R-1" RefId="{E}_P-P"/>
   <ParameterRef Id="{E}_P-A_R-1" RefId="{E}_P-A"/>
   <ParameterRef Id="{E}_P-H_R-1" RefId="{E}_P-H" Access="None"/>
   <ParameterRef Id="{E}_P-R_R-1" RefId="{E}_P-R"/>
  </ParameterRefs>
  <ParameterCalculations><ParameterCalculation>
   <RParameters><ParameterRefRef RefId="{E}_P-R_R-1"/></RParameters></ParameterCalculation></ParameterCalculations>
 </Static>
 <Dynamic>
  <Channel Name="Lights">
   <ParameterBlock ParamRefId="{E}_P-S_R-1">
    <ParameterRefRef RefId="{E}_P-F_R-1"/><ParameterRefRef RefId="{E}_P-C_R-1"/>
    <ParameterRefRef RefId="{E}_P-Bad_R-1"/><ParameterRefRef RefId="{E}_P-P_R-1" Access="Read"/>
    <ParameterRefRef RefId="{E}_P-H_R-1"/><ParameterRefRef RefId="{E}_P-R_R-1"/>
    <Assign TargetParamRefRef="{E}_P-A_R-1" Value="1"/>
    <choose ParamRefId="{E}_P-A_R-1"><when test="1"><ParameterRefRef RefId="{E}_P-A_R-1"/></when></choose>
    <choose ParamRefId="{E}_P-S_R-1"><when test="a"><ParameterRefRef RefId="{E}_P-S_R-1"/></when></choose>
   </ParameterBlock>
  </Channel>
  <Channel Name="Generic"><ParameterBlock Access="None"><ParameterRefRef RefId="{E}_P-X_R-1"/></ParameterBlock>
  </Channel>
  <Module Id="{E}_MD-9_M-1" RefId="{E}_MD-9"/>
 </Dynamic>
</ApplicationProgram></KNX>'''


@pytest.fixture
def edge():
    from xml.etree import ElementTree
    from knxplain.products.application import Application
    return Application(ElementTree.fromstring(EDGE_XML))


class TestEdgeCases:
    def test_named_channel_and_parameter_titled_block_form_the_group(self, edge):
        factor = rows(edge)[f'{E}_P-F_R-1']
        assert factor['group_labels'] == ['Lights', 'Block title'] and factor['group'] == 'Lights › Block title'
        assert factor['group_ids'][0].startswith('pos:general/') and factor['group_ids'][1].startswith('pos:pos:')

    def test_name_is_the_text_of_a_parameter_without_text_and_dangling_refs_are_skipped(self, edge):
        found = rows(edge)
        assert found[f'{E}_P-F_R-1']['text'] == 'Factor' and f'{E}_P-X_R-1' not in found

    def test_property_parameters_are_written_and_steering_texts_are_not_local(self, edge):
        found = rows(edge)
        assert found[f'{E}_P-P_R-1']['written'] is True and found[f'{E}_P-P_R-1']['editable'] is False
        assert found[f'{E}_P-S_R-1']['local'] is False  # a choose depends on it
        assert found[f'{E}_P-R_R-1']['written'] is True and found[f'{E}_P-R_R-1']['local'] is False

    def test_assign_in_the_tree_opens_a_branch_and_hidden_refs_stay_hidden(self, edge):
        found = rows(edge)
        assert found[f'{E}_P-A_R-1']['visible'] is True
        assert found[f'{E}_P-H_R-1']['visible'] is False

    def test_text_values_are_kept_to_their_bytes_type_and_the_widths_are_whole_numbers(self, edge):
        code = rows(edge)[f'{E}_P-C_R-1']
        assert code['max_bytes'] == 4 and type(code['max_bytes']) is int

    @pytest.mark.parametrize('value', ['-1.5', '2.5', '0.25', '1e0'])
    def test_float_values_inside_the_range_are_accepted(self, edge, value):
        validate_parameters(edge, {f'{E}_P-F_R-1': value})

    @pytest.mark.parametrize('value', ['-1.6', '2.51', 'NaN', 'Infinity', 'one'])
    def test_float_values_outside_the_range_are_refused(self, edge, value):
        with pytest.raises(ValueError):
            validate_parameters(edge, {f'{E}_P-F_R-1': value})

    def test_text_patterns_of_the_manufacturer_are_enforced(self, edge):
        validate_parameters(edge, {f'{E}_P-C_R-1': 'AB12'})
        for value in ('ab', 'A1', 'ABC12'):
            with pytest.raises(ValueError):
                validate_parameters(edge, {f'{E}_P-C_R-1': value})
        with using_language('de'), pytest.raises(ValueError) as caught:
            validate_parameters(edge, {f'{E}_P-Bad_R-1': 'X'})
        assert caught.value.args[0].source in i18n.catalog('de')

    def test_text_of_exactly_the_field_width_passes(self, app):
        validate_parameters(app, {LABEL: 'x' * 10})
        with pytest.raises(ValueError):
            validate_parameters(app, {LABEL: 'x' * 11})

    def test_positions_are_computed_once_per_application(self, edge):
        from knxplain.products.parameters import node_positions
        first = node_positions(edge)
        assert node_positions(edge) is first and len(first) == sum(1 for _ in edge.program.iter())


class TestTypeBoundaries:
    @pytest.mark.parametrize('node, expected', [
        (type_node('TypeNumber', Type='unsignedInt', SizeInBit='1'), {'kind': 'integer', 'min': '0', 'max': '1'}),
        (type_node('TypeFloat', Encoding='DPT 9', minInclusive='3', maxInclusive='3'),
         {'kind': 'float', 'encoding': 'DPT 9', 'min': '3', 'max': '3'}),
        (type_node('TypeFloat', Encoding='IEEE-754 Single', maxInclusive='1'),
         {'kind': 'float', 'encoding': 'IEEE-754 Single', 'min': '-3.4028234663852886E+38', 'max': '1'}),
        (type_node('TypeFloat', Encoding='IEEE-754 Single', minInclusive='-1'),
         {'kind': 'float', 'encoding': 'IEEE-754 Single', 'min': '-1', 'max': '3.4028234663852886E+38'}),
        (type_node('TypeTime', Unit='Seconds', SizeInBit='1'), {'kind': 'duration', 'unit': 's', 'min': '0',
                                                                 'max': '1'}),
        (type_node('TypeTime', Unit='Seconds', SizeInBit='64'),
         {'kind': 'duration', 'unit': 's', 'min': '0', 'max': str((1 << 64) - 1)}),
        (type_node('TypeTime', Unit='Seconds', SizeInBit='8', minInclusive='5', maxInclusive='5'),
         {'kind': 'duration', 'unit': 's', 'min': '5', 'max': '5'}),
    ])
    def test_edges_of_each_range_are_supported(self, node, expected):
        assert _type_info(node) == expected

    def test_time_wider_than_64_bits_is_unsupported(self):
        assert _type_info(type_node('TypeTime', Unit='Seconds', SizeInBit='65')) == {'kind': 'unsupported'}


class TestValidation:
    def test_valid_values_are_accepted(self, app):
        values = {MODE: '1', DELAY: '100', LABEL: 'Küche', TIME: '3600'}
        assert {row['id'] for row in validate_parameters(app, values)} >= set(values)

    @pytest.mark.parametrize('values', [
        {MODE: '2'}, {MODE: 1}, {MODE: 'x' * 65},
        {f'{APP}_P-9_R-9': '1'},
        {DELAY: '50'},                      # hidden while the mode is off
        {MODE: '1', DELAY: '0'}, {MODE: '1', DELAY: '101'}, {MODE: '1', DELAY: '05'}, {MODE: '1', DELAY: '1.5'},
        {TEMP: '21'},                       # read-only
        {LABEL: 'eleven char'}, {LABEL: 'a\0b'},
        {TIME: '3601'}, {TIME: '-1'},
    ])
    def test_invalid_values_are_refused_in_the_user_language(self, app, values):
        with using_language('de'), pytest.raises(ValueError) as caught:
            validate_parameters(app, values)
        assert isinstance(caught.value.args[0], Translated)
        assert caught.value.args[0].source in i18n.catalog('de')

    def test_device_values_open_hidden_parameters_for_editing(self, app):
        validate_parameters(app, {DELAY: '50'}, baseline={MODE: '1'})
