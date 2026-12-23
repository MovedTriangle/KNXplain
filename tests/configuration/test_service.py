"""The configuration service of the web layer: product lookup, readings, drafts, previews and images."""
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from configuration.conftest import APP, refused, translated
from configuration.service_fixtures import (ADDRESS, DELAY, DEVICE, DOWNLOAD, LOOSE, MODE, OTHER, PROGRAM, World,
                                            device_row, linked, object_row, product_xml, project_raw, write_product)
from knxplain import i18n
from knxplain.configuration import activation_resolution, reader, service
from knxplain.configuration.decoding import DECODER_VERSION
from knxplain.configuration.image import IMAGE_VERSION
from knxplain.configuration import project_policy as project_policy_module
from knxplain.configuration.service import ConfigurationDraft, ConfigurationError, device_activation
from knxplain.configuration.table_formats import TableCapacityError, fixed_flags
from knxplain.configuration.tables import TableConfigurationError
from knxplain.devices import facts
from knxplain.devices.masks import catalog
from knxplain.devices.facts import PROBLEM_KEY
from knxplain.devices.keys import UnsupportedArtifact
from knxplain.devices.readings import reading_bytes
from knxplain.i18n import t, using_language
from knxplain.downloads import execution_profile, typed_contract
from knxplain.products.application import Application
from knxplain.projects.model import ProjectModel


@pytest.fixture(autouse=True)
def fresh_profile_cache():
    facts._CACHE.clear()


MASK_PROFILES = {}


@pytest.fixture(autouse=True)
def remembered_mask_profiles(monkeypatch):
    """Resolving the mask profile parses the bundled mask definition on every call and made one preview cost 7 ms.
    The test products carry no mask data of their own, so the profile depends only on the mask number. This keeps
    the result of the real function per mask number. The mask files have their own tests."""
    real = catalog.profile_for_application

    def remembered(app):
        if app.mask_version not in MASK_PROFILES:
            MASK_PROFILES[app.mask_version] = real(app)
        return MASK_PROFILES[app.mask_version]

    for module in (catalog, reader, execution_profile, typed_contract):
        monkeypatch.setattr(module, 'profile_for_application', remembered)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


