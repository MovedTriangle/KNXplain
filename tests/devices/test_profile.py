"""The device profile: a product joined with a verified capture, and what it says about usability."""
import copy
import json

import pytest

from configuration.conftest import refused
from configuration.image_snapshots import (ADDRESS, SYSTEM_B_MASK, Product, property_reading, reading)
from devices.profile_data import sha
from knxplain.configuration import decoding
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.devices.profile import DeviceProfile, archive_application


@pytest.fixture(autouse=True)
def fresh_decoder_cache():
    """The decoder keeps decoded readings per process; a mutated profile must decode again."""
    decoding._CACHE.clear()
    yield
    decoding._CACHE.clear()


@pytest.fixture
def product():
    return Product()


@pytest.fixture
def snapshot(product):
    return reading(product)


def profile_of(product, snapshot, **kwargs):
    return DeviceProfile(product.app, snapshot, address=ADDRESS, product_sha256=product.sha256, **kwargs)


def archive_of(product, snapshot):
    image = build_image(product.app, snapshot, {}, address=ADDRESS, product_sha256=product.sha256)
    return package_image(image, product.bytes, json.dumps(snapshot).encode())


class TestConstruction:
    def test_the_profile_keeps_the_product_the_address_and_the_hash(self, product, snapshot):
        profile = profile_of(product, snapshot)
        assert (profile.application, profile.address, profile.product_sha256) == (product.app, ADDRESS, product.sha256)
        assert profile.project_application is None

    def test_the_project_application_is_kept(self, product, snapshot):
        assert profile_of(product, snapshot, project_application='M-1_A-2').project_application == 'M-1_A-2'

    def test_the_profile_decodes_the_capture_against_the_product(self, product, snapshot):
        decoded = profile_of(product, snapshot).decoded
        assert decoded['values'] and decoded == decoding.decode_snapshot(
            product.app, snapshot, address=ADDRESS, product_sha256=product.sha256)

    def test_the_snapshot_is_a_copy(self, product, snapshot):
        profile = profile_of(product, snapshot)
        snapshot['program']['version'] = 99
        assert profile.snapshot['program']['version'] == 11 and profile.snapshot is not snapshot

    def test_a_capture_of_another_program_version_is_refused(self, product, snapshot):
        snapshot['program']['version'] ^= 1
        with pytest.raises(ValueError):
            profile_of(product, snapshot)

    def test_a_capture_made_for_another_product_file_is_refused(self, product, snapshot):
        with pytest.raises(ValueError):
            DeviceProfile(product.app, snapshot, address=ADDRESS, product_sha256='0' * 64)

    def test_a_capture_of_another_address_is_refused(self, product, snapshot):
        with pytest.raises(ValueError):
            DeviceProfile(product.app, snapshot, address='1.1.9', product_sha256=product.sha256)


