import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from products.conftest import APP, APPLICATION_XML, HARDWARE_XML, MASTER_XML, write_knxprod
from knxplain import i18n
from knxplain.i18n import Translated, using_language
from knxplain.products.candidates import Candidate, factory_candidates, preselected
from knxplain.products.collection import index_files, used_applications
from knxplain.products.comparison import compare_application_xml, readable_member
from knxplain.products.compatibility import manufacturers_compatible
from knxplain.products.database import ProductDatabaseError
from knxplain.products.extraction import extract_product_data
from knxplain.products.help_texts import info_texts, localized_text

MODE, DELAY = f'{APP}_P-1_R-1', f'{APP}_P-2_R-2'


def german_refusal(error):
    message = error.args[0]
    return isinstance(message, Translated) and message.source in i18n.catalog('de')


class TestCompatibility:
    APP = SimpleNamespace(manufacturer_compatibility={131: 1, 132: 1, 133: 2, 2: None, 3: None})

    @pytest.mark.parametrize('selected, observed, expected', [
        (131, 131, True), (131, 132, True), (131, 133, False), (2, 2, True), (2, 3, False), (131, 2, False),
        (999, 999, False), (131, 999, False),
    ])
    def test_only_the_same_compatibility_group_matches(self, selected, observed, expected):
        assert manufacturers_compatible(self.APP, selected, observed) is expected

    @pytest.mark.parametrize('selected, observed', [(-1, 1), (65536, 1), (1, '131'), (True, 1)])
    def test_invalid_identifiers_are_refused(self, selected, observed):
        with using_language('de'), pytest.raises(ValueError) as caught:
            manufacturers_compatible(self.APP, selected, observed)
        assert german_refusal(caught.value)


class TestFactoryCandidates:
    def test_every_product_of_matching_applications_is_a_candidate(self, knxprod, tmp_path):
        broken = tmp_path / 'broken.knxprod'
        broken.write_bytes(b'x')
        found = factory_candidates([broken, knxprod], '0083a1b2c3d4', 0x07B0)
        assert found == [
            Candidate('MDT_AKK.knxprod', APP, 'AKK Switch', 'Switch actuator 4-fold 10A', 'AKK-0410.03', 'AKK-0410.03'),
            Candidate('MDT_AKK.knxprod', APP, 'AKK Switch', 'Switch actuator 4-fold 16A', 'AKK-0410.03', 'AKK-0416.03')]

    @pytest.mark.parametrize('serial, mask', [('0084a1b2c3d4', 0x07B0), ('0083a1b2c3d4', 0x0705), (None, 0x07B0),
                                              ('008', 0x07B0), ('0083a1b2c3d4', None)])
    def test_other_manufacturer_mask_or_missing_facts_give_no_candidate(self, knxprod, serial, mask):
        assert factory_candidates([knxprod], serial, mask) == []

    def test_order_info_preselects_a_clear_candidate(self, knxprod):
        found = factory_candidates([knxprod], '0083a1b2c3d4', 0x07B0)
        assert preselected(found, 'AKK-0416.03') == found[1]
        assert preselected(found, 'AKK') is None
        assert preselected(found[:1], '') == found[0]


class TestHelpTexts:
    def test_info_separators_of_the_block_belong_to_its_parameters(self, app):
        # The fixture has a ModuleDef with its own Dynamic before the main Dynamic, as the KNX schema orders them.
        assert info_texts(app, MODE) == ['Mind the load.']
        assert info_texts(app, DELAY) == ['Mind the load.']
        assert info_texts(app, f'{APP}_P-9_R-9') == []

    def test_translated_text_of_the_reference_or_its_parameter(self, app):
        assert localized_text(app, MODE) == 'Betriebsart'
        assert localized_text(app, DELAY) == 'Verzögerung'
        assert localized_text(app, MODE, 'fr-FR') is None
        assert localized_text(SimpleNamespace(root=None), MODE) is None


def knxproj(path, extra=None, *, skip=()):
    files = {'knx_master.xml': MASTER_XML, f'M-0083/{APP}.xml': APPLICATION_XML,
             'M-0083/Hardware.xml': HARDWARE_XML, 'M-0083.signature': 'sig', 'P-0123/0.xml': '<project/>',
             'P-0123/project.xml': '<project/>'}
    files.update(extra or {})
    with zipfile.ZipFile(path, 'w') as archive:
        for name, text in files.items():
            if name not in skip:
                archive.writestr(name, text)
    return path


