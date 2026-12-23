import warnings
import zipfile

import pytest

from products.conftest import APP, APPLICATION_XML, HARDWARE_XML, MASTER_XML, MODULE, NS, write_knxprod
from knxplain.products.application import (Application, ProductInfo, application_entry, closest_application,
                                           find_application, index_applications, is_secure_enabled,
                                           list_applications, management_model, master_data_version, pick_product,
                                           read_manufacturer_name, read_mask_version, read_product, read_products,
                                           when_matches, _parse_mask)
from knxplain.products.database import ProductDatabaseError

MODE, DELAY, LABEL = f'{APP}_P-1_R-1', f'{APP}_P-2_R-2', f'{APP}_P-3_R-3'
SWITCH, STATUS, CHANNEL_B = f'{APP}_O-1_R-1', f'{APP}_O-2_R-2', f'{MODULE}_MI-1_O-1_R-1'
MODULE_ENABLE = f'{MODULE}_MI-1_P-1_R-1'


class TestConditions:
    @pytest.mark.parametrize('test, value, expected', [
        ('1', '1', True), ('1', '01', True), ('1 2 3', '2', True), ('1 2 3', '4', False),
        ('<5', '4', True), ('<5', '5', False), ('<=5', '5', True), ('>5', '6', True), ('>=5', '4', False),
        ('!=0', '3', True), ('!=0', '0', False), ('=7', '7', True),
        ('abc', 'abc', True), ('!=abc', 'xyz', True), ('<abc', 'abc', False), ('>3', 'abc', False),
        ('1', None, False), ('', '1', False),
    ])
    def test_when_tests_compare_numbers_and_texts(self, test, value, expected):
        assert when_matches(test, value) is expected

    @pytest.mark.parametrize('value, mask', [
        ('MV-07B0', 0x07B0), ('MV-0705', 0x0705), ('MV-091A-0123456789ABCDEF0123', 0x091A),
        ('MV-07B', None), ('07B0', None), (None, None), ('MV-XYZW', None),
        ('MV-07B0-0123', None), ('MV-07B0-0123456789ABCDEF012G', None),
    ])
    def test_mask_versions_are_parsed_strictly(self, value, mask):
        assert _parse_mask(value) == mask

    def test_archive_path_of_an_application(self):
        assert application_entry('M-0008_A-20CD-11-67E4') == 'M-0008/M-0008_A-20CD-11-67E4.xml'


