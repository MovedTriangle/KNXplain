"""Packaging and comparing a local recipe capture in tmp_path (`archive_input` is the boundary)."""
import json

import pytest

from configuration.conftest import refused
from diagnostics import diagnostics_data as data
from downloads.ids import safe_id
from knxplain.diagnostics import ets_reference
from knxplain.diagnostics.ets_reference import SOURCE_API, compare_imported_recipe, export_recipe_xml

XML = f'<Procedures>{data.recipe()}</Procedures>'.encode()
SHA = 'AB' * 32
LIMIT = 8 * 1024 * 1024


def technical(match):
    return pytest.raises(ValueError, match=f'^{match}')


def export(target, xml=XML, **changes):
    arguments = {'application_id': data.APP, 'product_sha256': SHA} | changes
    return export_recipe_xml(xml, target, **arguments)


def padded(size):
    return b'<a>' + b' ' * (size - 7) + b'</a>'


class TestExport:
    def test_the_bytes_and_their_manifest_are_written(self, tmp_path):
        target = tmp_path / 'deep' / 'capture'

        manifest = export(target, ets_version='6.2', sdk_version='1.0')

        assert manifest == {
            'format': 'knxplain-ets-imported-recipe', 'version': 1, 'stage': 'supplied_recipe_xml',
            'source_api': 'provided_xml', 'collection_method': 'python_packaging_without_ETS_access',
            'ets_version': '6.2', 'sdk_version': '1.0', 'application_id': data.APP,
            'product_sha256': SHA.lower(), 'identity_binding': 'caller_declared', 'prepared_image': False,
            'bus_access_performed': False, 'files': {'load-procedures.xml': data.sha(XML)}}
        assert (target / 'load-procedures.xml').read_bytes() == XML
        text = (target / 'manifest.json').read_text(encoding='utf-8')
        assert json.loads(text) == manifest and text.endswith('}\n')

    def test_a_lower_case_product_hash_is_accepted(self, tmp_path):
        assert export(tmp_path / 'c', product_sha256='cdef' * 16)['product_sha256'] == 'cdef' * 16

    def test_versions_default_to_not_accessed(self, tmp_path):
        manifest = export(tmp_path / 'c')

        assert manifest['ets_version'] == manifest['sdk_version'] == 'not_accessed'

    def test_an_existing_folder_is_never_overwritten(self, tmp_path):
        with pytest.raises(FileExistsError):
            export(tmp_path)

    def test_the_largest_xml(self, tmp_path):
        assert export(tmp_path / 'c', padded(LIMIT))['files']

    @pytest.mark.parametrize('xml', ['empty', 'text', 'bytearray', 'long'])
    def test_the_size_and_type_of_the_xml(self, tmp_path, xml):
        value = {'empty': b'', 'text': '<a/>', 'bytearray': bytearray(b'<a/>'), 'long': padded(LIMIT + 1)}[xml]

        with technical('Invalid recipe XML size'):
            export(tmp_path / 'c', value)

        assert not (tmp_path / 'c').exists()

    @pytest.mark.parametrize('xml', ['upper', 'lower'])
    def test_a_dtd_is_refused(self, tmp_path, xml):
        value = {'upper': b'<!DOCTYPE a><a/>', 'lower': b'<!doctype a><a/>'}[xml]

        with technical('DTD is outside the recipe capture format'):
            export(tmp_path / 'c', value)

    def test_invalid_xml_is_refused_with_a_translated_text(self, tmp_path):
        with refused():
            export(tmp_path / 'c', b'<a>')

    def test_one_byte_is_a_size_that_reaches_the_parser(self, tmp_path):
        with refused() as caught:
            export(tmp_path / 'c', b'x')

        assert caught.value.args[0].source == 'Invalid recipe XML'

    @pytest.mark.parametrize('changes', [
        {'application_id': ''}, {'application_id': 5}, {'ets_version': '  '}, {'sdk_version': None}], ids=safe_id)
    def test_missing_metadata(self, tmp_path, changes):
        with technical('Missing recipe metadata'):
            export(tmp_path / 'c', **changes)

    @pytest.mark.parametrize('value', [None, 'ab' * 31, 'ab' * 33, 'g' * 64, b'ab' * 32], ids=safe_id)
    def test_the_product_hash_must_be_exact(self, tmp_path, value):
        with technical('Exact source-product SHA-256 required'):
            export(tmp_path / 'c', product_sha256=value)

    def test_the_metadata_is_bounded(self, tmp_path):
        base = len((export(tmp_path / 'a', ets_version='x') and (tmp_path / 'a' / 'manifest.json').read_bytes()))

        export(tmp_path / 'b', ets_version='x' * (65536 - base + 1))
        with technical('Capture metadata size limit exceeded'):
            export(tmp_path / 'c', ets_version='x' * (65536 - base + 2))

        assert (tmp_path / 'b' / 'manifest.json').stat().st_size == 65536
        assert not (tmp_path / 'c').exists()

    def test_other_characters_stay_readable_utf8(self, tmp_path):
        export(tmp_path / 'c', ets_version='Ö')

        assert 'Ö'.encode() in (tmp_path / 'c' / 'manifest.json').read_bytes()


