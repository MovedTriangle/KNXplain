"""Mask profiles: live descriptors resolved against the active mask definitions, product master data compared."""
import hashlib
import warnings
import zipfile
from types import MappingProxyType, SimpleNamespace
from xml.etree import ElementTree as E

import pytest

from configuration.conftest import make_app, refused
from devices.mask_master import (NS, default_store, feature, isolated_masks, mask_xml, master_xml,  # noqa: F401
                                 product_file, resource_xml)
from downloads.ids import safe_id
from knxplain.devices.masks import catalog
from knxplain.devices.masks.catalog import (MaskCatalog, _data, _descriptor, _object_types, _semantic,
                                            profile_for_application, require_current_mask_files)
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.devices.masks.inventory import DEFINITIONS as BASE
from knxplain.devices.masks.model import MaskProfile

VARIANT = 'MV-0300-01000000000000000000'
OTHER_VARIANT = 'MV-0300-01000001000000000000'
DESCRIPTOR = '01000000000000000000'
UNKNOWN = 0x0799  # no definition in the shipped base
PRODUCT_SOURCE = 'product.knxprod/knx_master.xml'


def parse(text):
    return E.fromstring(text)


def base_text(identifier):
    return BASE[identifier].DEFINITION_XML


def changed(identifier, old, new):
    """The base definition with one text replaced. The replacement must hit."""
    text = base_text(identifier)
    assert old in text, old
    return text.replace(old, new)


def activate(tmp_path, masks, review=None, version=(23, 199), source=None):
    """Make a store with these definitions the active one of the default store."""
    default_store(tmp_path).install(version, masks, source or {'product': 'p.knxprod', 'sha256': 'abc'}, review or {})


def resolve(mask=0x0701, **options):
    return MaskCatalog().resolve(mask, **options)


def deviations_of(*texts, mask=0x0701, **options):
    """The product deviations that resolving `mask` reports for the given product definitions."""
    found = MaskCatalog()
    for index, text in enumerate(texts):
        found.add(parse(text), source=f'p{index}.knxprod', sha256=f'h{index}', **options)
    return found.resolve(mask).product_deviations


class TestDescriptor:
    def test_without_a_descriptor_there_is_none(self):
        assert _descriptor(None) is None

    @pytest.mark.parametrize('value', [DESCRIPTOR, '0A0B0C0D0E0F10111213', bytes.fromhex(DESCRIPTOR)], ids=safe_id)
    def test_a_descriptor_of_ten_bytes_is_returned_as_lower_case_hex(self, value):
        assert _descriptor(value) == (value.hex() if isinstance(value, bytes) else value.lower())

    @pytest.mark.parametrize('value', ['0' * 19, '0' * 21, '', 'z' * 20, '0' * 18 + 'g0', '01 23 45678901234567',
                                       bytes(9), bytes(11), b'', 12345, bytearray(10), 1.5, ['00'] * 10],
                             ids=safe_id)
    def test_anything_else_is_refused(self, value):
        with refused(UnsupportedMask) as caught:
            _descriptor(value)

        assert caught.value.args[0].source == 'Invalid management descriptor 01.'

    def test_a_non_text_object_is_refused_even_if_it_has_ten_bytes(self):
        class Raw:
            def __len__(self):
                return 20

        with refused(UnsupportedMask):
            _descriptor(Raw())


class TestData:
    def test_model_medium_features_and_resources_are_read(self):
        definition = parse(mask_xml(model='Bcu2', medium='MT-5', features=(feature('A', '1'), feature('B', '2')),
                                    resources=(resource_xml('R1'), resource_xml('R2'))))

        model, medium, features, resources = _data(definition)

        assert (model, medium, features) == ('Bcu2', 'MT-5', {'A': '1', 'B': '2'})
        assert [parse(r.decode()).get('Name') for r in resources] == ['R1', 'R2']
        assert all(isinstance(r, bytes) for r in resources)

    def test_a_definition_without_a_configuration_has_no_features_or_resources(self):
        definition = parse(f'<MaskVersion xmlns="{NS}" Id="MV-0001" ManagementModel="None"/>')

        assert _data(definition) == ('None', None, {}, ())

    def test_a_legacy_configuration_is_ignored(self):
        definition = parse(mask_xml(features=(feature('A', '1'),), legacy='1'))

        assert _data(definition)[2] == {'A': '1'}

    def test_a_definition_with_only_a_legacy_configuration_is_empty(self):
        text = (f'<MaskVersion xmlns="{NS}" Id="MV-0001"><HawkConfigurationData LegacyVersion="1"><Features>'
                f'{feature("A", "1")}</Features></HawkConfigurationData></MaskVersion>')

        assert _data(parse(text))[2:] == ({}, ())

    def test_two_current_configurations_are_ambiguous(self):
        with refused(UnsupportedMask) as caught:
            _data(parse(mask_xml(configs=2)))

        assert caught.value.args[0].source == 'Ambiguous current mask configuration.'

    def test_a_configuration_without_features_is_empty(self):
        text = (f'<MaskVersion xmlns="{NS}" Id="MV-0001"><HawkConfigurationData>'
                f'<Resources>{resource_xml("R")}</Resources></HawkConfigurationData></MaskVersion>')

        _, _, features, resources = _data(parse(text))

        assert features == {} and len(resources) == 1

    def test_a_configuration_without_resources_has_none(self):
        text = (f'<MaskVersion xmlns="{NS}" Id="MV-0001"><HawkConfigurationData><Features>{feature("A", "1")}'
                f'</Features></HawkConfigurationData></MaskVersion>')

        assert _data(parse(text))[2:] == ({'A': '1'}, ())

    def test_an_empty_feature_value_is_a_value(self):
        assert _data(parse(mask_xml(features=(feature('A', ''),))))[2] == {'A': ''}

    @pytest.mark.parametrize('features', [
        ('<Feature Value="1"/>',),
        ('<Feature Name="" Value="1"/>',),
        ('<Feature Name="A"/>',),
        (feature('A', '1'), feature('A', '2')),
    ], ids=['no-name', 'empty-name', 'no-value', 'duplicate'])
    def test_a_feature_that_is_unnamed_incomplete_or_doubled_is_refused(self, features):
        with refused(UnsupportedMask) as caught:
            _data(parse(mask_xml(features=features)))

        assert caught.value.args[0].source == 'Ambiguous or incomplete mask features.'