class TestApplication:
    def test_header_tables_and_defaults(self, app):
        assert (app.id, app.name, app.mask_version) == (APP, 'AKK Switch', 0x07B0)
        assert (app.address_table_max, app.association_table_max) == (255, 254)
        assert app.defaults[MODE] == '0' and app.defaults[DELAY] == '20'  # the ParameterRef value wins
        assert app.has_modules and is_secure_enabled(app) is False

    def test_object_refs_combine_reference_and_object(self, app):
        switch, status = app.object_ref(SWITCH), app.object_ref(STATUS)
        assert (switch.number, switch.text, switch.function_text, switch.object_size) == (0, 'Switch {{0}}', 'On/Off',
                                                                                         '1 Bit')
        assert switch.datapoint_types == ('1.001',) and (switch.sends, switch.receives) == (False, True)
        assert switch.default_flags['communication'] is True and switch.default_flags['transmit'] is False
        assert (switch.text_parameter, switch.text_parameter_default) == (LABEL, '')
        assert (status.priority, status.sends, status.receives) == ('High', True, False)
        assert switch.priority == 'Low'

    def test_module_objects_are_numbered_from_their_base_and_named_by_their_arguments(self, app):
        channel = app.object_ref(CHANNEL_B)
        assert (channel.number, channel.text) == (10, 'Channel B')
        assert set(app.object_refs()) == {SWITCH, STATUS, CHANNEL_B}

    def test_visibility_follows_choose_assign_and_module_values(self, app):
        assert app.visible_object_refs() == {SWITCH, CHANNEL_B}
        assert app.visible_object_refs({MODE: '1'}) == {SWITCH, STATUS, CHANNEL_B}
        assert app.visible_object_refs({MODULE_ENABLE: '0'}) == {SWITCH}

    def test_assign_copies_a_value_or_a_source_parameter(self):
        values = {'a': '7'}
        Application._assign(_element('Assign', TargetParamRefRef='b', SourceParamRefRef='a'), values)
        Application._assign(_element('Assign', TargetParamRefRef='c', Value='3'), values)
        Application._assign(_element('Assign', TargetParamRefRef='d', SourceParamRefRef='missing'), values)
        assert values == {'a': '7', 'b': '7', 'c': '3'}

    def test_choose_takes_the_first_matching_when_else_the_default(self):
        choose = _element('choose', ParamRefId='p')
        first, second, default = (_element('when', test='1 2'), _element('when', test='2'),
                                  _element('when', default='true'))
        choose.extend([default, first, second])
        assert Application._select(choose, {'p': '2'}) is first
        assert Application._select(choose, {'p': '9'}) is default
        assert Application._select(_element('choose', ParamRefId='p'), {'p': '9'}) is None

    def test_instance_ids_insert_module_and_instance(self):
        assert Application.instance_id('A_MD-1', 'A_MD-1_M-2', 'A_MD-1_O-1_R-1') == 'A_MD-1_M-2_MI-1_O-1_R-1'

    def test_missing_application_gives_none(self, knxprod):
        assert Application.load(knxprod, 'M-0083_A-FFFF-01-0000') is None
        assert read_mask_version(knxprod, 'M-0083_A-FFFF-01-0000') is None