class TestProductIndex:
    def test_lists_the_applications_of_the_product_folder(self, world):
        index = world.draft.product_index()

        assert index == {(0x83, 176, 50): {'file': world.product, 'id': APP, 'name': 'Test'}}

    def test_is_not_rebuilt_while_the_product_files_stay(self, world):
        assert world.draft.product_index() is world.draft.product_index()

    def test_a_new_product_file_is_found(self, world):
        world.draft.product_index()
        other = APP.replace('A-00B0', 'A-00B1')
        write_product(world.folder, 'second.knxprod', product_xml(program='ApplicationNumber="177" '
                                                                           'ApplicationVersion="50"'), other)

        assert (0x83, 177, 50) in world.draft.product_index()

    def test_a_changed_modification_time_rebuilds_the_index(self, world):
        first = world.draft.product_index()
        stamp = world.product.stat()
        os.utime(world.product, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))

        assert world.draft.product_index() is not first

    def test_a_changed_size_rebuilds_the_index(self, world):
        first = world.draft.product_index()
        stamp = world.product.stat()
        write_product(world.folder, xml=product_xml() + '<!-- longer -->')
        os.utime(world.product, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        assert world.draft.product_index() is not first


class TestProductData:
    @staticmethod
    def data(world, application, **device):
        return world.draft.product_data({'application': application, **device})

    def test_an_application_of_the_folder_is_exact(self, world):
        assert self.data(world, APP) == {'state': 'exact', 'source': 'product', 'can_adopt': False}

    def test_a_device_source_offers_to_adopt_an_exact_application(self, world):
        assert self.data(world, APP, product_source='device') == {'state': 'exact', 'source': 'device',
                                                                  'can_adopt': True}

    def test_the_same_version_under_another_id_is_exact(self, world):
        # Version 0x32 is the decimal 50 of the product header.
        assert self.data(world, 'M-0083_A-00B0-32-FFFF')['state'] == 'exact'

    def test_an_exact_version_under_another_id_is_adopted_only_from_the_device(self, world):
        other_id = 'M-0083_A-00B0-32-FFFF'

        assert self.data(world, other_id)['can_adopt'] is False
        assert self.data(world, other_id, product_source='device')['can_adopt'] is True

    def test_another_version_of_the_application_is_named(self, world):
        result = self.data(world, 'M-0083_A-00B0-33-0B5E', product_source='device')

        assert result == {'state': 'other_version', 'source': 'device', 'can_adopt': False}

    def test_an_application_that_the_folder_lacks_is_missing(self, world):
        result = self.data(world, 'M-0083_A-00B1-32-0B5E', product_source='device')

        assert result == {'state': 'missing', 'source': 'device', 'can_adopt': False}

    def test_another_manufacturer_is_missing(self, world):
        assert self.data(world, 'M-0084_A-00B0-32-0B5E')['state'] == 'missing'

    def test_the_hex_digits_of_the_id_may_be_lower_case(self, world):
        assert self.data(world, 'M-0083_A-00b0-32-ffff')['state'] == 'exact'

    @pytest.mark.parametrize('application', [None, '', 'garbage', 'M-83_A-00B0-32-0B5E', 'M-0083_A-00B0-32'])
    def test_an_application_id_of_no_known_form_is_unknown(self, world, application):
        result = self.data(world, application, product_source='device')

        assert result == {'state': 'unknown', 'source': 'device', 'can_adopt': False}

    def test_a_device_without_application_is_unknown(self, world):
        assert world.draft.product_data({}) == {'state': 'unknown', 'source': 'product', 'can_adopt': False}

    def test_a_profile_problem_makes_the_product_unknown(self, world):
        result = self.data(world, 'M-0083_A-00B0-33-0B5E', **{PROBLEM_KEY: {'detail': 'x'}})

        assert result['state'] == 'unknown'

    def test_an_empty_index_replaces_the_one_of_the_folder(self, world):
        assert world.draft.product_data({'application': APP}, {}) == {'state': 'missing', 'source': 'product',
                                                                      'can_adopt': False}


class TestProfileFolder:
    def test_the_profile_of_a_device_lies_in_the_profile_folder(self, world):
        name = world.device()['profile_name'] + '.json'

        assert world.draft.profile_path(DEVICE) == world.profiles / name

    def test_without_a_draft_file_and_folder_there_is_no_profile_folder(self, world):
        draft = ConfigurationDraft(lambda: world.model, [])

        assert draft.profile_store is None

    def test_a_given_folder_wins_over_the_folder_next_to_the_draft_file(self, tmp_path):
        world = World(tmp_path / 'w', profiles_directory=tmp_path / 'other')

        assert world.draft.profile_path(DEVICE).parent == tmp_path / 'other'

    def test_a_folder_without_a_draft_file_is_used(self, tmp_path):
        world = World(tmp_path / 'w')
        draft = ConfigurationDraft(lambda: world.model, [], profiles_directory=tmp_path / 'folder')

        assert draft.profile_path(DEVICE).parent == tmp_path / 'folder'

    def test_without_a_profile_folder_the_path_is_refused(self, world):
        draft = ConfigurationDraft(lambda: world.model, [world.folder])

        with refused(ConfigurationError):
            draft.profile_path(DEVICE)

    def test_an_address_instead_of_a_device_id_is_refused(self, world):
        with refused():
            world.draft.profile_path(ADDRESS)


class TestDefaultsOfTheService:
    @pytest.fixture
    def plain(self, world):
        world.read(mode=1, links=[[2, '1/1/9']])
        return ConfigurationDraft(lambda: world.model, [world.folder], world.path)

    def test_without_a_new_start_function_no_link_is_stale(self, plain):
        assert plain.stale_links(DEVICE) == []
        assert plain.summary() == []

    def test_without_an_effective_model_the_project_is_the_link_draft(self, plain):
        result = plain.describe(DEVICE)

        assert result['link_draft'] is False
        assert result['stale_links'] == []


class TestStoredReading:
    def test_a_device_without_a_stored_reading_has_none(self, world):
        assert world.draft.reading(DEVICE) is None
        assert world.draft.reading_bytes(DEVICE) is None

    def test_the_stored_record_is_returned(self, world):
        record = world.read()

        assert world.draft.reading(DEVICE) == record

    def test_the_bytes_are_those_of_the_stored_record(self, world):
        record = world.read()

        assert world.draft.reading_bytes(DEVICE) == reading_bytes(record)

    def test_without_a_profile_folder_there_is_no_reading(self, world):
        draft = ConfigurationDraft(lambda: world.model, [world.folder])
        world.read()

        assert draft.reading(DEVICE) is None
        assert draft.reading_bytes(DEVICE) is None

    def test_a_damaged_profile_file_gives_no_reading(self, world):
        world.read()
        world.draft.profile_path(DEVICE).write_text('{broken')

        assert world.draft.reading(DEVICE) is None

    def test_an_address_instead_of_a_device_id_is_refused(self, world):
        with refused():
            world.draft.reading(ADDRESS)

    def test_an_address_is_refused_also_without_a_profile_folder(self, world):
        draft = ConfigurationDraft(lambda: world.model, [world.folder])

        with refused():
            draft.reading(ADDRESS)

    def test_a_reading_of_a_changed_device_is_not_found(self, world):
        world.read()
        raw = project_raw()
        raw['devices'][DEVICE]['profile_name'] = 'other_' + DEVICE
        world.use(raw)

        assert world.draft.reading(DEVICE) is None


class TestFixedFlags:
    def test_the_flags_come_from_the_mask_of_the_application(self, world):
        expected = fixed_flags(Application.load(world.product, APP))

        assert expected
        assert world.draft.fixed_flags(DEVICE) == expected

    def test_an_unknown_device_has_none(self, world):
        assert world.draft.fixed_flags(OTHER) == frozenset()

    def test_a_device_without_readable_application_has_none(self, world):
        world.use({**world.raw, 'devices': {DEVICE: device_row(DEVICE, ADDRESS, application=None)}})

        assert world.draft.fixed_flags(DEVICE) == frozenset()


class TestStaleLinks:
    def test_a_link_only_the_device_holds_is_stale_after_a_new_start(self, world):
        world.stale = True
        world.read(links=[[1, '1/1/1'], [2, '1/1/9'], [3, '1/2/3']])

        assert world.draft.stale_links(DEVICE) == [[2, '1/1/9'], [3, '1/2/3']]

    def test_the_stale_links_are_sorted(self, world):
        world.stale = True
        world.read(links=[[3, '1/2/3'], [2, '1/1/9'], [1, '1/1/1']])

        assert world.draft.stale_links(DEVICE) == [[2, '1/1/9'], [3, '1/2/3']]

    def test_without_a_new_start_the_device_keeps_precedence(self, world):
        world.read(links=[[2, '1/1/9']])

        assert world.draft.stale_links(DEVICE) == []

    def test_without_a_reading_nothing_is_stale(self, world):
        world.stale = True

        assert world.draft.stale_links(DEVICE) == []

    def test_a_reading_without_table_capture_has_nothing_stale(self, world):
        world.stale = True
        world.read()

        assert world.draft.stale_links(DEVICE) == []

    def test_a_reading_with_empty_links_has_nothing_stale(self, world):
        world.stale = True
        world.read(links=[])

        assert world.draft.stale_links(DEVICE) == []

    def test_a_link_the_project_has_is_not_stale(self, world):
        world.stale = True
        world.read(links=[[1, '1/1/1']])

        assert world.draft.stale_links(DEVICE) == []

    def test_the_link_draft_counts_as_the_project(self, world):
        world.stale = True
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/9'))
        world.read(links=[[1, '1/1/1'], [2, '1/1/9']])

        assert world.draft.stale_links(DEVICE) == []

    def test_a_number_with_another_address_is_stale(self, world):
        world.stale = True
        world.read(links=[[1, '1/1/2']])

        assert world.draft.stale_links(DEVICE) == [[1, '1/1/2']]

    def test_the_links_of_other_devices_are_no_project_links(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.stale = True
        world.use(linked(world.raw, 1, '1/1/5', OTHER))
        world.read(links=[[1, '1/1/5']])

        assert world.draft.stale_links(DEVICE) == [[1, '1/1/5']]


def with_device(world, **changes):
    """The project data with the device row changed."""
    row = device_row(DEVICE, ADDRESS, **changes)
    world.use({**world.raw, 'devices': {DEVICE: row}})


class TestCatalog:
    """`_catalog` is the one accessor of the product data of a device (the web layer reads it as well)."""

    def test_it_returns_the_application_file_device_and_version_state(self, world):
        app, path, device, fingerprint, same_version = world.draft._catalog(DEVICE)

        assert (app.id, path, same_version) == (APP, world.product, True)
        assert device == world.device()
        assert len(fingerprint) == 64

    def test_the_application_is_loaded_once_per_product_file(self, world):
        assert world.draft._catalog(DEVICE)[0] is world.draft._catalog(DEVICE)[0]

    def test_a_changed_product_file_gives_a_new_application_and_fingerprint(self, world):
        first = world.draft._catalog(DEVICE)
        write_product(world.folder, xml=product_xml() + '<!-- changed -->')
        second = world.draft._catalog(DEVICE)

        assert second[0] is not first[0]
        assert second[3] != first[3]

    def test_the_cache_of_applications_is_emptied_at_its_limit_of_32(self, world):
        for number in range(32):
            write_product(world.folder, xml=product_xml() + f'<!-- {number} -->')
            world.draft._catalog(DEVICE)
        assert len(world.draft._apps) == 32

        write_product(world.folder, xml=product_xml() + '<!-- last -->')
        world.draft._catalog(DEVICE)

        assert len(world.draft._apps) == 1

    def test_the_fingerprint_is_the_same_for_the_same_inputs(self, tmp_path, world):
        other = World(tmp_path / 'other')

        assert other.draft._catalog(DEVICE)[3] == world.draft._catalog(DEVICE)[3]

    @pytest.mark.parametrize(('field', 'value'), [('name', 'Renamed'), ('order_number', 'OTHER')])
    def test_a_changed_device_changes_the_fingerprint(self, world, field, value):
        before = world.draft._catalog(DEVICE)[3]
        with_device(world, **{field: value})

        assert world.draft._catalog(DEVICE)[3] != before

    def test_a_changed_flag_of_an_object_changes_the_fingerprint(self, world):
        before = world.draft._catalog(DEVICE)[3]
        raw = linked(world.raw, 1, '1/1/1')
        raw['communication_objects'][f'{DEVICE}/O-1_R-1']['flags']['read'] = True
        world.use(raw)

        assert world.draft._catalog(DEVICE)[3] != before

    def test_the_application_source_of_the_project_changes_the_fingerprint(self, world):
        plain = world.draft._catalog(DEVICE)[3]
        world.source = b'<application one/>'
        first = world.draft._catalog(DEVICE)[3]
        world.source = b'<application two/>'
        second = world.draft._catalog(DEVICE)[3]

        assert len({plain, first, second}) == 3

    def test_a_missing_application_source_leaves_the_fingerprint(self, world):
        plain = world.draft._catalog(DEVICE)[3]
        world.source = None

        assert world.draft._catalog(DEVICE)[3] == plain

    def test_an_empty_application_source_still_counts(self, world):
        plain = world.draft._catalog(DEVICE)[3]
        world.source = b''

        assert world.draft._catalog(DEVICE)[3] != plain

    @pytest.mark.parametrize('kind', ['text', 'bytearray', 'number'])
    def test_an_application_source_that_is_no_bytes_is_refused(self, world, kind):
        world.source = {'text': lambda: 'text', 'bytearray': lambda: bytearray(b'xml'), 'number': lambda: 5}[kind]()

        with refused(ConfigurationError):
            world.draft._catalog(DEVICE)

    def test_the_source_of_the_project_is_asked_for_the_device(self, world):
        asked = []
        world.draft.project_application_source = lambda address: asked.append(address)

        world.draft._catalog(DEVICE)

        assert asked == [DEVICE]

    def test_a_device_id_is_required(self, world):
        with refused():
            world.draft._catalog(ADDRESS)

    def test_an_unknown_device_is_not_found(self, world):
        with pytest.raises(KeyError):
            world.draft._catalog(OTHER)

    def test_a_dummy_device_has_no_product_data(self, world):
        with_device(world, hardware_name='Dummy')

        with refused(ConfigurationError):
            world.draft._catalog(DEVICE)

    def test_a_profile_problem_is_reported_with_its_own_text(self, world):
        detail = facts.corrupt_text()
        with_device(world, **{PROBLEM_KEY: {'detail': detail}})

        with refused(ConfigurationError) as caught:
            world.draft._catalog(DEVICE)

        assert caught.value.args[0] == detail

    def test_an_identity_device_has_no_product_data(self, world):
        with_device(world, product_source='identity')

        with refused(ConfigurationError):
            world.draft._catalog(DEVICE)

    @pytest.mark.parametrize('application', [None, '', 'garbage', 'M-0083_A-00B0-32'])
    def test_a_device_without_an_application_id_of_the_known_form_is_refused(self, world, application):
        with_device(world, application=application)

        with refused(ConfigurationError):
            world.draft._catalog(DEVICE)

    def test_an_empty_product_folder_is_refused(self, world):
        world.product.unlink()

        with refused(ConfigurationError):
            world.draft._catalog(DEVICE)

    def test_a_product_folder_of_other_applications_is_refused(self, world):
        with_device(world, application='M-0083_A-00B1-32-0B5E')

        with refused(ConfigurationError):
            world.draft._catalog(DEVICE)

    def test_a_damaged_file_before_the_right_one_is_skipped(self, world):
        (world.folder / 'a-damaged.knxprod').write_bytes(b'no zip')

        assert world.draft._catalog(DEVICE)[1] == world.product

    def test_a_file_that_only_has_a_damaged_application_is_refused(self, world):
        write_product(world.folder, xml=product_xml()[:product_xml().index('<Static>') + 8])

        with refused(ConfigurationError) as caught:
            world.draft._catalog(DEVICE)

        assert caught.value.__cause__ is not None

    def test_an_application_that_the_archive_cannot_deliver_is_refused(self, world):
        write_product(world.folder, application=APP.replace('B0-32', 'B0-33'), xml=product_xml())
        with_device(world, application=APP.replace('B0-32', 'B0-33'))
        # The header names application 0x32 in a file that is named for 0x33: the entry of the id is missing.

        with refused(ConfigurationError):
            world.draft._catalog(DEVICE)

    def test_another_version_of_the_application_is_used_and_marked(self, world):
        with_device(world, application='M-0083_A-00B0-33-0B5E')

        app, _, _, _, same_version = world.draft._catalog(DEVICE)

        assert (app.id, same_version) == (APP, False)

    def test_the_first_file_that_holds_the_exact_application_wins(self, world):
        write_product(world.folder, 'a-first.knxprod', product_xml())

        assert world.draft._catalog(DEVICE)[1].name == 'a-first.knxprod'


def rows(description):
    return {row['id']: row for row in description['parameters']}


def pending_entry(**flags):
    return {'fingerprint': '0' * 64, 'parameters': {MODE: '1'}, **flags}


class TestDescribeIdentity:
    def test_the_preview_names_the_device_product_and_application(self, world):
        result = world.draft.describe(DEVICE)

        assert (result['device'], result['address'], result['name']) == (DEVICE, ADDRESS, f'Actuator {ADDRESS}')
        assert (result['project_application'], result['application']) == (APP, APP)
        assert (result['file'], result['mask']) == ('product.knxprod', '0x0705')
        assert (result['exact_application'], result['same_version']) == (True, True)
        assert (result['device_id'], result['profile_name']) == (DEVICE, world.device()['profile_name'])

    def test_the_fingerprint_is_that_of_the_catalog_without_a_reading(self, world):
        assert world.draft.describe(DEVICE)['fingerprint'] == world.draft._catalog(DEVICE)[3]

    def test_another_version_is_marked_and_blocks_the_download(self, world):
        with_device(world, application='M-0083_A-00B0-33-0B5E')
        normal = World(world.tmp_path / 'normal').draft.describe(DEVICE)

        result = world.draft.describe(DEVICE)

        assert (result['exact_application'], result['same_version']) == (False, False)
        assert len(result['plan']['blockers']) == len(normal['plan']['blockers']) + 2

    def test_another_version_cannot_be_read_with_this_description(self, world):
        with_device(world, application='M-0083_A-00B0-33-0B5E')

        support = world.draft.describe(DEVICE)['read_support']

        assert support['supported'] is False
        assert translated(support['reason'])

    def test_the_read_support_counts_segments_and_properties(self, world):
        assert world.draft.describe(DEVICE)['read_support'] == {'supported': True, 'segments': 1, 'properties': 0}

    def test_an_application_without_a_known_mask_has_no_mask(self, tmp_path):
        world = World(tmp_path)
        write_product(world.folder, xml=product_xml().replace('MV-0705', 'unknown'))

        result = world.draft.describe(DEVICE)

        assert result['mask'] is None
        assert result['read_support']['supported'] is False

    def test_without_a_reading_the_preview_has_the_defaults_as_basis(self, world):
        result = world.draft.describe(DEVICE)

        assert result['basis'] == 'manufacturer_defaults'
        assert result['plan']['comparison_basis'] == 'manufacturer_defaults'
        assert result['device_values_known'] is False
        assert result['device_profile'] is None
        assert result['reading'] == {'available': False, 'captured_at': None, 'complete': False}

    def test_the_plan_is_never_ready_and_never_written(self, world):
        plan = world.draft.describe(DEVICE)['plan']

        assert plan['download_ready'] is False
        assert plan['written'] is False
        assert plan['restoration'] is None
        assert len(plan['steps']) == 4
        assert all(translated(step) for step in plan['steps'])

    def test_a_device_without_product_data_is_refused(self, world):
        with_device(world, product_source='identity')

        with refused(ConfigurationError):
            world.draft.describe(DEVICE)

    def test_an_unknown_device_is_not_found(self, world):
        with pytest.raises(KeyError):
            world.draft.describe(OTHER)


class TestDescribeReading:
    def test_a_complete_reading_is_the_basis_of_the_values(self, world):
        world.read(mode=1, delay=9)

        result = world.draft.describe(DEVICE)

        assert result['basis'] == 'device_snapshot'
        assert result['plan']['comparison_basis'] == 'device_snapshot'
        assert result['device_values_known'] is True
        assert {key: row['device_value'] for key, row in rows(result).items()} == {MODE: '1', DELAY: '9'}
        assert {row['value_source'] for row in result['parameters']} == {'device'}

    def test_the_reading_is_described(self, world):
        world.read(finished='2026-11-06T22:48:22+00:00')

        reading = world.draft.describe(DEVICE)['reading']

        assert reading['available'] is True
        assert reading['complete'] is True
        assert reading['captured_at'] == '2026-11-06T22:48:22+00:00'
        assert reading['visibility_reliable'] is True
        assert reading['decoded_count'] == 2
        assert reading['reference_count'] == 2
        assert reading['coverage_complete'] is True
        assert reading['unread_segments'] == []
        assert reading['unknown'] == []
        assert 'error' not in reading

    def test_the_device_profile_belongs_to_the_device(self, world):
        world.read()

        profile = world.draft.describe(DEVICE)['device_profile']

        assert (profile['device_id'], profile['address']) == (DEVICE, ADDRESS)
        assert profile['write_authorized'] is False

    def test_the_values_of_a_reading_change_the_fingerprint(self, world):
        plain = world.fingerprint()
        world.read(mode=1)
        first = world.fingerprint()
        world.read(mode=0)

        assert len({plain, first, world.fingerprint()}) == 3

    def test_the_same_reading_gives_the_same_fingerprint_after_a_restart(self, world):
        world.read()
        before = world.fingerprint()

        assert world.restart().describe(DEVICE)['fingerprint'] == before

    def test_the_fingerprint_depends_on_the_decoder_and_the_image_version(self, world, monkeypatch):
        world.read()
        before = world.fingerprint()
        monkeypatch.setattr('knxplain.configuration.service.DECODER_VERSION', 'other-decoder')
        decoder = world.fingerprint()
        monkeypatch.undo()
        monkeypatch.setattr('knxplain.configuration.service.IMAGE_VERSION', 'other-image')

        assert len({before, decoder, world.fingerprint()}) == 3

    def test_a_reading_with_an_unknown_value_is_incomplete_and_the_basis_is_mixed(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.read()

        result = world.draft.describe(DEVICE)

        assert result['reading']['available'] is True
        assert result['reading']['complete'] is False
        assert result['device_values_known'] is False
        assert [row['id'] for row in result['reading']['unknown']] == [DOWNLOAD]
        assert (result['basis'], result['plan']['comparison_basis']) == ('mixed', 'manufacturer_defaults')

    def test_a_damaged_stored_reading_is_reported_and_the_preview_still_works(self, world):
        world.read()
        world.draft.profile_path(DEVICE).write_text('{broken')

        result = world.draft.describe(DEVICE)

        assert result['reading']['available'] is False
        assert translated(result['reading']['error'])
        assert result['reading']['error'] in result['plan']['warnings']
        assert result['basis'] == 'manufacturer_defaults'
        assert isinstance(result['reading']['error'].values['error'], ValueError)

    def test_a_reading_of_another_product_file_is_reported(self, world):
        world.read()
        write_product(world.folder, xml=product_xml() + '<!-- changed -->')

        result = world.draft.describe(DEVICE)

        assert result['reading']['available'] is False
        assert translated(result['reading']['error'])
        assert isinstance(result['reading']['error'].values['error'], ValueError)
        assert result['basis'] == 'manufacturer_defaults'

    def test_a_damaged_reading_still_changes_the_fingerprint(self, world):
        plain = world.fingerprint()
        world.read()
        write_product(world.folder, xml=product_xml() + '<!-- changed -->')

        assert world.draft.describe(DEVICE)['fingerprint'] != world.draft._catalog(DEVICE)[3]
        assert world.fingerprint() != plain

    def test_without_a_profile_folder_no_reading_is_looked_for(self, world):
        world.read()

        result = ConfigurationDraft(lambda: world.model, [world.folder]).describe(DEVICE)

        assert result['reading'] == {'available': False, 'captured_at': None, 'complete': False}

    def test_the_restoration_inventory_comes_from_the_image_module(self, world, monkeypatch):
        calls = []

        def inventory(app, snapshot, **options):
            calls.append((app.id, snapshot['address'], options['address'], options['product_sha256'],
                          sorted(options['decoded']['values'])))
            return {'restore_ready': True}

        monkeypatch.setattr('knxplain.configuration.service.inventory', inventory)
        world.read()

        result = world.draft.describe(DEVICE)

        assert result['reading']['restoration'] == {'restore_ready': True}
        assert result['plan']['restoration'] == {'restore_ready': True}
        checksum = hashlib.sha256(world.product.read_bytes()).hexdigest()
        assert calls == [(APP, ADDRESS, ADDRESS, checksum, [MODE, DELAY])]

    def test_a_failing_inventory_is_reported_as_a_restoration_without_readiness(self, world):
        world.read(links=[[1, '1/1/1']])

        restoration = world.draft.describe(DEVICE)['reading']['restoration']

        assert restoration['restore_ready'] is False
        assert restoration['download_ready'] is False
        assert restoration['error'] not in ('', 'None')

    def test_a_translated_refusal_of_the_inventory_keeps_its_translation(self, world, monkeypatch):
        def refuse(*args, **kwargs):
            raise ValueError(t('Reading aborted.'))
        world.read()
        monkeypatch.setattr(service, 'inventory', refuse)

        restoration = world.draft.describe(DEVICE)['reading']['restoration']

        assert translated(restoration['error'])


class TestDescribeDraft:
    def test_a_saved_draft_is_the_proposal(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        result = world.draft.describe(DEVICE)

        assert result['proposals'] == {MODE: '1'}
        assert result['pending_address_proposal'] is None

    def test_values_that_are_given_replace_the_saved_draft(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert world.draft.describe(DEVICE, {})['proposals'] == {}

    @pytest.mark.parametrize('flag', ['readdress_pending', 'review_required'])
    def test_a_retained_draft_is_no_active_proposal_but_is_shown(self, world, flag):
        world.preset({DEVICE: pending_entry(**{flag: True})})

        result = world.draft.describe(DEVICE)

        assert result['proposals'] == {}
        assert result['pending_address_proposal'] == pending_entry(**{flag: True})
        assert result['plan']['edits'] == []

    @pytest.mark.parametrize('flag', ['readdress_pending', 'review_required'])
    def test_a_retained_draft_adds_a_blocker(self, world, flag):
        plain = world.draft.describe(DEVICE)
        world.preset({DEVICE: pending_entry(**{flag: True})})

        assert len(world.draft.describe(DEVICE)['plan']['blockers']) == len(plain['plan']['blockers']) + 1

    def test_a_draft_with_other_flags_is_an_active_proposal(self, world):
        fingerprint = world.fingerprint()
        world.preset({DEVICE: {**pending_entry(readdress_pending=False, review_required=False),
                               'fingerprint': fingerprint}})

        result = world.draft.describe(DEVICE)

        assert result['proposals'] == {MODE: '1'}
        assert result['pending_address_proposal'] is None

    def test_a_draft_of_another_state_of_the_project_is_refused(self, world):
        world.preset({DEVICE: pending_entry()})

        with refused(ConfigurationError):
            world.draft.describe(DEVICE)

    def test_the_stale_fingerprint_of_a_draft_is_not_checked_for_given_values(self, world):
        world.preset({DEVICE: pending_entry()})

        assert world.draft.describe(DEVICE, {MODE: '1'})['proposals'] == {MODE: '1'}

    def test_the_download_options_of_the_draft_are_used_without_given_values(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.draft.save(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '1'})

        assert world.draft.describe(DEVICE)['download_options'] == {DOWNLOAD: '1'}

    def test_the_download_options_of_the_draft_are_dropped_when_values_are_given(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.draft.save(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '1'})

        assert world.draft.describe(DEVICE, {})['download_options'] == {}

    def test_given_download_options_win_over_the_saved_ones(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.draft.save(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '1'})

        result = world.draft.describe(DEVICE, None, None, {DOWNLOAD: '0'})

        assert result['download_options'] == {DOWNLOAD: '0'}

    def test_a_retained_draft_gives_no_download_options(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.preset({DEVICE: {**pending_entry(review_required=True), 'download_options': {DOWNLOAD: '1'}}})

        assert world.draft.describe(DEVICE)['download_options'] == {}

    def test_the_download_options_are_copied(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        options = {DOWNLOAD: '1'}

        result = world.draft.describe(DEVICE, {}, None, options)
        result['download_options']['x'] = 'y'

        assert options == {DOWNLOAD: '1'}

    def test_the_download_fields_are_listed_and_not_among_the_parameters(self, world):
        write_product(world.folder, xml=product_xml(selector=True))

        result = world.draft.describe(DEVICE, {}, None, {DOWNLOAD: '1'})

        assert [(f['id'], f['value']) for f in result['download_option_fields']] == [(DOWNLOAD, '1')]
        assert DOWNLOAD not in rows(result)

    def test_a_download_decision_among_the_parameter_changes_is_refused(self, world):
        write_product(world.folder, xml=product_xml(selector=True))

        with refused(ConfigurationError):
            world.draft.describe(DEVICE, {DOWNLOAD: '1'})

    def test_an_invalid_download_option_is_refused(self, world):
        write_product(world.folder, xml=product_xml(selector=True))

        with refused():
            world.draft.describe(DEVICE, {}, None, {DOWNLOAD: '7'})


class TestDescribeFingerprintCheck:
    def test_the_current_fingerprint_is_accepted(self, world):
        assert world.draft.describe(DEVICE, {}, world.fingerprint())['device'] == DEVICE

    def test_another_fingerprint_is_refused(self, world):
        with refused(ConfigurationError):
            world.draft.describe(DEVICE, {}, '0' * 64)

    def test_the_fingerprint_of_the_catalog_is_refused_once_a_reading_exists(self, world):
        before = world.fingerprint()
        world.read()

        with refused(ConfigurationError):
            world.draft.describe(DEVICE, {}, before)

    def test_an_empty_fingerprint_is_no_fingerprint_that_is_skipped(self, world):
        with refused(ConfigurationError):
            world.draft.describe(DEVICE, {}, '')


class TestDescribeValues:
    def test_a_changed_value_is_an_edit_against_the_device_value(self, world):
        world.read(mode=1, delay=9)

        plan = world.draft.describe(DEVICE, {DELAY: '20'})['plan']

        assert plan['edits'] == [{'id': DELAY, 'label': plan['edits'][0]['label'], 'device_value': '9',
                                  'default': '5', 'requested': '20', 'local': False, 'written': True}]

    def test_the_label_names_the_group_and_the_text_of_the_parameter(self, world):
        result = world.draft.describe(DEVICE, {MODE: '1'})

        assert result['plan']['edits'][0]['label'] == f"{rows(result)[MODE]['group']} › Mode"

    def test_without_a_reading_the_device_value_of_an_edit_is_unknown(self, world):
        edit = world.draft.describe(DEVICE, {MODE: '1'})['plan']['edits'][0]

        assert edit['device_value'] is None
        assert edit['requested'] == '1'

    def test_every_value_is_an_edit_in_the_given_order(self, world):
        result = world.draft.describe(DEVICE, {MODE: '1', DELAY: '7'})

        assert [edit['id'] for edit in result['plan']['edits']] == [MODE, DELAY]

    def test_the_parameter_rows_show_the_requested_values(self, world):
        result = world.draft.describe(DEVICE, {MODE: '1', DELAY: '7'})

        assert {key: row['value'] for key, row in rows(result).items()} == {MODE: '1', DELAY: '7'}
        assert rows(result)[MODE]['proposed'] is True

    def test_a_parameter_the_value_hides_is_not_listed(self, world):
        assert list(rows(world.draft.describe(DEVICE))) == [MODE]

    def test_a_parameter_without_a_reading_comes_from_the_manufacturer_default(self, world):
        assert rows(world.draft.describe(DEVICE))[MODE]['value_source'] == 'manufacturer_default'

    def test_the_value_source_of_a_value_that_the_device_does_not_hold_is_the_default(self, world):
        write_product(world.folder, xml=product_xml(loose=True))
        world.read(mode=0)

        result = world.draft.describe(DEVICE)

        assert rows(result)[LOOSE]['value_source'] == 'manufacturer_default'
        assert rows(result)[MODE]['value_source'] == 'device'

    def test_a_value_for_an_unknown_parameter_is_refused(self, world):
        with refused():
            world.draft.describe(DEVICE, {'unknown': '1'})

    def test_a_value_for_a_hidden_parameter_is_refused(self, world):
        with refused():
            world.draft.describe(DEVICE, {DELAY: '7'})

    def test_a_value_outside_the_range_is_refused(self, world):
        with refused():
            world.draft.describe(DEVICE, {MODE: '1', DELAY: '256'})

    def test_1024_values_are_checked_like_any(self, world):
        values = {f'k{n}': '1' for n in range(1024)}

        with pytest.raises(ValueError) as caught:
            world.draft.describe(DEVICE, values)

        assert not isinstance(caught.value, ConfigurationError)

    def test_more_than_1024_values_are_refused_at_once(self, world):
        values = {f'k{n}': '1' for n in range(1025)}

        with refused(ConfigurationError):
            world.draft.describe(DEVICE, values)

    def test_a_parameter_without_device_memory_is_an_edit_that_is_not_written(self, world):
        write_product(world.folder, xml=product_xml(loose=True))

        edit = world.draft.describe(DEVICE, {LOOSE: '1'})['plan']['edits'][0]

        assert (edit['local'], edit['written']) == (False, False)

    def test_a_text_without_device_memory_is_a_local_edit(self, world):
        write_product(world.folder, xml=product_xml(loose='Text'))

        edit = world.draft.describe(DEVICE, {LOOSE: 'new'})['plan']['edits'][0]

        assert (edit['local'], edit['written']) == (True, False)


class TestDeviceActivation:
    @pytest.fixture
    def app(self, world):
        return Application.load(world.product, APP)

    def test_without_a_reading_the_known_values_decide(self, app):
        result = device_activation(app, {MODE: '0'}, None)

        assert result.numbers == {1: True, 2: False}
        assert result.sources == {1: 'device', 2: 'device'}

    def test_without_values_and_reading_nothing_is_decided(self, app):
        assert device_activation(app, {}, None).numbers == {1: None, 2: None}

    def test_the_links_of_a_reading_are_evidence(self, app):
        record = {'snapshot': {'tables': {'links': [[2, '1/1/1']]}}}

        result = device_activation(app, {}, record)

        assert result.numbers == {1: False, 2: True}
        assert result.sources == {1: 'link', 2: 'link'}

    def test_the_first_field_of_a_link_is_the_object_number(self, app):
        record = {'snapshot': {'tables': {'links': [['1/1/1', 2]]}}}

        assert device_activation(app, {}, record).numbers == {1: None, 2: None}

    def test_a_link_against_a_value_is_a_conflict(self, app):
        record = {'snapshot': {'tables': {'links': [[2, '1/1/1']]}}}

        result = device_activation(app, {MODE: '0'}, record)

        assert result.numbers == {1: True, 2: None}
        assert list(result.conflicts) == [2]

    @pytest.mark.parametrize('snapshot', ['{}', '{"tables": null}', '{"tables": {}}', '{"tables": {"links": []}}'])
    def test_a_reading_without_links_gives_no_evidence(self, app, snapshot):
        record = {'snapshot': json.loads(snapshot)}

        assert device_activation(app, {}, record).numbers == {1: None, 2: None}


class TestDescribeObjects:
    def test_every_object_reference_is_a_row_in_the_order_of_the_numbers(self, world):
        result = world.draft.describe(DEVICE)

        assert [(row['id'], row['number'], row['text']) for row in result['functions']] == [
            (f'{APP}_O-1_R-1', 1, 'Object 1'), (f'{APP}_O-2_R-1', 2, 'Object 2')]

    def test_a_row_names_the_direction_of_the_object(self, world):
        row = world.draft.describe(DEVICE)['functions'][0]

        assert (row['sends'], row['receives']) == (False, True)
        assert (row['function'], row['dpts']) == ('', [])

    def test_without_a_reading_the_activation_is_open(self, world):
        states = [row['activation'] for row in world.draft.describe(DEVICE)['functions']]

        assert states == [{'state': None, 'source': None}] * 2

    def test_the_values_of_a_reading_decide_the_activation(self, world):
        world.read(mode=1)

        states = [row['activation'] for row in world.draft.describe(DEVICE)['functions']]

        assert states == [{'state': False, 'source': 'device'}, {'state': True, 'source': 'device'}]

    def test_the_template_marks_the_objects_the_values_activate(self, world):
        world.read(mode=1)

        rows_of_draft = world.draft.describe(DEVICE, {MODE: '0'})['functions']
        active = {row['number']: row['template_active'] for row in rows_of_draft}

        assert active == {1: True, 2: False}

    def test_the_objects_a_change_adds_and_removes_are_listed(self, world):
        world.read(mode=0)

        plan = world.draft.describe(DEVICE, {MODE: '1'})['plan']

        assert plan['template_added'] == [f'{APP}_O-2_R-1']
        assert plan['template_removed'] == [f'{APP}_O-1_R-1']

    def test_an_unchanged_draft_adds_and_removes_nothing(self, world):
        world.read(mode=0)

        plan = world.draft.describe(DEVICE, {MODE: '0'})['plan']

        assert (plan['template_added'], plan['template_removed']) == ([], [])

    def test_a_linked_object_the_draft_deactivates_is_a_link_impact(self, world):
        result = world.draft.describe(DEVICE, {MODE: '1'})

        assert result['plan']['link_impacts'] == [{
            'object_number': 1, 'label': world.model.objects[f'{DEVICE}/O-1_R-1'].label, 'addresses': ['1/1/1'],
            'reason': result['plan']['link_impacts'][0]['reason']}]
        assert translated(result['plan']['link_impacts'][0]['reason'])

    def test_a_link_impact_blocks_the_download(self, world):
        plain = world.draft.describe(DEVICE, {MODE: '0'})
        impact = world.draft.describe(DEVICE, {MODE: '1'})

        assert len(impact['plan']['blockers']) == len(plain['plan']['blockers']) + 1

    def test_a_linked_object_that_stays_active_is_no_impact(self, world):
        assert world.draft.describe(DEVICE, {MODE: '0'})['plan']['link_impacts'] == []

    def test_an_inactive_object_without_links_is_no_impact(self, world):
        assert world.draft.describe(DEVICE)['plan']['link_impacts'] == []

    def test_the_link_draft_counts_for_the_impacts(self, world):
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/2'))

        impacts = world.draft.describe(DEVICE)['plan']['link_impacts']

        assert [(i['object_number'], i['addresses']) for i in impacts] == [(2, ['1/1/2'])]

    def test_the_links_of_another_device_are_no_impact(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.use(linked(world.raw, 2, '1/1/2', OTHER))

        assert world.draft.describe(DEVICE)['plan']['link_impacts'] == []

    def test_a_link_to_the_object_of_another_device_with_the_same_number_is_no_impact(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER), links=())
        world.use(linked(world.raw, 1, '1/1/2', OTHER))

        assert world.draft.describe(DEVICE, {MODE: '1'})['plan']['link_impacts'] == []

    def test_the_addresses_of_an_impact_are_a_list_of_the_links_of_the_object(self, world):
        world.effective = ProjectModel(linked(world.raw, 1, '1/1/2'))

        impact = world.draft.describe(DEVICE, {MODE: '1'})['plan']['link_impacts'][0]

        assert impact['addresses'] == ['1/1/1', '1/1/2']


class TestDescribePlan:
    def test_without_a_reading_the_plan_blocks_for_two_reasons(self, world):
        blockers = world.draft.describe(DEVICE)['plan']['blockers']

        assert len(blockers) == 2
        assert all(translated(text) for text in blockers)

    def test_with_a_complete_reading_the_plan_still_blocks_for_two_reasons(self, world):
        world.read(mode=0)

        plan = world.draft.describe(DEVICE)['plan']

        assert len(plan['blockers']) == 2
        assert len(plan['warnings']) == 1

    def test_a_reading_and_a_defaults_preview_warn_with_different_texts(self, world):
        defaults = world.draft.describe(DEVICE)['plan']
        world.read(mode=0)
        stored = world.draft.describe(DEVICE)['plan']

        assert defaults['warnings'] != stored['warnings']
        assert defaults['blockers'][1] != stored['blockers'][1]
        assert defaults['blockers'][0] == stored['blockers'][0]

    def test_all_warnings_are_translated(self, world):
        world.read()

        assert all(translated(text) for text in world.draft.describe(DEVICE)['plan']['warnings'])

    def test_a_conflict_of_the_activation_is_a_warning_and_listed(self, world):
        world.read(mode=1, links=[[1, '1/1/1']])

        plan = world.draft.describe(DEVICE)['plan']

        assert [row['object_number'] for row in plan['activation_conflicts']] == [1]
        assert translated(plan['activation_conflicts'][0]['reason'])
        assert plan['warnings'][-1] == plan['activation_conflicts'][0]['reason']
        assert len(plan['warnings']) == 2

    def test_the_activation_of_a_conflict_stays_open_with_its_source(self, world):
        world.read(mode=1, links=[[1, '1/1/1']])

        first = world.draft.describe(DEVICE)['functions'][0]

        assert first['activation'] == {'state': None, 'source': 'conflict'}

    def test_the_links_of_a_damaged_reading_are_no_evidence(self, world):
        world.read(mode=1, links=[[1, '1/1/1']])
        write_product(world.folder, xml=product_xml() + '<!-- changed -->')

        assert world.draft.describe(DEVICE)['plan']['activation_conflicts'] == []

    def test_the_notes_of_the_calculations_follow_the_warnings(self, world, monkeypatch):
        monkeypatch.setattr('knxplain.configuration.service.script_notes', lambda app: ['first note', 'second note'])

        warnings = world.draft.describe(DEVICE)['plan']['warnings']

        assert warnings[-2:] == ['first note', 'second note']
        assert len(warnings) == 3

    def test_the_notes_of_the_calculations_come_from_the_application(self, world, monkeypatch):
        seen = []
        monkeypatch.setattr('knxplain.configuration.service.script_notes', lambda app: seen.append(app.id) or [])

        world.draft.describe(DEVICE)

        assert seen == [APP]

    def test_the_flag_changes_of_the_project_are_shown(self, world):
        changed = f'{DEVICE}/O-1_R-1'
        raw = world.raw
        before = dict(raw['communication_objects'][changed]['flags'], read=True)
        raw['knxplain'] = {'settings': {'communication_flag_changes': {changed: before}}}
        world.use(raw)

        flags = world.draft.describe(DEVICE)['flag_changes']

        assert flags == {changed: {'before': before, 'requested': raw['communication_objects'][changed]['flags']}}

    def test_without_flag_changes_there_are_none(self, world):
        assert world.draft.describe(DEVICE)['flag_changes'] == {}

    def test_a_link_draft_is_marked(self, world):
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/2'))

        assert world.draft.describe(DEVICE)['link_draft'] is True

    def test_the_same_links_are_no_link_draft(self, world):
        world.effective = ProjectModel(world.raw)

        assert world.draft.describe(DEVICE)['link_draft'] is False

    def test_stale_links_are_a_link_draft_and_listed(self, world):
        world.stale = True
        world.read(links=[[1, '1/1/1'], [2, '1/1/9']])

        result = world.draft.describe(DEVICE)

        assert result['link_draft'] is True
        assert result['stale_links'] == [[2, '1/1/9']]

    def test_the_links_of_other_devices_do_not_make_a_link_draft(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.effective = ProjectModel(linked(world.raw, 1, '1/1/9', OTHER))

        assert world.draft.describe(DEVICE)['link_draft'] is False


def draft_file(**changes):
    """The text of a draft file; `changes` replace the top level fields."""
    entry = {'fingerprint': 'f' * 64, 'parameters': {MODE: '1'}}
    return json.dumps({'format': 'knxplain-configuration-draft', 'version': 2, 'devices': {DEVICE: entry}, **changes})


def entry_file(**entry):
    return draft_file(devices={DEVICE: {'fingerprint': 'f' * 64, 'parameters': {MODE: '1'}, **entry}})


class TestDraftFile:
    def test_a_missing_file_gives_an_empty_draft(self, world):
        assert world.draft.entries() == {}

    def test_a_valid_file_is_loaded_with_all_its_fields(self, world):
        world.path.write_text(entry_file(saved_at='2026-01-01T00:00:00+00:00', download_options={DOWNLOAD: '1'},
                                         reading_sha256='abc'))

        assert world.restart().entries() == {DEVICE: {
            'fingerprint': 'f' * 64, 'parameters': {MODE: '1'}, 'saved_at': '2026-01-01T00:00:00+00:00',
            'download_options': {DOWNLOAD: '1'}, 'reading_sha256': 'abc'}}

    def test_a_draft_without_parameters_but_with_options_is_valid(self, world):
        world.path.write_text(entry_file(parameters={}, download_options={DOWNLOAD: '1'}))

        assert world.restart().entries()[DEVICE]['parameters'] == {}

    def test_a_file_without_a_draft_for_a_device_of_the_project_is_still_loaded(self, world):
        world.path.write_text(draft_file(devices={OTHER: {'fingerprint': 'f', 'parameters': {}}}))

        assert list(world.restart().entries()) == [OTHER]

    @pytest.mark.parametrize('text', [
        '{broken', '[]', '"text"', 'null', '{}',
        json.dumps({'format': 'other', 'version': 2, 'devices': {}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2, 'devices': []}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2, 'devices': {ADDRESS: {}}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2, 'devices': {DEVICE: []}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2, 'devices': {DEVICE: {}}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2,
                    'devices': {DEVICE: {'fingerprint': 5, 'parameters': {}}}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2,
                    'devices': {DEVICE: {'fingerprint': 'f'}}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2,
                    'devices': {DEVICE: {'fingerprint': 'f', 'parameters': []}}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2,
                    'devices': {DEVICE: {'fingerprint': 'f', 'parameters': {MODE: 1}}}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2,
                    'devices': {DEVICE: {'fingerprint': 'f', 'parameters': {}, 'download_options': []}}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 2,
                    'devices': {DEVICE: {'fingerprint': 'f', 'parameters': {}, 'download_options': {DOWNLOAD: 1}}}}),
    ])
    def test_a_file_of_an_unknown_format_is_kept_aside_and_the_draft_starts_empty(self, world, text):
        world.path.write_text(text)

        draft = world.restart()

        backups = list(world.tmp_path.glob('configuration-draft.json.broken-*'))
        assert draft.entries() == {}
        assert not world.path.exists()
        assert [backup.read_text() for backup in backups] == [text]
        assert re.fullmatch(r'configuration-draft\.json\.broken-[0-9a-f]{8}', backups[0].name)

    def test_the_backup_is_logged_with_its_place(self, world, caplog):
        world.path.write_text('{broken')

        with caplog.at_level(logging.ERROR, logger='knxplain'):
            world.restart()

        [record] = caplog.records
        backup = next(world.tmp_path.glob('configuration-draft.json.broken-*'))
        assert record.name == 'knxplain'
        assert str(backup) in record.getMessage()
        assert record.exc_info is not None

    def test_a_second_broken_file_gets_another_backup_name(self, world):
        for _ in range(2):
            world.path.write_text('{broken')
            world.restart()

        assert len(list(world.tmp_path.glob('configuration-draft.json.broken-*'))) == 2

    def test_a_directory_instead_of_the_file_is_kept_aside_too(self, world):
        world.path.mkdir()

        assert world.restart().entries() == {}
        assert not world.path.exists()

    @pytest.mark.parametrize('text', [
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 1, 'devices': {}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': 3, 'devices': {}}),
        json.dumps({'format': 'knxplain-configuration-draft', 'version': '2', 'devices': {}}),
        json.dumps({'devices': {}}),
    ])
    def test_a_file_of_an_unsupported_version_stops_the_start_and_stays(self, world, text):
        world.path.write_text(text)

        with refused(UnsupportedArtifact):
            world.restart()

        assert world.path.read_text() == text
        assert list(world.tmp_path.glob('*.broken-*')) == []

    def test_a_draft_without_a_file_path_is_kept_in_memory_only(self, world):
        draft = ConfigurationDraft(lambda: world.model, [world.folder])

        draft.save(DEVICE, {MODE: '1'}, draft.describe(DEVICE)['fingerprint'])

        assert list(draft.entries()) == [DEVICE]
        assert not world.path.exists()


class TestSave:
    def test_the_draft_is_stored_with_its_fingerprint_values_and_time(self, world):
        fingerprint = world.fingerprint()

        world.draft.save(DEVICE, {MODE: '1'}, fingerprint)

        entry = world.stored()['devices'][DEVICE]
        assert set(entry) == {'fingerprint', 'parameters', 'reading_sha256', 'saved_at'}
        assert (entry['fingerprint'], entry['parameters']) == (fingerprint, {MODE: '1'})

    def test_the_file_has_its_format_and_version(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        stored = world.stored()

        assert (stored['format'], stored['version']) == ('knxplain-configuration-draft', 2)
        assert list(stored['devices']) == [DEVICE]

    def test_the_time_of_the_save_is_utc_to_the_second(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        saved_at = world.stored()['devices'][DEVICE]['saved_at']

        moment = datetime.fromisoformat(saved_at)
        assert moment.utcoffset() == timedelta(0)
        assert moment.microsecond == 0
        assert abs(datetime.now(timezone.utc) - moment) < timedelta(minutes=1)

    def test_without_a_reading_the_digest_of_the_reading_is_empty(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert world.stored()['devices'][DEVICE]['reading_sha256'] == ''

    def test_the_draft_is_bound_to_the_digest_of_the_stored_reading(self, world):
        world.read(mode=0)

        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        expected = hashlib.sha256(world.draft.reading_bytes(DEVICE)).hexdigest()
        assert world.stored()['devices'][DEVICE]['reading_sha256'] == expected

    def test_without_a_profile_folder_the_digest_of_the_reading_is_empty(self, world):
        draft = ConfigurationDraft(lambda: world.model, [world.folder], world.path)
        draft.profile_store = None

        draft.save(DEVICE, {MODE: '1'}, draft.describe(DEVICE)['fingerprint'])

        assert world.stored()['devices'][DEVICE]['reading_sha256'] == ''

    def test_the_result_is_the_preview_of_the_draft(self, world):
        result = world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert result['proposals'] == {MODE: '1'}
        assert result['plan']['edits'][0]['id'] == MODE

    def test_a_saved_draft_is_loaded_again_after_a_restart(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert world.restart().entries() == world.draft.entries()
        assert world.draft.describe(DEVICE)['proposals'] == {MODE: '1'}

    def test_the_values_are_copied(self, world):
        values = {MODE: '1'}
        world.draft.save(DEVICE, values, world.fingerprint())

        values[MODE] = '0'

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '1'}

    def test_a_save_replaces_the_draft_of_the_device_and_keeps_those_of_others(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.draft.save(OTHER, {MODE: '1'}, world.fingerprint(OTHER))
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.save(DEVICE, {MODE: '0'}, world.fingerprint())

        assert {key: entry['parameters'] for key, entry in world.draft.entries().items()} == {
            OTHER: {MODE: '1'}, DEVICE: {MODE: '0'}}

    def test_a_save_without_values_and_options_removes_the_draft(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.draft.save(OTHER, {MODE: '1'}, world.fingerprint(OTHER))
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.save(DEVICE, {}, world.fingerprint())

        assert list(world.draft.entries()) == [OTHER]
        assert list(world.stored()['devices']) == [OTHER]

    def test_a_save_without_values_of_a_device_without_draft_is_fine(self, world):
        world.draft.save(DEVICE, {}, world.fingerprint())

        assert world.draft.entries() == {}

    def test_download_options_are_stored_when_given(self, world):
        write_product(world.folder, xml=product_xml(selector=True))

        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint(), {DOWNLOAD: '1'})

        entry = world.stored()['devices'][DEVICE]
        assert entry['download_options'] == {DOWNLOAD: '1'}
        assert entry['parameters'] == {MODE: '1'}

    def test_download_options_alone_are_a_draft(self, world):
        write_product(world.folder, xml=product_xml(selector=True))

        world.draft.save(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '1'})

        assert world.draft.entries()[DEVICE]['parameters'] == {}
        assert world.draft.entries()[DEVICE]['download_options'] == {DOWNLOAD: '1'}

    def test_without_download_options_the_entry_has_none(self, world):
        write_product(world.folder, xml=product_xml(selector=True))

        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint(), {})

        assert 'download_options' not in world.draft.entries()[DEVICE]

    def test_the_download_options_are_copied(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        options = {DOWNLOAD: '1'}
        world.draft.save(DEVICE, {}, world.fingerprint(), options)

        options[DOWNLOAD] = '0'

        assert world.draft.entries()[DEVICE]['download_options'] == {DOWNLOAD: '1'}

    def test_another_fingerprint_stores_nothing(self, world):
        with refused(ConfigurationError):
            world.draft.save(DEVICE, {MODE: '1'}, '0' * 64)

        assert world.draft.entries() == {}
        assert not world.path.exists()

    def test_an_invalid_value_stores_nothing(self, world):
        with refused():
            world.draft.save(DEVICE, {DELAY: '7'}, world.fingerprint())

        assert world.draft.entries() == {}

    def test_a_draft_that_waits_for_the_new_address_is_never_replaced(self, world):
        world.preset({DEVICE: pending_entry(readdress_pending=True)})

        with refused(ConfigurationError):
            world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert world.draft.entries() == {DEVICE: pending_entry(readdress_pending=True)}

    def test_a_draft_that_waits_for_review_is_never_replaced(self, world):
        world.preset({DEVICE: pending_entry(review_required=True)})

        with refused(ConfigurationError):
            world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert world.draft.entries() == {DEVICE: pending_entry(review_required=True)}

    def test_a_retained_draft_of_another_device_does_not_matter(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.preset({OTHER: pending_entry(review_required=True)})

        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert set(world.draft.entries()) == {DEVICE, OTHER}

    def test_the_folder_of_the_draft_file_is_created(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE,))
        world.path = tmp_path / 'deep' / 'folder' / 'draft.json'
        world.restart()

        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert world.path.exists()

    def test_no_temporary_file_stays(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        assert sorted(path.name for path in world.tmp_path.iterdir() if path.suffix == '.tmp') == []

    def test_the_file_is_utf8_with_readable_text(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint(), {DOWNLOAD: '1'})

        assert world.path.read_text(encoding='utf-8').startswith('{\n')


class TestRemoveAndClear:
    def test_remove_drops_only_the_draft_of_the_device(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.draft.save(OTHER, {MODE: '1'}, world.fingerprint(OTHER))
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.remove(DEVICE)

        assert list(world.draft.entries()) == [OTHER]
        assert list(world.stored()['devices']) == [OTHER]

    def test_removing_a_device_without_a_draft_is_fine(self, world):
        world.draft.remove(DEVICE)

        assert world.draft.entries() == {}

    def test_an_address_instead_of_a_device_id_is_refused(self, world):
        with refused():
            world.draft.remove(ADDRESS)

    def test_clear_drops_every_draft(self, tmp_path):
        world = World(tmp_path, devices=(DEVICE, OTHER))
        world.draft.save(OTHER, {MODE: '1'}, world.fingerprint(OTHER))
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.clear()

        assert world.draft.entries() == {}
        assert world.stored()['devices'] == {}

    def test_a_cleared_draft_stays_empty_after_a_restart(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())
        world.draft.clear()

        assert world.restart().entries() == {}


class TestEntries:
    def test_the_entries_are_a_copy(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.entries()[DEVICE]['parameters'][MODE] = '0'
        world.draft.entries().clear()

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '1'}

    def test_a_reload_takes_over_a_draft_that_another_service_stored(self, world):
        other = World(world.tmp_path / 'same').restart()
        other.path = world.path
        service = ConfigurationDraft(lambda: world.model, [world.folder], world.path)
        service.save(DEVICE, {MODE: '1'}, service.describe(DEVICE)['fingerprint'])
        assert world.draft.entries() == {}

        world.draft.reload()

        assert list(world.draft.entries()) == [DEVICE]

    def test_a_reload_forgets_what_the_file_no_longer_holds(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())
        world.path.unlink()

        world.draft.reload()

        assert world.draft.entries() == {}

    def test_a_reload_keeps_the_profile_folder_and_the_link_draft(self, world):
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/2'))
        world.read(mode=0)
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.reload()

        assert world.draft.describe(DEVICE)['link_draft'] is True
        assert world.draft.describe(DEVICE)['reading']['available'] is True


THIRD = 'c' * 32


@pytest.fixture
def trio(tmp_path):
    """Three actuators; the first one has the link of the project."""
    return World(tmp_path, devices=(DEVICE, OTHER, THIRD))


class TestPlans:
    def test_without_drafts_there_are_no_plans(self, world):
        assert world.draft.plans() == []

    def test_a_saved_draft_is_a_plan_with_its_time(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        plans = world.draft.plans()

        assert [plan['device'] for plan in plans] == [DEVICE]
        assert plans[0]['saved_at'] == world.draft.entries()[DEVICE]['saved_at']
        assert plans[0]['proposals'] == {MODE: '1'}
        assert plans[0]['plan']['edits'][0]['id'] == MODE

    def test_a_device_with_a_link_draft_is_a_plan_without_a_time(self, world):
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/2'))

        plans = world.draft.plans()

        assert [(plan['device'], plan['saved_at'], plan['link_draft']) for plan in plans] == [(DEVICE, None, True)]

    def test_saved_drafts_come_first_then_the_link_drafts_in_order_of_the_ids(self, trio):
        trio.draft.save(OTHER, {MODE: '1'}, trio.fingerprint(OTHER))
        raw = linked(linked(trio.raw, 2, '1/1/8', THIRD), 2, '1/1/9', DEVICE)
        trio.effective = ProjectModel(raw)

        assert [plan['device'] for plan in trio.draft.plans()] == [OTHER, DEVICE, THIRD]

    def test_a_device_with_a_draft_and_a_link_draft_is_listed_once(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/2'))

        assert [plan['device'] for plan in world.draft.plans()] == [DEVICE]

    def test_a_draft_that_cannot_be_described_is_a_plan_with_its_reason(self, world):
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {MODE: '1'}}})

        plans = world.draft.plans()

        assert plans == [{'device': DEVICE, 'name': f'Actuator {ADDRESS}', 'plan': {
            'download_ready': False, 'written': False, 'edits': [], 'blockers': [plans[0]['plan']['blockers'][0]]}}]
        assert plans[0]['plan']['blockers'][0]

    def test_the_reason_is_the_text_of_the_error(self, world):
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {MODE: '1'}}})
        with pytest.raises(ConfigurationError) as caught:
            world.draft.describe(DEVICE)

        assert world.draft.plans()[0]['plan']['blockers'] == [str(caught.value)]

    def test_a_draft_of_a_device_that_the_project_lacks_is_a_plan_without_a_name(self, world):
        world.preset({OTHER: {'fingerprint': 'f', 'parameters': {}}})

        plans = world.draft.plans()

        assert [(plan['device'], plan['name']) for plan in plans] == [(OTHER, '')]
        assert plans[0]['plan']['edits'] == []

    def test_a_failing_file_access_is_a_plan_with_its_reason(self, world, monkeypatch):
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {}}})

        def refuse(path):
            raise OSError('disk gone')

        monkeypatch.setattr('knxplain.configuration.service.file_hash', refuse)

        assert world.draft.plans()[0]['plan']['blockers'] == ['disk gone']

    def test_a_translated_reason_stays_translated(self, world, monkeypatch):
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {}}})

        def refuse(path):
            raise ValueError(t('Reading aborted.'))

        monkeypatch.setattr('knxplain.configuration.service.file_hash', refuse)

        (blocker,) = world.draft.plans()[0]['plan']['blockers']
        assert translated(blocker)


class TestSummary:
    def test_without_drafts_there_is_nothing(self, world):
        assert world.draft.summary() == []

    def test_a_draft_counts_the_edits_that_reach_the_device(self, world):
        world.draft.save(DEVICE, {MODE: '1', DELAY: '7'}, world.fingerprint())

        assert world.draft.summary() == [{'device': DEVICE, 'edits': 2,
                                          'saved_at': world.draft.entries()[DEVICE]['saved_at']}]

    def test_a_link_draft_has_no_edits_and_no_time(self, world):
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/2'))

        assert world.draft.summary() == [{'device': DEVICE, 'edits': 0, 'saved_at': None}]

    def test_the_link_drafts_follow_the_saved_drafts_in_order_of_the_ids(self, trio):
        trio.draft.save(OTHER, {MODE: '1'}, trio.fingerprint(OTHER))
        trio.effective = ProjectModel(linked(linked(trio.raw, 2, '1/1/8', THIRD), 2, '1/1/9', DEVICE))

        assert [row['device'] for row in trio.draft.summary()] == [OTHER, DEVICE, THIRD]

    def test_a_draft_with_download_options_only_has_no_edits(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.draft.save(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '1'})

        assert [row['edits'] for row in world.draft.summary()] == [0]

    def test_an_edit_that_stays_in_the_project_does_not_reach_the_device(self, world):
        write_product(world.folder, xml=product_xml(loose='Text'))
        world.draft.save(DEVICE, {LOOSE: 'new', MODE: '1'}, world.fingerprint())

        assert [row['edits'] for row in world.draft.summary()] == [1]

    def test_an_edit_of_a_parameter_without_device_memory_does_not_reach_the_device(self, world):
        write_product(world.folder, xml=product_xml(loose=True))
        world.draft.save(DEVICE, {LOOSE: '1', MODE: '1'}, world.fingerprint())

        assert [row['edits'] for row in world.draft.summary()] == [1]

    @pytest.mark.parametrize('flag', ['readdress_pending', 'review_required'])
    def test_a_retained_draft_has_no_edits(self, world, flag):
        world.preset({DEVICE: pending_entry(**{flag: True})})

        assert [(row['device'], row['edits']) for row in world.draft.summary()] == [(DEVICE, 0)]

    def test_a_draft_that_cannot_be_described_has_no_edits(self, world):
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {MODE: '1'}}})

        assert [(row['device'], row['edits']) for row in world.draft.summary()] == [(DEVICE, 0)]

    def test_a_draft_without_parameters_is_not_described(self, world, monkeypatch):
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {}}})
        monkeypatch.setattr(ConfigurationDraft, 'describe', lambda *args: pytest.fail('describe was called'))

        assert world.draft.summary() == [{'device': DEVICE, 'edits': 0, 'saved_at': None}]

    def test_a_failing_file_access_is_no_edit(self, world, monkeypatch):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        def refuse(path):
            raise OSError('disk gone')

        monkeypatch.setattr('knxplain.configuration.service.file_hash', refuse)

        assert [row['edits'] for row in world.draft.summary()] == [0]

    def test_a_dummy_device_never_needs_a_job_for_its_links(self, world):
        with_device(world, hardware_name='Dummy')
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/2'))

        assert world.draft.summary() == []

    def test_a_new_object_in_the_link_draft_marks_its_device(self, trio):
        raw = json.loads(json.dumps(trio.raw))
        raw['communication_objects'][f'{OTHER}/O-3_R-1'] = object_row(OTHER, 3)
        trio.effective = ProjectModel(raw)

        assert [row['device'] for row in trio.draft.summary()] == [OTHER]

    def test_an_unchanged_object_does_not_mark_its_device(self, world):
        world.effective = ProjectModel(json.loads(json.dumps(world.raw)))

        assert world.draft.summary() == []

    def test_the_devices_with_stale_links_need_a_job_after_a_new_start(self, trio):
        trio.stale = True
        trio.read(OTHER, links=[[1, '1/1/9']])

        assert [row['device'] for row in trio.draft.summary()] == [OTHER]

    def test_the_stale_links_do_not_count_without_a_new_start(self, trio):
        trio.read(OTHER, links=[[1, '1/1/9']])

        assert trio.draft.summary() == []

    def test_a_dummy_device_with_stale_links_needs_no_job(self, trio):
        trio.stale = True
        trio.read(OTHER, links=[[1, '1/1/9']])
        raw = json.loads(json.dumps(trio.raw))
        raw['devices'][OTHER]['hardware_name'] = 'Dummy'
        trio.use(raw)

        assert trio.draft.summary() == []