class TestObjectTypes:
    def test_the_types_of_the_indexed_objects_are_listed_by_index(self):
        definition = parse(mask_xml(objects=((0, 0), (3, 9), (1, 1))))

        assert _object_types(definition) == {0: 0, 3: 9, 1: 1}

    def test_an_object_without_an_index_is_left_out(self):
        assert _object_types(parse(mask_xml(objects=((0, 0), (None, 5))))) == {0: 0}

    def test_the_objects_after_an_object_without_an_index_are_still_read(self):
        assert _object_types(parse(mask_xml(objects=((0, 0), (None, 5), (1, 1), (None, 6), (2, 2))))) == {
            0: 0, 1: 1, 2: 2}

    def test_a_definition_without_a_configuration_has_no_types(self):
        assert _object_types(parse(f'<MaskVersion xmlns="{NS}" Id="MV-0001"/>')) == {}

    def test_a_legacy_configuration_has_no_types_here(self):
        text = (f'<MaskVersion xmlns="{NS}" Id="MV-0001"><HawkConfigurationData LegacyVersion="1"><InterfaceObjects>'
                f'<InterfaceObject Index="1" ObjectType="1"/></InterfaceObjects></HawkConfigurationData>'
                f'</MaskVersion>')

        assert _object_types(parse(text)) == {}

    def test_a_configuration_without_objects_has_no_types(self):
        text = f'<MaskVersion xmlns="{NS}" Id="MV-0001"><HawkConfigurationData/></MaskVersion>'

        assert _object_types(parse(text)) == {}

    def test_an_index_declared_twice_is_refused(self):
        with refused(UnsupportedMask) as caught:
            _object_types(parse(mask_xml(objects=((1, 1), (1, 2)))))

        assert caught.value.args[0].source == 'Duplicate index of an interface object in the mask.'

    def test_an_index_of_zero_counts_like_any_other(self):
        with refused(UnsupportedMask):
            _object_types(parse(mask_xml(objects=((0, 0), (0, 0)))))


class TestSemantic:
    def test_the_prefix_of_the_namespace_does_not_matter(self):
        first = parse('<a:R xmlns:a="urn:x" Name="n"><a:C v="1"/></a:R>')
        second = parse('<b:R xmlns:b="urn:x" Name="n"><b:C v="1"/></b:R>')

        assert _semantic(first) == _semantic(second)

    def test_the_order_of_attributes_and_the_formatting_do_not_matter(self):
        first = parse('<R a="1" b="2">\n  text  <C/>\n</R>')
        second = parse('<R b="2" a="1">text<C/></R>')

        assert _semantic(first) == _semantic(second)

    def test_a_tail_text_does_not_matter(self):
        assert _semantic(parse('<R><C/>tail</R>')) == _semantic(parse('<R><C/></R>'))

    @pytest.mark.parametrize('other', ['<S a="1"/>', '<R a="2"/>', '<R a="1" b="1"/>', '<R a="1">x</R>',
                                       '<R a="1"><C/></R>'], ids=safe_id)
    def test_a_difference_in_name_attribute_text_or_children_counts(self, other):
        assert _semantic(parse('<R a="1"/>')) != _semantic(parse(other))

    def test_the_order_of_the_children_counts(self):
        assert _semantic(parse('<R><A/><B/></R>')) != _semantic(parse('<R><B/><A/></R>'))

    def test_the_value_names_the_element_its_attributes_its_text_and_its_children(self):
        assert _semantic(parse('<R xmlns="urn:x" a="1"> t <C b="2"/></R>')) == (
            'R', (('a', '1'),), 't', (('C', (('b', '2'),), '', ()),))


