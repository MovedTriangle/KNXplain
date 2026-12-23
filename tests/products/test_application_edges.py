"""Edge cases of the application reader: modules in branches, module texts, dangling references, ranges."""
import zipfile
from xml.etree import ElementTree

import pytest

from products.conftest import APP, HARDWARE_XML, MASTER_XML, NS, write_knxprod
from knxplain.products.application import (Application, _dpt_labels, _longest_common_substring, index_applications,
                                           when_matches)

E = 'M-0001_A-0002-01-0000'
MD, MD2, MD3 = f'{E}_MD-1', f'{E}_MD-2', f'{E}_MD-3'
EDGE_XML = f'''<KNX xmlns="{NS}"><ApplicationProgram Id="{E}" ApplicationNumber="2" ApplicationVersion="1"
 MaskVersion="MV-07B0" Name="Edge objects">
 <Static>
  <Parameters>
   <Parameter Id="{E}_P-1" Name="Enable" Value="0"/><Parameter Id="{E}_P-2" Name="Assigned" Value="0"/>
   <Parameter Id="{E}_P-G" Name="Global label" Value="Hall"/>
  </Parameters>
  <ParameterRefs><ParameterRef Id="{E}_P-1_R-1" RefId="{E}_P-1"/><ParameterRef Id="{E}_P-2_R-1" RefId="{E}_P-2"/>
   <ParameterRef Id="{E}_P-G_R-1" RefId="{E}_P-G"/></ParameterRefs>
  <ComObjectTable><ComObject Id="{E}_O-1" Number="5" Text="Main"/></ComObjectTable>
  <ComObjectRefs><ComObjectRef Id="{E}_O-9_R-1" RefId="{E}_O-9"/><ComObjectRef Id="{E}_O-1_R-1" RefId="{E}_O-1"/>
  </ComObjectRefs>
 </Static>
 <ModuleDefs>
  <ModuleDef Id="{MD}"><Arguments><Argument Id="{MD}_A-1" Name="ObjNumberBase"/><Argument Id="{MD}_A-2" Name="Ch"/>
   </Arguments>
   <Static>
    <Parameters><Parameter Id="{MD}_P-1" Name="Label" Value="Lamp {{{{Ch}}}}"/></Parameters>
    <ParameterRefs><ParameterRef Id="{MD}_P-1_R-1" RefId="{MD}_P-1"/></ParameterRefs>
    <ComObjects>
     <ComObject Id="{MD}_O-1" Number="1" Text="Out {{{{Ch}}}}" FunctionText="Switch {{{{Ch}}}}"/>
     <ComObject Id="{MD}_O-2" Text="Without number"/>
     <ComObject Id="{MD}_O-3" Number="2" Text="Global text"/>
    </ComObjects>
    <ComObjectRefs>
     <ComObjectRef Id="{MD}_O-1_R-1" RefId="{MD}_O-1" TextParameterRefId="{MD}_P-1_R-1"/>
     <ComObjectRef Id="{MD}_O-2_R-1" RefId="{MD}_O-2"/>
     <ComObjectRef Id="{MD}_O-3_R-1" RefId="{MD}_O-3" TextParameterRefId="{E}_P-G_R-1"/>
    </ComObjectRefs>
   </Static>
   <Dynamic><ComObjectRefRef RefId="{MD}_O-1_R-1"/></Dynamic>
  </ModuleDef>
  <ModuleDef Id="{MD2}"><Static><ComObjects><ComObject Id="{MD2}_O-1" Number="0" Text="No dynamic"/></ComObjects>
   <ComObjectRefs><ComObjectRef Id="{MD2}_O-1_R-1" RefId="{MD2}_O-1"/></ComObjectRefs></Static></ModuleDef>
 </ModuleDefs>
 <Dynamic>
  <Module Id="{MD3}_M-1" RefId="{MD3}"/>
  <choose ParamRefId="{E}_P-1_R-1">
   <when test="1">
    <Module Id="{MD}_M-1" RefId="{MD}"><NumericArg RefId="{MD}_A-1" Value="20"/><TextArg RefId="{MD}_A-2" Value="1"/>
    </Module>
   </when>
  </choose>
  <Module Id="{MD2}_M-1" RefId="{MD2}"/>
  <Assign TargetParamRefRef="{E}_P-2_R-1" Value="1"/>
  <choose ParamRefId="{E}_P-2_R-1"><when test="1"><ComObjectRefRef RefId="{E}_O-1_R-1"/></when></choose>
 </Dynamic>
</ApplicationProgram></KNX>'''
INSTANCE = f'{MD}_M-1_MI-1'


