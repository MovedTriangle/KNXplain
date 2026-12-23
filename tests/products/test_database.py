import hashlib
import io
import json
import zipfile

import pytest

from products.conftest import APP, APPLICATION_XML, write_knxprod
from knxplain import i18n
from knxplain.i18n import Translated, using_language
from knxplain.products.database import (LegacyConversionRequired, ProductDatabaseError, ProductFileMissing,
                                        add_product_file, list_product_files, product_file_path, product_files,
                                        register_conversion, remove_product_file, xml_database)


def legacy_archive(path, member='ETS.vd_'):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(member, b'\x00legacy database')
    return path


def translated(error):
    message = error.args[0]
    return isinstance(message, Translated) and message.source in i18n.catalog('de')


class TestLegacyConversion:
    def test_knxprod_and_xml_containers_with_a_vd_suffix_are_used_directly(self, tmp_path, knxprod):
        assert xml_database(knxprod) == knxprod
        disguised = write_knxprod(tmp_path / 'xml-inside.vd5')
        assert xml_database(disguised) == disguised

    def test_unregistered_legacy_file_asks_for_a_conversion(self, tmp_path):
        source = legacy_archive(tmp_path / 'Gira.vd4')
        with using_language('de'), pytest.raises(LegacyConversionRequired) as caught:
            xml_database(source)
        assert translated(caught.value) and 'Gira.vd4' in str(caught.value)

    def test_registered_conversion_is_bound_to_the_source_bytes(self, tmp_path, knxprod):
        source = legacy_archive(tmp_path / 'Gira.vd5')
        converted = register_conversion(source, knxprod)
        assert xml_database(source) == converted and converted.read_bytes() == knxprod.read_bytes()
        manifest = json.loads((converted.parent / 'conversion.json').read_text())
        assert manifest['applications'] == [APP] and manifest['source_sha256'] == converted.parent.name
        assert manifest['source_sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()

    def test_same_conversion_again_is_accepted_another_one_refused(self, tmp_path, knxprod):
        source = legacy_archive(tmp_path / 'Gira.vd5')
        first = register_conversion(source, knxprod)
        assert register_conversion(source, knxprod) == first
        other = write_knxprod(tmp_path / 'other.knxprod', application=APPLICATION_XML.replace('AKK Switch', 'Other'))
        with pytest.raises(ProductDatabaseError):
            register_conversion(source, other)

    def test_changed_source_needs_a_new_conversion(self, tmp_path, knxprod):
        source = legacy_archive(tmp_path / 'Gira.vd5')
        register_conversion(source, knxprod)
        legacy_archive(source, 'ets.VD_')
        with pytest.raises(LegacyConversionRequired):
            xml_database(source)

    def test_tampered_conversion_is_refused(self, tmp_path, knxprod):
        source = legacy_archive(tmp_path / 'Gira.vd5')
        converted = register_conversion(source, knxprod)
        converted.write_bytes(converted.read_bytes() + b'x')
        with using_language('de'), pytest.raises(ProductDatabaseError) as caught:
            xml_database(source)
        assert translated(caught.value)

    @pytest.mark.parametrize('change', [
        lambda m: m.update(format='other'), lambda m: m.update(schema_version=2),
        lambda m: m.update(source_sha256='0' * 64), lambda m: m.update(converted_sha256='0' * 64),
    ])
    def test_each_manifest_field_is_checked(self, tmp_path, knxprod, change):
        source = legacy_archive(tmp_path / 'Gira.vd5')
        converted = register_conversion(source, knxprod)
        manifest_path = converted.parent / 'conversion.json'
        manifest = json.loads(manifest_path.read_text())
        change(manifest)
        manifest_path.write_text(json.dumps(manifest))
        with pytest.raises(ProductDatabaseError):
            xml_database(source)

    def test_manifest_that_is_no_object_is_refused(self, tmp_path, knxprod):
        source = legacy_archive(tmp_path / 'Gira.vd5')
        converted = register_conversion(source, knxprod)
        (converted.parent / 'conversion.json').write_text('[]')
        with pytest.raises(ProductDatabaseError):
            xml_database(source)

    def test_conversion_without_application_xml_is_refused_even_with_matching_checksums(self, tmp_path, knxprod):
        source = legacy_archive(tmp_path / 'Gira.vd5')
        converted = register_conversion(source, knxprod)
        with zipfile.ZipFile(converted, 'w') as archive:
            archive.writestr('knx_master.xml', '<KNX/>')
        manifest_path = converted.parent / 'conversion.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['converted_sha256'] = hashlib.sha256(converted.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
        with pytest.raises(ProductDatabaseError, match='Gira.vd5'):
            xml_database(source)

    @pytest.mark.parametrize('member', ['Gira/ETS.vd_', 'Gira\\ETS.VD_', 'ets.vd_'])
    def test_legacy_database_inside_a_folder_or_with_any_case_is_found(self, tmp_path, knxprod, member):
        converted = register_conversion(legacy_archive(tmp_path / 'Gira.vd4', member), knxprod)
        manifest = json.loads((converted.parent / 'conversion.json').read_text())
        assert manifest['source_name'] == 'Gira.vd4' and manifest['converted_sha256'] == hashlib.sha256(
            knxprod.read_bytes()).hexdigest()

    @pytest.mark.parametrize('member', ['Gira/notETS.vd_x', 'ETS.vd', 'ETS.vd_/readme'])
    def test_similar_names_are_no_legacy_database(self, tmp_path, knxprod, member):
        with pytest.raises(ProductDatabaseError):
            register_conversion(legacy_archive(tmp_path / 'Gira.vd4', member), knxprod)

    def test_unreadable_source_explains_the_reason(self, tmp_path):
        broken = tmp_path / 'broken.vd4'
        broken.write_bytes(b'no zip')
        with pytest.raises(ProductDatabaseError, match='BadZipFile'):
            xml_database(broken)

    @pytest.mark.parametrize('source_name, converted_name', [('Gira.knxprod', 'x.knxprod'), ('Gira.vd4', 'x.zip')])
    def test_registration_needs_a_vd_source_and_a_knxprod_result(self, tmp_path, knxprod, source_name,
                                                                  converted_name):
        source = legacy_archive(tmp_path / source_name)
        converted = tmp_path / converted_name
        converted.write_bytes(knxprod.read_bytes())
        with pytest.raises(ProductDatabaseError):
            register_conversion(source, converted)

    def test_source_without_a_legacy_database_is_refused(self, tmp_path, knxprod):
        with pytest.raises(ProductDatabaseError):
            register_conversion(legacy_archive(tmp_path / 'setup.vd4', 'setup.exe'), knxprod)

    @pytest.mark.parametrize('application', [
        APPLICATION_XML.replace(f'Id="{APP}" ApplicationNumber', 'Id="M-0083_A-0000-00-0000" ApplicationNumber'),
        APPLICATION_XML.replace('ApplicationNumber="176"', 'ApplicationNumber="x"'),
    ])
    def test_result_with_inconsistent_application_xml_is_refused(self, tmp_path, application):
        result = write_knxprod(tmp_path / 'bad.knxprod', application=application)
        with pytest.raises(ProductDatabaseError):
            register_conversion(legacy_archive(tmp_path / 'Gira.vd4'), result)

    def test_result_without_application_is_refused(self, tmp_path):
        empty = tmp_path / 'empty.knxprod'
        with zipfile.ZipFile(empty, 'w') as archive:
            archive.writestr('knx_master.xml', '<KNX/>')
        with pytest.raises(ProductDatabaseError):
            register_conversion(legacy_archive(tmp_path / 'Gira.vd4'), empty)


class TestProjectProductFolder:
    def test_adding_a_product_database_and_adding_it_again(self, tmp_path, knxprod):
        folder = tmp_path / 'product-data'
        added = add_product_file(folder, ' MDT_AKK.knxprod ', knxprod.read_bytes())
        assert (added['name'], added['added'], added['applications']) == ('MDT_AKK.knxprod', True, 1)
        again = add_product_file(folder, 'MDT_AKK.knxprod', knxprod.read_bytes())
        assert again['added'] is False and again['message']
        assert (folder / 'MDT_AKK.knxprod').read_bytes() == knxprod.read_bytes()

    def test_another_file_with_the_same_name_is_refused(self, tmp_path, knxprod):
        folder = tmp_path / 'product-data'
        add_product_file(folder, 'MDT_AKK.knxprod', knxprod.read_bytes())
        other = write_knxprod(tmp_path / 'o.knxprod', application=APPLICATION_XML.replace('AKK Switch', 'Other'))
        with pytest.raises(ProductDatabaseError):
            add_product_file(folder, 'MDT_AKK.knxprod', other.read_bytes())
        assert (folder / 'MDT_AKK.knxprod').read_bytes() == knxprod.read_bytes()

    @pytest.mark.parametrize('name', ['', '   ', '../x.knxprod', 'a/b.knxprod', '.hidden.knxprod', 'a\\b.knxprod',
                                      'products.zip', None])
    def test_unsafe_or_foreign_names_are_refused(self, tmp_path, knxprod, name):
        with using_language('de'), pytest.raises(ProductDatabaseError) as caught:
            add_product_file(tmp_path, name, knxprod.read_bytes())
        assert translated(caught.value)

    def test_unreadable_empty_and_oversized_files_are_refused(self, tmp_path, monkeypatch):
        with pytest.raises(ProductDatabaseError):
            add_product_file(tmp_path, 'x.knxprod', b'not a zip')
        empty = io.BytesIO()
        with zipfile.ZipFile(empty, 'w') as archive:
            archive.writestr('knx_master.xml', '<KNX/>')
        with pytest.raises(ProductDatabaseError):
            add_product_file(tmp_path, 'x.knxprod', empty.getvalue())
        monkeypatch.setattr('knxplain.products.database.MAX_PRODUCT_BYTES', 10)
        with pytest.raises(ProductDatabaseError):
            add_product_file(tmp_path, 'x.knxprod', b'x' * 11)
        assert list(tmp_path.iterdir()) == []

    def test_a_file_of_exactly_the_size_limit_is_accepted(self, tmp_path, knxprod, monkeypatch):
        monkeypatch.setattr('knxplain.products.database.MAX_PRODUCT_BYTES', knxprod.stat().st_size)
        added = add_product_file(tmp_path / 'product-data', 'MDT_AKK.knxprod', knxprod.read_bytes())
        assert added['added'] is True and '1' in added['message']

    def test_path_listing_and_removal(self, tmp_path, knxprod):
        folder = tmp_path / 'product-data'
        add_product_file(folder, 'MDT_AKK.knxprod', knxprod.read_bytes())
        (folder / 'broken.knxprod').write_bytes(b'x')
        (folder / 'notes.txt').write_text('ignored')
        assert product_file_path(folder, 'MDT_AKK.knxprod') == folder / 'MDT_AKK.knxprod'
        assert list_product_files(folder) == [
            {'name': 'MDT_AKK.knxprod', 'size': knxprod.stat().st_size, 'applications': 1},
            {'name': 'broken.knxprod', 'size': 1, 'applications': 0}]
        remove_product_file(folder, 'MDT_AKK.knxprod')
        with pytest.raises(ProductFileMissing):
            product_file_path(folder, 'MDT_AKK.knxprod')
        with pytest.raises(ProductDatabaseError):
            remove_product_file(folder, '../project.json')

    def test_product_files_keep_folder_priority_and_stable_order(self, tmp_path):
        first, second = tmp_path / 'project', tmp_path / 'shared'
        for folder, names in ((first, ['b.knxprod', 'a.VD5']), (second, ['a.knxprod', 'x.txt'])):
            folder.mkdir()
            for name in names:
                (folder / name).write_bytes(b'')
        found = product_files([first, second, tmp_path / 'missing'])
        assert [p.relative_to(tmp_path).as_posix() for p in found] == ['project/a.VD5', 'project/b.knxprod',
                                                                        'shared/a.knxprod']