class TestResetToDefaults:
    def test_a_changed_value_goes_back_to_the_default_and_hides_what_depends_on_it(self, world):
        world.read(mode=1, delay=9)

        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '0'}

    def test_the_result_is_the_saved_preview(self, world):
        world.read(mode=1, delay=9)

        result = world.draft.reset_to_defaults(DEVICE)

        assert result['proposals'] == {MODE: '0'}
        assert result['fingerprint'] == world.draft.entries()[DEVICE]['fingerprint']

    def test_a_device_at_its_defaults_ends_the_draft(self, world):
        world.read(mode=0)
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries() == {}

    def test_without_a_reading_the_default_is_written_explicitly(self, world):
        world.draft.save(DEVICE, {MODE: '1', DELAY: '7'}, world.fingerprint())

        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '0'}

    def test_without_a_reading_and_a_draft_nothing_is_written(self, world):
        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries() == {}

    def test_a_default_that_shows_a_field_brings_its_default_too(self, world):
        world.read(mode=0, delay=9)
        world.draft.save(DEVICE, {MODE: '1', DELAY: '7'}, world.fingerprint())

        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries() == {}

    def test_a_value_the_device_already_holds_is_not_a_change(self, world):
        world.read(mode=1, delay=5)
        world.draft.save(DEVICE, {DELAY: '7'}, world.fingerprint())

        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '0'}

    def test_a_local_text_keeps_its_draft_value(self, world):
        write_product(world.folder, xml=product_xml(loose='Text'))
        world.read(mode=0)
        world.draft.save(DEVICE, {LOOSE: 'mine'}, world.fingerprint())

        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries()[DEVICE]['parameters'] == {LOOSE: 'mine'}

    def test_a_field_without_device_memory_keeps_its_draft_value(self, world):
        write_product(world.folder, xml=product_xml(loose=True))
        world.read(mode=0)
        world.draft.save(DEVICE, {LOOSE: '1'}, world.fingerprint())

        world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries()[DEVICE]['parameters'] == {LOOSE: '1'}

    def test_an_unknown_device_is_not_found(self, world):
        with pytest.raises(KeyError):
            world.draft.reset_to_defaults(OTHER)

    def test_a_device_without_product_data_is_refused(self, world):
        with_device(world, product_source='identity')

        with refused(ConfigurationError):
            world.draft.reset_to_defaults(DEVICE)

    def test_a_retained_draft_is_not_replaced(self, world):
        world.preset({DEVICE: pending_entry(review_required=True)})

        with refused(ConfigurationError):
            world.draft.reset_to_defaults(DEVICE)

        assert world.draft.entries() == {DEVICE: pending_entry(review_required=True)}