class TestExtraction:
    def test_manufacturer_entries_are_copied_with_provenance_and_project_data_left_out(self, tmp_path):
        source = knxproj(tmp_path / 'home.knxproj')
        target = tmp_path / 'out' / 'home.knxprod'
        provenance = extract_product_data(source, target)
        with zipfile.ZipFile(target) as archive:
            assert sorted(archive.namelist()) == ['M-0083.signature', 'M-0083/Hardware.xml', f'M-0083/{APP}.xml',
                                                  'knx_master.xml']
        assert [a['Id'] for a in provenance['applications']] == [APP]
        assert json.loads(target.with_suffix('.provenance.json').read_text()) == provenance
        assert provenance['source'] == 'home.knxproj' and len(provenance['entries_sha256']) == 4

    def test_requested_applications_limit_the_copy(self, tmp_path):
        other = 'M-0083_A-00B1-01-0000'
        source = knxproj(tmp_path / 'home.knxproj',
                         {f'M-0083/{other}.xml': APPLICATION_XML.replace(APP, other)})
        provenance = extract_product_data(source, tmp_path / 'one.knxprod', [APP])
        assert [a['Id'] for a in provenance['applications']] == [APP]

    @pytest.mark.parametrize('arguments', [
        dict(target='x.zip'), dict(source='home.zip'), dict(ids=['M-0083_A-00B0']), dict(ids=['M-0083_A-0000-01-0000']),
    ])
    def test_wrong_files_or_ids_are_refused(self, tmp_path, arguments):
        source = knxproj(tmp_path / arguments.get('source', 'home.knxproj'))
        with using_language('de'), pytest.raises(ProductDatabaseError) as caught:
            extract_product_data(source, tmp_path / arguments.get('target', 'out.knxprod'), arguments.get('ids'))
        assert german_refusal(caught.value)

    def test_existing_targets_are_never_replaced(self, tmp_path):
        source = knxproj(tmp_path / 'home.knxproj')
        target = tmp_path / 'out.knxprod'
        target.with_suffix('.provenance.json').write_text('{}')
        with pytest.raises(ProductDatabaseError):
            extract_product_data(source, target)
        assert not target.exists()

    def test_traversing_entries_and_projects_without_applications_are_refused(self, tmp_path):
        with pytest.raises(ProductDatabaseError):
            extract_product_data(knxproj(tmp_path / 'evil.knxproj', {'M-0083/../evil.xml': 'x'}),
                                 tmp_path / 'evil.knxprod')
        with pytest.raises(ProductDatabaseError):
            extract_product_data(knxproj(tmp_path / 'empty.knxproj', skip={f'M-0083/{APP}.xml'}),
                                 tmp_path / 'empty.knxprod')

    def test_size_limits_apply_to_source_and_content(self, tmp_path, monkeypatch):
        source = knxproj(tmp_path / 'home.knxproj')
        monkeypatch.setattr('knxplain.products.extraction.MAX_BYTES', 100)
        with pytest.raises(ProductDatabaseError):
            extract_product_data(source, tmp_path / 'big.knxprod')