@pytest.fixture
def archive(monkeypatch):
    state = {'image': data.image(), 'contract': {}, 'seen': []}
    state['image']['product_sha256'] = SHA.lower()

    def fake(raw):
        state['seen'].append(raw)
        return state['image'], state['contract']

    monkeypatch.setattr(ets_reference, 'archive_input', fake)
    return state


def capture(tmp_path, xml=XML, **manifest):
    """A capture folder; the manifest matches the bytes, and `manifest` replaces its fields (None removes one)."""
    folder = tmp_path / 'capture'
    folder.mkdir()
    fields = {'format': 'knxplain-ets-imported-recipe', 'version': 1, 'stage': 'supplied_recipe_xml',
              'source_api': 'provided_xml', 'collection_method': 'python_packaging_without_ETS_access',
              'ets_version': '6', 'sdk_version': '1', 'application_id': data.APP, 'product_sha256': SHA.lower(),
              'identity_binding': 'caller_declared', 'prepared_image': False, 'bus_access_performed': False,
              'files': {'load-procedures.xml': data.sha(xml)}} | manifest
    (folder / 'load-procedures.xml').write_bytes(xml)
    (folder / 'manifest.json').write_text(json.dumps({k: v for k, v in fields.items() if v is not None}))
    return folder


def observed(body, namespace=''):
    return f'<P{namespace}>{body}</P>'.encode()