class TestReadTarget:
    def test_the_application_and_the_checksum_of_the_product_file_are_returned(self, world):
        app, checksum = world.draft.read_target(DEVICE, world.fingerprint())

        assert app.id == APP
        assert checksum == hashlib.sha256(world.product.read_bytes()).hexdigest()

    def test_another_fingerprint_is_refused(self, world):
        with refused(ConfigurationError):
            world.draft.read_target(DEVICE, '0' * 64)

    def test_another_version_cannot_be_read(self, world):
        with_device(world, application='M-0083_A-00B0-33-0B5E')

        with pytest.raises(ConfigurationError) as caught:
            world.draft.read_target(DEVICE, world.fingerprint())

        assert str(caught.value) not in ('', 'None')

    def test_an_unknown_device_is_not_found(self, world):
        with pytest.raises(KeyError):
            world.draft.read_target(OTHER, 'x')


def drafted(world, values, device_id=DEVICE, **reading):
    """A draft of `values` made against a first reading (mode 1 and delay 9 unless said otherwise)."""
    world.read(device_id, **reading)
    world.draft.save(device_id, values, world.fingerprint(device_id))


def renamed(world, name):
    raw = json.loads(json.dumps(world.raw))
    raw['devices'][DEVICE]['name'] = name
    world.use(raw)