class TestComparison:
    def test_same_program_under_another_id_is_equal_in_the_projection(self):
        other = APPLICATION_XML.replace(APP, 'M-0083_A-00B0-33-1234')
        result = compare_application_xml(APPLICATION_XML.encode(), other.encode())
        assert all(row['projected_equal'] for row in result['sections'])
        assert result['sources'][0]['xml_sha256'] != result['sources'][1]['xml_sha256']
        assert result['download_compatibility_proven'] is False and result['execution_authorized'] is False
        assert {'Id'} <= set(result['application_attribute_differences'])

    def test_a_changed_default_shows_in_its_section(self):
        changed = APPLICATION_XML.replace('Text="Delay" Value="10"', 'Text="Delay" Value="11"')
        rows = {row['section']: row for row in compare_application_xml(APPLICATION_XML.encode(),
                                                                       changed.encode())['sections']}
        assert rows['Static/Parameters']['projected_equal'] is False and rows['Dynamic']['projected_equal'] is True

    @pytest.mark.parametrize('raw', [b'<broken', 'text', b'<KNX/>',
                                     b'<KNX><ApplicationProgram Id="A"/><ApplicationProgram Id="B"/></KNX>',
                                     b'<KNX><ApplicationProgram Id="A"><Static/><Static/></ApplicationProgram></KNX>'])
    def test_malformed_or_ambiguous_programs_are_refused(self, raw):
        with using_language('de'), pytest.raises(ValueError) as caught:
            compare_application_xml(raw, APPLICATION_XML.encode())
        assert german_refusal(caught.value)

    def test_reference_member_must_be_single_and_readable(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr(f'M-0083/{APP}.xml', APPLICATION_XML)
            archive.writestr('M-0083/Hardware.xml', HARDWARE_XML)
        raw, name = readable_member(data.getvalue(), 'M-0083_A-')
        assert name == f'M-0083/{APP}.xml' and raw == APPLICATION_XML.encode()
        with pytest.raises(ValueError):
            readable_member(data.getvalue(), '')  # both XML members match
        with pytest.raises(ValueError):
            readable_member(data.getvalue(), 'M-0099')


class TestLookupDetails:
    @pytest.mark.parametrize('identifier', [0, 65535])
    def test_identifier_range_includes_both_ends(self, identifier):
        assert manufacturers_compatible(SimpleNamespace(manufacturer_compatibility={identifier: None}), identifier,
                                        identifier) is True

    def test_lowercase_serial_and_a_bare_manufacturer_prefix_find_candidates(self, knxprod):
        assert len(factory_candidates([knxprod], '0083', 0x07B0)) == 2
        lower = APPLICATION_XML.replace('M-0083_A', 'M-00FA_A').replace('M-0083/', 'M-00FA/')
        path = write_knxprod(knxprod.with_name('fa.knxprod'), {f'M-0083/{APP}.xml': None,
                                                               f'M-00FA/{APP.replace("0083", "00FA")}.xml': lower},
                             hardware=HARDWARE_XML.replace('M-0083_A', 'M-00FA_A'))
        assert factory_candidates([path], '00fa0000aaaa', 0x07B0)[0].application_id.startswith('M-00FA_')

    def test_each_block_keeps_its_own_hints(self):
        from xml.etree import ElementTree
        from knxplain.products.application import Application
        xml = f'''<KNX><ApplicationProgram Id="A"><Dynamic>
          <ParameterSeparator Text="Top note" UIHint="Error"/><ParameterRefRef RefId="top"/>
          <ParameterBlock><ParameterSeparator Text="First" UIHint="Information"/><ParameterRefRef RefId="one"/>
           <ParameterSeparator Text="  " UIHint="Information"/><ParameterSeparator Text="Plain" UIHint="Headline"/>
           <ParameterRefRef/></ParameterBlock>
          <ParameterBlock><ParameterSeparator Text="Second" UIHint="Information"/><ParameterRefRef RefId="two"/>
           <Channel><ParameterSeparator Text="Inner" UIHint="Information"/><ParameterRefRef RefId="two"/></Channel>
          </ParameterBlock></Dynamic></ApplicationProgram></KNX>'''
        app = Application(ElementTree.fromstring(xml))
        assert info_texts(app, 'top') == ['Top note']
        assert info_texts(app, 'one') == ['First']
        assert info_texts(app, 'two') == ['Second', 'Inner']

    def test_only_text_translations_of_the_wanted_parameter_count(self, app):
        from xml.etree.ElementTree import SubElement
        language = next(n for n in app.root.iter() if n.tag.endswith('Language'))
        element = SubElement(language, 'TranslationElement', {'RefId': f'{APP}_P-3_R-3'})
        SubElement(element, 'Translation', {'AttributeName': 'SuffixText', 'Text': 'not the text'})
        assert localized_text(app, f'{APP}_P-3_R-3') is None


class TestExtractionDetails:
    def test_folder_entries_are_skipped_and_nested_targets_are_created(self, tmp_path):
        source = tmp_path / 'home.knxproj'
        knxproj(source)
        with zipfile.ZipFile(source, 'a') as archive:
            archive.writestr(zipfile.ZipInfo('M-0083/'), '')
        target = tmp_path / 'out' / 'sub' / 'home.knxprod'
        provenance = extract_product_data(source, target)
        assert target.exists() and 'M-0083/' not in provenance['entries_sha256']

    def test_backslash_entries_are_refused(self, tmp_path):
        source = knxproj(tmp_path / 'home.knxproj', {'M-0083/sub\\evil.xml': 'x'})
        with pytest.raises(ProductDatabaseError):
            extract_product_data(source, tmp_path / 'out.knxprod')

    def test_requested_applications_keep_only_their_manufacturer_and_its_signature(self, tmp_path):
        other = APPLICATION_XML.replace('M-0083', 'M-0084')
        source = knxproj(tmp_path / 'home.knxproj', {'M-0084/M-0084_A-00B0-32-0B5E.xml': other,
                                                     'M-0084.signature': 'sig'})
        extract_product_data(source, tmp_path / 'one.knxprod', [APP])
        with zipfile.ZipFile(tmp_path / 'one.knxprod') as archive:
            assert sorted(archive.namelist()) == ['M-0083.signature', 'M-0083/Hardware.xml', f'M-0083/{APP}.xml',
                                                  'knx_master.xml']


class TestComparisonDetails:
    def test_a_section_on_one_side_only_is_listed_with_nothing_on_the_other(self):
        without = APPLICATION_XML.replace('<ModuleDefs>', '<!--').replace('</ModuleDefs>', '-->')
        result = compare_application_xml(APPLICATION_XML.encode(), without.encode())
        rows = {r['section']: r for r in result['sections']}
        modules = rows['ModuleDefs']
        assert modules['projected_equal'] is False and modules['projected_sha256'][1] is None
        assert modules['element_counts'][1] is None and modules['element_counts'][0]['ModuleDef'] == 1
        assert modules['section_attributes'] == [{}, None]

    def test_differences_in_inner_whitespace_of_texts_stay_visible(self):
        left = APPLICATION_XML.replace('<AddressTable MaxEntries="255"/>', '<AddressTable MaxEntries="255">a b'
                                                                             '</AddressTable>')
        right = left.replace('a b</AddressTable>', 'a  b</AddressTable>')
        rows = {r['section']: r for r in compare_application_xml(left.encode(), right.encode())['sections']}
        assert rows['Static/AddressTable']['projected_equal'] is False

    def test_application_attributes_present_on_one_side_only_are_reported(self):
        right = APPLICATION_XML.replace('IsSecureEnabled="false"', '')
        differences = compare_application_xml(APPLICATION_XML.encode(), right.encode())[
            'application_attribute_differences']
        assert differences == {'IsSecureEnabled': ['false', None]}

    def test_encrypted_reference_member_is_refused(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            info = zipfile.ZipInfo(f'M-0083/{APP}.xml')
            archive.writestr(info, APPLICATION_XML)
        raw = bytearray(data.getvalue())
        # Set the "encrypted" bit (general purpose flag bit 0) in the local and the central header.
        for signature, offset in ((b'PK\x03\x04', 6), (b'PK\x01\x02', 8)):
            position = raw.find(signature)
            raw[position + offset] |= 1
        with pytest.raises(ValueError):
            readable_member(bytes(raw), 'M-0083_A-')


class TestCollection:
    def test_used_applications_skip_dummies_and_devices_without_application(self):
        raw = {'devices': {'a': {'hardware_name': 'AKK', 'application': APP},
                           'b': {'hardware_name': 'AKK', 'application': APP},
                           'c': {'hardware_name': 'Dummy', 'application': APP},
                           'd': {'hardware_name': 'LK', 'application': None}}}
        assert used_applications(raw) == {APP: ['a', 'b']}

    def test_index_lists_files_per_application_and_skips_broken_ones(self, tmp_path, capsys):
        folder = tmp_path / 'products'
        folder.mkdir()
        write_knxprod(folder / 'a.knxprod')
        write_knxprod(folder / 'b.knxprod')
        (folder / 'broken.knxprod').write_bytes(b'x')
        index = index_files([folder])
        assert {app: [p.name for p in files] for app, files in index.items()} == {APP: ['a.knxprod', 'b.knxprod']}
        assert 'skipped broken.knxprod' in capsys.readouterr().out