class TestArchive:
    def test_the_application_the_image_and_the_product_hash_come_from_the_archive(self, product, snapshot):
        app, image, product_sha256 = archive_application(archive_of(product, snapshot))
        assert app.id == product.app.id and product_sha256 == product.sha256
        assert image['address'] == ADDRESS and image['application'] == product.app.id

    def test_the_hash_is_the_hash_of_the_product_file_in_the_archive(self, product, snapshot):
        assert archive_application(archive_of(product, snapshot))[2] == sha(product.bytes)

    def test_a_profile_from_an_archive_uses_the_source_capture_and_the_address_of_the_image(self, product, snapshot):
        profile = DeviceProfile.from_archive(archive_of(product, snapshot))
        assert profile.address == ADDRESS and profile.product_sha256 == product.sha256
        assert profile.snapshot == snapshot and profile.project_application is None
        assert profile.decoded['values']

    @pytest.mark.parametrize('raw', [b'', b'not an archive'])
    def test_bytes_that_are_no_archive_are_refused_with_a_translated_text(self, raw):
        with refused():
            archive_application(raw)

    def test_a_changed_archive_is_refused(self, product, snapshot):
        raw = bytearray(archive_of(product, snapshot))
        raw[len(raw) // 2] ^= 0xFF
        with pytest.raises(Exception):
            DeviceProfile.from_archive(bytes(raw))


class TestDescribe:
    def test_the_report_names_product_and_capture_as_separate_sources(self, product, snapshot):
        report = profile_of(product, snapshot).describe()
        assert (report['format'], report['version'], report['address']) == ('knxplain-device-profile', 1, ADDRESS)
        assert report['product'] == {'application': product.app.id, 'mask': '0x0020', 'sha256': product.sha256,
                                     'master_data_sha256': None}
        assert report['capture']['application'] == snapshot['application']
        assert report['capture']['program'] == snapshot['program']
        assert report['capture']['mask'] == '0x0020' and report['capture']['captured_at'] == snapshot['finished']

    def test_the_mask_is_written_with_four_upper_case_hex_digits(self):
        product = Product(mask=SYSTEM_B_MASK)
        report = profile_of(product, property_reading(product)).describe()
        assert report['product']['mask'] == '0x07B0'

    def test_the_master_data_hash_of_the_product_is_reported(self, product, snapshot):
        product.app.master_data_sha256 = 'cd' * 32
        assert profile_of(product, snapshot).describe()['product']['master_data_sha256'] == 'cd' * 32

    def test_the_capture_hash_is_the_hash_of_the_sorted_snapshot(self, product, snapshot):
        report = profile_of(product, snapshot).describe()
        assert report['capture']['sha256'] == sha(json.dumps(snapshot, sort_keys=True).encode())

    def test_the_capture_counts_its_segments_and_properties(self, product, snapshot):
        capture = profile_of(product, snapshot).describe()['capture']
        assert (capture['segments'], capture['properties']) == (1, 0)

    def test_the_program_of_the_report_is_a_copy(self, product, snapshot):
        profile = profile_of(product, snapshot)
        profile.describe()['capture']['program']['version'] = 99
        assert profile.snapshot['program']['version'] == 11

    def test_the_parameters_are_counted_from_the_decoded_values(self, product, snapshot):
        profile = profile_of(product, snapshot)
        assert profile.describe()['parameters'] == {
            'known': len(profile.decoded['values']), 'visible_complete': profile.decoded['visible_parameters_complete']}

    def test_a_profile_never_claims_write_rights_or_a_verified_download(self, product, snapshot):
        report = profile_of(product, snapshot).describe()
        assert report['write_authorized'] is False and report['hardware_download_verified'] is False
        assert report['usage']['requires_plan_validation'] is True
        assert report['provenance'] == {'layout_and_types': 'product_and_mask_data',
                                        'actual_values': 'verified_capture', 'unknown_values_filled': False,
                                        'fresh_capture_proven': False}

    @pytest.mark.parametrize('project, matches', [(None, None), ('M-0083_A-00B0-32-0B5E', True), ('M-1_A-2', False),
                                                  ('', False)])
    def test_the_application_of_the_project_is_compared_with_the_product(self, product, snapshot, project, matches):
        report = profile_of(product, snapshot, project_application=project).describe()
        assert report['project_application'] == project and report['project_application_matches'] is matches

    def test_the_description_does_not_change_the_profile(self, product, snapshot):
        profile = profile_of(product, snapshot)
        before = copy.deepcopy(profile.snapshot)
        profile.describe()
        assert profile.snapshot == before


class TestDownloadModes:
    def test_a_product_with_an_execution_model_offers_the_full_download(self, product, snapshot):
        assert profile_of(product, snapshot).describe()['usage']['simulation_download_modes'] == ['full']

    def test_the_partial_modes_follow_the_full_one(self, monkeypatch, product, snapshot):
        seen = []

        def partial_modes(app, baseline):
            seen.append((app, baseline))
            return ['partial_a', 'partial_b']

        monkeypatch.setattr('knxplain.downloads.partial.partial_modes', partial_modes)
        profile = profile_of(product, snapshot)
        assert profile.describe()['usage']['simulation_download_modes'] == ['full', 'partial_a', 'partial_b']
        assert seen[0][0] is product.app and seen[0][1]['address'] == ADDRESS

    def test_the_baseline_image_is_built_from_the_capture_without_changes(self, monkeypatch, product, snapshot):
        built = []

        def fake_build(app, source, changes, *, address, product_sha256):
            built.append((app, source, changes, address, product_sha256))
            return {'address': address}

        monkeypatch.setattr('knxplain.configuration.image.build_image', fake_build)
        monkeypatch.setattr('knxplain.downloads.partial.partial_modes', lambda app, baseline: ['partial'])
        assert profile_of(product, snapshot).partial_modes() == ['partial']
        assert built == [(product.app, snapshot, {}, ADDRESS, product.sha256)]

    def test_an_image_that_cannot_be_built_offers_no_partial_mode(self, monkeypatch, product, snapshot):
        def refuse(*args, **kwargs):
            raise ValueError('no image')

        monkeypatch.setattr('knxplain.configuration.image.build_image', refuse)
        profile = profile_of(product, snapshot)
        assert profile.partial_modes() == []
        assert profile.describe()['usage']['simulation_download_modes'] == ['full']

    def test_partial_modes_that_cannot_be_planned_are_left_out(self, monkeypatch, product, snapshot):
        def refuse(app, baseline):
            raise ValueError('no plan')

        monkeypatch.setattr('knxplain.downloads.partial.partial_modes', refuse)
        assert profile_of(product, snapshot).partial_modes() == []

    def test_without_an_execution_model_there_is_no_download_mode_at_all(self, monkeypatch, product, snapshot):
        def refuse(app):
            raise ValueError('no model')

        monkeypatch.setattr('knxplain.downloads.execution_profile.execution_model', refuse)
        monkeypatch.setattr('knxplain.downloads.partial.partial_modes', lambda app, baseline: ['partial'])
        assert profile_of(product, snapshot).describe()['usage']['simulation_download_modes'] == []

    def test_the_execution_model_is_asked_for_the_product_of_the_profile(self, monkeypatch, product, snapshot):
        asked = []
        monkeypatch.setattr('knxplain.downloads.execution_profile.execution_model', asked.append)
        profile_of(product, snapshot).describe()
        assert asked == [product.app]