class TestRebase:
    def test_a_draft_that_still_matches_stays_untouched(self, world):
        drafted(world, {MODE: '0'})
        before = world.path.stat().st_mtime_ns

        assert world.draft.rebase() == []

        assert list(world.draft.entries()) == [DEVICE]
        assert world.path.stat().st_mtime_ns == before
        assert world.draft.take_outcomes() == []

    def test_without_drafts_nothing_happens(self, world):
        assert world.draft.rebase() == []
        assert not world.path.exists()

    def test_a_draft_that_the_project_changed_is_dropped_with_a_note(self, world):
        drafted(world, {MODE: '0'})
        renamed(world, 'Another name')

        assert world.draft.rebase() == [f'config-{DEVICE}']

        assert world.draft.entries() == {}
        assert world.stored()['devices'] == {}
        [note] = world.draft.take_outcomes()
        assert note['kind'] == 'dropped'
        assert translated(note['text'])
        assert note['text'].values['label'] == 'Another name'

    def test_a_draft_that_the_product_file_changed_is_dropped(self, world):
        drafted(world, {MODE: '0'})
        write_product(world.folder, xml=product_xml() + '<!-- changed -->')

        assert world.draft.rebase() == [f'config-{DEVICE}']

    def test_the_note_of_a_dropped_draft_names_the_device_by_its_id_when_the_project_lacks_it(self, world):
        world.preset({OTHER: {'fingerprint': 'f', 'parameters': {}}})

        assert world.draft.rebase() == [f'config-{OTHER}']

        assert world.draft.take_outcomes()[0]['text'].values['label'] == OTHER

    def test_a_draft_without_a_digest_of_a_reading_is_dropped_even_when_the_reading_is_new(self, world):
        drafted(world, {MODE: '0'})
        entries = world.draft.entries()
        del entries[DEVICE]['reading_sha256']
        world.preset(entries)
        world.read(mode=0)

        assert world.draft.rebase() == [f'config-{DEVICE}']

    def test_a_draft_made_against_the_same_reading_is_dropped_when_it_no_longer_matches(self, world):
        drafted(world, {MODE: '0'})
        renamed(world, 'Another name')

        assert world.draft.rebase() == [f'config-{DEVICE}']

    def test_a_draft_that_lost_its_reading_is_dropped(self, world):
        drafted(world, {MODE: '0'})
        world.draft.profile_path(DEVICE).unlink()

        assert world.draft.rebase() == [f'config-{DEVICE}']

    def test_the_dropped_devices_are_named_in_the_order_of_the_drafts(self, trio):
        drafted(trio, {MODE: '0'}, OTHER)
        drafted(trio, {MODE: '0'}, DEVICE)
        drafted(trio, {MODE: '0'}, THIRD)
        raw = json.loads(json.dumps(trio.raw))
        for key in (THIRD, OTHER):
            raw['devices'][key]['name'] = 'changed'
        trio.use(raw)

        assert trio.draft.rebase() == [f'config-{OTHER}', f'config-{THIRD}']
        assert list(trio.draft.entries()) == [DEVICE]

    def test_the_other_drafts_are_kept_and_written(self, trio):
        drafted(trio, {MODE: '0'}, OTHER)
        drafted(trio, {MODE: '0'}, DEVICE)
        renamed(trio, 'changed')

        trio.draft.rebase()

        assert list(trio.draft.entries()) == [OTHER]
        assert list(trio.stored()['devices']) == [OTHER]