class TestProductContext:
    def test_single_program_product_has_no_second_program(self, app):
        assert app.download_program_context == {
            'expected_ap2': None, 'ap2_source': 'complete_product_hardware_associations_with_one_program'}
        assert app.has_ex_factory_image is True and app.rf_multi_device is False

    def test_master_data_gives_compatibility_mask_and_version(self, app):
        assert app.manufacturer_compatibility == {131: 1, 132: 1, 133: 2, 2: None}
        assert app.product_master_version == (20, 198) and len(app.master_data_sha256) == 64
        assert app.product_mask_definition.get('ManagementModel') == 'Bcu1'

    def test_callers_get_their_own_copy_of_cached_master_facts(self, knxprod):
        first = Application.load(knxprod, APP)
        first.manufacturer_compatibility[999] = 1
        first.product_mask_definition.set('ManagementModel', 'changed')
        second = Application.load(knxprod, APP)
        assert 999 not in second.manufacturer_compatibility
        assert second.product_mask_definition.get('ManagementModel') == 'Bcu1'

    def test_application_with_its_pei_program_names_the_expected_second_program(self, tmp_path):
        pei = 'M-0083_A-00B1-01-0000'
        hardware = HARDWARE_XML.replace(f'<ApplicationProgramRef RefId="{APP}"/>',
                                        f'<ApplicationProgramRef RefId="{APP}"/><ApplicationProgramRef RefId="{pei}"/>')
        pei_xml = (f'<KNX xmlns="{NS}"><ApplicationProgram Id="{pei}" ApplicationNumber="177" ApplicationVersion="1"'
                   ' ProgramType="PeiProgram" MaskVersion="MV-07B0"/></KNX>')
        path = write_knxprod(tmp_path / 'pei.knxprod', {f'M-0083/{pei}.xml': pei_xml}, hardware=hardware)
        assert Application.load(path, APP).download_program_context == {
            'expected_ap2': {'manufacturer': 0x83, 'number': 177, 'version': 1},
            'ap2_source': 'complete_product_associations_and_explicit_ProgramType'}

    @pytest.mark.parametrize('extra_ref, pei_type', [('M-0083_A-00B1-01-0000', 'ApplicationProgram'),
                                                     ('M-0083_A-00B2-01-0000', 'PeiProgram')])
    def test_unclear_program_association_is_reported_as_an_error(self, tmp_path, extra_ref, pei_type):
        pei = 'M-0083_A-00B1-01-0000'
        hardware = HARDWARE_XML.replace(f'<ApplicationProgramRef RefId="{APP}"/>',
                                        f'<ApplicationProgramRef RefId="{APP}"/>'
                                        f'<ApplicationProgramRef RefId="{extra_ref}"/>')
        pei_xml = (f'<KNX xmlns="{NS}"><ApplicationProgram Id="{pei}" ApplicationNumber="177" ApplicationVersion="1"'
                   f' ProgramType="{pei_type}"/></KNX>')
        path = write_knxprod(tmp_path / 'pei.knxprod', {f'M-0083/{pei}.xml': pei_xml}, hardware=hardware)
        assert Application.load(path, APP).download_program_context == {
            'ap2_context_error': 'missing_or_ambiguous_product_program_association'}

    def test_rf_capabilities_make_an_rf_multi_device(self, tmp_path):
        hardware = HARDWARE_XML.replace('LoadedImage="image"', 'RFRxCapabilities="Ready" RFTxCapabilities="Retransmit"')
        app = Application.load(write_knxprod(tmp_path / 'rf.knxprod', hardware=hardware), APP)
        assert app.rf_multi_device is True and app.has_ex_factory_image is False

    def test_product_without_hardware_or_master_data_leaves_facts_unknown(self, tmp_path):
        app = Application.load(write_knxprod(tmp_path / 'bare.knxprod', hardware=None, master=None), APP)
        assert (app.download_program_context, app.rf_multi_device, app.master_data_sha256) == ({}, None, None)
        assert app.manufacturer_compatibility == {}

    @pytest.mark.parametrize('master', [
        MASTER_XML.replace('KnxManufacturerId="132"', 'KnxManufacturerId="131"'),
        MASTER_XML.replace('KnxManufacturerId="2"', 'KnxManufacturerId="70000"'),
        MASTER_XML.replace('<MaskVersion Id="MV-07B0" ManagementModel="Bcu1"/>',
                           '<MaskVersion Id="MV-07B0"/><MaskVersion Id="MV-07B0"/>'),
    ])
    def test_ambiguous_or_invalid_master_data_is_refused(self, tmp_path, master):
        with pytest.raises(ValueError):
            Application.load(write_knxprod(tmp_path / 'm.knxprod', master=master.replace('198', '199')), APP)

    @pytest.mark.parametrize('name', [f'M-0083/{APP}.xml', 'knx_master.xml'])
    def test_duplicate_archive_entries_are_refused(self, knxprod, name):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')  # zipfile warns about the duplicate name it writes on purpose
            with zipfile.ZipFile(knxprod, 'a') as archive:
                archive.writestr(name, APPLICATION_XML if name.endswith(f'{APP}.xml') else MASTER_XML)
        with pytest.raises(ValueError):
            Application.load(knxprod, APP)

    def test_management_model_comes_from_the_bundled_mask_file(self, app):
        assert management_model(app) == app.mask_definition.get('ManagementModel')

    @pytest.mark.parametrize('tag, expected', [(f'{{{NS}}}KNX', (20, 198)), ('KNX', None)])
    def test_master_data_version_needs_schema_and_version(self, tag, expected):
        root = _element(tag)
        root.append(_element('MasterData', Version='198'))
        assert master_data_version(root) == expected