class TestAdd:
    def definition(self, identifier='MV-0701', **options):
        return parse(mask_xml(identifier, **options))

    @pytest.mark.parametrize('identifier', ['MV-0000', 'MV-0701', 'MV-FFFF', 'MV-07b0'])
    def test_an_identifier_with_a_mask_number_is_accepted(self, identifier):
        MaskCatalog().add(self.definition(identifier), source='p', sha256='h')

    def test_a_variant_with_its_descriptor_is_accepted(self):
        for descriptor in (DESCRIPTOR, DESCRIPTOR.upper()):
            MaskCatalog().add(parse(mask_xml(f'MV-0300-{descriptor}', descriptor=descriptor)), source='p', sha256='h')

    @pytest.mark.parametrize('identifier, descriptor, mask_version', [
        ('', None, None),
        ('MV', None, None),
        ('MV-', None, None),
        ('MV-XYZ', None, None),
        ('XX-0701', None, None),
        ('mv-0701', None, None),
        ('MV-10000', None, None),
        ('MV-0701-AA', None, None),
        (f'MV-0701-{DESCRIPTOR}', None, None),
        ('MV-0701', DESCRIPTOR, None),
        ('MV-0701-00000000000000000000', DESCRIPTOR, None),
        ('MV-0701', 'not hex', None),
        ('MV-0701', None, 1),
        ('MV-0701', None, 'x'),
    ], ids=safe_id)
    def test_an_inconsistent_identifier_is_refused(self, identifier, descriptor, mask_version):
        attributes = f'Id="{identifier}"' + (f' MgmtDescriptor01="{descriptor}"' if descriptor else '')
        attributes += f' MaskVersion="{mask_version}"' if mask_version is not None else ''

        with refused(UnsupportedMask) as caught:
            MaskCatalog().add(parse(f'<MaskVersion xmlns="{NS}" {attributes}/>'), source='p', sha256='h')

        assert caught.value.args[0].source == 'Invalid mask identifier in the master data.'

    def test_a_definition_without_an_identifier_is_refused(self):
        with refused(UnsupportedMask) as caught:
            MaskCatalog().add(parse(f'<MaskVersion xmlns="{NS}"/>'), source='p', sha256='h')

        assert caught.value.args[0].source == 'Invalid mask identifier in the master data.'

    def test_a_mask_version_that_matches_the_identifier_is_accepted(self):
        MaskCatalog().add(self.definition(mask_version=0x0701), source='p', sha256='h')

    def test_a_definition_without_a_mask_version_is_accepted(self):
        MaskCatalog().add(self.definition(mask_version=None), source='p', sha256='h')

    def test_the_definition_is_stored_as_a_copy(self):
        definition = parse(base_text('MV-0701'))
        found = MaskCatalog()
        found.add(definition, source='p', sha256='h')

        definition.set('ManagementModel', 'Changed')

        assert found.resolve(0x0701).product_deviations == ()

    def test_the_origin_is_kept_with_the_deviation(self):
        found = MaskCatalog()
        found.add(parse(mask_xml('MV-0701')), source='where', sha256='digest', master_version=(23, 199))

        entry, = found.resolve(0x0701).product_deviations

        assert (entry['source'], entry['sha256'], entry['master_data_version']) == ('where', 'digest', [23, 199])
        assert entry['definition_id'] == 'MV-0701'

    def test_without_a_master_version_the_origin_has_none(self):
        entry, = deviations_of(mask_xml('MV-0701'))

        assert entry['master_data_version'] is None

    def test_definitions_of_one_mask_accumulate_in_order(self):
        first, second = deviations_of(mask_xml('MV-0701', model='A'), mask_xml('MV-0701', model='B'))

        assert (first['source'], second['source']) == ('p0.knxprod', 'p1.knxprod')

    def test_a_definition_is_kept_apart_per_mask_number_and_descriptor(self):
        found = MaskCatalog()
        found.add(parse(mask_xml('MV-0701')), source='p', sha256='h')
        found.add(parse(mask_xml(VARIANT, descriptor=DESCRIPTOR)), source='p', sha256='h')

        assert len(found.resolve(0x0701).product_deviations) == 1
        assert found.resolve(0x0300, management_descriptor=DESCRIPTOR).product_deviations[0][
            'definition_id'] == VARIANT
        assert found.resolve(0x0300).product_deviations == ()


class TestFromProducts:
    def product(self, tmp_path, *masks, name='p.knxprod', version=198, schema=23):
        return product_file(tmp_path, master_xml(masks, version=version, schema=schema), name=name)

    def test_the_definitions_of_the_products_are_collected_with_their_origin(self, tmp_path):
        path = self.product(tmp_path, mask_xml('MV-0701'), version=199)

        entry, = MaskCatalog.from_products([path]).resolve(0x0701).product_deviations

        raw = master_xml([mask_xml('MV-0701')], version=199).encode()
        assert entry['source'] == str(path)
        assert entry['sha256'] == hashlib.sha256(raw).hexdigest()
        assert entry['master_data_version'] == [23, 199]

    def test_a_product_without_master_data_has_no_version(self, tmp_path):
        path = product_file(tmp_path, f'<KNX xmlns="{NS}">{mask_xml("MV-0701")}</KNX>')

        entry, = MaskCatalog.from_products([path]).resolve(0x0701).product_deviations

        assert entry['master_data_version'] is None

    def test_a_product_file_that_is_listed_twice_is_read_once(self, tmp_path):
        path = self.product(tmp_path, mask_xml('MV-0701'))

        assert len(MaskCatalog.from_products([path, path]).resolve(0x0701).product_deviations) == 1

    def test_two_products_with_the_same_mask_both_report_it(self, tmp_path):
        first = self.product(tmp_path, mask_xml('MV-0701'), name='a.knxprod')
        second = self.product(tmp_path, mask_xml('MV-0701'), name='b.knxprod')

        found = MaskCatalog.from_products([first, second]).resolve(0x0701).product_deviations

        assert [d['source'] for d in found] == [str(first), str(second)]

    def test_without_products_the_catalog_is_empty(self):
        assert MaskCatalog.from_products([]).resolve(0x0701).product_deviations == ()

    def test_a_product_without_a_master_file_is_skipped(self, tmp_path):
        path = product_file(tmp_path, None, members={'other.xml': b'<x/>'})

        assert MaskCatalog.from_products([path]).resolve(0x0701).product_deviations == ()

    def test_a_product_without_a_master_file_does_not_hide_the_next_product(self, tmp_path):
        empty = product_file(tmp_path, None, members={'other.xml': b'<x/>'}, name='a.knxprod')
        full = self.product(tmp_path, mask_xml('MV-0701'), name='b.knxprod')

        found = MaskCatalog.from_products([empty, full]).resolve(0x0701).product_deviations

        assert [d['source'] for d in found] == [str(full)]

    def test_a_master_file_in_a_folder_of_the_archive_is_no_master_file(self, tmp_path):
        path = product_file(tmp_path, None, members={'M-1/knx_master.xml': master_xml([mask_xml('MV-0701')])})

        assert MaskCatalog.from_products([path]).resolve(0x0701).product_deviations == ()

    def test_a_product_with_two_master_files_is_refused(self, tmp_path):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            path = tmp_path / 'twice.knxprod'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('knx_master.xml', master_xml([mask_xml('MV-0701')]))
                archive.writestr('knx_master.xml', master_xml([mask_xml('MV-0701')]))

        with refused(UnsupportedMask) as caught:
            MaskCatalog.from_products([path])

        assert caught.value.args[0].source == 'Duplicate KNX master data in the product archive.'

    def test_a_mask_listed_twice_in_one_product_is_refused(self, tmp_path):
        path = self.product(tmp_path, mask_xml('MV-0701'), mask_xml('MV-0701'))

        with refused(UnsupportedMask) as caught:
            MaskCatalog.from_products([path])

        assert caught.value.args[0].source == 'Duplicate mask identifier in the product archive.'

    def test_the_same_mask_in_different_products_is_no_duplicate(self, tmp_path):
        first = self.product(tmp_path, mask_xml('MV-0701'), name='a.knxprod')
        second = self.product(tmp_path, mask_xml('MV-0701'), name='b.knxprod')

        MaskCatalog.from_products([first, second])

    def test_other_elements_with_an_id_are_no_masks(self, tmp_path):
        master = (f'<KNX xmlns="http://knx.org/xml/project/23"><MasterData Version="198"><Other Id="MV-0701"/>'
                  f'<Other Id="MV-0701"/></MasterData></KNX>')

        assert MaskCatalog.from_products([product_file(tmp_path, master)]).resolve(0x0701).product_deviations == ()

    def test_an_invalid_mask_in_a_product_is_refused(self, tmp_path):
        path = self.product(tmp_path, mask_xml('MV-0701', mask_version=5))

        with refused(UnsupportedMask):
            MaskCatalog.from_products([path])

    def test_a_missing_identifier_is_refused_as_an_invalid_one(self, tmp_path):
        path = self.product(tmp_path, f'<MaskVersion xmlns="{NS}" Name="x"/>')

        with refused(UnsupportedMask) as caught:
            MaskCatalog.from_products([path])

        assert caught.value.args[0].source == 'Invalid mask identifier in the master data.'