class TestRebaseOnANewReading:
    def test_a_value_the_device_now_holds_ends_the_draft_without_a_drop(self, world):
        drafted(world, {DELAY: '7'})
        world.read(mode=1, delay=7)

        assert world.draft.rebase() == []

        assert world.draft.entries() == {}
        assert world.stored()['devices'] == {}
        [note] = world.draft.take_outcomes()
        assert note['kind'] == 'fulfilled'
        assert translated(note['text'])
        assert note['text'].values == {'label': f'Actuator {ADDRESS}'}

    def test_a_value_the_device_does_not_hold_stays_against_the_new_reading(self, world):
        drafted(world, {DELAY: '7'})
        world.read(mode=1, delay=3)

        assert world.draft.rebase() == []

        entry = world.draft.entries()[DEVICE]
        assert entry['parameters'] == {DELAY: '7'}
        assert entry['reading_sha256'] == hashlib.sha256(world.draft.reading_bytes(DEVICE)).hexdigest()
        assert entry['fingerprint'] == world.fingerprint()
        edit = world.draft.describe(DEVICE)['plan']['edits'][0]
        assert (edit['device_value'], edit['requested']) == ('3', '7')

    def test_the_followed_draft_is_written_and_keeps_its_other_fields(self, world):
        drafted(world, {DELAY: '7'})
        saved_at = world.draft.entries()[DEVICE]['saved_at']
        world.read(mode=1, delay=3)

        world.draft.rebase()

        assert world.stored()['devices'] == world.draft.entries()
        assert world.draft.entries()[DEVICE]['saved_at'] == saved_at

    def test_a_followed_draft_is_noted_as_open_with_its_count(self, world):
        drafted(world, {DELAY: '7'})
        world.read(mode=1, delay=3)

        world.draft.rebase()

        [note] = world.draft.take_outcomes()
        assert note['kind'] == 'open'
        assert translated(note['text'])
        assert note['text'].values == {'count': 1, 'label': f'Actuator {ADDRESS}'}

    def test_one_and_several_open_changes_have_their_own_text(self, world, tmp_path):
        drafted(world, {DELAY: '7'})
        world.read(mode=1, delay=3)
        world.draft.rebase()
        other = World(tmp_path / 'other')
        drafted(other, {MODE: '1', DELAY: '7'}, mode=0)
        other.read(mode=0, delay=3)
        other.draft.rebase()

        one, several = world.draft.take_outcomes()[0]['text'], other.draft.take_outcomes()[0]['text']

        assert (one.values['count'], several.values['count']) == (1, 2)
        assert one.source != several.source

    def test_only_the_open_part_of_a_draft_stays(self, world):
        drafted(world, {MODE: '1', DELAY: '7'}, mode=0)
        world.read(mode=1, delay=3)

        world.draft.rebase()

        assert world.draft.entries()[DEVICE]['parameters'] == {DELAY: '7'}

    def test_a_value_becomes_valid_through_another_one_that_shows_it(self, world):
        drafted(world, {DELAY: '7', MODE: '1'}, mode=0)
        world.read(mode=0, delay=3)

        world.draft.rebase()

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '1', DELAY: '7'}
        assert world.draft.take_outcomes()[0]['text'].values['count'] == 2

    def test_a_value_the_new_reading_hides_leaves_the_draft_with_a_note(self, world):
        drafted(world, {DELAY: '7'})
        world.read(mode=0)

        assert world.draft.rebase() == [f'config-{DEVICE}']

        assert world.draft.entries() == {}
        [note] = world.draft.take_outcomes()
        assert note['kind'] == 'dropped'
        assert translated(note['text'])
        assert note['text'].values['parameter'] == 'Delay'
        assert note['text'].values['value'] == '7'
        assert note['text'].values['label'] == f'Actuator {ADDRESS}'
        assert isinstance(note['text'].values['error'], ValueError)

    def test_the_note_of_a_value_without_a_description_names_its_id(self, world):
        world.read()
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {'unknown': '1'}, 'reading_sha256': 'old'}})

        assert world.draft.rebase() == [f'config-{DEVICE}']

        assert world.draft.take_outcomes()[0]['text'].values['parameter'] == 'unknown'

    def test_a_rejected_value_is_noted_before_the_open_ones(self, world):
        world.read(mode=1)
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {'unknown': '1', MODE: '0'},
                               'reading_sha256': 'old'}})

        world.draft.rebase()

        assert [note['kind'] for note in world.draft.take_outcomes()] == ['dropped', 'open']
        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '0'}

    def test_download_options_keep_a_draft_without_parameter_changes(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.read(mode=1)
        world.draft.save(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '1'})
        world.read(mode=1, delay=3)

        assert world.draft.rebase() == []

        entry = world.draft.entries()[DEVICE]
        assert (entry['parameters'], entry['download_options']) == ({}, {DOWNLOAD: '1'})
        assert world.draft.take_outcomes()[0]['kind'] == 'open'
        assert world.draft.take_outcomes() == []

    def test_download_options_keep_the_draft_although_every_value_leaves(self, world):
        write_product(world.folder, xml=product_xml(selector=True))
        world.read(mode=1)
        world.draft.save(DEVICE, {DELAY: '7'}, world.fingerprint(), {DOWNLOAD: '1'})
        world.read(mode=0)

        assert world.draft.rebase() == []

        entry = world.draft.entries()[DEVICE]
        assert (entry['parameters'], entry['download_options']) == ({}, {DOWNLOAD: '1'})
        assert [note['kind'] for note in world.draft.take_outcomes()] == ['dropped', 'open']

    def test_a_reading_the_product_does_not_describe_drops_the_draft(self, world):
        drafted(world, {DELAY: '7'})
        world.read(mode=1, delay=3)
        write_product(world.folder, xml=product_xml() + '<!-- changed -->')

        assert world.draft.rebase() == [f'config-{DEVICE}']

        assert world.draft.take_outcomes()[0]['kind'] == 'dropped'

    def test_the_notes_are_taken_once(self, world):
        drafted(world, {DELAY: '7'})
        world.read(mode=1, delay=7)
        world.draft.rebase()

        texts = world.draft.take_notes()

        assert len(texts) == 1
        assert translated(texts[0])
        assert world.draft.take_notes() == []
        assert world.draft.take_outcomes() == []

    def test_the_outcomes_are_taken_once(self, world):
        drafted(world, {DELAY: '7'})
        world.read(mode=1, delay=7)
        world.draft.rebase()

        assert [note['kind'] for note in world.draft.take_outcomes()] == ['fulfilled']
        assert world.draft.take_outcomes() == []

    def test_the_notes_of_several_reconciliations_collect_in_order(self, trio):
        drafted(trio, {DELAY: '7'}, OTHER)
        drafted(trio, {DELAY: '7'}, DEVICE)
        trio.read(OTHER, mode=1, delay=7)
        trio.read(DEVICE, mode=0)

        trio.draft.rebase()

        assert [note['kind'] for note in trio.draft.take_outcomes()] == ['fulfilled', 'dropped']

    def test_the_parameter_text_of_an_unknown_device_is_its_id(self, world):
        assert world.draft._parameter_text(OTHER, 'some-id') == 'some-id'

    def test_the_parameter_text_is_the_text_of_the_description(self, world):
        assert world.draft._parameter_text(DEVICE, DELAY) == 'Delay'


class TestRebaseOfAChangedAddress:
    @staticmethod
    def waiting(**changes):
        return {'fingerprint': 'f', 'parameters': {MODE: '1'}, 'readdress_pending': True,
                'previous_address': '1.1.9', 'saved_at': 'then', 'reading_sha256': 'x', **changes}

    def test_a_draft_that_waited_is_taken_up_when_the_device_was_read_again(self, world):
        world.read()
        world.preset({DEVICE: self.waiting(download_options={})})

        assert world.draft.rebase() == []

        entry = world.draft.entries()[DEVICE]
        assert entry == {'fingerprint': world.fingerprint(), 'parameters': {MODE: '1'}, 'saved_at': 'then',
                         'reading_sha256': 'x', 'download_options': {}}
        assert world.stored()['devices'] == world.draft.entries()

    def test_the_taken_up_draft_is_bound_to_the_fingerprint_of_the_checked_values(self, world):
        world.read()
        world.preset({DEVICE: self.waiting()})

        world.draft.rebase()

        assert world.draft.entries()[DEVICE]['fingerprint'] == world.draft.describe(DEVICE)['fingerprint']

    def test_without_a_reading_the_draft_keeps_waiting(self, world):
        world.preset({DEVICE: self.waiting()})
        before = world.path.stat().st_mtime_ns

        assert world.draft.rebase() == []

        assert world.draft.entries() == {DEVICE: self.waiting()}
        assert world.path.stat().st_mtime_ns == before

    def test_a_reading_with_unknown_values_keeps_the_draft_waiting(self, world):
        write_product(world.folder, xml=product_xml(loose=True))
        world.read()
        world.preset({DEVICE: self.waiting()})

        world.draft.rebase()

        assert world.draft.entries() == {DEVICE: self.waiting()}

    def test_values_that_do_not_fit_the_reading_keep_the_draft_waiting(self, world):
        world.read(mode=0)
        world.preset({DEVICE: self.waiting(parameters={DELAY: '7'})})

        assert world.draft.rebase() == []

        assert world.draft.entries() == {DEVICE: self.waiting(parameters={DELAY: '7'})}

    def test_a_waiting_draft_of_a_device_the_project_lacks_is_dropped(self, world):
        world.preset({OTHER: self.waiting()})

        assert world.draft.rebase() == [f'config-{OTHER}']

    def test_a_draft_that_review_retains_is_dropped_like_any_stale_draft(self, world):
        world.read()
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {MODE: '1'}, 'review_required': True}})

        assert world.draft.rebase() == [f'config-{DEVICE}']

    def test_the_copy_does_not_share_values_with_the_stored_draft(self, world):
        world.read()
        world.preset({DEVICE: self.waiting(download_options={})})

        world.draft.rebase()
        world.draft.entries()[DEVICE]['parameters'][MODE] = '0'

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '1'}


class Images:
    """Stands in for the image builder, the verifier and the archive of the service. They have their own tests, and
    their arguments are what the service decides."""

    def __init__(self, monkeypatch):
        self.built, self.verified, self.packed = [], [], []
        self.during_build = self.during_pack = self.build_error = None
        monkeypatch.setattr(service, 'build_image', self.build)
        monkeypatch.setattr(service, 'verify_image', self.verify)
        monkeypatch.setattr(service, 'package_image', self.pack)

    def build(self, app, snapshot, parameters, **options):
        self.built.append({'application': app.id, 'snapshot': snapshot, 'parameters': parameters, **options})
        if self.during_build:
            self.during_build()
        if self.build_error:
            raise self.build_error
        return {'image': 'candidate'}

    def verify(self, app, image, **options):
        self.verified.append({'application': app.id, 'image': image, **options})

    def pack(self, image, product, reading):
        self.packed.append({'image': image, 'product': product, 'reading': reading})
        if self.during_pack:
            self.during_pack()
        return b'archive'


@pytest.fixture
def images(monkeypatch):
    return Images(monkeypatch)


def flags_of(world, number, device_id=DEVICE):
    return world.raw['communication_objects'][f'{device_id}/O-{number}_R-1']['flags']


class TestOfflineImage:
    def test_the_image_of_the_builder_is_returned_after_it_was_verified(self, world, images):
        world.read(mode=1, links=[])

        image = world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert image == {'image': 'candidate'}
        checksum = hashlib.sha256(world.product.read_bytes()).hexdigest()
        assert images.verified == [{'application': APP, 'image': image, 'address': ADDRESS,
                                    'product_sha256': checksum}]

    def test_the_builder_gets_the_reading_the_values_and_the_product(self, world, images):
        record = world.read(mode=1, delay=9)

        world.draft.offline_image(DEVICE, {DELAY: '20'}, world.fingerprint())

        [built] = images.built
        assert built['snapshot'] == record['snapshot']
        assert built['parameters'] == {DELAY: '20'}
        assert built['address'] == ADDRESS
        assert built['product_sha256'] == hashlib.sha256(world.product.read_bytes()).hexdigest()

    def test_without_a_change_of_links_flags_or_activation_no_tables_are_rebuilt(self, world, images):
        world.read(mode=1)

        world.draft.offline_image(DEVICE, {DELAY: '20'}, world.fingerprint())

        built = images.built[0]
        assert built['table_configuration'] is None
        assert built['load_context'] is None
        assert built['project_application_xml'] is None

    def test_download_options_are_the_load_context(self, world, images):
        write_product(world.folder, xml=product_xml(selector=True))
        world.read(mode=1)

        world.draft.offline_image(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '1'})

        assert images.built[0]['load_context'] == {'load_selector_values': {DOWNLOAD: '1'}}

    @pytest.mark.parametrize('kind', ['none', 'empty'])
    def test_without_download_options_there_is_no_load_context(self, world, images, kind):
        world.read(mode=1)
        options = None if kind == 'none' else {}

        world.draft.offline_image(DEVICE, {}, world.fingerprint(), options)

        assert images.built[0]['load_context'] is None

    def test_a_draft_that_waits_for_the_new_address_gets_no_image(self, world, images):
        world.read()
        world.preset({DEVICE: pending_entry(readdress_pending=True)})

        with refused(ConfigurationError):
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built == []

    def test_another_fingerprint_gets_no_image(self, world, images):
        world.read()

        with refused(ConfigurationError):
            world.draft.offline_image(DEVICE, {}, '0' * 64)

        assert images.built == []

    def test_invalid_values_get_no_image(self, world, images):
        world.read(mode=0)

        with refused():
            world.draft.offline_image(DEVICE, {DELAY: '7'}, world.fingerprint())

        assert images.built == []

    def test_without_a_reading_there_is_no_image(self, world, images):
        with refused(ConfigurationError):
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built == []

    def test_an_unknown_device_is_not_found(self, world, images):
        with pytest.raises(KeyError):
            world.draft.offline_image(OTHER, {}, 'x')

    def test_a_reading_that_changes_while_the_image_is_built_is_refused(self, world, images):
        world.read(mode=1)
        images.during_build = lambda: world.read(mode=1, delay=3)

        with refused(ConfigurationError):
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

    @pytest.mark.parametrize('kind', [TableCapacityError, TableConfigurationError])
    def test_a_refusal_of_the_tables_is_a_configuration_error(self, world, images, kind):
        world.read(mode=1)
        images.build_error = error = kind(t('Duplicate group links'))

        with refused(ConfigurationError) as caught:
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert caught.value.__cause__ is error
        assert caught.value.args[0] is error.args[0]
        assert images.verified == []

    def test_another_error_of_the_builder_passes_unchanged(self, world, images):
        world.read(mode=1)
        images.build_error = ValueError('other')

        with pytest.raises(ValueError) as caught:
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert not isinstance(caught.value, ConfigurationError)


