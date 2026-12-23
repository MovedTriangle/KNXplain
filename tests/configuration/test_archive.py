"""The portable archive of an offline candidate: the image, its reading and the product file, verified on every read.

The archives hold real images from image_snapshots.py. Only the cache tests replace the verification (the cache is
the unit there, not the verification).
"""
import hashlib
import io
import json
import struct
import zipfile

import pytest

from configuration.conftest import APP, refused
from configuration.image_snapshots import ADDRESS, Product, reading, ref
from knxplain.configuration import archive, decoding
from knxplain.configuration.archive import (FIXED_DATE_TIME, MEMBERS, PROJECT_MEMBERS, package_image,
                                            package_project_image, verify_archive, verify_project_archive)
from knxplain.configuration.image import build_image
from knxplain.configuration.project_image import build_project_image


@pytest.fixture(autouse=True)
def fresh_caches():
    """The archive keeps verified archives in a module dictionary, the decoder keeps readings; a mutated module
    must verify and decode again."""
    archive._VERIFIED.clear()
    decoding._CACHE.clear()
    yield
    archive._VERIFIED.clear()
    decoding._CACHE.clear()


def members(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as handle:
        return {name: handle.read(name) for name in handle.namelist()}


def zipped(parts, compression=zipfile.ZIP_STORED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=compression) as handle:
        for name, data in parts.items():
            handle.writestr(name, data)
    return buffer.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def declared_sizes(raw, sizes):
    """The archive with other uncompressed sizes in the first entries of its central directory. The sizes are
    only declared; nothing is unpacked, so the limit check of the reader is what answers."""
    data = bytearray(raw)
    end = data.rindex(b'PK\x05\x06')
    offset = struct.unpack('<I', data[end + 16:end + 20])[0]
    for size in sizes:
        assert data[offset:offset + 4] == b'PK\x01\x02'
        data[offset + 24:offset + 28] = struct.pack('<I', size)
        name, extra, comment = struct.unpack('<HHH', data[offset + 28:offset + 34])
        offset += 46 + name + extra + comment
    return bytes(data)


class Offline:
    """A product, a reading and the image built from them, with the parts of their archive."""

    def __init__(self, parameters=None, **options):
        self.product = Product()
        self.snapshot = reading(self.product)
        self.image = build_image(self.product.app, self.snapshot, parameters or {}, address=ADDRESS,
                                 product_sha256=self.product.sha256, **options)
        self.reading_bytes = json.dumps(self.snapshot).encode()
        self.raw = package_image(self.image, self.product.bytes, self.reading_bytes)

    def parts(self):
        return members(self.raw)

    def rebuilt(self, **replacements):
        """The archive with other member bytes and a manifest that matches them (`manifest` replaces its fields)."""
        parts = self.parts()
        manifest = json.loads(parts.pop('manifest.json'))
        manifest.update(replacements.pop('manifest', {}))
        parts.update(replacements)
        manifest['sha256'] = {name: sha(data) for name, data in parts.items()}
        parts['manifest.json'] = json.dumps(manifest).encode()
        return zipped(parts)

    def with_manifest(self, **fields):
        """The archive with the same members and a manifest with changed fields (its hashes stay)."""
        parts = self.parts()
        manifest = json.loads(parts['manifest.json'])
        manifest.update(fields)
        parts['manifest.json'] = json.dumps(manifest).encode()
        return zipped(parts)


@pytest.fixture
def offline():
    return Offline({ref('byte'): '99'})


class TestPackageImage:
    def test_the_archive_has_exactly_the_four_members(self, offline):
        assert set(offline.parts()) == MEMBERS == {'manifest.json', 'reading.json', 'product.knxprod',
                                                   'offline-image.json'}

    def test_the_members_hold_the_image_the_product_and_the_reading_unchanged(self, offline):
        parts = offline.parts()

        assert json.loads(parts['offline-image.json']) == offline.image
        assert parts['product.knxprod'] == offline.product.bytes
        assert parts['reading.json'] == offline.reading_bytes

    def test_the_image_is_written_as_indented_utf8_json_with_a_final_newline(self):
        offline = Offline({ref('text'): 'ä'}, load_context={'text_encoding': 'utf-8'})

        text = offline.parts()['offline-image.json']

        assert text == (json.dumps(offline.image, ensure_ascii=False, indent=2) + '\n').encode()
        assert 'ä'.encode() in text

    def test_the_manifest_names_the_hashes_of_the_other_members(self, offline):
        parts = offline.parts()

        manifest = json.loads(parts['manifest.json'])
        assert manifest == {
            'format': 'knxplain-offline-evidence-archive', 'version': 1, 'address': ADDRESS, 'restore_ready': False,
            'sha256': {name: sha(parts[name]) for name in ('offline-image.json', 'product.knxprod', 'reading.json')}}
        assert parts['manifest.json'] == (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()

    def test_every_member_has_the_fixed_date_and_is_compressed(self, offline):
        with zipfile.ZipFile(io.BytesIO(offline.raw)) as handle:
            infos = handle.infolist()

        assert FIXED_DATE_TIME == (1980, 1, 1, 0, 0, 0)
        assert {i.date_time for i in infos} == {FIXED_DATE_TIME}
        assert {i.compress_type for i in infos} == {zipfile.ZIP_DEFLATED}

    def test_the_same_input_gives_the_same_bytes(self, offline):
        again = package_image(offline.image, offline.product.bytes, offline.reading_bytes)

        assert again == offline.raw

    def test_an_archive_whose_reading_differs_from_the_image_is_not_made(self, offline):
        other = json.dumps(reading(offline.product, tables=False)).encode()

        with refused():
            package_image(offline.image, offline.product.bytes, other)

    def test_an_archive_with_an_unfitting_product_file_is_not_made(self, offline):
        empty = zipped({'other.txt': b''})

        with refused():
            package_image(offline.image, empty, offline.reading_bytes)

    def test_an_archive_of_an_altered_image_is_not_made(self, offline):
        image = json.loads(json.dumps(offline.image))
        image['download_ready'] = True

        with refused():
            package_image(image, offline.product.bytes, offline.reading_bytes)


class TestVerifyArchive:
    def test_a_good_archive_returns_its_checks_and_the_address(self, offline):
        assert verify_archive(offline.raw) == {'checks': offline.image['checks'], 'address': ADDRESS,
                                               'restore_ready': False, 'download_ready': False}

    def test_the_checks_come_from_the_regenerated_image(self):
        offline = Offline()

        assert verify_archive(offline.raw)['checks'] == {'source_validated': True, 'scalar_roundtrip': True,
                                                         'unrequested_bits_preserved': True}

    def test_a_reading_that_wraps_the_snapshot_is_accepted(self, offline):
        wrapped = json.dumps({'snapshot': offline.snapshot, 'saved': 'today'}).encode()

        assert verify_archive(offline.rebuilt(**{'reading.json': wrapped}))['address'] == ADDRESS

    @pytest.mark.parametrize('extra', [{'extra.txt': b'x'}])
    def test_an_extra_member_is_refused(self, offline, extra):
        parts = offline.parts()
        parts.update(extra)

        with refused():
            verify_archive(zipped(parts))

    @pytest.mark.parametrize('name', sorted(MEMBERS))
    def test_a_missing_member_is_refused(self, offline, name):
        parts = offline.parts()
        del parts[name]

        with refused():
            verify_archive(zipped(parts))

    def test_a_renamed_member_is_refused(self, offline):
        parts = offline.parts()
        parts['reading2.json'] = parts.pop('reading.json')

        with refused():
            verify_archive(zipped(parts))

    @pytest.mark.parametrize('name', ['offline-image.json', 'product.knxprod', 'reading.json'])
    def test_a_member_that_differs_from_its_hash_is_refused(self, offline, name):
        parts = offline.parts()
        parts[name] = parts[name] + b' '

        with refused():
            verify_archive(zipped(parts))

    @pytest.mark.parametrize('fields', [{'format': 'other'}, {'version': 2}, {'version': '1'}, {'version': None},
                                        {'restore_ready': True}, {'restore_ready': None}, {'restore_ready': 0},
                                        {'sha256': {}}])
    def test_a_manifest_with_another_format_version_or_flag_is_refused(self, offline, fields):
        with refused():
            verify_archive(offline.with_manifest(**fields))

    def test_a_manifest_that_misses_a_field_is_refused(self, offline):
        for name in ('format', 'version', 'sha256', 'restore_ready'):
            parts = offline.parts()
            manifest = json.loads(parts['manifest.json'])
            del manifest[name]
            parts['manifest.json'] = json.dumps(manifest).encode()

            with refused():
                verify_archive(zipped(parts))

    def test_a_manifest_with_an_extra_hash_is_refused(self, offline):
        manifest = json.loads(offline.parts()['manifest.json'])
        manifest['sha256']['more.txt'] = sha(b'')

        with refused():
            verify_archive(offline.with_manifest(sha256=manifest['sha256']))

    def test_a_hash_of_the_manifest_itself_is_no_hash_of_a_member(self, offline):
        manifest = json.loads(offline.parts()['manifest.json'])
        manifest['sha256']['manifest.json'] = sha(b'')

        with refused():
            verify_archive(offline.with_manifest(sha256=manifest['sha256']))

    def test_a_reading_that_differs_from_the_source_of_the_image_is_refused(self, offline):
        other = reading(offline.product, tables=False)

        with refused():
            verify_archive(offline.rebuilt(**{'reading.json': json.dumps(other).encode()}))

    def test_a_wrapped_reading_that_differs_is_refused(self, offline):
        wrapped = json.dumps({'snapshot': reading(offline.product, tables=False)}).encode()

        with refused():
            verify_archive(offline.rebuilt(**{'reading.json': wrapped}))

    def test_a_product_file_without_the_application_of_the_image_is_refused(self, offline):
        with refused():
            verify_archive(offline.rebuilt(**{'product.knxprod': zipped({'M-0083/other.xml': b'<a/>'})}))

    def test_another_product_file_with_the_same_application_is_refused_by_its_hash(self, offline):
        again = zipped({'M-0083/' + APP + '.xml': offline.product.xml, 'readme.txt': b'x'})

        with pytest.raises(decoding.SnapshotError):
            verify_archive(offline.rebuilt(**{'product.knxprod': again}))

    def test_an_address_in_the_manifest_that_is_not_the_one_of_the_reading_is_refused(self, offline):
        with pytest.raises(decoding.SnapshotError):
            verify_archive(offline.rebuilt(manifest={'address': '1.1.6'}))

    def test_an_edited_image_with_a_matching_manifest_is_refused(self, offline):
        image = json.loads(offline.parts()['offline-image.json'])
        image['segments'][0]['data_hex'] = '00' + image['segments'][0]['data_hex'][2:]

        with refused():
            verify_archive(offline.rebuilt(**{'offline-image.json': json.dumps(image).encode()}))

    def test_an_image_that_claims_readiness_is_refused(self, offline):
        image = json.loads(offline.parts()['offline-image.json'])
        image['restore_ready'] = True

        with refused():
            verify_archive(offline.rebuilt(**{'offline-image.json': json.dumps(image).encode()}))

    @pytest.mark.parametrize('raw', [b'not a zip file', b''], ids=['text', 'empty'])
    def test_bytes_that_are_no_zip_file_are_refused(self, raw):
        with refused() as caught:
            verify_archive(raw)

        assert not isinstance(caught.value, zipfile.BadZipFile)

    def test_a_product_file_that_is_no_zip_file_is_refused(self, offline):
        with refused() as caught:
            verify_archive(offline.rebuilt(**{'product.knxprod': b'not a zip file'}))

        assert caught.value.args[0].source == 'The product file in the archive is not a ZIP file.'

    def test_a_manifest_that_is_no_json_is_refused(self, offline):
        parts = offline.parts()
        parts['manifest.json'] = b'{not json'

        with pytest.raises(ValueError):
            verify_archive(zipped(parts))


class TestVerificationCache:
    """The result depends only on the bytes, so a passed archive is verified once. The verification is replaced
    here by a counter; the cache is the unit under test."""

    @pytest.fixture
    def counter(self, monkeypatch):
        calls = []

        def verify(raw):
            calls.append(raw)
            if raw.startswith(b'bad'):
                raise ValueError('bad archive')
            return {'checks': {'n': len(calls)}, 'nested': [len(raw)]}
        monkeypatch.setattr(archive, '_verify_archive', verify)
        return calls

    def test_an_archive_is_verified_once_per_content(self, counter):
        first = verify_archive(b'one')
        second = verify_archive(b'one')

        assert first == second
        assert counter == [b'one']

    def test_another_content_is_verified_again(self, counter):
        verify_archive(b'one')
        verify_archive(b'two')

        assert counter == [b'one', b'two']

    def test_the_caller_gets_a_copy_of_the_result(self, counter):
        verify_archive(b'one')['nested'].append(99)

        assert verify_archive(b'one')['nested'] == [3]

    def test_a_failure_is_never_kept(self, counter):
        for _ in range(2):
            with pytest.raises(ValueError):
                verify_archive(b'bad one')

        assert counter == [b'bad one', b'bad one']
        assert archive._VERIFIED == {}

    def test_the_cache_holds_sixteen_archives(self, counter):
        for n in range(16):
            verify_archive(b'a%d' % n)
        for n in range(16):
            verify_archive(b'a%d' % n)

        assert len(counter) == 16
        assert len(archive._VERIFIED) == 16

    def test_the_seventeenth_archive_clears_the_cache(self, counter):
        for n in range(17):
            verify_archive(b'a%d' % n)

        assert len(archive._VERIFIED) == 1
        verify_archive(b'a0')
        assert len(counter) == 18

    def test_the_cache_key_is_the_digest_of_the_bytes(self, counter):
        verify_archive(b'one')

        assert list(archive._VERIFIED) == [sha(b'one')]


def project_archive_of(values=None, **options):
    product = Product()
    values = values if values is not None else {ref('byte'): '200', ref('mode'): '2'}
    image = build_project_image(product.app, values, product_sha256=product.sha256, text_encoding='utf-8', **options)
    return product, image, package_project_image(image, product.bytes)


class TestPackageProjectImage:
    def test_the_archive_has_exactly_the_four_project_members(self):
        _, _, raw = project_archive_of()

        assert set(members(raw)) == PROJECT_MEMBERS == {'manifest.json', 'project-image.json', 'product.knxprod',
                                                        'project-context.json'}

    def test_the_members_hold_the_image_the_product_and_the_explicit_context(self):
        product, image, raw = project_archive_of(load_context={'module_load_context': {'a': 1}})

        parts = members(raw)
        assert json.loads(parts['project-image.json']) == image
        assert parts['product.knxprod'] == product.bytes
        assert json.loads(parts['project-context.json']) == {
            'parameters': image['parameters'], 'text_encoding': 'utf-8',
            'load_context': {'module_load_context': {'a': 1}}}

    def test_the_image_and_context_are_indented_json_with_a_final_newline(self):
        _, image, raw = project_archive_of()

        parts = members(raw)
        assert parts['project-image.json'] == (json.dumps(image, ensure_ascii=False, indent=2) + '\n').encode()
        assert parts['project-context.json'].endswith(b'}\n') and b'\n  "' in parts['project-context.json']

    def test_the_manifest_names_the_hashes_of_the_other_members(self):
        _, _, raw = project_archive_of()

        parts = members(raw)
        assert json.loads(parts['manifest.json']) == {
            'format': 'knxplain-project-evidence-archive', 'version': 1,
            'sha256': {name: sha(parts[name]) for name in ('project-image.json', 'product.knxprod',
                                                           'project-context.json')}}
        assert parts['manifest.json'].endswith(b'}\n')

    def test_the_archive_is_compressed(self):
        _, _, raw = project_archive_of()

        with zipfile.ZipFile(io.BytesIO(raw)) as handle:
            assert {i.compress_type for i in handle.infolist()} == {zipfile.ZIP_DEFLATED}

    def test_an_archive_with_a_product_file_without_the_application_is_not_made(self):
        product, image, _ = project_archive_of()

        with refused():
            package_project_image(image, zipped({'x.txt': b''}))

    def test_an_archive_of_an_altered_image_is_not_made(self):
        product, image, _ = project_archive_of()
        image = json.loads(json.dumps(image))
        image['download_ready'] = True

        with refused():
            package_project_image(image, product.bytes)


class ProjectParts:
    """The parts of a project archive, to be changed and put together again with a matching manifest."""

    def __init__(self):
        self.product, self.image, self.raw = project_archive_of()
        self.parts = members(self.raw)

    def rebuilt(self, manifest=None, **replacements):
        parts = dict(self.parts)
        old = json.loads(parts.pop('manifest.json'))
        parts.update(replacements)
        old['sha256'] = {name: sha(data) for name, data in parts.items()}
        old.update(manifest or {})
        parts['manifest.json'] = json.dumps(old).encode()
        return zipped(parts)


class TestVerifyProjectArchive:
    @pytest.fixture
    def project(self):
        return ProjectParts()

    def test_a_good_archive_returns_its_checks_and_the_application(self, project):
        assert verify_project_archive(project.raw) == {
            'checks': {'product_source_verified': True, 'project_values_explicit': True,
                       'device_reading_synthesized': False},
            'application': APP, 'generation_mode': 'product_project', 'download_ready': False,
            'write_authorized': False}

    @pytest.mark.parametrize('name', sorted(PROJECT_MEMBERS))
    def test_a_missing_member_is_refused(self, project, name):
        parts = dict(project.parts)
        del parts[name]

        with refused():
            verify_project_archive(zipped(parts))

    def test_an_extra_member_is_refused(self, project):
        with refused():
            verify_project_archive(zipped({**project.parts, 'extra.txt': b''}))

    def test_a_reading_archive_is_no_project_archive(self, offline):
        with refused():
            verify_project_archive(offline.raw)

    def test_an_archive_that_would_unpack_to_more_than_256_mebibytes_is_refused_before_unpacking(self, project):
        raw = declared_sizes(zipped(project.parts), [256 * 1024 * 1024 + 1])

        with refused():
            verify_project_archive(raw)

    def test_the_size_limit_counts_all_members_together(self, project):
        raw = declared_sizes(zipped(project.parts), [128 * 1024 * 1024 + 1, 128 * 1024 * 1024])

        with refused():
            verify_project_archive(raw)

    def test_an_archive_of_exactly_256_mebibytes_is_within_the_limit(self, project):
        raw = zipped(project.parts)
        with zipfile.ZipFile(io.BytesIO(raw)) as handle:
            real = [i.file_size for i in handle.infolist()]
        real[0] += 256 * 1024 * 1024 - sum(real)

        assert verify_project_archive(declared_sizes(raw, real))['application'] == APP

    @pytest.mark.parametrize('fields', [{'format': 'other'}, {'version': 2}, {'version': '1'}, {'sha256': {}}])
    def test_a_manifest_with_another_format_version_or_hashes_is_refused(self, project, fields):
        with refused():
            verify_project_archive(project.rebuilt(manifest=fields))

    def test_a_manifest_that_misses_a_field_is_refused(self, project):
        for name in ('format', 'version', 'sha256'):
            manifest = json.loads(project.parts['manifest.json'])
            del manifest[name]

            with refused():
                verify_project_archive(zipped({**project.parts, 'manifest.json': json.dumps(manifest).encode()}))

    @pytest.mark.parametrize('name', ['project-image.json', 'product.knxprod', 'project-context.json'])
    def test_a_member_that_differs_from_its_hash_is_refused(self, project, name):
        with refused():
            verify_project_archive(zipped({**project.parts, name: project.parts[name] + b' '}))

    @pytest.mark.parametrize('change', [
        lambda c: c.update(parameters={}),
        lambda c: c.update(text_encoding='ascii'),
        lambda c: c.update(text_encoding=None),
        lambda c: c.update(load_context={'module_load_context': {}}),
        lambda c: c.update(load_context=None),
        lambda c: c.update(more=1),
        lambda c: c.pop('text_encoding'),
    ], ids=['parameters', 'encoding', 'no encoding', 'context', 'no context', 'extra key', 'missing key'])
    def test_a_context_that_differs_from_the_values_of_the_image_is_refused(self, project, change):
        context = json.loads(project.parts['project-context.json'])
        change(context)

        with refused():
            verify_project_archive(project.rebuilt(**{'project-context.json': json.dumps(context).encode()}))

    def test_missing_encoding_and_context_of_the_image_count_as_none_in_the_context(self):
        product = Product()
        image = build_project_image(product.app, {ref('byte'): '1'}, product_sha256=product.sha256)
        image.pop('text_encoding')
        image.pop('load_context')
        parts = {'project-image.json': json.dumps(image).encode(), 'product.knxprod': product.bytes,
                 'project-context.json': json.dumps({'parameters': image['parameters'], 'text_encoding': None,
                                                     'load_context': None}).encode()}
        manifest = {'format': 'knxplain-project-evidence-archive', 'version': 1,
                    'sha256': {name: sha(data) for name, data in parts.items()}}

        # the context check passes; the image does not reproduce, because the build writes both keys
        with refused():
            verify_project_archive(zipped({**parts, 'manifest.json': json.dumps(manifest).encode()}))

    def test_a_product_file_without_the_application_is_refused(self, project):
        with refused():
            verify_project_archive(project.rebuilt(**{'product.knxprod': zipped({'x.txt': b''})}))

    def test_an_edited_image_with_a_matching_manifest_is_refused(self, project):
        image = json.loads(project.parts['project-image.json'])
        image['segments'][0]['data_hex'] = 'ff' + image['segments'][0]['data_hex'][2:]

        with refused():
            verify_project_archive(project.rebuilt(**{'project-image.json': json.dumps(image).encode()}))

    def test_another_product_file_is_found_by_its_hash(self, project):
        again = zipped({'M-0083/' + APP + '.xml': project.product.xml, 'readme.txt': b'x'})

        with refused():
            verify_project_archive(project.rebuilt(**{'product.knxprod': again}))

    @pytest.mark.parametrize('raw', [b'not a zip file', b''], ids=['text', 'empty'])
    def test_bytes_that_are_no_zip_file_are_refused(self, raw):
        with refused() as caught:
            verify_project_archive(raw)

        assert not isinstance(caught.value, zipfile.BadZipFile)

    def test_a_product_file_that_is_no_zip_file_is_refused(self, project):
        with refused() as caught:
            verify_project_archive(project.rebuilt(**{'product.knxprod': b'not a zip file'}))

        assert caught.value.args[0].source == 'The product file in the archive is not a ZIP file.'