class TestCompare:
    def test_an_exported_capture_is_compared(self, archive, tmp_path):
        manifest = export(tmp_path / 'c')

        result = compare_imported_recipe(b'raw', str(tmp_path / 'c'))

        assert archive['seen'] == [b'raw']
        assert result['status'] == 'supplied_recipe_compared' and result['stage'] == 'supplied_recipe_xml'
        assert result['ETS_access_performed_by_exporter'] is False
        assert result['capture_provenance'] == manifest
        assert result['capture_xml_sha256'] == data.sha(XML)
        assert result['application_id'] == data.APP
        assert result['identity_binding'] == 'caller_declared_not_ETS_attested'
        assert (result['format'], result['version']) == ('knxplain-ets-imported-recipe-comparison', 1)
        assert result['changed_targets'] == 0 and len(result['comparison']) == 8
        for key in ('prepared_standard_image_proven', 'pid27_wire_transformation_proven', 'download_ready',
                    'restore_ready', 'written', 'spec_conformant'):
            assert result[key] is False, key
        assert result['selected_execution_crc'] is None and len(result['limitations']) == 4
        raw = data.recipe_data(1, 1).hex()
        assert result['comparison'][0] == {
            'object_index': 1, 'start_index': 1, 'count': 1, 'source_hex': raw, 'captured_hex': raw,
            'source_bytes': 10, 'captured_bytes': 10, 'same_bytes': True,
            'captured_attributes': {'ObjIdx': '1', 'PropId': '27', 'StartElement': '1', 'InlineData': raw}}

    def test_an_observed_product_recipe(self, archive, tmp_path):
        folder = capture(tmp_path, stage='imported_product_recipe', source_api=SOURCE_API, collection_method=None)

        result = compare_imported_recipe(b'raw', folder)

        assert result['status'] == 'imported_recipe_observed'
        assert result['ETS_access_performed_by_exporter'] is None

    def test_changed_and_shorter_bytes_are_counted(self, archive, tmp_path):
        body = data.recipe().replace(data.recipe_data(1, 1).hex(), '0102').replace(
            data.recipe_data(4, 2).hex(), 'ff')

        result = compare_imported_recipe(b'raw', capture(tmp_path, observed(body)))

        assert result['changed_targets'] == 2
        assert result['comparison'][0]['captured_bytes'] == 2
        assert [r['same_bytes'] for r in result['comparison']] == [False] + [True] * 6 + [False]

    def test_other_controls_are_ignored_and_namespaces_and_defaults_apply(self, archive, tmp_path):
        rows = archive['image']['bound_load_plan']['operations']
        for operation in rows[1:9]:
            operation['property_request'].update(start_index=1, object_index=operation['index'])
        body = ''.join(f'<LdCtrlWriteProp ObjIdx="{n}" PropId="27" InlineData="01"/>' for n in range(8))
        body += '<LdCtrlWriteProp ObjIdx="9" PropId="13"/><LdCtrlLoad PropId="27"/>'

        result = compare_imported_recipe(b'raw', capture(tmp_path, observed(body, ' xmlns="urn:x"')))

        assert [(r['object_index'], r['start_index'], r['count']) for r in result['comparison']] == [
            (n, 1, 1) for n in range(8)]

    @pytest.mark.parametrize('obj, start, count', [(0, 1, 1), (255, 4095, 15)])
    def test_the_bounds_of_a_target(self, archive, tmp_path, obj, start, count):
        operation = archive['image']['bound_load_plan']['operations'][1]
        operation['property_request'].update(object_index=obj, start_index=start, count=count)
        body = data.recipe().replace(data.write_prop(1, 1), data.write_prop(
            obj, start, data=data.recipe_data(1, 1).hex(), extra=f' Count="{count}"'))

        assert compare_imported_recipe(b'raw', capture(tmp_path, observed(body)))['changed_targets'] == 0

    @pytest.mark.parametrize('attributes', [
        'ObjIdx="256"', 'ObjIdx="-1"', '', 'ObjIdx="1" StartElement="0"', 'ObjIdx="1" StartElement="4096"',
        'ObjIdx="1" Count="0"', 'ObjIdx="1" Count="16"'], ids=safe_id)
    def test_a_target_out_of_range(self, archive, tmp_path, attributes):
        body = f'<LdCtrlWriteProp PropId="27" {attributes} InlineData="01"/>'

        with technical('Invalid captured property range'):
            compare_imported_recipe(b'raw', capture(tmp_path, observed(body)))

    @pytest.mark.parametrize('inline, message', [
        ('', 'PID27 data is not inline'), ('InlineData=""', 'Empty captured property data')], ids=['none', 'empty'])
    def test_data_must_be_inline(self, archive, tmp_path, inline, message):
        body = f'<LdCtrlWriteProp PropId="27" ObjIdx="1" {inline}/>'

        with technical(message):
            compare_imported_recipe(b'raw', capture(tmp_path, observed(body)))

    def test_a_target_appears_once(self, archive, tmp_path):
        body = data.write_prop(1, 1) * 2

        with technical('Ambiguous duplicate PID27 target'):
            compare_imported_recipe(b'raw', capture(tmp_path, observed(body)))

    @pytest.mark.parametrize('case', ['missing', 'extra', 'duplicate_plan', 'seven'])
    def test_the_targets_are_the_eight_of_the_candidate(self, archive, tmp_path, case):
        body = data.recipe()
        operations = archive['image']['bound_load_plan']['operations']
        if case == 'missing':
            body = body.replace(data.write_prop(1, 1), '')
        elif case == 'extra':
            body += data.write_prop(7, 1)
        elif case == 'duplicate_plan':
            operations.append(operations[1])
        else:
            operations.pop(1)
            body = body.replace(data.write_prop(1, 1), '')

        with technical('Captured PID27 target set differs'):
            compare_imported_recipe(b'raw', capture(tmp_path, observed(body)))

    @pytest.mark.parametrize('case', ['no_contract', 'parameters', 'changes'])
    def test_only_the_unchanged_reference(self, archive, tmp_path, case):
        if case == 'no_contract':
            archive['contract'] = None
        else:
            archive['image'][case] = [1]

        with technical('Only the unchanged bounded reference'):
            compare_imported_recipe(b'raw', capture(tmp_path))