class TestProductFiles:
    def test_headers_products_mask_and_manufacturer(self, knxprod):
        assert list_applications(knxprod) == [{'Id': APP, 'ApplicationNumber': '176', 'ApplicationVersion': '50',
                                               'MaskVersion': 'MV-07B0', 'Name': 'AKK Switch', 'Hash': None}]
        assert [p.order_number for p in read_products(knxprod, APP)] == ['AKK-0410.03', 'AKK-0416.03']
        assert read_product(knxprod, APP) is None  # two products share the application
        assert read_mask_version(knxprod, APP) == 0x07B0
        assert read_manufacturer_name(knxprod, 'M-0083') == 'MDT technologies'
        assert read_manufacturer_name(knxprod, 'M-0099') is None

    def test_product_without_program_reference_matches_by_suffix(self, tmp_path):
        hardware = HARDWARE_XML.replace(f'<ApplicationProgramRef RefId="{APP}"/>', '').replace(
            'AKK-0416.03', 'removed').replace('<Product Id="M-0083_H-1_P-2" Text="Switch actuator 4-fold 16A" '
                                              'OrderNumber="removed"/>', '')
        path = write_knxprod(tmp_path / 'legacy.knxprod', hardware=hardware)
        assert read_product(path, APP) == ProductInfo('AKK-0410.03', 'Switch actuator 4-fold 10A', 'AKK-0410.03')

    def test_explicit_reference_to_another_program_does_not_match(self, tmp_path):
        hardware = HARDWARE_XML.replace(f'RefId="{APP}"', 'RefId="M-0083_A-0001-01-0000"')
        assert read_products(write_knxprod(tmp_path / 'other.knxprod', hardware=hardware), APP) == []

    def test_index_and_lookup_by_what_the_device_reports(self, knxprod, tmp_path):
        broken = tmp_path / 'broken.knxprod'
        broken.write_bytes(b'not a zip')
        index = index_applications([broken, knxprod])
        assert index == {(0x83, 176, 50): {'file': knxprod, 'id': APP, 'name': 'AKK Switch'}}
        assert find_application([knxprod], 0x83, 176, 50) == (knxprod, APP)
        assert find_application([knxprod], 0x83, 176, 51) is None
        with pytest.raises(ProductDatabaseError, match='broken.knxprod'):
            find_application([broken, knxprod], 0x83, 176, 51)
        assert find_application([broken, knxprod], 0x83, 176, 50) == (knxprod, APP)


class TestChoosingProducts:
    PRODUCTS = [ProductInfo('AKK', 'Actuator 10A', 'AKK-0410.03'), ProductInfo('AKK', 'Actuator 16A', 'AKK-0416.03')]

    @pytest.mark.parametrize('order_info, expected', [('AKK-0416.03', 1), ('akk 0410 03', 0), ('AKK-04', None),
                                                      ('', None), ('XYZ-9999', None)])
    def test_order_info_picks_only_a_clearly_better_match(self, order_info, expected):
        chosen = pick_product(self.PRODUCTS, order_info)
        assert chosen == (None if expected is None else self.PRODUCTS[expected])

    def test_single_or_no_candidate(self):
        assert pick_product(self.PRODUCTS[:1], 'anything') == self.PRODUCTS[0]
        assert pick_product([], 'AKK') is None

    def test_match_needs_four_common_characters(self):
        products = [ProductInfo('', '', 'ABCD-1'), ProductInfo('', '', 'WXYZ-2')]
        assert pick_product(products, 'ABC') is None
        assert pick_product(products, 'ABCD') == products[0]

    def test_closest_version_prefers_exact_then_nearest_then_higher(self):
        index = {(1, 5, 10): 'v10', (1, 5, 12): 'v12', (1, 5, 14): 'v14', (2, 5, 11): 'other'}
        assert closest_application(index, 1, 5, 12) == ('v12', 12)
        assert closest_application(index, 1, 5, 11) == ('v12', 12)
        assert closest_application(index, 1, 5, 100) == ('v14', 14)
        assert closest_application(index, 1, 6, 10) is None


def _element(tag, **attributes):
    from xml.etree.ElementTree import Element
    return Element(tag, attributes)