class TestDeviations:
    def test_a_product_definition_equal_to_the_mask_file_is_no_deviation(self):
        assert deviations_of(base_text('MV-0701')) == ()

    def test_formatting_and_the_order_of_resources_are_no_deviation(self):
        text = base_text('MV-0701')
        start, end = text.index('<ns0:Resources>'), text.index('</ns0:Resources>')
        resources = text[start + len('<ns0:Resources>'):end]
        items = [r + '</ns0:Resource>' for r in resources.split('</ns0:Resource>')[:-1]]
        reordered = text[:start] + '<ns0:Resources>' + ''.join(reversed(items)) + text[end:]

        assert reordered != text
        assert deviations_of(reordered) == ()

    @pytest.mark.parametrize('old, new', [
        ('ManagementModel="BimM112"', 'ManagementModel="Bcu1"'),
        ('MediumTypeRefId="MT-0"', 'MediumTypeRefId="MT-5"'),
        ('MediumTypeRefId="MT-0"', 'MediumTypeRefId="MT-0" OtherMediumTypeRefId="MT-1"'),
    ], ids=safe_id)
    def test_another_model_medium_or_other_medium_is_a_deviation(self, old, new):
        entry, = deviations_of(changed('MV-0701', old, new))

        assert entry['reason'].source == 'Differs from the mask file.'

    def test_another_resource_is_a_deviation(self):
        entry, = deviations_of(changed('MV-0701', 'Name="DeviceSerialNumber"', 'Name="DeviceSerial"'))

        assert entry['reason'].source == 'Differs from the mask file.'

    def test_another_feature_value_is_a_deviation(self):
        text = base_text('MV-0701')
        marker = '<ns0:Feature '
        start = text.index(marker)
        end = text.index('/>', start)
        feature_text = text[start:end]
        value = feature_text.split('Value="')[1].split('"')[0]

        entry, = deviations_of(text.replace(feature_text, feature_text.replace(f'Value="{value}"', 'Value="changed"')))

        assert entry['reason'].source == 'Differs from the mask file.'

    def test_a_mask_without_a_mask_file_is_reported_as_missing(self):
        entry, = deviations_of(mask_xml(f'MV-{UNKNOWN:04X}'), mask=UNKNOWN)

        assert entry['reason'].source == 'The mask is missing in the mask files.'
        assert entry['definition_id'] == f'MV-{UNKNOWN:04X}'

    def test_invalid_product_data_is_reported_with_its_error(self):
        entry, = deviations_of(mask_xml('MV-0701', configs=2))

        assert entry['reason'].source == 'Invalid product mask data: {error}'
        assert entry['reason'].values['error'].args[0].source == 'Ambiguous current mask configuration.'

    def test_the_deviation_names_origin_definition_reason_and_newer_data(self):
        entry, = deviations_of(mask_xml('MV-0701'), master_version=(23, 200))

        assert set(entry) == {'source', 'sha256', 'master_data_version', 'definition_id', 'reason',
                              'newer_master_data'}
        assert (entry['source'], entry['sha256'], entry['master_data_version']) == ('p0.knxprod', 'h0', [23, 200])

    @pytest.mark.parametrize('version, newer', [((23, 199), True), ((23, 198), False), ((23, 197), False),
                                                ((24, 500), False), ((22, 500), False), (None, False)], ids=safe_id)
    def test_master_data_is_newer_only_within_the_schema_of_the_active_version(self, version, newer):
        entry, = deviations_of(mask_xml('MV-0701'), master_version=version)

        assert entry['newer_master_data'] is newer

    def test_the_active_store_version_is_the_reference_for_newer_data(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')}, version=(23, 205))

        equal, newer = (deviations_of(mask_xml('MV-0701'), master_version=version)[0]['newer_master_data']
                        for version in ((23, 205), (23, 206)))

        assert (equal, newer) == (False, True)

    def test_only_the_deviating_definitions_are_reported(self):
        found = deviations_of(base_text('MV-0701'), mask_xml('MV-0701'), base_text('MV-0701'))

        assert [d['source'] for d in found] == ['p1.knxprod']


class TestResolveArguments:
    @pytest.mark.parametrize('mask', ['1', 1.0, True, None, -1, 0x10000, b'\x01'], ids=safe_id)
    def test_a_mask_that_is_no_16_bit_integer_is_refused(self, mask):
        with refused(UnsupportedMask) as caught:
            resolve(mask)

        assert caught.value.args[0].source == 'Invalid device descriptor.'

    @pytest.mark.parametrize('mask', [0, 0xFFFF])
    def test_the_bounds_of_the_mask_number_are_valid(self, mask):
        assert resolve(mask).mask == mask

    def test_a_recorded_error_is_raised_as_it_is(self):
        found = MaskCatalog()
        found.error = 'The catalog failed.'

        with pytest.raises(UnsupportedMask, match='The catalog failed'):
            found.resolve(0x0701)

    def test_the_mask_is_checked_before_the_recorded_error(self):
        found = MaskCatalog()
        found.error = 'The catalog failed.'

        with refused(UnsupportedMask) as caught:
            found.resolve('x')

        assert caught.value.args[0].source == 'Invalid device descriptor.'

    def test_the_recorded_error_comes_before_the_descriptor_check(self):
        found = MaskCatalog()
        found.error = 'The catalog failed.'

        with pytest.raises(UnsupportedMask, match='The catalog failed'):
            found.resolve(0x0701, management_descriptor='bad')

    def test_an_invalid_descriptor_is_refused(self):
        with refused(UnsupportedMask) as caught:
            resolve(0x0701, management_descriptor='bad')

        assert caught.value.args[0].source == 'Invalid management descriptor 01.'

    def test_a_new_catalog_has_no_error(self):
        assert MaskCatalog().error is None


class TestResolveUnknownMask:
    def test_a_mask_without_a_definition_gives_an_empty_profile(self):
        found = resolve(UNKNOWN)

        assert isinstance(found, MaskProfile)
        assert (found.mask, found.management_model, found.family, found.medium) == (UNKNOWN, None, None, None)
        assert found.resources == () and found.capabilities == frozenset() and found.definition_id is None
        assert found.schema_source == 'unavailable' and found.product_deviations == ()

    def test_a_descriptor_of_an_unknown_variant_is_refused(self):
        with refused(UnsupportedMask) as caught:
            resolve(UNKNOWN, management_descriptor=DESCRIPTOR)

        assert caught.value.args[0].source == 'Unknown descriptor variant for mask 0x{mask}.'
        assert caught.value.args[0].values == {'mask': '0799'}

    def test_a_descriptor_that_the_mask_does_not_know_is_refused(self):
        with refused(UnsupportedMask) as caught:
            resolve(0x0701, management_descriptor=DESCRIPTOR)

        assert caught.value.args[0].source == 'Unknown descriptor variant for mask 0x{mask}.'

    def test_the_deviations_of_an_unknown_mask_are_reported(self):
        found = MaskCatalog()
        found.add(parse(mask_xml(f'MV-{UNKNOWN:04X}')), source='p', sha256='h')

        assert len(found.resolve(UNKNOWN).product_deviations) == 1

    def test_a_definition_that_a_newer_master_data_removed_is_refused_with_its_version(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')}, version=(23, 199))

        with refused(UnsupportedMask) as caught:
            resolve(0x0001)

        assert caught.value.args[0].source == '{identifier} has been removed since master data {schema}/{version}.'
        assert caught.value.args[0].values == {'identifier': 'MV-0001', 'schema': 23, 'version': 199}

    def test_the_removal_of_a_variant_is_reported_before_the_unknown_descriptor(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')})

        with refused(UnsupportedMask) as caught:
            resolve(0x0300, management_descriptor=DESCRIPTOR)

        assert caught.value.args[0].source == '{identifier} has been removed since master data {schema}/{version}.'
        assert caught.value.args[0].values['identifier'] == VARIANT

    def test_a_definition_that_the_store_never_held_is_not_removed(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')})

        assert resolve(UNKNOWN).definition_id is None


class TestResolveBundled:
    def test_the_profile_of_a_base_mask_carries_its_definition(self):
        found = resolve(0x0701)

        assert (found.mask, found.management_model, found.family, found.medium) == (0x0701, 'BimM112', 'system7',
                                                                                    'MT-0')
        assert (found.definition_id, found.management_descriptor, found.other_medium) == ('MV-0701', None, None)
        assert found.definition_variants == () and found.product_deviations == ()

    def test_the_features_resources_and_object_types_come_from_the_definition(self):
        found = resolve(0x0701)

        assert isinstance(found.features, MappingProxyType) and found.features
        assert len(found.resources) == 23 and all(isinstance(r, bytes) for r in found.resources)
        assert isinstance(found.object_types, MappingProxyType)
        assert dict(found.object_types) == {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}

    def test_the_provenance_names_the_file_and_the_definition_of_the_base(self):
        found = resolve(0x0701)

        assert found.provenance == ({'source': BASE['MV-0701'].SOURCE + '#MV-0701',
                                     'sha256': BASE['MV-0701'].SOURCE_SHA256},)

    def test_a_definition_of_the_store_names_its_product_in_the_provenance(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')}, source={'product': 'p.knxprod', 'sha256': 'abc'})

        found, = resolve(0x0701).provenance

        assert found['source'].endswith('/23/199/masks.json#MV-0701')
        assert (found['sha256'], found['product']) == ('abc', 'p.knxprod')

    def test_a_definition_of_the_store_without_a_product_has_no_product_entry(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')}, source={'sha256': 'abc'})

        assert resolve(0x0701).provenance[0].keys() == {'source', 'sha256'}

    def test_a_mask_of_the_store_with_changed_data_uses_the_stored_data(self, tmp_path):
        activate(tmp_path, {'MV-0701': changed('MV-0701', 'MediumTypeRefId="MT-0"', 'MediumTypeRefId="MT-5"')})

        assert resolve(0x0701).medium == 'MT-5'

    def test_the_variant_is_chosen_by_the_descriptor(self):
        found = resolve(0x0300, management_descriptor=DESCRIPTOR)

        assert found.definition_id == VARIANT and found.management_descriptor == DESCRIPTOR

    def test_a_descriptor_in_upper_case_or_as_bytes_finds_the_same_variant(self):
        assert resolve(0x0300, management_descriptor=DESCRIPTOR.upper()).definition_id == VARIANT
        assert resolve(0x0300, management_descriptor=bytes.fromhex(DESCRIPTOR)).definition_id == VARIANT

    def test_a_descriptor_with_letters_is_looked_up_in_upper_case(self, tmp_path):
        letters = '0A0B0C0D0E0F10111213'
        identifier = f'MV-0300-{letters}'
        activate(tmp_path, {identifier: mask_xml(identifier, descriptor=letters.lower(), model='PropertyBased')})

        found = resolve(0x0300, management_descriptor=letters.lower())

        assert found.definition_id == identifier and found.management_descriptor == letters.lower()

    def test_the_other_medium_of_the_definition_is_carried(self):
        assert resolve(0x1900).other_medium == 'MT-1' and resolve(0x1900).medium == 'MT-0'

    def test_a_definition_of_the_store_carries_its_other_medium(self, tmp_path):
        activate(tmp_path, {'MV-0701': mask_xml('MV-0701', other_medium='MT-5')})

        assert resolve(0x0701).other_medium == 'MT-5'

    def test_the_variants_of_a_mask_are_listed_sorted(self):
        assert resolve(0x0300).definition_variants == (VARIANT, OTHER_VARIANT)
        assert resolve(0x0300, management_descriptor=OTHER_VARIANT[-20:]).definition_variants == (VARIANT,
                                                                                                    OTHER_VARIANT)

    def test_the_plain_mask_of_a_variant_family_has_no_descriptor(self):
        found = resolve(0x0300)

        assert found.definition_id == 'MV-0300' and found.management_descriptor is None

    def test_a_mask_without_variants_lists_none(self):
        assert resolve(0x0020).definition_variants == ()

    def test_the_variants_of_the_store_are_counted_not_those_of_other_masks(self, tmp_path):
        other = mask_xml('MV-0301-01000000000000000000', descriptor='01000000000000000000')
        activate(tmp_path, {'MV-0701': base_text('MV-0701'), 'MV-0301-01000000000000000000': other,
                            VARIANT: base_text(VARIANT)})

        assert resolve(0x0300, management_descriptor=DESCRIPTOR).definition_variants == (VARIANT,)

    def test_product_deviations_are_passed_to_the_profile(self):
        found = MaskCatalog()
        found.add(parse(mask_xml('MV-0701')), source='p', sha256='h')

        assert len(found.resolve(0x0701).product_deviations) == 1
        assert isinstance(found.resolve(0x0701).product_deviations, tuple)


class TestCapabilities:
    def test_a_base_mask_gets_the_capabilities_of_its_family(self):
        found = resolve(0x0020)

        assert found.schema_source == 'verified_implementation'
        assert found.capabilities == {'communication_tables', 'configuration', 'offline_download', 'order_info',
                                      'program_identity', 'tables'}

    def test_a_definition_that_waits_for_review_has_no_capabilities(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')}, review={'MV-0701': 'changed'})

        found = resolve(0x0701)

        assert found.capabilities == frozenset() and found.schema_source == 'review_pending'
        assert found.family == 'system7'

    def test_an_accepted_definition_keeps_its_capabilities(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701')}, review={'MV-0701': 'accepted'})

        assert resolve(0x0701).schema_source == 'verified_implementation'

    def test_the_review_of_another_definition_does_not_matter(self, tmp_path):
        activate(tmp_path, {'MV-0701': base_text('MV-0701'), 'MV-0020': base_text('MV-0020')},
                 review={'MV-0020': 'new'})

        assert resolve(0x0701).schema_source == 'verified_implementation'
        assert resolve(0x0020).schema_source == 'review_pending'

    def test_a_new_definition_waiting_for_review_is_reported_as_pending(self, tmp_path):
        activate(tmp_path, {'MV-0799': mask_xml('MV-0799', model='Bcu2')}, review={'MV-0799': 'new'})

        assert resolve(0x0799).schema_source == 'review_pending'

    def test_a_new_accepted_definition_is_only_declared(self, tmp_path):
        activate(tmp_path, {'MV-0799': mask_xml('MV-0799', model='Bcu2')})

        found = resolve(0x0799)

        assert found.capabilities == frozenset() and found.schema_source == 'declared_only'
        assert found.family == 'system2' and found.definition_id == 'MV-0799'

    def test_a_new_definition_gets_no_capabilities_even_if_its_family_names_some(self, tmp_path, monkeypatch):
        activate(tmp_path, {'MV-0799': mask_xml('MV-0799', model='Bcu2')})
        monkeypatch.setattr(catalog, 'import_module',
                            lambda name: SimpleNamespace(for_definition=lambda identifier: frozenset({'tables'})))

        found = resolve(0x0799)

        assert found.family == 'system2'
        assert found.capabilities == frozenset() and found.schema_source == 'declared_only'

    def test_a_new_definition_without_a_family_is_only_declared(self, tmp_path):
        activate(tmp_path, {'MV-0799': mask_xml('MV-0799', model='NoSuchModel')})

        found = resolve(0x0799)

        assert found.family is None and found.schema_source == 'declared_only'

    def test_a_family_without_capabilities_for_the_definition_is_only_declared(self, tmp_path, monkeypatch):
        asked = []

        def family_module(name):
            asked.append(name)
            return SimpleNamespace(for_definition=lambda identifier: frozenset())

        monkeypatch.setattr(catalog, 'import_module', family_module)

        found = resolve(0x0701)

        assert asked == ['knxplain.devices.masks.system7.capabilities']
        assert found.capabilities == frozenset() and found.schema_source == 'declared_only'


class TestSerialIdentity:
    def test_a_coupler_with_a_remote_serial_number_resource_reads_it(self):
        assert 'serial_identity' in resolve(0x091A).capabilities

    @pytest.mark.parametrize('old, new', [
        ('Name="DeviceSerialNumber" Access="remote local2"', 'Name="DeviceSerialNumber" Access="local2"'),
        ('Name="DeviceSerialNumber" Access="remote local2"', 'Name="DeviceSerialNumber" Access="nonremote"'),
        ('Name="DeviceSerialNumber" Access="remote local2"', 'Name="DeviceSerialNumber"'),
        ('Name="DeviceSerialNumber"', 'Name="DeviceSerial"'),
    ], ids=['not-remote', 'only-looks-remote', 'no-access', 'other-name'])
    def test_without_a_remote_serial_number_resource_the_capability_is_dropped(self, tmp_path, old, new):
        activate(tmp_path, {'MV-091A': changed('MV-091A', old, new)})

        found = resolve(0x091A)

        assert found.capabilities == {'coupler_address', 'filter_table'}
        assert found.schema_source == 'verified_implementation'

    def test_a_legacy_configuration_does_not_declare_the_resource(self, tmp_path):
        text = changed('MV-091A', 'Name="DeviceSerialNumber" Access="remote local2"',
                       'Name="DeviceSerialNumber" Access="local2"')
        legacy = ('<ns0:HawkConfigurationData LegacyVersion="1"><ns0:Resources><ns0:Resource '
                  'Name="DeviceSerialNumber" Access="remote"/></ns0:Resources></ns0:HawkConfigurationData>')
        activate(tmp_path, {'MV-091A': text.replace('</ns0:MaskVersion>', legacy + '</ns0:MaskVersion>')})

        assert 'serial_identity' not in resolve(0x091A).capabilities

    def test_a_mask_without_the_capability_is_not_checked(self, tmp_path):
        activate(tmp_path, {'MV-0900': base_text('MV-0900')})

        assert resolve(0x0900).capabilities == {'coupler_address', 'filter_table'}


class TestCommunicationTables:
    def test_a_mask_with_all_three_table_resources_and_a_formatter_can_download_offline(self):
        assert {'communication_tables', 'offline_download'} <= resolve(0x0020).capabilities

    @pytest.mark.parametrize('name', ['GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable'])
    def test_a_missing_table_resource_withdraws_the_communication_capabilities(self, tmp_path, name):
        activate(tmp_path, {'MV-0020': changed('MV-0020', f'Name="{name}"', f'Name="{name}Renamed"')})

        found = resolve(0x0020)

        assert 'tables' in found.capabilities
        assert not {'communication_tables', 'offline_download'} & found.capabilities

    def test_a_mask_with_exactly_the_three_table_resources_can_download_offline(self, tmp_path):
        tables = [resource_xml(name) for name in ('GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable')]
        activate(tmp_path, {'MV-0020': mask_xml('MV-0020', model='Bcu2', resources=tables)})

        assert {'communication_tables', 'offline_download'} <= resolve(0x0020).capabilities

    def test_a_router_mask_has_no_table_formatter_even_with_the_three_table_resources(self, tmp_path, monkeypatch):
        tables = [resource_xml(name) for name in ('GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable')]
        activate(tmp_path, {'MV-091A': mask_xml('MV-091A', model='Bcu1', resources=tables)})
        monkeypatch.setattr(catalog, 'import_module',
                            lambda name: SimpleNamespace(for_definition=lambda identifier: frozenset({'tables'})))

        found = resolve(0x091A)

        assert found.capabilities == {'tables'}

    def test_a_mask_without_a_table_formatter_withdraws_them_too(self, tmp_path):
        text = changed(VARIANT, 'GroupObjectTable_Bcu2', 'GroupObjectTable_Other')
        activate(tmp_path, {VARIANT: text})

        found = resolve(0x0300, management_descriptor=DESCRIPTOR)

        assert 'tables' in found.capabilities
        assert not {'communication_tables', 'offline_download'} & found.capabilities

    def test_a_mask_without_the_tables_capability_gets_no_communication_capabilities(self):
        assert not {'communication_tables', 'offline_download'} & resolve(0x091A).capabilities


class TestProfileForApplication:
    def app(self, mask_version=0x0701, definition='base', product=None, **extra):
        definition = parse(base_text('MV-0701')) if definition == 'base' else definition
        fields = {'mask_version': mask_version, 'mask_definition': definition, **extra}
        if product is not None:
            fields['product_mask_definition'] = product
        return SimpleNamespace(**fields)

    def test_the_application_selects_the_profile_of_its_mask(self):
        found = profile_for_application(self.app())

        assert (found.definition_id, found.family) == ('MV-0701', 'system7')
        assert found.product_deviations == ()

    def test_a_real_application_selects_its_profile(self):
        found = profile_for_application(make_app('MV-0020'))

        assert (found.definition_id, found.family, found.product_deviations) == ('MV-0020', 'system2', ())

    @pytest.mark.parametrize('version', [None, '1793', 1793.0, True, -1, 0x10000], ids=safe_id)
    def test_an_invalid_mask_version_is_refused(self, version):
        with refused(UnsupportedMask) as caught:
            profile_for_application(self.app(mask_version=version))

        assert caught.value.args[0].source == 'Invalid mask version of the application.'

    @pytest.mark.parametrize('version', [0, 0xFFFF])
    def test_the_bounds_of_the_mask_version_are_valid(self, version):
        assert profile_for_application(self.app(mask_version=version, definition=None)).mask == version

    def test_an_application_without_a_mask_definition_resolves_by_its_version(self):
        found = profile_for_application(self.app(definition=None))

        assert found.definition_id == 'MV-0701'

    def test_a_mask_definition_of_another_mask_is_refused(self):
        with refused(UnsupportedMask) as caught:
            profile_for_application(self.app(definition=parse(base_text('MV-0020'))))

        assert caught.value.args[0].source == 'The mask definition does not match the chosen application.'

    def test_a_product_definition_of_another_mask_is_refused(self):
        with refused(UnsupportedMask) as caught:
            profile_for_application(self.app(product=parse(base_text('MV-0020'))))

        assert caught.value.args[0].source == 'The mask definition does not match the chosen application.'

    def test_a_product_definition_of_another_mask_is_refused_without_a_mask_definition(self):
        with refused(UnsupportedMask):
            profile_for_application(self.app(definition=None, product=parse(base_text('MV-0020'))))

    def test_the_identifier_is_compared_without_regard_to_the_case(self):
        definition = parse(base_text('MV-0701').replace('Id="MV-0701"', 'Id="mv-0701"', 1))

        assert profile_for_application(self.app(definition=definition)).definition_id == 'MV-0701'

    def test_a_missing_identifier_does_not_match(self):
        with refused(UnsupportedMask):
            profile_for_application(self.app(definition=parse(f'<MaskVersion xmlns="{NS}"/>')))

    def test_the_descriptor_of_the_mask_definition_selects_the_variant(self):
        found = profile_for_application(self.app(0x0300, definition=parse(base_text(VARIANT))))

        assert found.definition_id == VARIANT and found.management_descriptor == DESCRIPTOR

    def test_the_descriptor_of_the_product_selects_the_variant_without_a_mask_definition(self):
        found = profile_for_application(self.app(0x0300, definition=None, product=parse(base_text(VARIANT))))

        assert found.definition_id == VARIANT

    def test_the_descriptor_comes_from_the_mask_definition_before_the_product(self):
        found = profile_for_application(self.app(0x0300, definition=parse(base_text('MV-0300')),
                                                 product=parse(base_text(VARIANT))))

        assert found.definition_id == 'MV-0300'

    def test_a_product_definition_that_equals_the_mask_file_is_no_deviation(self):
        assert profile_for_application(self.app(product=parse(base_text('MV-0701')))).product_deviations == ()

    def test_a_product_definition_that_differs_is_reported_with_the_data_of_the_application(self):
        product = parse(mask_xml('MV-0701'))

        found = profile_for_application(self.app(product=product, master_data_sha256='digest',
                                                 product_master_version=(23, 199)))

        entry, = found.product_deviations
        assert entry['source'] == PRODUCT_SOURCE and entry['sha256'] == 'digest'
        assert entry['master_data_version'] == [23, 199] and entry['newer_master_data'] is True

    def test_an_application_without_the_master_data_fields_reports_them_as_unknown(self):
        entry, = profile_for_application(self.app(product=parse(mask_xml('MV-0701')))).product_deviations

        assert entry['sha256'] is None and entry['master_data_version'] is None
        assert entry['newer_master_data'] is False

    def test_the_product_definition_alone_is_compared_when_the_application_has_no_mask_definition(self):
        found = profile_for_application(self.app(definition=None, product=parse(mask_xml('MV-0701'))))

        assert len(found.product_deviations) == 1


class TestRequireCurrentMaskFiles:
    def profile(self, **changes):
        fields = {'mask': 0x0701, 'management_model': 'BimM112', 'family': 'system7', 'definition_id': 'MV-0701',
                  'provenance': ({'source': '/store/masks.json#MV-0701'},)}
        return MaskProfile(**{**fields, **changes})

    def test_a_current_profile_passes(self):
        require_current_mask_files(self.profile(schema_source='verified_implementation'))

    def test_a_profile_that_waits_for_review_is_refused_with_its_definition_and_file(self):
        with refused(UnsupportedMask) as caught:
            require_current_mask_files(self.profile(schema_source='review_pending'))

        assert caught.value.args[0].values == {'definition': 'MV-0701', 'source': '/store/masks.json#MV-0701'}

    def test_newer_differing_master_data_is_refused_with_all_its_sources(self):
        deviations = ({'source': 'a.knxprod', 'newer_master_data': True},
                      {'source': 'b.knxprod', 'newer_master_data': False},
                      {'source': 'c.knxprod', 'newer_master_data': True})

        with refused(UnsupportedMask) as caught:
            require_current_mask_files(self.profile(product_deviations=deviations))

        assert caught.value.args[0].values == {'definition': 'MV-0701', 'sources': 'a.knxprod, c.knxprod'}

    def test_older_or_unmarked_deviations_pass(self):
        deviations = ({'source': 'a.knxprod', 'newer_master_data': False}, {'source': 'b.knxprod'})

        require_current_mask_files(self.profile(product_deviations=deviations))

    def test_a_review_wait_is_reported_before_newer_master_data(self):
        profile = self.profile(schema_source='review_pending',
                               product_deviations=({'source': 'a', 'newer_master_data': True},))

        with refused(UnsupportedMask) as caught:
            require_current_mask_files(profile)

        assert 'source' in caught.value.args[0].values