class TestOfflineImageTables:
    """The tables are rebuilt when links, flags or the activation of objects change."""

    @staticmethod
    def tables(images):
        return images.built[0]['table_configuration']

    def test_an_activation_change_rebuilds_the_links_without_the_objects_it_closes(self, world, images):
        world.read(mode=1, links=[[2, '1/1/5']])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert self.tables(images) == {'links': [], 'flags': {'1': flags_of(world, 1)}}

    def test_the_links_of_the_other_objects_stay(self, world, images):
        world.read(mode=1, links=[[2, '1/1/5'], [1, '1/1/6']])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert self.tables(images)['links'] == [[1, '1/1/6']]

    def test_the_stored_reading_is_the_evidence_of_the_activation_before_the_change(self, world, images,
                                                                                    monkeypatch):
        real, seen = service.device_activation, []
        monkeypatch.setattr(service, 'device_activation',
                            lambda app, known, record: seen.append(record) or real(app, known, record))
        record = world.read(mode=1, links=[[2, '1/1/5']])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert seen
        assert all(evidence == record for evidence in seen)

    def test_the_download_options_count_as_requested_values(self, world, images, monkeypatch):
        requested = []

        def requested_activation(app, before, values):
            requested.append(values)
            return SimpleNamespace(numbers={1: False, 2: True})

        monkeypatch.setattr(activation_resolution, 'requested_activation', requested_activation)
        write_product(world.folder, xml=product_xml(selector=True))
        world.read(mode=1, links=[[2, '1/1/5']])

        world.draft.offline_image(DEVICE, {DELAY: '20'}, world.fingerprint(), {DOWNLOAD: '1'})

        assert requested == [{MODE: '1', DELAY: '20', DOWNLOAD: '1'}]

    def test_an_object_that_stays_open_for_lack_of_values_is_refused(self, world, images, monkeypatch):
        monkeypatch.setattr(activation_resolution, 'requested_activation',
                            lambda app, before, values: SimpleNamespace(numbers={1: None, 2: None}))
        world.read(mode=1, links=[])

        with refused(ConfigurationError) as caught:
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert caught.value.args[0].values == {'objects': '1, 2'}
        assert images.built == []

    def test_an_object_that_was_open_before_stays_open_without_a_refusal(self, world, images, monkeypatch):
        monkeypatch.setattr(activation_resolution, 'requested_activation',
                            lambda app, before, values: SimpleNamespace(numbers={1: None, 2: None}))
        world.read()
        monkeypatch.setattr(service, 'device_activation', lambda app, known, record: SimpleNamespace(
            numbers={1: None, 2: None}, sources={}, conflicts={}))

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built[0]['table_configuration'] is None

    def test_an_object_that_a_default_decided_may_be_opened(self, world, images, monkeypatch):
        monkeypatch.setattr(activation_resolution, 'requested_activation',
                            lambda app, before, values: SimpleNamespace(numbers={1: None, 2: True}))
        monkeypatch.setattr(service, 'device_activation', lambda app, known, record: SimpleNamespace(
            numbers={1: True, 2: True}, sources={1: 'default', 2: 'device'}, conflicts={}))
        world.read(mode=1, links=[])

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built

    def test_the_numbers_of_objects_that_stay_open_are_listed_in_order(self, world, images, monkeypatch):
        monkeypatch.setattr(activation_resolution, 'requested_activation',
                            lambda app, before, values: SimpleNamespace(numbers={2: None, 10: None, 1: None}))
        monkeypatch.setattr(service, 'device_activation', lambda app, known, record: SimpleNamespace(
            numbers={1: True, 2: True, 10: False}, sources={1: 'link', 2: 'link', 10: 'device'}, conflicts={}))
        world.read(mode=1, links=[])

        with refused(ConfigurationError) as caught:
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert caught.value.args[0].values == {'objects': '1, 2, 10'}

    def test_an_object_that_is_already_in_the_asked_state_is_no_change(self, world, images, monkeypatch):
        monkeypatch.setattr(activation_resolution, 'requested_activation',
                            lambda app, before, values: SimpleNamespace(numbers={1: True, 2: False, 3: None}))
        monkeypatch.setattr(service, 'device_activation', lambda app, known, record: SimpleNamespace(
            numbers={1: True, 2: False, 3: None}, sources={}, conflicts={}))
        world.read(mode=1, links=[])

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built[0]['table_configuration'] is None

    def test_an_activation_change_needs_the_communication_tables_of_the_reading(self, world, images):
        world.read(mode=1)

        with refused(ConfigurationError):
            world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert images.built == []

    def test_a_reading_with_empty_tables_is_no_reading_without_tables(self, world, images):
        world.read(mode=1, links=[])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert images.built

    def test_a_link_draft_rebuilds_the_tables_with_the_links_of_the_project(self, world, images):
        world.use(project_raw(links=()))
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/7'))
        world.read(mode=1, links=[[2, '1/1/5']])

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert self.tables(images) == {'links': [[2, '1/1/7']], 'flags': {}}

    def test_a_newly_linked_object_brings_its_flags(self, world, images):
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/7'))
        world.read(mode=1, links=[[2, '1/1/5']])

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert self.tables(images) == {'links': [[1, '1/1/1'], [2, '1/1/7']], 'flags': {'1': flags_of(world, 1)}}

    def test_a_newly_linked_object_that_the_draft_deactivates_brings_nothing(self, world, images):
        world.effective = ProjectModel(linked(world.raw, 2, '1/1/7'))
        world.read(mode=0, links=[])

        world.draft.offline_image(DEVICE, {MODE: '1'}, world.fingerprint())

        assert self.tables(images) == {'links': [[2, '1/1/7']], 'flags': {'2': flags_of(world, 2)}}

    def test_without_a_link_draft_the_links_of_the_reading_stay_even_when_the_project_differs(self, world, images):
        world.read(mode=1, links=[[2, '1/1/5']])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert self.tables(images)['links'] == []

    def test_stale_links_make_a_link_draft(self, world, images):
        world.stale = True
        world.read(mode=0, links=[[1, '1/1/1'], [2, '1/1/9']])

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert self.tables(images) == {'links': [[1, '1/1/1']], 'flags': {}}

    def test_a_flag_change_of_the_project_rebuilds_the_tables(self, world, images):
        changed = f'{DEVICE}/O-2_R-1'
        raw = world.raw
        raw['knxplain'] = {'settings': {'communication_flag_changes': {changed: dict(flags_of(world, 2), read=True)}}}
        world.use(raw)
        world.read(mode=1, links=[[2, '1/1/5']])

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert self.tables(images) == {'links': [[2, '1/1/5']], 'flags': {'2': flags_of(world, 2)}}

    def test_objects_with_the_same_number_and_the_same_flags_are_fine(self, world, images):
        raw = world.raw
        raw['communication_objects'][f'{DEVICE}/O-1_R-2'] = object_row(DEVICE, 1)
        world.use(raw)
        world.read(mode=1, links=[])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert self.tables(images)['flags'] == {'1': flags_of(world, 1)}

    def test_objects_with_the_same_number_and_other_flags_are_refused(self, world, images):
        raw = world.raw
        raw['communication_objects'][f'{DEVICE}/O-1_R-2'] = object_row(DEVICE, 1, read=True)
        world.use(raw)
        world.read(mode=1, links=[])

        with refused(ConfigurationError):
            world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert images.built == []

    def test_the_objects_of_other_devices_are_left_out(self, trio, images):
        raw = trio.raw
        raw['communication_objects'][f'{OTHER}/O-1_R-1'] = object_row(OTHER, 1, read=True)
        trio.use(raw)
        trio.read(mode=1, links=[])

        trio.draft.offline_image(DEVICE, {MODE: '0'}, trio.fingerprint())

        assert images.built[0]['table_configuration']['flags'] == {'1': flags_of(trio, 1)}

    def test_the_flags_are_a_copy(self, world, images):
        world.read(mode=1, links=[])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())
        images.built[0]['table_configuration']['flags']['1']['read'] = True

        assert flags_of(world, 1)['read'] is False

    def test_the_links_and_flags_are_handed_to_the_check_for_secure_group_addresses(self, world, images, monkeypatch):
        checked = []
        monkeypatch.setattr(ConfigurationDraft, 'refuse_secure_links',
                            lambda self, app, links: checked.append((app.id, links)))
        world.read(mode=1, links=[[2, '1/1/5'], [1, '1/1/6']])

        world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert checked == [(APP, [[1, '1/1/6'], [1, '1/1/1']])]

    def test_a_refusal_of_secure_links_stops_before_the_build(self, world, images, monkeypatch):
        def refuse(self, app, links):
            raise ConfigurationError('secure')

        monkeypatch.setattr(ConfigurationDraft, 'refuse_secure_links', refuse)
        world.read(mode=1, links=[])

        with pytest.raises(ConfigurationError):
            world.draft.offline_image(DEVICE, {MODE: '0'}, world.fingerprint())

        assert images.built == []

    def test_without_a_table_change_the_secure_links_are_not_checked(self, world, images, monkeypatch):
        monkeypatch.setattr(ConfigurationDraft, 'refuse_secure_links',
                            lambda self, app, links: pytest.fail('checked'))
        world.read(mode=1)

        world.draft.offline_image(DEVICE, {}, world.fingerprint())


class TestOfflineImageProjectPolicy:
    @pytest.fixture
    def policy(self, monkeypatch):
        seen = []
        source_application = SimpleNamespace(value=APP)

        def project_policy(app, source):
            seen.append((app.id, source))
            return None, {'source_application': source_application.value}

        monkeypatch.setattr(project_policy_module, 'project_policy', project_policy)
        return SimpleNamespace(seen=seen, answer=source_application)

    def test_the_project_application_is_handed_to_the_builder(self, world, images, policy):
        world.read(mode=1)
        world.source = b'<project application/>'

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built[0]['project_application_xml'] == b'<project application/>'
        assert policy.seen == [(APP, b'<project application/>')]

    def test_a_project_application_of_another_device_is_refused(self, world, images, policy):
        world.read(mode=1)
        world.source = b'<project application/>'
        policy.answer.value = 'M-0083_A-00B1-32-0B5E'

        with refused(ConfigurationError):
            world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built == []

    def test_without_a_project_application_the_policy_is_not_asked(self, world, images, policy):
        world.read(mode=1)

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert policy.seen == []

    def test_an_empty_project_application_is_still_one(self, world, images, policy):
        world.read(mode=1)
        world.source = b''

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert policy.seen == [(APP, b'')]

    def test_the_source_is_asked_for_the_device(self, world, images):
        world.read(mode=1)
        asked = []
        world.draft.project_application_source = lambda address: asked.append(address)

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert asked.count(DEVICE) >= 1
        assert set(asked) == {DEVICE}

    def test_without_a_source_function_no_project_application_is_used(self, world, images):
        world.read(mode=1)
        world.draft.project_application_source = None

        world.draft.offline_image(DEVICE, {}, world.fingerprint())

        assert images.built[0]['project_application_xml'] is None


class TestOfflineArchive:
    def test_the_archive_holds_the_image_the_product_file_and_the_reading(self, world, images):
        world.read(mode=1)

        raw = world.draft.offline_archive(DEVICE, {}, world.fingerprint())

        assert raw == b'archive'
        assert images.packed == [{'image': {'image': 'candidate'}, 'product': world.product.read_bytes(),
                                  'reading': world.draft.reading_bytes(DEVICE)}]

    def test_the_values_and_options_reach_the_image(self, world, images):
        write_product(world.folder, xml=product_xml(selector=True))
        world.read(mode=1)

        world.draft.offline_archive(DEVICE, {DELAY: '20'}, world.fingerprint(), {DOWNLOAD: '1'})

        assert images.built[0]['parameters'] == {DELAY: '20'}
        assert images.built[0]['load_context'] == {'load_selector_values': {DOWNLOAD: '1'}}

    def test_a_reading_that_changes_while_the_archive_is_packed_is_refused(self, world, images):
        world.read(mode=1)
        images.during_pack = lambda: world.read(mode=1, delay=3)

        with refused(ConfigurationError):
            world.draft.offline_archive(DEVICE, {}, world.fingerprint())

    def test_nothing_is_packed_without_an_image(self, world, images):
        with refused(ConfigurationError):
            world.draft.offline_archive(DEVICE, {}, world.fingerprint())

        assert images.packed == []


class TestRefuseSecureLinks:
    @pytest.fixture
    def secure(self, world):
        write_product(world.folder, xml=product_xml(program=PROGRAM + ' IsSecureEnabled="true"'))
        raw = world.raw
        raw['group_addresses']['1/1/1']['data_secure'] = True
        world.use(raw)
        return Application.load(world.product, APP)

    def test_a_secure_device_linked_to_a_secure_group_address_is_refused(self, world, secure):
        with refused(ConfigurationError) as caught:
            world.draft.refuse_secure_links(secure, [[1, '1/1/1']])

        assert isinstance(caught.value.__cause__, TableConfigurationError)
        assert caught.value.args[0] is caught.value.__cause__.args[0]

    def test_a_link_to_an_ordinary_group_address_is_fine(self, world, secure):
        world.draft.refuse_secure_links(secure, [[1, '1/1/2']])

    def test_a_device_that_is_not_secure_is_fine(self, world):
        raw = world.raw
        raw['group_addresses']['1/1/1']['data_secure'] = True
        world.use(raw)

        world.draft.refuse_secure_links(Application.load(world.product, APP), [[1, '1/1/1']])

    def test_the_group_addresses_of_the_link_draft_decide(self, world, secure):
        raw = json.loads(json.dumps(world.raw))
        raw['group_addresses']['1/1/1']['data_secure'] = False
        world.effective = ProjectModel(raw)

        world.draft.refuse_secure_links(secure, [[1, '1/1/1']])

    def test_a_secure_address_that_only_the_link_draft_marks_is_refused(self, world):
        write_product(world.folder, xml=product_xml(program=PROGRAM + ' IsSecureEnabled="true"'))
        raw = json.loads(json.dumps(world.raw))
        raw['group_addresses']['1/1/1']['data_secure'] = True
        world.effective = ProjectModel(raw)

        with pytest.raises(ConfigurationError):
            world.draft.refuse_secure_links(Application.load(world.product, APP), [[1, '1/1/1']])


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class TestStoredFingerprintFormat:
    """Drafts keep their fingerprint in a file, so the way it is built must not change by accident."""

    def test_the_fingerprint_of_the_catalog_digests_the_device_the_product_file_and_the_application(self, world):
        raw = json.loads(json.dumps(world.raw))
        raw['devices'][DEVICE]['name'] = 'Küche'
        world.use(raw)

        expected = digest({'device': world.device(), 'product_sha256': hashlib.sha256(
            world.product.read_bytes()).hexdigest(), 'application': APP})

        assert world.draft._catalog(DEVICE)[3] == expected

    def test_a_project_application_is_added_by_its_digest(self, world):
        base = world.draft._catalog(DEVICE)[3]
        world.source = b'<application/>'

        expected = digest({'base': base, 'project_application_sha256': hashlib.sha256(world.source).hexdigest()})

        assert world.draft._catalog(DEVICE)[3] == expected

    def test_a_stored_reading_is_added_with_the_versions_of_the_decoder_and_the_image(self, world):
        world.read()
        catalog = world.draft._catalog(DEVICE)[3]

        expected = digest({'catalog': catalog, 'reading_sha256': world.store.reading_digest(world.device()),
                           'decoder_version': DECODER_VERSION, 'image_version': IMAGE_VERSION})

        assert world.fingerprint() == expected