@pytest.fixture
def edge():
    return Application(ElementTree.fromstring(EDGE_XML))


class TestModules:
    def test_module_objects_get_their_instance_text_parameter_and_filled_texts(self, edge):
        out = edge.object_ref(f'{INSTANCE}_O-1_R-1')
        assert (out.number, out.text, out.function_text) == (21, 'Out 1', 'Switch 1')
        assert (out.text_parameter, out.text_parameter_default) == (f'{INSTANCE}_P-1_R-1', 'Lamp {{Ch}}')

    def test_module_object_with_a_global_text_parameter_keeps_it_global(self, edge):
        global_text = edge.object_ref(f'{INSTANCE}_O-3_R-1')
        assert (global_text.text_parameter, global_text.text_parameter_default) == (f'{E}_P-G_R-1', 'Hall')

    def test_module_object_without_number_stays_without_number(self, edge):
        assert edge.object_ref(f'{INSTANCE}_O-2_R-1').number is None

    def test_unknown_module_definitions_and_dangling_refs_are_skipped(self, edge):
        refs = edge.object_refs()
        assert f'{E}_O-9_R-1' not in refs and f'{E}_O-1_R-1' in refs
        assert f'{MD2}_M-1_MI-1_O-1_R-1' in refs  # a later module is still indexed

    def test_modules_inside_a_branch_follow_the_branch_and_assign_opens_one(self, edge):
        assert edge.visible_object_refs() == {f'{E}_O-1_R-1'}
        assert edge.visible_object_refs({f'{E}_P-1_R-1': '1'}) == {f'{E}_O-1_R-1', f'{INSTANCE}_O-1_R-1'}