class TestCaptureFiles:
    @pytest.mark.parametrize('name', ['manifest.json', 'load-procedures.xml'])
    def test_a_missing_member(self, archive, tmp_path, name):
        folder = capture(tmp_path)
        (folder / name).unlink()

        with technical('Incomplete recipe capture'):
            compare_imported_recipe(b'raw', folder)

    @pytest.mark.parametrize('name', ['manifest.json', 'load-procedures.xml'])
    def test_a_link_is_refused(self, archive, tmp_path, name):
        folder = capture(tmp_path)
        (folder / name).rename(tmp_path / name)
        (folder / name).symlink_to(tmp_path / name)

        with technical('Capture members must be regular local files'):
            compare_imported_recipe(b'raw', folder)

    def test_the_largest_members(self, archive, tmp_path):
        folder = capture(tmp_path, padded(LIMIT))
        manifest = folder / 'manifest.json'
        manifest.write_bytes(manifest.read_bytes().ljust(65536))

        with technical('Captured PID27 target set differs'):
            compare_imported_recipe(b'raw', folder)

    @pytest.mark.parametrize('name, size', [('manifest.json', 65537), ('load-procedures.xml', LIMIT + 1)],
                             ids=['manifest', 'xml'])
    def test_an_oversized_member(self, archive, tmp_path, name, size):
        folder = capture(tmp_path)
        (folder / name).write_bytes((folder / name).read_bytes().ljust(size))

        with technical('Capture size limit exceeded'):
            compare_imported_recipe(b'raw', folder)

    def test_a_duplicate_manifest_field(self, archive, tmp_path):
        folder = capture(tmp_path)
        (folder / 'manifest.json').write_text('{"a": 1, "a": 2}')

        with technical('Duplicate manifest field'):
            compare_imported_recipe(b'raw', folder)

    def test_the_manifest_is_an_object(self, archive, tmp_path):
        folder = capture(tmp_path)
        (folder / 'manifest.json').write_text('[]')

        with technical('Capture manifest must be an object'):
            compare_imported_recipe(b'raw', folder)

    @pytest.mark.parametrize('changes, message', [
        ({'format': 'x'}, 'Unsupported capture format/stage'), ({'version': 2}, 'Unsupported capture format/stage'),
        ({'version': True}, 'Unsupported capture format/stage'),
        ({'version': 1.0}, 'Unsupported capture format/stage'), ({'stage': 'x'}, 'Unsupported capture format/stage'),
        ({'source_api': SOURCE_API}, 'Unsupported capture provenance'),
        ({'identity_binding': 'attested'}, 'Unsupported capture provenance'),
        ({'collection_method': 'sdk'}, 'Unsupported supplied-XML provenance'),
        ({'prepared_image': True}, 'Imported recipe capture cannot represent'),
        ({'prepared_image': 0}, 'Imported recipe capture cannot represent'),
        ({'bus_access_performed': None}, 'Imported recipe capture cannot represent'),
        ({'ets_version': ' '}, 'ETS/SDK version metadata required'),
        ({'sdk_version': 6}, 'ETS/SDK version metadata required'),
        ({'application_id': 'M-1'}, 'Full application ID differs'),
        ({'product_sha256': 'cd' * 32}, 'Exact source product differs'),
        ({'files': []}, 'Unexpected capture member reference'),
        ({'files': {'load-procedures.xml': 'x', 'y': 'z'}}, 'Unexpected capture member reference'),
        ({'files': {'load-procedures.xml': '0' * 64}}, 'Captured XML checksum mismatch')], ids=safe_id)
    def test_the_manifest_must_match(self, archive, tmp_path, changes, message):
        with technical(message):
            compare_imported_recipe(b'raw', capture(tmp_path, **changes))

    def test_a_dtd_is_refused(self, archive, tmp_path):
        with technical('DTD is outside the recipe capture format'):
            compare_imported_recipe(b'raw', capture(tmp_path, b'<!doctype a><a/>'))

    def test_invalid_xml_is_refused_with_a_translated_text(self, archive, tmp_path):
        folder = capture(tmp_path, b'<a>')

        with refused():
            compare_imported_recipe(b'raw', folder)