class TestObjectWithoutNumber:
    def test_an_object_without_a_number_comes_first(self, world):
        xml = product_xml().replace(' Number="2"', '', 1)
        write_product(world.folder, xml=xml)

        result = world.draft.describe(DEVICE)

        assert [row['number'] for row in result['functions']] == [None, 1]

    def test_objects_without_a_number_are_ordered_by_their_id(self, world):
        xml = product_xml().replace(' Number="2"', '', 1).replace(' Number="1"', '', 1)
        write_product(world.folder, xml=xml)

        result = world.draft.describe(DEVICE)

        assert [row['id'] for row in result['functions']] == [f'{APP}_O-1_R-1', f'{APP}_O-2_R-1']


class TestApplicationFoundById:
    """The header of the file may name another number than the id does; the exact id still counts."""

    @pytest.fixture
    def odd(self, world):
        world.product.unlink()
        (world.folder / 'a-damaged.knxprod').write_bytes(b'no zip')
        write_product(world.folder, 'z-real.knxprod', product_xml(program='ApplicationNumber="999" '
                                                                         'ApplicationVersion="50"'))
        return world

    def test_the_application_is_found_by_its_id_behind_a_damaged_file(self, odd):
        app, path, _, _, same_version = odd.draft._catalog(DEVICE)

        assert (app.id, path.name, same_version) == (APP, 'z-real.knxprod', True)

    def test_the_product_data_are_exact_by_the_id(self, odd):
        assert odd.draft.product_data({'application': APP})['state'] == 'exact'

    def test_a_missing_device_is_not_found_with_its_id(self, world):
        with pytest.raises(KeyError) as caught:
            world.draft._catalog(OTHER)

        assert caught.value.args == (OTHER,)


class TestProductIndexOfRenamedFile:
    def test_a_renamed_file_with_the_same_stamp_is_indexed_under_its_new_name(self, world):
        world.draft.product_index()
        renamed_file = world.product.rename(world.folder / 'renamed.knxprod')

        assert world.draft.product_index()[(0x83, 176, 50)]['file'] == renamed_file


class TestDraftFileFormat:
    def test_the_file_is_indented_by_two_and_keeps_umlauts(self, world):
        write_product(world.folder, xml=product_xml(loose='Text'))
        world.draft.save(DEVICE, {LOOSE: 'Küche'}, world.fingerprint())

        text = world.path.read_text(encoding='utf-8')

        assert text.startswith('{\n  "format": "knxplain-configuration-draft"')
        assert 'Küche' in text


class TestReasonsAreTranslated:
    def test_the_reason_why_a_version_cannot_be_read_is_a_catalog_text(self, world):
        with_device(world, application='M-0083_A-00B0-33-0B5E')

        with using_language('de'):
            reason = world.draft.describe(DEVICE)['read_support']['reason']

        assert reason in i18n.catalog('de').values()

    def test_the_reason_a_read_target_is_refused_is_a_catalog_text(self, world):
        with_device(world, application='M-0083_A-00B0-33-0B5E')

        with using_language('de'), pytest.raises(ConfigurationError) as caught:
            world.draft.read_target(DEVICE, world.fingerprint())

        assert str(caught.value) in i18n.catalog('de').values()

    def test_a_failing_inventory_names_its_reason_in_the_restoration(self, world):
        world.read(links=[[1, '1/1/1']])

        with using_language('de'):
            restoration = world.draft.describe(DEVICE)['reading']['restoration']

        assert restoration['error'] != 'None'


def scenario(world, name):
    """The preview of a device in a situation that adds a blocker or a warning."""
    if name == 'reading':
        world.read(mode=0)
    elif name == 'retained':
        world.preset({DEVICE: pending_entry(review_required=True)})
    elif name == 'other_version':
        with_device(world, application='M-0083_A-00B0-33-0B5E')
    elif name == 'conflict':
        world.read(mode=1, links=[[1, '1/1/1']])
    elif name == 'damaged':
        world.read()
        world.draft.profile_path(DEVICE).write_text('{broken')
    values = {MODE: '1'} if name == 'link_impact' else None
    return world.draft.describe(DEVICE, values)


class TestEveryTextOfThePlanIsTranslated:
    @pytest.mark.parametrize('name', ['defaults', 'reading', 'retained', 'other_version', 'link_impact', 'conflict',
                                      'damaged'])
    def test_blockers_and_warnings_have_a_german_text(self, world, name):
        plan = scenario(world, name)['plan']

        assert plan['blockers']
        assert all(translated(text) for text in plan['blockers'] + plan['warnings'])

    def test_one_and_several_open_changes_are_translated(self, world):
        drafted(world, {MODE: '1', DELAY: '7'}, mode=0)
        world.read(mode=0, delay=3)
        world.draft.rebase()

        [note] = world.draft.take_outcomes()

        assert note['text'].values['count'] == 2
        assert translated(note['text'])

    def test_a_dropped_draft_names_the_error(self, world):
        drafted(world, {DELAY: '7'})
        renamed(world, 'Other')

        world.draft.rebase()

        assert world.draft.take_outcomes()[0]['text'].values['error'] is not None


class TestBlockersBySituation:
    def test_another_version_adds_the_blockers_of_the_application_and_the_version(self, world):
        plain = world.draft.describe(DEVICE)['plan']['blockers']
        with_device(world, application='M-0083_A-00B0-33-0B5E')

        blockers = world.draft.describe(DEVICE)['plan']['blockers']

        assert len(blockers) == len(plain) + 2
        assert len(set(blockers)) == len(blockers)

    def test_the_proposals_of_a_description_are_not_the_draft_itself(self, world):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())

        world.draft.describe(DEVICE)['proposals'][MODE] = '0'

        assert world.draft.entries()[DEVICE]['parameters'] == {MODE: '1'}

    def test_the_objects_a_draft_changes_are_measured_against_the_reading_not_the_defaults(self, world):
        world.read(mode=1)

        plan = world.draft.describe(DEVICE, {MODE: '1'})['plan']

        assert (plan['template_added'], plan['template_removed']) == ([], [])


class TestTheRecheckAfterTheBuild:
    """The fingerprint is checked before and after the image is built, but a retained draft of the device does not
    count for the values that were handed in."""

    def test_a_draft_of_another_state_does_not_matter_for_given_values(self, world, images):
        world.read(mode=1)
        fingerprint = world.fingerprint()
        world.preset({DEVICE: {'fingerprint': 'stale', 'parameters': {}}})

        assert world.draft.offline_image(DEVICE, {}, fingerprint) == {'image': 'candidate'}

    def test_the_archive_does_not_care_for_it_either(self, world, images):
        world.read(mode=1)
        fingerprint = world.fingerprint()
        world.preset({DEVICE: {'fingerprint': 'stale', 'parameters': {}}})

        assert world.draft.offline_archive(DEVICE, {}, fingerprint) == b'archive'

    def test_the_archive_checks_the_fingerprint_before_the_image_is_built(self, world, images):
        world.read(mode=1)

        with refused(ConfigurationError):
            world.draft.offline_archive(DEVICE, {}, '0' * 64)

        assert images.built == []

    def test_invalid_download_options_get_no_image(self, world, images):
        write_product(world.folder, xml=product_xml(selector=True))
        world.read(mode=1)

        with refused():
            world.draft.offline_image(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '9'})

        assert images.built == []

    def test_invalid_download_options_are_not_saved(self, world):
        write_product(world.folder, xml=product_xml(selector=True))

        with refused():
            world.draft.save(DEVICE, {}, world.fingerprint(), {DOWNLOAD: '9'})

        assert world.draft.entries() == {}

    def test_a_stale_draft_does_not_stop_a_read_target(self, world):
        fingerprint = world.fingerprint()
        world.preset({DEVICE: {'fingerprint': 'stale', 'parameters': {}}})

        app, _ = world.draft.read_target(DEVICE, fingerprint)

        assert app.id == APP


class TestLinkDraftsAndStaleLinksTogether:
    def test_a_device_with_a_link_draft_and_one_with_stale_links_are_both_listed(self, trio):
        trio.stale = True
        trio.read(OTHER, links=[[1, '1/1/9']])
        trio.effective = ProjectModel(linked(trio.raw, 2, '1/1/2'))

        assert [row['device'] for row in trio.draft.summary()] == [DEVICE, OTHER]


class OptionPolicy:
    """Stands in for the check of download options: the products of these tests have no usable load selector with a
    complete reading, so the check records what the service hands over."""

    def __init__(self, monkeypatch):
        self.policies = []
        monkeypatch.setattr(service, 'validate_selector_policy', self.validate)
        monkeypatch.setattr(service, 'describe_selector_policy', lambda app, policy, known: [])

    def validate(self, app, policy, known):
        self.policies.append(dict(policy))
        return dict(known), {}


@pytest.fixture
def policy(monkeypatch):
    return OptionPolicy(monkeypatch)


class TestRebaseHandsOverTheDownloadOptions:
    OPTIONS = {'any-option': '1'}

    def test_a_valid_draft_is_checked_with_its_options(self, world, policy):
        world.read(mode=1)
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint(), self.OPTIONS)
        policy.policies.clear()

        world.draft.rebase()

        assert policy.policies == [self.OPTIONS]

    def test_a_draft_without_options_is_checked_without(self, world, policy):
        world.read(mode=1)
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())
        policy.policies.clear()

        world.draft.rebase()

        assert policy.policies == [{}]

    def test_a_draft_that_waits_is_checked_with_its_options(self, world, policy):
        world.read(mode=1)
        entry = {'fingerprint': 'f', 'parameters': {MODE: '1'}, 'readdress_pending': True,
                 'download_options': self.OPTIONS}
        world.preset({DEVICE: entry})
        policy.policies.clear()

        world.draft.rebase()

        assert self.OPTIONS in policy.policies
        assert [] != policy.policies
        assert 'readdress_pending' not in world.draft.entries()[DEVICE]

    def test_a_draft_that_waits_without_options_is_checked_without(self, world, policy):
        world.read(mode=1)
        world.preset({DEVICE: {'fingerprint': 'f', 'parameters': {MODE: '1'}, 'readdress_pending': True}})
        policy.policies.clear()

        world.draft.rebase()

        assert policy.policies
        assert all(seen == {} for seen in policy.policies)

    def test_a_followed_draft_is_checked_with_its_options(self, world, policy):
        world.read(mode=1)
        world.draft.save(DEVICE, {DELAY: '7'}, world.fingerprint(), self.OPTIONS)
        world.read(mode=1, delay=3)
        policy.policies.clear()

        world.draft.rebase()

        assert policy.policies
        assert all(seen == self.OPTIONS for seen in policy.policies)

    def test_the_options_decide_whether_a_followed_draft_stays(self, world, monkeypatch):
        world.read(mode=1)
        world.draft.save(DEVICE, {DELAY: '7'}, world.fingerprint())
        entries = world.draft.entries()
        entries[DEVICE]['download_options'] = {'any-option': 'bad'}
        world.preset(entries)
        world.read(mode=1, delay=3)

        def validate(app, policy, known):
            if policy.get('any-option') == 'bad':
                raise ValueError('bad option')
            return dict(known), {}

        monkeypatch.setattr(service, 'validate_selector_policy', validate)
        monkeypatch.setattr(service, 'describe_selector_policy', lambda app, policy, known: [])

        assert world.draft.rebase() == [f'config-{DEVICE}']

        assert [note['kind'] for note in world.draft.take_outcomes()] == ['dropped', 'dropped']


class TestRebaseKeepsGoing:
    def test_a_draft_that_waits_does_not_stop_the_check_of_the_next_one(self, trio):
        trio.read(OTHER)
        trio.read(DEVICE)
        trio.preset({OTHER: {'fingerprint': 'f', 'parameters': {MODE: '1'}, 'readdress_pending': True},
                     DEVICE: {'fingerprint': 'f', 'parameters': {MODE: '1'}}})

        assert trio.draft.rebase() == [f'config-{DEVICE}']

        assert list(trio.draft.entries()) == [OTHER]

    def test_values_that_do_not_hold_for_a_retained_draft_drop_it(self, world):
        world.read(mode=1)
        world.preset({DEVICE: {'fingerprint': world.fingerprint(), 'parameters': {'unknown': '1'},
                               'review_required': True}})

        assert world.draft.rebase() == [f'config-{DEVICE}']


class TestSummaryDescribesOnlyActiveDrafts:
    @pytest.mark.parametrize('flag', ['readdress_pending', 'review_required'])
    def test_a_retained_draft_is_not_described(self, world, monkeypatch, flag):
        world.preset({DEVICE: pending_entry(**{flag: True})})
        monkeypatch.setattr(ConfigurationDraft, 'describe', lambda *args: pytest.fail('describe was called'))

        assert [row['edits'] for row in world.draft.summary()] == [0]

    def test_a_draft_with_parameters_is_described_once(self, world, monkeypatch):
        world.draft.save(DEVICE, {MODE: '1'}, world.fingerprint())
        described = []
        real = ConfigurationDraft.describe
        monkeypatch.setattr(ConfigurationDraft, 'describe',
                            lambda self, *args: described.append(args) or real(self, *args))

        world.draft.summary()

        assert described == [(DEVICE,)]


class TestOptionsReachEveryCheck:
    OPTIONS = {'any-option': '1'}

    def test_the_image_is_checked_before_and_after_with_the_same_options(self, world, images, policy):
        world.read(mode=1)
        fingerprint = world.fingerprint()
        policy.policies.clear()

        world.draft.offline_image(DEVICE, {}, fingerprint, self.OPTIONS)

        assert policy.policies == [self.OPTIONS, self.OPTIONS]

    def test_the_archive_is_checked_again_with_the_same_options(self, world, images, policy):
        world.read(mode=1)
        fingerprint = world.fingerprint()
        policy.policies.clear()

        world.draft.offline_archive(DEVICE, {}, fingerprint, self.OPTIONS)

        assert policy.policies == [self.OPTIONS] * 3