class TestProductContextEdges:
    def test_one_rf_mapping_makes_the_product_an_rf_device(self, tmp_path):
        second = ('<Hardware2Program Id="M-0083_H-1_HP-2"><ApplicationProgramRef RefId="' + APP +
                  '"/></Hardware2Program>')
        hardware = HARDWARE_XML.replace('LoadedImage="image"', 'RFTxCapabilities="Retransmit"').replace(
            '</Hardware2Programs>', second + '</Hardware2Programs>')
        assert Application.load(write_knxprod(tmp_path / 'rf.knxprod', hardware=hardware), APP).rf_multi_device

    def test_second_program_outside_the_value_ranges_is_an_error(self, tmp_path):
        pei = 'M-0083_A-00B1-01-0000'
        hardware = HARDWARE_XML.replace(f'<ApplicationProgramRef RefId="{APP}"/>',
                                        f'<ApplicationProgramRef RefId="{APP}"/><ApplicationProgramRef RefId="{pei}"/>')
        pei_xml = (f'<KNX xmlns="{NS}"><ApplicationProgram Id="{pei}" ApplicationNumber="177" ApplicationVersion="256"'
                   ' ProgramType="PeiProgram"/></KNX>')
        app = Application.load(write_knxprod(tmp_path / 'p.knxprod', {f'M-0083/{pei}.xml': pei_xml},
                                             hardware=hardware), APP)
        assert app.download_program_context == {'ap2_context_error': 'missing_or_ambiguous_product_program_association'}
        assert app.manufacturer_compatibility  # the master data is still read

    @pytest.mark.parametrize('pei_id, number, version', [('M-0000_A-0000-00-0000', '0', '0'),
                                                         ('M-FFFF_A-FFFF-FF-FFFF', '65535', '255')])
    def test_second_program_at_the_edges_of_the_ranges_is_accepted(self, tmp_path, pei_id, number, version):
        hardware = HARDWARE_XML.replace(f'<ApplicationProgramRef RefId="{APP}"/>',
                                        f'<ApplicationProgramRef RefId="{APP}"/>'
                                        f'<ApplicationProgramRef RefId="{pei_id}"/>')
        pei_xml = (f'<KNX xmlns="{NS}"><ApplicationProgram Id="{pei_id}" ApplicationNumber="{number}"'
                   f' ApplicationVersion="{version}" ProgramType="PeiProgram"/></KNX>')
        manufacturer = pei_id.split('_')[0]
        app = Application.load(write_knxprod(tmp_path / 'p.knxprod', {f'{manufacturer}/{pei_id}.xml': pei_xml},
                                             hardware=hardware), APP)
        assert app.download_program_context['expected_ap2'] == {
            'manufacturer': int(manufacturer[2:], 16), 'number': int(number), 'version': int(version)}

    @pytest.mark.parametrize('replacement', [('KnxManufacturerId="2"', 'KnxManufacturerId="0"'),
                                             ('KnxManufacturerId="2"', 'KnxManufacturerId="65535"'),
                                             ('CompatibilityGroup="2"', 'CompatibilityGroup="0"'),
                                             ('CompatibilityGroup="2"', 'CompatibilityGroup="65535"')])
    def test_master_data_at_the_edges_of_the_ranges_is_accepted(self, tmp_path, replacement):
        master = MASTER_XML.replace(*replacement)
        app = Application.load(write_knxprod(tmp_path / 'm.knxprod', master=master), APP)
        assert len(app.manufacturer_compatibility) == 4

    def test_compatibility_group_outside_the_range_is_refused(self, tmp_path):
        master = MASTER_XML.replace('CompatibilityGroup="2"', 'CompatibilityGroup="65536"').replace('198', '197')
        with pytest.raises(ValueError):
            Application.load(write_knxprod(tmp_path / 'm.knxprod', master=master), APP)

    def test_product_without_master_data_has_no_master_facts(self, tmp_path):
        app = Application.load(write_knxprod(tmp_path / 'bare.knxprod', master=None), APP)
        assert app.product_mask_definition is None and app.product_master_version is None


class TestHelpers:
    @pytest.mark.parametrize('first, second, length', [('ABCDEF', 'XBCDY', 3), ('', 'ABC', 0), ('A', 'B', 0),
                                                       ('AKK04', 'AKK0410', 5), ('XAB', 'ABX', 2)])
    def test_longest_common_substring(self, first, second, length):
        assert _longest_common_substring(first, second) == length

    @pytest.mark.parametrize('test, value, expected', [('>=5', '5', True), ('>5', '5', False), ('=abc', 'abc', True),
                                                       ('=abc', 'abd', False), ('<=5', '6', False)])
    def test_comparisons_at_their_edges(self, test, value, expected):
        assert when_matches(test, value) is expected

    def test_datapoint_labels_take_only_dpt_and_dpst_tokens(self):
        assert _dpt_labels('DPST-1-1 DPT-9 Foo-2 DPT') == ('1.001', '9')
        assert _dpt_labels(None) == ()

    def test_index_skips_headers_it_cannot_read_and_keeps_the_others(self, tmp_path):
        bad = 'M-0083_A-0001-01-0000'
        good = write_knxprod(tmp_path / 'good.knxprod')
        path = tmp_path / 'two.knxprod'
        with zipfile.ZipFile(good) as source, zipfile.ZipFile(path, 'w') as target:
            # The header without ApplicationNumber comes first, the readable application after it.
            target.writestr(f'M-0083/{bad}.xml',
                            f'<KNX xmlns="{NS}"><ApplicationProgram Id="{bad}" ApplicationVersion="1"/></KNX>')
            for name in source.namelist():
                target.writestr(name, source.read(name))
        assert set(index_applications([path])) == {(0x83, 176, 50)}
