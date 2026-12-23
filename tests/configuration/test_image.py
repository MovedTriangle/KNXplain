"""The offline image candidate: the captured bytes of a device plus the requested changes, no KNX write.

The products and readings come from image_snapshots.py: a small System 2 product with one parameter of every stored
kind. The collaborators (decoder, parameter validation, load plan, resources) are the real ones with small inputs.
"""
import base64
import copy
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree

import pytest
from xknx.dpt import DPT2ByteFloat

from configuration.activation_xml import assign, block, choose, obj, rid, rr, when
from configuration.conftest import APP, CODE, NS, SEGMENT, flags, make_app, refused
from configuration.image_snapshots import (ADDRESS, ADDRESS_TABLE, ETS5, FAR_CODE, FAR_SEGMENT, FIELDS,
                                           LOAD_PROCEDURE, MCB_OBJECT, MCB_PROCEDURE, PROPERTY_DATA, STANDARD,
                                           SYSTEM300_MASK, SYSTEM7_MASK, SYSTEM_B_MASK,
                                           EEPROM_PROCEDURE, TABLE_A, TABLE_B, TABLE_OBJECTS, TABLE_PROCEDURE, Product,
                                           block_device, calculation, calculation_rule, calculations, device_data,
                                           eeprom_table_device, linked_device, mcb_record,
                                           mcb_table_device, moved_tables_device, object_property_reading,
                                           option_procedure, project_xml, property_reading, ref, reading,
                                           system7_reading, with_property)
from knxplain.configuration import decoding
from knxplain.configuration.communication_capture import PROCEDURE_SOURCE, procedure_segment_id
from knxplain.configuration.crc import crc16_ccitt_false
from knxplain.configuration.image import (IMAGE_VERSION, _covered, _procedure_segments, _proven_values,
                                          _validate_overlaps, build_image, coupler_snapshot, digest, inventory,
                                          verify_image)
from knxplain.configuration.table_formats.router import format_filter
from knxplain.configuration.tables import TableConfigurationError
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.table_image import TableError, format_group_address
from knxplain.downloads.resources import filter_resource
from knxplain.products.application import Application

PRODUCT = 'ab' * 32


@pytest.fixture(autouse=True)
def fresh_decoder_cache():
    """The decoder keeps readings in a module cache; a mutated build must decode again."""
    decoding._CACHE.clear()
    yield
    decoding._CACHE.clear()


@pytest.fixture
def product():
    return Product()


def build(product, parameters=None, snapshot=None, **options):
    snapshot = snapshot if snapshot is not None else reading(product)
    return build_image(product.app, snapshot, parameters or {}, address=ADDRESS, product_sha256=product.sha256,
                       **options)


def changed(*patches):
    """The standard device bytes with the given (position, value) pairs replaced: changed((0, 200))."""
    raw = bytearray(device_data())
    for offset, value in patches:
        raw[offset] = value
    return bytes(raw)


def segment_bytes(image):
    return bytes.fromhex(next(s for s in image['segments'] if s['id'] == SEGMENT)['data_hex'])


def codes(image):
    return [b['code'] for b in image['blockers']]


class TestDigest:
    def test_it_is_the_sha256_of_compact_json_with_sorted_keys(self):
        expected = hashlib.sha256(b'{"a":[1,2],"b":{"c":null,"d":true}}').hexdigest()

        assert digest({'b': {'d': True, 'c': None}, 'a': [1, 2]}) == expected

    def test_non_ascii_characters_are_hashed_as_utf8(self):
        assert digest({'k': 'ä'}) == hashlib.sha256('{"k":"ä"}'.encode()).hexdigest()

    def test_the_key_order_does_not_matter(self):
        assert digest({'a': 1, 'b': 2}) == digest({'b': 2, 'a': 1})

    def test_another_value_gives_another_digest(self):
        assert digest({'a': 1}) != digest({'a': 2})


class TestUnchangedImage:
    """Without requested changes the candidate repeats the reading and proves only that it did."""

    def test_the_header_names_the_device_the_application_and_the_product(self, product):
        image = build(product)

        assert image['format'] == 'knxplain-offline-image-candidate'
        assert image['version'] == IMAGE_VERSION == 11
        assert image['address'] == ADDRESS
        assert image['application'] == APP
        assert image['product_sha256'] == product.sha256

    def test_nothing_is_ready_and_nothing_is_written(self, product):
        image = build(product)

        assert image['download_ready'] is False
        assert image['restore_ready'] is False
        assert image['written'] is False

    def test_the_reading_is_embedded_as_a_copy_and_named_by_its_digest(self, product):
        snapshot = reading(product)

        image = build(product, snapshot=snapshot)

        assert image['source_snapshot'] == snapshot
        assert image['source_snapshot'] is not snapshot
        assert image['snapshot_sha256'] == digest(snapshot)

    def test_the_reading_is_not_changed(self, product):
        snapshot = reading(product)
        before = copy.deepcopy(snapshot)

        build(product, {ref('byte'): '99'}, snapshot=snapshot)

        assert snapshot == before

    def test_the_segment_bytes_are_the_captured_bytes_with_their_hashes(self, product):
        image = build(product)

        (segment,) = image['segments']
        assert segment['id'] == SEGMENT
        assert bytes.fromhex(segment['data_hex']) == device_data()
        assert segment['sha256'] == hashlib.sha256(device_data()).hexdigest()
        assert segment['candidate_crc16_ccitt_false'] == f'{crc16_ccitt_false(device_data()):04x}'

    def test_no_change_is_recorded(self, product):
        image = build(product)

        assert image['changes'] == []
        assert image['parameters'] == {}

    def test_the_checks_name_what_was_proven(self, product):
        assert build(product)['checks'] == {'source_validated': True, 'scalar_roundtrip': True,
                                            'unrequested_bits_preserved': True}

    def test_the_tables_are_taken_from_the_reading(self, product):
        image = build(product)

        assert image['tables'] == reading(product)['tables']
        assert image['table_segments'] == []
        assert image['group_object_table'] is None
        assert image['properties'] == []
        assert image['load_properties'] == []
        assert image['supplemental_segments'] == []
        assert image['candidate_mcb'] is None

    def test_a_product_without_security_needs_no_security_mode(self, product):
        assert 'security_mode_required' not in build(product)

    def test_the_optional_records_are_absent(self, product):
        image = build(product)

        for key in ('table_configuration', 'table_resource_segments', 'warnings', 'not_written', 'fixup_results',
                    'table_additions', 'project_download_policy', 'project_application_xml_base64', 'load_context',
                    'derived_parameters', 'calculation_results'):
            assert key not in image

    def test_the_digest_covers_the_whole_candidate(self, product):
        image = build(product)

        assert image['sha256'] == digest({k: v for k, v in image.items() if k != 'sha256'})

    def test_the_same_input_gives_the_same_candidate(self, product):
        assert build(product) == build(product)

    def test_the_candidate_is_plain_json(self, product):
        image = build(product)

        assert json.loads(json.dumps(image)) == image

    def test_the_load_plan_and_its_binding_belong_to_the_candidate(self, product):
        image = build(product)

        assert image['load_plan']['format'] == 'knxplain-offline-load-program'
        assert 'download_resources' in image
        assert 'bound_load_plan' in image
        assert image['manufacturer_background']['segments'] == []
        assert image['legacy_parameter_image']['complete'] is True


class TestBitPatches:
    """Each parameter changes its own bits; every other bit of the segment stays as captured."""

    @pytest.mark.parametrize(('name', 'value', 'patch'), [
        ('byte', '200', ((0, 200),)),
        ('byte', '0', ((0, 0),)),
        ('signed', '-100', ((1, 0x9c),)),
        ('signed', '100', ((1, 100),)),
        ('signed', '-1', ((1, 0xff),)),
        ('high', '15', ((2, 0xf7),)),
        ('high', '0', ((2, 0x07),)),
        ('low', '0', ((2, 0x30),)),
        ('low', '15', ((2, 0x3f),)),
        ('mode', '2', ((3, 0x95),)),
        ('mode', '0', ((3, 0x15),)),
        ('flag', '0', ((3, 0x54),)),
        ('word', '60000', ((4, 0xea), (5, 0x60))),
        ('word', '0', ((4, 0), (5, 0))),
        ('delay', '100', ((12, 100),)),
    ])
    def test_the_value_is_encoded_into_its_bits_and_the_rest_stays(self, product, name, value, patch):
        image = build(product, {ref(name): value})

        assert segment_bytes(image) == changed(*patch)

    def test_a_float_is_encoded_in_the_dpt9_form(self, product):
        image = build(product, {ref('temp'): '-5.5'})

        assert segment_bytes(image)[6:8] == bytes(DPT2ByteFloat.to_knx(-5.5).value)
        assert segment_bytes(image)[:6] == device_data()[:6]
        assert segment_bytes(image)[8:] == device_data()[8:]

    @pytest.mark.parametrize(('value', 'raw'), [('xyz', b'xyz\0'), ('abcd', b'abcd'), ('a', b'a\0\0\0'),
                                                ('', b'\0\0\0\0')])
    def test_a_text_is_padded_with_zero_bytes(self, product, value, raw):
        image = build(product, {ref('text'): value})

        assert segment_bytes(image) == changed(*enumerate(raw, 8))

    def test_two_parameters_in_one_byte_change_independently(self, product):
        image = build(product, {ref('high'): '1', ref('low'): '2'})

        assert segment_bytes(image) == changed((2, 0x12))

    def test_a_value_equal_to_the_captured_one_changes_no_byte(self, product):
        image = build(product, {ref('byte'): '10', ref('mode'): '1'})

        assert segment_bytes(image) == device_data()
        assert [c['id'] for c in image['changes']] == sorted([ref('byte'), ref('mode')])

    def test_many_parameters_change_all_their_bytes_and_no_other(self, product):
        values = {ref('byte'): '200', ref('signed'): '-100', ref('word'): '60000', ref('delay'): '100',
                  ref('text'): 'xyz'}

        image = build(product, values)

        assert segment_bytes(image) == changed((0, 200), (1, 0x9c), (4, 0xea), (5, 0x60), (12, 100), (8, 0x78),
                                               (9, 0x79), (10, 0x7a), (11, 0))

    def test_the_candidate_hashes_follow_the_new_bytes(self, product):
        image = build(product, {ref('byte'): '200'})

        (segment,) = image['segments']
        raw = bytes.fromhex(segment['data_hex'])
        assert segment['sha256'] == hashlib.sha256(raw).hexdigest()
        assert segment['candidate_crc16_ccitt_false'] == f'{crc16_ccitt_false(raw):04x}'
        assert segment['candidate_crc16_ccitt_false'] != f'{crc16_ccitt_false(device_data()):04x}'

    def test_the_embedded_reading_keeps_the_captured_bytes(self, product):
        image = build(product, {ref('byte'): '200'})

        assert image['source_snapshot']['segments'][0]['data_hex'] == device_data().hex()

    def test_the_requested_parameters_are_part_of_the_candidate(self, product):
        image = build(product, {ref('byte'): '200', ref('mode'): '2'})

        assert image['parameters'] == {ref('byte'): '200', ref('mode'): '2'}
        assert 'derived_parameters' not in image


class TestChangeRecords:
    def test_a_record_names_the_value_before_and_after_and_the_mask(self, product):
        image = build(product, {ref('mode'): '2'})

        assert image['changes'] == [{'id': ref('mode'), 'before': '1', 'after': '2', 'target': ['segment', SEGMENT],
                                     'offset': 3, 'mask_hex': 'c0'}]

    def test_the_mask_of_a_two_byte_field_covers_both_bytes(self, product):
        (record,) = build(product, {ref('word'): '5'})['changes']

        assert (record['offset'], record['mask_hex'], record['before'], record['after']) == (4, 'ffff', '256', '5')

    @pytest.mark.parametrize(('name', 'mask'), [('high', 'f0'), ('low', '0f'), ('flag', '01'), ('byte', 'ff')])
    def test_the_mask_marks_the_bits_of_the_field(self, product, name, mask):
        (record,) = build(product, {ref(name): '0'})['changes']

        assert record['mask_hex'] == mask

    def test_the_records_follow_the_sorted_parameter_ids(self, product):
        image = build(product, {ref('delay'): '1', ref('byte'): '1', ref('signed'): '1', ref('word'): '1'})

        keys = [c['id'] for c in image['changes']]
        assert keys == sorted(keys)
        assert len(keys) == 4

    def test_the_value_before_comes_from_the_reading(self, product):
        snapshot = reading(product, changed((0, 77)))

        (record,) = build(product, {ref('byte'): '1'}, snapshot=snapshot)['changes']

        assert record['before'] == '77'


class TestTextEncoding:
    """A text needs an encoding. The image takes ASCII unless the load context names one."""

    def test_the_default_encoding_is_recorded_in_the_load_context(self, product):
        image = build(product, {ref('text'): 'abc'})

        assert image['load_context'] == {'text_encoding': 'ascii'}

    @pytest.mark.parametrize(('encoding', 'raw'), [('utf-8', b'\xc3\xa4'), ('cp1252', b'\xe4'),
                                                   ('iso-8859-1', b'\xe4')])
    def test_the_named_encoding_decides_the_bytes(self, product, encoding, raw):
        image = build(product, {ref('text'): 'ä'}, load_context={'text_encoding': encoding})

        assert segment_bytes(image)[8:8 + len(raw)] == raw
        assert image['load_context'] == {'text_encoding': encoding}

    def test_a_character_that_the_encoding_cannot_hold_is_refused(self, product):
        with pytest.raises(ValueError):
            build(product, {ref('text'): 'ä'})

    def test_a_text_that_is_too_long_is_refused(self, product):
        with refused():
            build(product, {ref('text'): 'abcde'})

    def test_a_change_without_text_adds_no_load_context(self, product):
        assert 'load_context' not in build(product, {ref('byte'): '1'})

    def test_another_load_context_key_is_kept_next_to_the_encoding(self, product):
        image = build(product, {ref('text'): 'abc'}, load_context={'sparse_transfer': False})

        assert image['load_context'] == {'text_encoding': 'ascii', 'sparse_transfer': False}


class TestRefusedChanges:
    """A change that cannot be proven refuses the whole candidate."""

    def test_an_unknown_parameter_is_refused(self, product):
        with refused():
            build(product, {f'{APP}_R-99': '1'})

    @pytest.mark.parametrize(('name', 'value'), [('byte', '201'), ('byte', '-1'), ('signed', '101'),
                                                 ('signed', '-101'), ('mode', '3'), ('flag', '2'),
                                                 ('word', '60001'), ('temp', '41'), ('delay', '101'),
                                                 ('byte', 'x'), ('byte', '')])
    def test_a_value_outside_the_declaration_is_refused(self, product, name, value):
        with refused():
            build(product, {ref(name): value})

    def test_a_value_that_is_no_string_is_refused(self, product):
        with refused():
            build(product, {ref('byte'): 5})

    def test_a_value_of_65_characters_is_refused(self, product):
        with refused():
            build(product, {ref('text'): 'a' * 65})

    def test_a_parameter_whose_bytes_were_not_read_is_refused(self):
        product = Product(names=STANDARD + ('far',))

        with refused():
            build(product, {ref('far'): '5'})

    def test_overlapping_parameters_with_contradicting_values_are_refused(self):
        product = Product(names=STANDARD + ('overlap',))

        with refused():
            build(product, {ref('high'): '1', ref('overlap'): '32'})

    def test_overlapping_parameters_that_differ_only_in_one_bit_are_refused(self):
        product = Product(names=STANDARD + ('overlap',))

        with refused():
            build(product, {ref('high'): '1', ref('overlap'): '0'})

    def test_overlapping_parameters_with_agreeing_values_are_accepted(self):
        product = Product(names=STANDARD + ('overlap',))

        image = build(product, {ref('high'): '2', ref('overlap'): '32'})

        assert segment_bytes(image)[2] == 0x20

    def test_a_parameter_in_an_inactive_branch_is_refused(self):
        dynamic = block(rr(13), choose(13, when('2', rr(1))))
        product = Product(names=('byte', 'selector'), dynamic=dynamic)

        with refused():
            build(product, {ref('byte'): '5'})

    def test_a_parameter_that_the_requested_selector_activates_is_accepted(self):
        dynamic = block(rr(13), choose(13, when('2', rr(1))))
        product = Product(names=('byte', 'selector'), dynamic=dynamic)

        image = build(product, {ref('byte'): '5', ref('selector'): '2'})

        assert segment_bytes(image) == changed((0, 5), (13, 0x80))

    def test_a_reading_of_another_device_is_refused(self, product):
        with pytest.raises(decoding.SnapshotError):
            build_image(product.app, reading(product), {}, address='1.1.6', product_sha256=product.sha256)

    def test_a_reading_of_another_product_file_is_refused(self, product):
        with pytest.raises(decoding.SnapshotError):
            build_image(product.app, reading(product), {}, address=ADDRESS, product_sha256='00' * 32)


class TestParametersWithoutDeviceBytes:
    """A parameter that the device does not store is not written; the image says so."""

    def test_a_helper_parameter_without_storage_is_listed_as_not_written(self):
        product = Product(names=STANDARD + ('helper',))

        image = build(product, {ref('helper'): '7'})

        assert image['not_written'] == [{'id': ref('helper'), 'text': 'Text helper'}]
        assert image['changes'] == []
        assert segment_bytes(image) == device_data()

    def test_without_a_title_the_id_names_the_parameter(self):
        xml = Product(names=STANDARD + ('helper',)).xml.replace(' Text="Text helper"', '')

        image = build(Product(xml), {ref('helper'): '7'})

        assert image['not_written'] == [{'id': ref('helper'), 'text': ref('helper')}]

    def test_a_text_without_storage_is_a_local_value_and_not_listed(self):
        product = Product(names=STANDARD + ('label',))

        image = build(product, {ref('label'): 'q'})

        assert 'not_written' not in image
        assert image['changes'] == []
        assert segment_bytes(image) == device_data()
        assert image['parameters'] == {ref('label'): 'q'}

    def test_the_other_changes_are_still_written(self):
        product = Product(names=STANDARD + ('helper',))

        image = build(product, {ref('helper'): '7', ref('byte'): '9'})

        assert [c['id'] for c in image['changes']] == [ref('byte')]
        assert segment_bytes(image)[0] == 9

    @pytest.mark.parametrize(('name', 'value'), [('helper', '7'), ('label', 'q')])
    def test_a_change_that_sorts_after_one_without_storage_is_still_written(self, name, value):
        product = Product(names=STANDARD + (name,))

        image = build(product, {ref(name): value, ref('signed'): '9'})

        assert [c['id'] for c in image['changes']] == [ref('signed')]
        assert segment_bytes(image)[1] == 9


class TestBlockers:
    """What keeps the candidate from being a download: general gaps, and the effects of the requested changes."""

    GENERAL = ['hardware_identity_not_verified', 'capture_atomicity_not_proven', 'load_procedure_not_verified',
               'restore_readback_not_verified']

    def test_an_unchanged_image_has_only_the_general_blockers(self, product):
        assert codes(build(product)) == self.GENERAL

    def test_a_change_adds_the_blockers_for_effects_and_tables(self, product):
        image = build(product, {ref('byte'): '1'})

        assert codes(image) == self.GENERAL + ['derived_download_effects_not_verified',
                                               'active_objects_and_link_tables_not_rebuilt']
        assert image['blockers'][4]['items'] == []

    def test_the_effects_blocker_names_the_transformations_of_the_product(self):
        product = Product(static='<Extension/>')

        blocker = build(product, {ref('byte'): '1'})['blockers'][4]

        assert blocker == {'code': 'derived_download_effects_not_verified', 'items': ['Extension']}

    def test_a_reading_without_tables_leaves_a_gap(self, product):
        image = build(product, snapshot=reading(product, tables=False))

        assert codes(image)[0] == 'missing_tables'
        assert image['evidence']['tables'] == {'status': 'missing'}
        assert image['tables'] is None

    @pytest.mark.parametrize(('attribute', 'flagged'), [('ConvertedFromPreEts4Data="true"', True),
                                                        ('PreEts4Style="true"', True),
                                                        ('ConvertedFromPreEts4Data="false"', False),
                                                        ('PreEts4Style="false"', False)])
    def test_a_program_of_the_old_ets_style_leaves_a_gap(self, attribute, flagged):
        product = Product(program=f'ApplicationNumber="176" ApplicationVersion="11" {attribute}')

        image = build(product)

        found = [b['code'] for b in image['evidence']['blockers']]
        assert ('legacy_download_semantics_unverified' in found) is flagged

    @pytest.mark.parametrize(('attribute', 'secure'), [('IsSecureEnabled="true"', True), ('IsSecureEnabled="1"', True),
                                                       ('IsSecureEnabled="false"', False)])
    def test_a_product_with_security_needs_the_security_mode_off(self, attribute, secure):
        product = Product(program=f'ApplicationNumber="176" ApplicationVersion="11" {attribute}')

        image = build(product)

        assert ('security_mode_and_restore_requirements_unverified' in codes(image)) is secure
        assert image.get('security_mode_required') == ('off' if secure else None)

    def test_the_blockers_of_the_image_are_those_of_the_evidence_plus_its_own(self, product):
        image = build(product, {ref('byte'): '1'})

        assert image['blockers'][:4] == image['evidence']['blockers']
        assert len(image['evidence']['blockers']) == 4

    def test_the_inventory_decodes_the_reading_itself_when_no_report_is_given(self, product):
        snapshot = reading(product)

        found = inventory(product.app, snapshot, address=ADDRESS, product_sha256=product.sha256)

        assert found == build(product, snapshot=snapshot)['evidence']
        assert [r['value'] for r in found['parameter_roles']][:3] == ['10', '-5', '3']

    def test_a_product_without_a_dynamic_part_has_no_calculations(self, product):
        xml = re.sub(r'<Dynamic>.*</Dynamic>', '', product.xml)
        bare = Product(xml)

        result = evidence(bare, reading(bare))

        assert result['calculations'] == []

    def test_the_evidence_never_claims_readiness(self, product):
        evidence = build(product)['evidence']

        assert evidence['restore_ready'] is False
        assert evidence['download_ready'] is False
        assert evidence['written'] is False
        assert evidence['acquisition_complete'] is True
        assert evidence['version'] == 1


class TestVerifyImage:
    """The image is regenerated from its raw reading; stored flags and hashes are never trusted."""

    def verify(self, product, image):
        return verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256)

    def test_a_fresh_image_verifies_and_returns_its_checks(self, product):
        image = build(product, {ref('byte'): '9'})

        assert self.verify(product, image) == image['checks']

    def test_an_unchanged_image_verifies(self, product):
        assert self.verify(product, build(product)) == {'source_validated': True, 'scalar_roundtrip': True,
                                                        'unrequested_bits_preserved': True}

    def test_an_image_after_a_json_round_trip_verifies(self, product):
        image = json.loads(json.dumps(build(product, {ref('text'): 'abc', ref('mode'): '2'})))

        assert self.verify(product, image)

    @pytest.mark.parametrize('image', [None, [], 'image', 0])
    def test_something_that_is_no_image_is_refused(self, product, image):
        with refused():
            self.verify(product, image)

    def test_another_format_name_is_refused(self, product):
        image = build(product) | {'format': 'something-else'}

        with refused():
            self.verify(product, image)

    @pytest.mark.parametrize('version', [IMAGE_VERSION - 1, IMAGE_VERSION + 1, None, '11'])
    def test_another_image_version_is_refused(self, product, version):
        image = build(product) | {'version': version}

        with refused():
            self.verify(product, image)

    def test_an_edited_segment_is_found(self, product):
        image = build(product, {ref('byte'): '9'})
        image['segments'][0]['data_hex'] = '00' + image['segments'][0]['data_hex'][2:]

        with refused():
            self.verify(product, image)

    def test_a_changed_success_flag_is_found(self, product):
        image = build(product)
        image['download_ready'] = True

        with refused():
            self.verify(product, image)

    def test_a_changed_request_is_found(self, product):
        image = build(product, {ref('byte'): '9'})
        image['parameters'] = {ref('byte'): '8'}

        with refused():
            self.verify(product, image)

    def test_the_load_context_is_applied_again(self, product):
        image = build(product, {ref('text'): 'ä'}, load_context={'text_encoding': 'utf-8'})

        assert self.verify(product, image) == image['checks']
        image['load_context'] = {'text_encoding': 'cp1252'}
        with refused():
            self.verify(product, image)


class TestProvenValues:
    """Only values the reading proves feed the calculations; a sampled value is a guess of the decoder."""

    def test_a_sampled_value_is_left_out(self):
        report = {'values': {'a': '1', 'b': '2', 'c': '3'},
                  'parameters': [{'id': 'a', 'variation': 'sampled'}, {'id': 'b', 'variation': 'fixed'}, {'id': 'c'}]}

        assert _proven_values(report) == {'b': '2', 'c': '3'}


class TestDerivedParameters:
    """A formula can carry a change into a stored parameter; the image writes that value too."""

    def derived_product(self, formula='b = a * 2;', right='word'):
        return Product(names=STANDARD + ('helper',), static=calculation('helper', right, lr=formula))

    def test_a_change_of_a_parameter_without_storage_writes_the_derived_stored_value(self):
        product = self.derived_product()

        image = build(product, {ref('helper'): '7'})

        assert segment_bytes(image) == changed((4, 0), (5, 14))
        assert [c['id'] for c in image['changes']] == [ref('word')]
        assert image['derived_parameters'] == {ref('word'): '14'}

    def test_the_request_and_the_derived_values_stay_apart(self):
        image = build(self.derived_product(), {ref('helper'): '7'})

        assert image['parameters'] == {ref('helper'): '7'}
        (record,) = image['calculation_results']
        assert record['inputs'] == [ref('helper')]
        assert record['values'] == {ref('word'): '14'}
        assert record['direction'] == 'lr'

    def test_the_driving_parameter_without_storage_is_not_listed_as_not_written(self):
        image = build(self.derived_product(), {ref('helper'): '7'})

        assert 'not_written' not in image

    def test_the_blockers_name_the_calculation(self):
        image = build(self.derived_product(), {ref('helper'): '7'})

        assert image['blockers'][4] == {'code': 'derived_download_effects_not_verified',
                                        'items': ['ParameterCalculation']}

    def test_a_derived_value_at_the_limit_is_written(self):
        product = self.derived_product(right='byte')

        image = build(product, {ref('helper'): '100'})

        assert segment_bytes(image)[0] == 200

    def test_a_derived_value_above_the_limit_is_refused(self):
        product = self.derived_product(right='byte')

        with pytest.raises(ValueError):
            build(product, {ref('helper'): '101'})

    def test_a_derived_value_below_the_limit_is_refused(self):
        product = self.derived_product('b = a - 120;', right='signed')

        with pytest.raises(ValueError):
            build(product, {ref('helper'): '19'})

    def test_a_negative_derived_value_at_the_limit_is_written(self):
        product = self.derived_product('b = a - 120;', right='signed')

        image = build(product, {ref('helper'): '20'})

        assert segment_bytes(image)[1] == 0x9c

    def test_a_derived_enumeration_value_is_written(self):
        product = self.derived_product('b = a;', right='mode')

        image = build(product, {ref('helper'): '2'})

        assert segment_bytes(image)[3] == 0x95

    def test_a_derived_enumeration_value_outside_the_options_is_refused(self):
        product = self.derived_product('b = a;', right='mode')

        with pytest.raises(ValueError):
            build(product, {ref('helper'): '3'})

    @pytest.mark.parametrize('right', ['temp', 'delay', 'text'])
    def test_a_derived_value_of_another_kind_is_refused(self, right):
        product = self.derived_product('b = a;', right=right)

        with refused():
            build(product, {ref('helper'): '1'})

    def test_a_stored_driver_keeps_its_own_change_next_to_the_derived_one(self):
        product = Product(static=calculation('byte', 'word', lr='b = a * 2;'))

        image = build(product, {ref('byte'): '7'})

        assert segment_bytes(image) == changed((0, 7), (4, 0), (5, 14))
        assert [c['id'] for c in image['changes']] == [ref('byte'), ref('word')]

    def test_a_change_without_a_formula_derives_nothing(self):
        product = Product(static=calculation('byte', 'word', lr='b = a * 2;'))

        image = build(product, {ref('mode'): '2'})

        assert 'derived_parameters' not in image and 'calculation_results' not in image

    def test_the_derived_image_verifies(self):
        product = self.derived_product()
        image = build(product, {ref('helper'): '7'})

        assert verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256) == image['checks']


class TestLoadContext:
    """The load context is checked field by field and kept as given."""

    @pytest.mark.parametrize('context', [
        {}, {'sparse_transfer': True}, {'sparse_transfer': False}, {'text_encoding': 'ascii'},
        {'text_encoding': 'utf-8'}, {'text_encoding': 'cp1252'}, {'text_encoding': 'iso-8859-1'},
        {'online_task_identity_hex': ''}, {'online_task_identity_hex': '0102030405'},
        {'module_load_context': {'anything': [1, 2]}}, {'load_selector_values': {}},
    ])
    def test_a_supported_context_is_kept(self, product, context):
        image = build(product, load_context=context)

        assert image['load_context'] == context
        assert image['load_context'] is not context

    @pytest.mark.parametrize('context', [
        {'unknown': 1}, {'sparse_transfer': 1}, {'sparse_transfer': 'yes'}, {'sparse_transfer': None},
        {'text_encoding': 'utf-16'}, {'text_encoding': 'UTF-8'}, {'text_encoding': None},
        {'online_task_identity_hex': '010203040506'}, {'online_task_identity_hex': 'zz'},
        {'online_task_identity_hex': 1}, {'online_task_identity_hex': '012'},
        {'load_selector_values': []}, {'load_selector_values': {'x': '1'}},
    ])
    def test_an_unsupported_context_is_refused(self, product, context):
        with pytest.raises(ValueError):
            build(product, load_context=context)

    @pytest.mark.parametrize('context', [[], 'text', 5, ()])
    def test_a_context_that_is_no_mapping_is_refused(self, product, context):
        with pytest.raises(ValueError):
            build(product, load_context=context)

    @pytest.mark.parametrize('context', [[], 'text', 5])
    def test_a_context_that_is_no_mapping_is_refused_with_changes_too(self, product, context):
        with pytest.raises(ValueError):
            build(product, {ref('byte'): '1'}, load_context=context)

    def test_the_longest_identity_is_five_bytes(self, product):
        build(product, load_context={'online_task_identity_hex': 'ab' * 5})
        with pytest.raises(ValueError):
            build(product, load_context={'online_task_identity_hex': 'ab' * 5 + '0'})

    def test_the_context_is_part_of_the_verified_image(self, product):
        image = build(product, load_context={'sparse_transfer': True})

        assert verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256)
        image['load_context'] = {'sparse_transfer': False}
        with refused():
            verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256)


class TestDownloadOptions:
    """A selector of the load procedure that the device does not store is chosen in the load context."""

    @pytest.fixture
    def optioned(self):
        return Product(names=STANDARD + ('option',), static=option_procedure())

    def test_an_explicit_option_is_kept_in_the_load_context(self, optioned):
        context = {'load_selector_values': {ref('option'): '1'}}

        image = build(optioned, {ref('byte'): '3'}, load_context=context)

        assert image['load_context'] == context
        assert segment_bytes(image)[0] == 3

    def test_an_option_without_changes_is_accepted(self, optioned):
        image = build(optioned, load_context={'load_selector_values': {ref('option'): '1'}})

        assert image['load_context'] == {'load_selector_values': {ref('option'): '1'}}

    def test_a_value_outside_the_options_is_refused(self, optioned):
        with refused():
            build(optioned, {ref('byte'): '3'}, load_context={'load_selector_values': {ref('option'): '7'}})

    def test_a_parameter_that_is_no_option_is_refused(self, optioned):
        with refused():
            build(optioned, load_context={'load_selector_values': {ref('byte'): '1'}})

    def test_an_option_that_is_also_changed_is_refused(self, optioned):
        with refused():
            build(optioned, {ref('option'): '1'}, load_context={'load_selector_values': {ref('option'): '1'}})

    def test_an_option_makes_a_parameter_available_for_the_change(self):
        dynamic = block(rr(16), choose(16, when('1', rr(1))))
        product = Product(names=('byte', 'option'), dynamic=dynamic, static=option_procedure())

        image = build(product, {ref('byte'): '3'}, load_context={'load_selector_values': {ref('option'): '1'}})

        assert segment_bytes(image)[0] == 3
        with refused():
            build(product, {ref('byte'): '3'})

    def test_the_verified_image_applies_the_option_again(self, optioned):
        image = build(optioned, load_context={'load_selector_values': {ref('option'): '1'}})

        assert verify_image(optioned.app, image, address=ADDRESS, product_sha256=optioned.sha256) == image['checks']


class TestCovered:
    """A region counts as read when the logged requests cover it without a gap."""

    def memory(self, *ranges, kind='MemoryRead'):
        return [{'type': kind, 'address': start, 'count': count} for start, count in ranges]

    def test_one_read_over_the_region_covers_it(self):
        assert _covered(self.memory((10, 5)), 'memory', 10, 5) is True

    def test_a_read_that_stops_one_byte_early_does_not_cover(self):
        assert _covered(self.memory((10, 4)), 'memory', 10, 5) is False

    def test_a_read_that_starts_one_byte_late_does_not_cover(self):
        assert _covered(self.memory((11, 4)), 'memory', 10, 5) is False

    def test_a_larger_read_covers(self):
        assert _covered(self.memory((0, 100)), 'memory', 10, 5) is True

    def test_reads_that_touch_cover_together(self):
        assert _covered(self.memory((10, 2), (12, 3)), 'memory', 10, 5) is True

    def test_reads_in_any_order_cover_together(self):
        assert _covered(self.memory((12, 3), (10, 2)), 'memory', 10, 5) is True

    def test_reads_with_a_gap_do_not_cover(self):
        assert _covered(self.memory((10, 2), (13, 2)), 'memory', 10, 5) is False

    def test_overlapping_reads_cover_together(self):
        assert _covered(self.memory((10, 3), (12, 3)), 'memory', 10, 5) is True

    def test_an_extended_read_counts_like_a_read(self):
        assert _covered(self.memory((10, 5), kind='MemoryExtendedRead'), 'memory', 10, 5) is True

    def test_another_request_type_does_not_cover(self):
        assert _covered(self.memory((10, 5), kind='PropertyValueRead'), 'memory', 10, 5) is False

    def test_no_request_covers_nothing(self):
        assert _covered([], 'memory', 10, 5) is False

    def test_an_empty_region_is_always_covered(self):
        assert _covered([], 'memory', 10, 0) is True

    def test_a_read_that_starts_before_the_region_covers_it(self):
        assert _covered(self.memory((2, 20)), 'memory', 10, 5) is True

    def test_a_later_read_after_a_gap_does_not_bridge_it(self):
        assert _covered(self.memory((0, 3), (10, 5)), 'memory', 10, 5) is True
        assert _covered(self.memory((0, 3), (12, 3)), 'memory', 10, 5) is False

    def property_reads(self, *rows):
        return [{'type': 'PropertyValueRead', 'object_index': i, 'property_id': p, 'start_index': s, 'count': c}
                for i, p, s, c in rows]

    def test_property_elements_are_covered_by_reads_of_the_same_property(self):
        audit = self.property_reads((3, 23, 1, 4))

        assert _covered(audit, 'property', 1, 4, index=3, pid=23) is True
        assert _covered(audit, 'property', 1, 5, index=3, pid=23) is False

    def test_a_read_of_another_object_or_property_does_not_cover(self):
        audit = self.property_reads((4, 23, 1, 4), (3, 24, 1, 4))

        assert _covered(audit, 'property', 1, 4, index=3, pid=23) is False

    def test_a_property_read_that_starts_after_the_first_element_does_not_cover_it(self):
        audit = self.property_reads((3, 23, 2, 3))

        assert _covered(audit, 'property', 1, 4, index=3, pid=23) is False
        assert _covered(audit, 'property', 2, 3, index=3, pid=23) is True

    def test_property_reads_in_pieces_cover_together(self):
        audit = self.property_reads((3, 23, 3, 2), (3, 23, 1, 2))

        assert _covered(audit, 'property', 1, 4, index=3, pid=23) is True

    def test_a_property_read_without_start_index_starts_at_zero(self):
        audit = [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 23, 'count': 5}]

        assert _covered(audit, 'property', 1, 4, index=3, pid=23) is True

    def test_a_property_read_without_start_index_ends_one_element_early(self):
        audit = [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 23, 'count': 4}]

        assert _covered(audit, 'property', 1, 4, index=3, pid=23) is False

    def test_a_property_read_without_start_index_covers_from_zero(self):
        audit = [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 23, 'count': 1}]

        assert _covered(audit, 'property', 0, 1, index=3, pid=23) is True

    def test_a_property_read_without_count_covers_nothing(self):
        audit = [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 23, 'start_index': 1}]

        assert _covered(audit, 'property', 1, 1, index=3, pid=23) is False

    def test_memory_reads_do_not_cover_properties_and_the_other_way_round(self):
        assert _covered(self.memory((1, 10)), 'property', 1, 4, index=3, pid=23) is False
        assert _covered(self.property_reads((3, 23, 1, 4)), 'memory', 1, 4) is False


class TestOverlaps:
    """Regions of one image must not contradict each other, whatever kind of region holds the bytes."""

    def region(self, address, data):
        return {'address': address, 'data_hex': data.hex()}

    def relative(self, index, offset, size):
        return {'kind': 'relative', 'object_index': index, 'offset': offset, 'size': size, 'data_hex': '00' * size}

    def test_regions_that_agree_in_the_overlap_are_accepted(self):
        _validate_overlaps([self.region(0, b'\1\2\3'), self.region(2, b'\3\4')], None, [])

    def test_regions_that_disagree_in_the_overlap_are_refused(self):
        with refused():
            _validate_overlaps([self.region(0, b'\1\2\3'), self.region(2, b'\x09\4')], None, [])

    def test_a_disagreement_in_the_last_byte_of_the_overlap_is_found(self):
        with refused():
            _validate_overlaps([self.region(0, b'\1\2\3\4'), self.region(2, b'\3\x09\5')], None, [])

    def test_a_disagreement_in_the_first_byte_of_the_overlap_is_found(self):
        with refused():
            _validate_overlaps([self.region(0, b'\1\2\3\4'), self.region(2, b'\x09\4\5')], None, [])

    def test_regions_that_only_touch_are_accepted(self):
        _validate_overlaps([self.region(0, b'\1\2'), self.region(2, b'\x09\x09')], None, [])

    def test_the_inventory_compares_the_supplemental_regions_of_the_reading(self, product):
        snapshot = reading(product, supplemental_segments=[
            {'id': f'{APP}_AS-X', 'address': 256, 'data_hex': 'ff'}])

        with refused():
            evidence(product, snapshot)

    def test_a_supplemental_region_is_compared_too(self):
        with refused():
            _validate_overlaps([self.region(0, b'\1\2')], None, [self.region(1, b'\x09')])

    def test_the_first_region_is_compared_with_every_later_one(self):
        regions_ = [self.region(0, b'\1\2'), self.region(10, b'\0'), self.region(1, b'\x09'), self.region(20, b'\0')]

        with refused():
            _validate_overlaps(regions_, None, [])

    def test_a_region_of_another_object_in_between_does_not_hide_an_overlap(self):
        regions_ = [self.relative(1, 0, 4), self.relative(2, 0, 4), self.relative(1, 2, 4)]

        with refused():
            _validate_overlaps(regions_, None, [])

    def test_a_first_region_without_offset_starts_at_zero(self):
        first = self.relative(1, 0, 1)
        del first['offset']

        _validate_overlaps([first, self.relative(1, 1, 1)], None, [])

    def test_a_later_region_without_offset_starts_at_zero(self):
        later = self.relative(1, 0, 1)
        del later['offset']

        _validate_overlaps([self.relative(1, 1, 1), later], None, [])

    def test_the_table_regions_of_a_memory_reading_are_compared(self):
        tables = {'layout': 'memory', 'address_location': 1, 'address_hex': '09',
                  'association_location': 100, 'association_hex': '00'}

        with refused():
            _validate_overlaps([self.region(0, b'\1\2')], tables, [])

    def test_the_association_table_is_compared_as_well(self):
        tables = {'layout': 'memory', 'address_location': 100, 'address_hex': '00',
                  'association_location': 1, 'association_hex': '09'}

        with refused():
            _validate_overlaps([self.region(0, b'\1\2')], tables, [])

    def test_agreeing_table_regions_are_accepted(self):
        tables = {'layout': 'memory', 'address_location': 1, 'address_hex': '02',
                  'association_location': 100, 'association_hex': '00'}

        _validate_overlaps([self.region(0, b'\1\2')], tables, [])

    def test_the_tables_of_another_layout_are_not_memory_regions(self):
        tables = {'layout': 'property', 'address_location': 1, 'address_hex': '09',
                  'association_location': 1, 'association_hex': '09'}

        _validate_overlaps([self.region(0, b'\1\2')], tables, [])

    def test_symbolic_regions_of_one_object_must_not_overlap(self):
        with refused():
            _validate_overlaps([self.relative(1, 0, 4), self.relative(1, 3, 4)], None, [])

    def test_the_overlap_is_found_in_the_other_direction_too(self):
        with refused():
            _validate_overlaps([self.relative(1, 3, 4), self.relative(1, 0, 4)], None, [])

    def test_symbolic_regions_that_touch_are_accepted(self):
        _validate_overlaps([self.relative(1, 0, 4), self.relative(1, 4, 4)], None, [])
        _validate_overlaps([self.relative(1, 4, 4), self.relative(1, 0, 4)], None, [])

    def test_symbolic_regions_of_different_objects_may_share_offsets(self):
        _validate_overlaps([self.relative(1, 0, 4), self.relative(2, 0, 4)], None, [])

    def test_a_symbolic_region_without_offset_starts_at_zero(self):
        first = self.relative(1, 0, 4) | {'offset': None}
        del first['offset']

        with refused():
            _validate_overlaps([first, self.relative(1, 2, 4)], None, [])

    def test_a_symbolic_region_is_no_memory_region(self):
        _validate_overlaps([self.relative(1, 0, 4), self.region(0, b'\1')], None, [])


def evidence(product, snapshot):
    """The evidence inventory of a reading. The decoder is not under test here, so a finished (empty) report is
    handed in, as `inventory` allows; the checks of the tables and regions run for real."""
    return inventory(product.app, snapshot, address=ADDRESS, product_sha256=product.sha256,
                     decoded={'parameters': []})


def tweaked(product, change, data=None):
    snapshot = reading(product, data)
    change(snapshot)
    return snapshot


class TestMemoryTables:
    """The tables of a memory device are checked against their raw bytes, their places and the read log."""

    def test_valid_tables_are_reported_as_captured(self, product):
        result = evidence(product, reading(product))

        assert result['tables'] == {'status': 'captured', 'layout': 'memory', 'address_bytes': 7,
                                    'association_bytes': 5, 'allocations': []}

    @pytest.mark.parametrize('change', [
        lambda s: s['tables'].update(layout='bogus'),
        lambda s: s['tables'].pop('layout'),
        lambda s: s['tables'].update(address_hex=''),
        lambda s: s['tables'].update(address_hex='00'),
        lambda s: s['tables'].update(address_hex='031105' '0801'),
        lambda s: s['tables'].update(address_hex='01' '1105' '0801'),
        lambda s: s['tables'].update(association_hex=''),
        lambda s: s['tables'].update(association_hex='02' '0100'),
        lambda s: s['tables'].update(association_hex='01' '0100' '0202'),
    ], ids=['unknown layout', 'no layout', 'no address table', 'empty address table', 'short address table',
            'long address table', 'no association table', 'short association table', 'long association table'])
    def test_tables_of_an_impossible_shape_are_refused(self, product, change):
        with refused():
            evidence(product, tweaked(product, change))

    def test_an_empty_association_table_is_accepted(self, product):
        def change(snapshot):
            snapshot['tables'].update(association_hex='00', links=[])

        result = evidence(product, tweaked(product, change, data=changed((0x50, 0))))

        assert result['tables']['association_bytes'] == 1

    @pytest.mark.parametrize('location', ['278', 278.0, True, None, -1, 65536, 65535, 0x300])
    def test_a_table_place_outside_the_read_memory_is_refused(self, product, location):
        with refused():
            evidence(product, tweaked(product, lambda s: s['tables'].update(address_location=location)))

    def test_the_association_table_place_is_checked_as_well(self, product):
        with refused():
            evidence(product, tweaked(product, lambda s: s['tables'].update(association_location=0x300)))

    def test_a_missing_table_place_is_refused(self, product):
        with refused():
            evidence(product, tweaked(product, lambda s: s['tables'].pop('association_location')))

    def test_tables_that_end_exactly_where_the_reads_end_are_covered(self, product):
        data = bytearray(device_data())
        data[0xf9:0x100] = ADDRESS_TABLE
        snapshot = reading(product, bytes(data))
        snapshot['tables']['address_location'] = 0x1f9

        assert evidence(product, snapshot)['tables']['status'] == 'captured'

    def test_an_address_table_with_only_the_own_address_is_accepted(self, product):
        def change(snapshot):
            snapshot['tables'].update(address_hex='01' '1105', association_hex='00', links=[])

        result = evidence(product, tweaked(product, change, data=changed((0x16, 1), (0x50, 0))))

        assert result['tables']['address_bytes'] == 3

    def test_tables_at_the_start_of_the_memory_are_accepted(self, product):
        snapshot = reading(product)
        snapshot['tables']['address_location'] = 0
        snapshot['audit'].append({'type': 'MemoryRead', 'address': 0, 'count': 7})

        assert evidence(product, snapshot)['tables']['status'] == 'captured'

    def test_tables_that_end_exactly_at_the_end_of_the_memory_are_accepted(self, product):
        snapshot = reading(product)
        snapshot['tables']['address_location'] = 65529
        snapshot['audit'].append({'type': 'MemoryRead', 'address': 65529, 'count': 7})

        assert evidence(product, snapshot)['tables']['status'] == 'captured'

    def test_tables_that_end_one_byte_behind_the_memory_are_refused_even_if_a_read_names_them(self, product):
        snapshot = tweaked(product, lambda s: s['tables'].update(address_location=65530))
        snapshot['audit'].append({'type': 'MemoryRead', 'address': 65530, 'count': 7})

        with refused():
            evidence(product, snapshot)

    def test_tables_that_end_one_byte_after_the_reads_are_refused(self, product):
        with refused():
            evidence(product, tweaked(product, lambda s: s['tables'].update(address_location=0x1fa)))

    def test_a_read_log_that_misses_the_tables_is_refused(self, product):
        def change(snapshot):
            snapshot['audit'] = [r for r in snapshot['audit'] if r['address'] != 0x100 + 63]

        with refused():
            evidence(product, tweaked(product, change))

    def test_tables_of_another_device_address_are_refused(self, product):
        def change(snapshot):
            snapshot['tables'].update(address_hex='03' '1106' '0801' '0802')

        with refused():
            evidence(product, tweaked(product, change))

    def test_links_that_contradict_the_raw_bytes_are_refused(self, product):
        for links in ([], [[0, '1/0/1']], [[2, '1/0/2'], [0, '1/0/1']], [[0, '1/0/1'], [2, '1/0/3']]):
            with refused():
                evidence(product, tweaked(product, lambda s: s['tables'].update(links=links)))

    def test_a_reading_without_tables_has_the_status_missing(self, product):
        assert evidence(product, reading(product, tables=False))['tables'] == {'status': 'missing'}

    def test_a_group_object_table_in_the_code_segment_needs_no_extra_record(self, product):
        assert evidence(product, reading(product))['group_objects'] == {'status': 'in_code_segment'}

    def test_group_responders_of_a_power_line_product_do_not_hide_the_links(self):
        product = Product(mask='MV-1011')
        snapshot = reading(product, changed((0x19, 0x88)), mask='0x1011')
        raw = bytearray.fromhex(snapshot['tables']['address_hex'])
        raw[3] |= 0x80
        snapshot['tables']['address_hex'] = raw.hex()

        assert evidence(product, snapshot)['tables']['status'] == 'captured'

    def test_group_responder_bits_in_a_twisted_pair_product_change_the_links(self, product):
        def change(snapshot):
            raw = bytearray.fromhex(snapshot['tables']['address_hex'])
            raw[3] |= 0x80
            snapshot['tables']['address_hex'] = raw.hex()

        with refused():
            evidence(product, tweaked(product, change, changed((0x19, 0x88))))


class TestPropertyTables:
    """System B reads its tables as properties of the objects 1 to 3."""

    @pytest.fixture
    def product(self):
        return Product(mask=SYSTEM_B_MASK)

    def test_valid_tables_are_reported_as_captured(self, product):
        result = evidence(product, property_reading(product))

        assert result['tables'] == {'status': 'captured', 'layout': 'property', 'address_bytes': 6,
                                    'association_bytes': 8, 'allocations': []}
        assert result['group_objects'] == {'status': 'captured', 'bytes': 4}

    def test_compact_associations_have_two_bytes(self, product):
        snapshot = property_reading(product)
        snapshot['tables'].update(layout='property_compact', association_hex='01' '01' '02' '02',
                                  links=[[1, '2/1/5'], [2, '1/0/1']])
        snapshot['audit'][-2]['count'] = 2

        assert evidence(product, snapshot)['tables']['layout'] == 'property_compact'

    def test_compact_associations_need_not_fill_four_bytes(self, product):
        snapshot = property_reading(product)
        snapshot['tables'].update(layout='property_compact', association_hex='01' '01' '02' '02' '02' '01',
                                  links=[[1, '1/0/1'], [1, '2/1/5'], [2, '1/0/1']])
        snapshot['audit'][-2]['count'] = 3

        assert evidence(product, snapshot)['tables']['association_bytes'] == 6

    def test_an_address_table_of_two_entries_is_accepted(self, product):
        snapshot = property_reading(product)
        snapshot['tables'].update(address_hex='1105' '0801', association_hex='0001' '0001', links=[[1, '2/1/5']])
        snapshot['audit'][-3]['count'] = 2
        snapshot['audit'][-2]['count'] = 1

        assert evidence(product, snapshot)['tables']['address_bytes'] == 4

    @pytest.mark.parametrize('change', [
        lambda s: s['tables'].update(address_hex='1105' '08'),
        lambda s: s['tables'].update(association_hex='0001' '0001' '00'),
        lambda s: s['tables'].update(association_hex='0001' '0001' '0002'),
    ], ids=['odd address table', 'odd association table', 'half association entry'])
    def test_tables_of_an_impossible_shape_are_refused(self, product, change):
        with refused():
            evidence(product, tweaked_property(product, change))

    def test_an_address_table_that_the_reads_do_not_cover_is_refused(self, product):
        def change(snapshot):
            snapshot['audit'][-3]['count'] = 2

        with refused():
            evidence(product, tweaked_property(product, change))

    def test_an_association_table_that_the_reads_do_not_cover_is_refused(self, product):
        def change(snapshot):
            snapshot['audit'][-2]['count'] = 1

        with refused():
            evidence(product, tweaked_property(product, change))

    def test_reads_that_cover_more_than_the_table_are_accepted(self, product):
        def change(snapshot):
            snapshot['audit'][-3]['count'] = 9
            snapshot['audit'][-2]['count'] = 9

        assert evidence(product, tweaked_property(product, change))['tables']['status'] == 'captured'

    def test_reads_of_another_object_do_not_cover_the_table(self, product):
        def change(snapshot):
            snapshot['audit'][-3]['object_index'] = 2

        with refused():
            evidence(product, tweaked_property(product, change))

    def test_links_that_contradict_the_raw_bytes_are_refused(self, product):
        with refused():
            evidence(product, tweaked_property(product, lambda s: s['tables'].update(links=[])))

    @staticmethod
    def group_objects(count, raw):
        def change(snapshot):
            snapshot['group_object_table'].update(count=count, data_hex=raw.hex(),
                                                  sha256=hashlib.sha256(raw).hexdigest())
            snapshot['audit'][-1]['count'] = count
        return change

    def test_a_group_object_table_of_one_byte_is_accepted(self, product):
        result = evidence(product, tweaked_property(product, self.group_objects(1, b'\0')))

        assert result['group_objects'] == {'status': 'captured', 'bytes': 1}

    def test_a_group_object_table_with_entries_but_no_bytes_is_refused(self, product):
        with refused():
            evidence(product, tweaked_property(product, self.group_objects(2, b'')))

    def test_a_group_object_table_of_4096_entries_is_refused(self, product):
        with refused():
            evidence(product, tweaked_property(product, self.group_objects(4096, bytes(4096))))


def tweaked_property(product, change):
    snapshot = property_reading(product)
    change(snapshot)
    return snapshot


class TestObjectPropertyTables:
    """System 300 reads its tables from device objects that the capture resolved by object type."""

    @pytest.fixture
    def product(self):
        return Product(mask=SYSTEM300_MASK)

    def tweaked(self, product, change):
        snapshot = object_property_reading(product)
        change(snapshot)
        return snapshot

    def test_tables_at_the_resolved_indexes_are_captured(self, product):
        result = evidence(product, object_property_reading(product))

        assert result['tables']['status'] == 'captured'
        assert result['group_objects'] == {'status': 'captured', 'bytes': 4}

    def test_reads_of_the_system_b_objects_do_not_count_here(self, product):
        def change(snapshot):
            for r in snapshot['audit']:
                if r['type'] == 'PropertyValueRead' and r['object_index'] in (7, 8, 9):
                    r['object_index'] -= 6

        with refused():
            evidence(product, self.tweaked(product, change))

    @pytest.mark.parametrize('change', [
        lambda r: r[0].update(resource='GroupObjectTable'),
        lambda r: r[0].update(object_type=2),
        lambda r: r[0].update(property_id=24),
        lambda r: r[2].update(property_id=23),
        lambda r: r[0].update(object_index=None),
        lambda r: r[0].update(object_index='7'),
        lambda r: r[0].update(object_index=True),
        lambda r: r[0].update(object_index=-1),
        lambda r: r[0].update(object_index=256),
        lambda r: r[1].update(object_index=7),
        lambda r: r.pop(),
        lambda r: r.reverse(),
        lambda r: r.append(dict(r[0])),
    ], ids=['resource', 'object type', 'property', 'object table property', 'no index', 'text index', 'bool index',
            'negative index', 'index 256', 'duplicate index', 'missing record', 'order', 'extra record'])
    def test_a_record_that_does_not_match_the_mask_file_is_refused(self, product, change):
        with refused():
            evidence(product, self.tweaked(product, lambda s: change(s['table_properties'])))

    @pytest.mark.parametrize('index', [0, 255])
    def test_the_runtime_index_may_be_0_to_255(self, product, index):
        def change(snapshot):
            snapshot['table_properties'][0]['object_index'] = index
            snapshot['audit'][-3]['object_index'] = index

        assert evidence(product, self.tweaked(product, change))['tables']['status'] == 'captured'

    def test_a_runtime_index_of_256_is_refused(self, product):
        def change(snapshot):
            snapshot['table_properties'][0]['object_index'] = 256
            snapshot['audit'][-3]['object_index'] = 256

        with refused():
            evidence(product, self.tweaked(product, change))

    def test_a_reading_without_the_records_uses_the_system_b_objects(self):
        product = Product(mask=SYSTEM_B_MASK)
        snapshot = property_reading(product)

        assert 'table_properties' not in snapshot
        assert evidence(product, snapshot)['tables']['status'] == 'captured'

    def test_the_group_object_table_record_must_name_the_resolved_object(self, product):
        with refused():
            evidence(product, self.tweaked(product, lambda s: s['group_object_table'].update(object_index=3)))


class TestPropertyGroupObjects:
    """The group object table of System B is a property too; it must match its hash and its reads."""

    @pytest.fixture
    def product(self):
        return Product(mask=SYSTEM_B_MASK)

    def test_a_reading_without_the_record_leaves_a_gap(self, product):
        snapshot = property_reading(product)
        del snapshot['group_object_table']

        result = evidence(product, snapshot)

        assert result['group_objects'] == {'status': 'missing'}
        assert {'code': 'missing_group_object_table'} in result['blockers']
        assert result['declared_nonvolatile_coverage'] is False

    @pytest.mark.parametrize('change', [
        lambda r: r.update(object_index=2),
        lambda r: r.update(property_id=24),
        lambda r: r.update(count=None),
        lambda r: r.update(count='2'),
        lambda r: r.update(count=True),
        lambda r: r.update(count=-1),
        lambda r: r.update(count=4096),
        lambda r: r.update(count=3),
        lambda r: r.update(count=0),
        lambda r: r.update(data_hex=''),
        lambda r: r.update(sha256='00' * 32),
        lambda r: r.pop('sha256'),
        lambda r: r.pop('data_hex'),
    ], ids=['object', 'property', 'no count', 'text count', 'bool count', 'negative count', 'count 4096',
            'count not dividing', 'count 0 with data', 'no data', 'hash', 'no hash', 'no data key'])
    def test_a_record_that_does_not_match_is_refused(self, product, change):
        with refused():
            evidence(product, tweaked_property(product, lambda s: change(s['group_object_table'])))

    def test_an_empty_table_with_count_zero_is_accepted(self, product):
        def change(snapshot):
            snapshot['group_object_table'].update(count=0, data_hex='', sha256=hashlib.sha256(b'').hexdigest())

        result = evidence(product, tweaked_property(product, change))

        assert result['group_objects'] == {'status': 'captured', 'bytes': 0}

    def test_a_table_of_one_object_is_accepted(self, product):
        raw = bytes(2)

        def change(snapshot):
            snapshot['group_object_table'].update(count=1, data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())

        result = evidence(product, tweaked_property(product, change))

        assert result['group_objects'] == {'status': 'captured', 'bytes': 2}

    def test_the_largest_count_is_4095(self, product):
        raw = bytes(4095 * 2)

        def change(snapshot):
            snapshot['group_object_table'].update(count=4095, data_hex=raw.hex(),
                                                  sha256=hashlib.sha256(raw).hexdigest())
            snapshot['audit'][-1]['count'] = 4095

        assert evidence(product, tweaked_property(product, change))['group_objects']['bytes'] == 8190

    def test_reads_that_stop_short_are_refused(self, product):
        def change(snapshot):
            snapshot['audit'][-1]['count'] = 1

        with refused():
            evidence(product, tweaked_property(product, change))

    def test_reads_of_another_property_are_refused(self, product):
        def change(snapshot):
            snapshot['audit'][-1]['property_id'] = 51

        with refused():
            evidence(product, tweaked_property(product, change))


TABLE_SEGMENT, OBJECT_SEGMENT, APPLICATION_SEGMENT = f'{APP}_AS-0300', f'{APP}_AS-0400', f'{APP}_AS-0500'
SPLIT_CODE = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
              f'<AbsoluteSegment Id="{TABLE_SEGMENT}" Address="768" Size="16"/>'
              f'<AbsoluteSegment Id="{OBJECT_SEGMENT}" Address="1024" Size="16"/>'
              f'<AbsoluteSegment Id="{APPLICATION_SEGMENT}" Address="1280" Size="16"/>')
# the tables live in their own segment, the group objects in another, the parameters stay in the standard one
SPLIT = {'code': SPLIT_CODE,
         'tables': (f'<AddressTable CodeSegment="{TABLE_SEGMENT}" MaxEntries="8"/>'
                    f'<AssociationTable CodeSegment="{TABLE_SEGMENT}" MaxEntries="8"/>'),
         'object_table': f'CodeSegment="{OBJECT_SEGMENT}" Offset="0"'}


def regions(result):
    return {r['id']: r for r in result['regions']}


class TestRegions:
    """Each code segment of the product is a region of the inventory with a role and the state of its bytes."""

    def split_product(self, **options):
        return Product(**SPLIT, **options)

    def test_a_segment_without_size_is_a_region_of_size_zero(self):
        product = Product(Product().xml.replace('</Code>', f'<AbsoluteSegment Id="{APP}_AS-Z" Address="4096"/></Code>'))

        found = regions(evidence(product, reading(product)))

        assert found[f'{APP}_AS-Z']['size'] == 0
        assert found[f'{APP}_AS-Z']['status'] == 'missing'

    def test_every_declared_segment_is_a_region_in_the_order_of_the_product(self):
        result = evidence(self.split_product(), reading(self.split_product()))

        assert [r['id'] for r in result['regions']] == [SEGMENT, TABLE_SEGMENT, OBJECT_SEGMENT, APPLICATION_SEGMENT]
        assert {r['kind'] for r in result['regions']} == {'AbsoluteSegment'}
        assert [r['size'] for r in result['regions']] == [256, 16, 16, 16]

    def test_the_role_follows_the_use_of_the_segment(self):
        product = self.split_product()

        found = regions(evidence(product, reading(product, tables=False)))

        assert found[SEGMENT]['role'] == 'parameters'
        assert found[TABLE_SEGMENT]['role'] == 'tables'
        assert found[OBJECT_SEGMENT]['role'] == 'communication_objects'
        assert found[APPLICATION_SEGMENT]['role'] == 'application'

    def test_a_segment_with_tables_and_parameters_counts_as_tables(self, product):
        assert regions(evidence(product, reading(product)))[SEGMENT]['role'] == 'tables'

    def test_a_captured_segment_is_captured_and_verified(self):
        product = self.split_product()

        region = regions(evidence(product, reading(product)))[SEGMENT]

        assert region['status'] == 'captured'
        assert region['raw_bytes_available'] is True
        assert region['mapping_verified'] is True

    def test_a_segment_that_was_not_read_is_missing(self):
        product = self.split_product()

        found = regions(evidence(product, reading(product, tables=False)))

        for key in (TABLE_SEGMENT, OBJECT_SEGMENT, APPLICATION_SEGMENT):
            assert found[key]['status'] == 'missing'
            assert found[key]['raw_bytes_available'] is False
            assert found[key]['mapping_verified'] is False

    def test_a_table_segment_is_covered_by_the_captured_tables(self):
        product = self.split_product()
        snapshot = reading(product)
        snapshot['tables'].update(address_location=0x116, association_location=0x150)

        found = regions(evidence(product, snapshot))

        assert found[TABLE_SEGMENT]['status'] == 'actual_table_extent'
        assert found[TABLE_SEGMENT]['raw_bytes_available'] is False
        assert found[OBJECT_SEGMENT]['status'] == 'missing'

    def test_a_volatile_application_segment_needs_no_bytes(self):
        procedure = (f'<LoadProcedures><LoadProcedure><LdCtrlAbsSegment Address="1280" Size="16" MemType="2"/>'
                     f'</LoadProcedure></LoadProcedures>')
        product = self.split_product(static=procedure)

        found = regions(evidence(product, reading(product, tables=False)))

        assert found[APPLICATION_SEGMENT]['status'] == 'volatile_allocation'
        assert found[APPLICATION_SEGMENT]['raw_bytes_available'] is False

    @pytest.mark.parametrize('allocation', [
        '<LdCtrlAbsSegment Address="1280" Size="16" MemType="1"/>',
        '<LdCtrlAbsSegment Address="1280" Size="16"/>',
        '<LdCtrlAbsSegment Address="1280" Size="16" MemType="2"/>'
        '<LdCtrlAbsSegment Address="1280" Size="16" MemType="1"/>',
    ], ids=['other memory type', 'no memory type', 'one of two is not volatile'])
    def test_an_allocation_that_is_not_only_volatile_leaves_the_segment_missing(self, allocation):
        product = self.split_product(static=f'<LoadProcedures><LoadProcedure>{allocation}</LoadProcedure>'
                                            f'</LoadProcedures>')

        found = regions(evidence(product, reading(product, tables=False)))

        assert found[APPLICATION_SEGMENT]['status'] == 'missing'

    def test_a_volatile_allocation_of_another_size_does_not_make_the_segment_volatile(self):
        procedure = ('<LoadProcedures><LoadProcedure><LdCtrlAbsSegment Address="1280" Size="15" MemType="2"/>'
                     '</LoadProcedure></LoadProcedures>')
        product = self.split_product(static=procedure)

        found = regions(evidence(product, reading(product, tables=False)))

        assert found[APPLICATION_SEGMENT]['status'] == 'missing'

    def test_a_segment_with_parameters_is_never_volatile(self):
        procedure = ('<LoadProcedures><LoadProcedure><LdCtrlAbsSegment Address="1280" Size="16" MemType="2"/>'
                     '</LoadProcedure></LoadProcedures>')
        xml = self.split_product(static=procedure).xml.replace(
            f'<Memory CodeSegment="{SEGMENT}" Offset="12"', f'<Memory CodeSegment="{APPLICATION_SEGMENT}" Offset="12"')
        product = Product(xml)

        found = regions(evidence(product, reading(product, tables=False)))

        assert found[APPLICATION_SEGMENT]['role'] == 'parameters'
        assert found[APPLICATION_SEGMENT]['status'] == 'missing'

    def test_a_segment_that_only_a_supplemental_region_holds_has_an_unverified_mapping(self):
        product = self.split_product()
        data = bytes(16)
        snapshot = reading(product, supplemental_segments=[
            {'id': APPLICATION_SEGMENT, 'address': 1280, 'size': 16, 'data_hex': data.hex(),
             'sha256': hashlib.sha256(data).hexdigest()}])

        result = evidence(product, snapshot)

        region = regions(result)[APPLICATION_SEGMENT]
        assert region['status'] == 'raw_mapping_unverified'
        assert region['raw_bytes_available'] is True
        assert region['mapping_verified'] is False
        assert {'code': 'unverified_segment_mapping', 'items': [APPLICATION_SEGMENT]} in result['blockers']
        assert result['declared_nonvolatile_coverage'] is False

    def test_a_captured_segment_wins_over_a_supplemental_one(self):
        product = self.split_product()
        snapshot = reading(product, supplemental_segments=[{'id': SEGMENT, 'address': 256, 'data_hex': '0a'}])

        assert regions(evidence(product, snapshot))[SEGMENT]['status'] == 'captured'

    def test_a_segment_that_the_product_uses_but_does_not_declare_is_missing(self):
        xml = Product().xml.replace(f'<Memory CodeSegment="{SEGMENT}" Offset="12"',
                                    '<Memory CodeSegment="undeclared" Offset="12"')
        product = Product(xml)

        result = evidence(product, reading(product))

        assert {'code': 'missing_raw_segments', 'items': ['undeclared']} in result['blockers']

    def test_the_missing_segments_are_listed_in_the_order_of_the_regions_then_the_undeclared_ones(self):
        xml = Product(**SPLIT).xml.replace('<Memory CodeSegment="' + SEGMENT + '" Offset="12"',
                                           '<Memory CodeSegment="zzz" Offset="12"', 1)
        xml = xml.replace('<Memory CodeSegment="' + SEGMENT + '" Offset="8"', '<Memory CodeSegment="aaa" Offset="8"')
        product = Product(xml)

        result = evidence(product, reading(product, tables=False))

        gap = next(b for b in result['blockers'] if b['code'] == 'missing_raw_segments')
        assert gap['items'] == [TABLE_SEGMENT, OBJECT_SEGMENT, APPLICATION_SEGMENT, 'aaa', 'zzz']

    def test_a_product_without_code_has_no_regions(self):
        product = Product(code='')

        result = evidence(product, reading(product))

        assert result['regions'] == []


class TestCoverageGaps:
    """The declared non-volatile coverage is complete only if no gap is left."""

    def test_a_complete_reading_covers_everything(self, product):
        result = evidence(product, reading(product))

        assert result['declared_nonvolatile_coverage'] is True
        assert result['acquisition_complete'] is True
        assert [b['code'] for b in result['blockers']] == TestBlockers.GENERAL
        assert result['properties'] == []

    def test_the_acquisition_flag_follows_the_reading(self, product):
        assert evidence(product, reading(product, complete=False))['acquisition_complete'] is False

    def test_missing_tables_leave_a_gap_and_prevent_the_coverage(self, product):
        result = evidence(product, reading(product, tables=False))

        assert result['blockers'][0] == {'code': 'missing_tables'}
        assert result['declared_nonvolatile_coverage'] is False

    def test_a_missing_segment_prevents_the_coverage(self):
        product = Product(**SPLIT)

        result = evidence(product, reading(product, tables=False))

        assert result['declared_nonvolatile_coverage'] is False

    def test_an_allocation_without_a_segment_is_listed(self, product):
        allocation = '<LdCtrlAbsSegment Address="9" Size="4" MemType="1"/>'
        product = Product(static=f'<LoadProcedures><LoadProcedure>{allocation}</LoadProcedure></LoadProcedures>')

        result = evidence(product, reading(product))

        assert {'code': 'unmapped_load_allocations', 'items': [
            {'operation': 'LdCtrlAbsSegment', 'attributes': {'Address': '9', 'Size': '4', 'MemType': '1'}}]
        } in result['blockers']
        assert result['declared_nonvolatile_coverage'] is False

    def test_an_allocation_of_a_declared_segment_is_no_gap(self, product):
        allocation = '<LdCtrlAbsSegment Address="256" Size="256" MemType="1"/>'
        product = Product(static=f'<LoadProcedures><LoadProcedure>{allocation}</LoadProcedure></LoadProcedures>')

        result = evidence(product, reading(product))

        assert 'unmapped_load_allocations' not in [b['code'] for b in result['blockers']]

    def test_an_allocation_of_the_right_address_and_another_size_is_a_gap(self):
        allocation = '<LdCtrlAbsSegment Address="256" Size="255" MemType="1"/>'
        product = Product(static=f'<LoadProcedures><LoadProcedure>{allocation}</LoadProcedure></LoadProcedures>')

        result = evidence(product, reading(product))

        assert 'unmapped_load_allocations' in [b['code'] for b in result['blockers']]

    def test_an_allocation_of_another_address_and_the_right_size_is_a_gap(self):
        allocation = '<LdCtrlAbsSegment Address="257" Size="256" MemType="1"/>'
        product = Product(static=f'<LoadProcedures><LoadProcedure>{allocation}</LoadProcedure></LoadProcedures>')

        result = evidence(product, reading(product))

        assert 'unmapped_load_allocations' in [b['code'] for b in result['blockers']]


class TestPropertyInventory:
    """Property parameters of the product must have been read as properties."""

    @pytest.fixture
    def product(self):
        return Product(names=STANDARD + ('prop',))

    def test_a_property_that_was_read_is_captured(self, product):
        result = evidence(product, with_property(reading(product)))

        assert result['properties'] == [{'object_index': '5', 'property_id': '9', 'status': 'captured'}]
        assert result['declared_nonvolatile_coverage'] is True

    def test_a_property_without_object_index_is_listed_as_missing(self, product):
        tag = '<Property ObjectIndex="5" PropertyId="9" Offset="1" BitOffset="0"/>'
        other = Product(product.xml.replace(tag, tag + '<Property PropertyId="9" Offset="1" BitOffset="0"/>'))

        result = evidence(other, with_property(reading(other)))

        assert result['properties'] == [{'object_index': '5', 'property_id': '9', 'status': 'captured'},
                                        {'object_index': None, 'property_id': '9', 'status': 'missing'}]

    def test_a_property_that_was_not_read_leaves_a_gap(self, product):
        result = evidence(product, reading(product))

        assert result['properties'] == [{'object_index': '5', 'property_id': '9', 'status': 'missing'}]
        assert {'code': 'missing_parameter_properties'} in result['blockers']
        assert result['declared_nonvolatile_coverage'] is False

    def test_a_property_of_another_id_does_not_count(self, product):
        snapshot = with_property(reading(product))
        snapshot['properties'][0]['property_id'] = 10

        assert evidence(product, snapshot)['properties'][0]['status'] == 'missing'

    def test_a_property_of_another_object_does_not_count(self, product):
        snapshot = with_property(reading(product))
        snapshot['properties'][0]['object_reference'] = 6

        assert evidence(product, snapshot)['properties'][0]['status'] == 'missing'

    def test_a_property_element_without_its_ids_is_missing(self, product):
        xml = product.xml.replace('<Property ObjectIndex="5" PropertyId="9"', '<Property ObjectIndex="5"')
        product = Product(xml)

        result = evidence(product, reading(product))

        assert result['properties'] == [{'object_index': '5', 'property_id': None, 'status': 'missing'}]

    def test_the_properties_are_listed_in_the_text_order_of_their_ids(self, product):
        extra = ('<Property ObjectIndex="10" PropertyId="1"/><Property ObjectIndex="9" PropertyId="2"/>'
                 '<Property ObjectIndex="5" PropertyId="9"/>')
        product = Product(product.xml.replace('<Property ObjectIndex="5" PropertyId="9" Offset="1" BitOffset="0"/>',
                                              extra))

        result = evidence(product, reading(product))

        assert [(p['object_index'], p['property_id']) for p in result['properties']] == [
            ('10', '1'), ('5', '9'), ('9', '2')]

    def test_the_same_property_of_two_parameters_is_listed_once(self, product):
        again = '<Property ObjectIndex="5" PropertyId="9" Offset="2" BitOffset="0"/>'
        product = Product(product.xml.replace('<Property ObjectIndex="5" PropertyId="9" Offset="1" BitOffset="0"/>',
                                              '<Property ObjectIndex="5" PropertyId="9" Offset="1" BitOffset="0"/>'
                                              + again))

        assert len(evidence(product, reading(product))['properties']) == 1

    def test_the_property_of_the_candidate_follows_the_change(self, product):
        image = build(product, {ref('prop'): '200'}, snapshot=with_property(reading(product)))

        (prop,) = image['properties']
        assert bytes.fromhex(prop['data_hex']) == bytes([0x11, 200, 0x33, 0x44])
        assert prop['sha256'] == hashlib.sha256(bytes.fromhex(prop['data_hex'])).hexdigest()
        assert image['changes'] == [{'id': ref('prop'), 'before': '34', 'after': '200', 'target': ['property', 5, 9],
                                     'offset': 1, 'mask_hex': 'ff'}]
        assert segment_bytes(image) == device_data()
        assert prop['object_index'] == 5

    def test_the_unchanged_property_stays_as_read(self, product):
        image = build(product, {ref('byte'): '3'}, snapshot=with_property(reading(product)))

        assert bytes.fromhex(image['properties'][0]['data_hex']) == PROPERTY_DATA

    def test_the_property_image_verifies(self, product):
        image = build(product, {ref('prop'): '200'}, snapshot=with_property(reading(product)))

        assert verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256) == image['checks']


def row(name, **fields):
    """A row of a decoded report, as the inventory reads it."""
    return {'id': f'{APP}_R-{name}', 'name': f'P{name}', 'status': 'decoded', 'value': '1', **fields}


class TestParameterRoles:
    """Each parameter of the report gets the role that explains where its value lives."""

    def roles(self, product, *rows):
        snapshot = reading(product)
        return inventory(product.app, snapshot, address=ADDRESS, product_sha256=product.sha256,
                         decoded={'parameters': list(rows)})['parameter_roles']

    def test_a_row_carries_its_identity_state_and_value(self, product):
        (role,) = self.roles(product, row(1, memory_backed=True, status='unknown', value=None))

        assert role == {'id': f'{APP}_R-1', 'name': 'P1', 'role': 'stored', 'status': 'unknown', 'value': None}

    @pytest.mark.parametrize(('fields', 'expected'), [
        ({'memory_backed': True}, 'stored'),
        ({'memory_backed': True, 'fixed_selector': True}, 'stored'),
        ({'memory_backed': True, 'source': 'parameter_calculation'}, 'stored'),
        ({'fixed_selector': True}, 'ui_helper'),
        ({'fixed_selector': True, 'source': 'parameter_calculation'}, 'ui_helper'),
        ({'source': 'parameter_calculation'}, 'derived'),
        ({'memory_backed': False}, 'unresolved_storage_free'),
        ({'fixed_selector': False, 'source': 'other'}, 'unresolved_storage_free'),
        ({}, 'unresolved_storage_free'),
    ])
    def test_the_role_follows_storage_selector_and_source(self, product, fields, expected):
        (role,) = self.roles(product, row(1, **fields))

        assert role['role'] == expected

    def test_a_selector_that_a_calculation_reads_is_no_ui_helper(self):
        product = Product(names=STANDARD + ('helper', 'option'), static=calculation('helper', 'option', lr='b = a;'))

        roles = {r['id']: r['role'] for r in TestParameterRoles.roles(
            self, product, row(14, fixed_selector=True), row(16, fixed_selector=True), row(1, fixed_selector=True))}

        assert roles == {ref('helper'): 'unresolved_storage_free', ref('option'): 'unresolved_storage_free',
                         ref('byte'): 'ui_helper'}

    def test_a_derived_row_that_a_calculation_reads_stays_derived(self):
        product = Product(names=STANDARD + ('helper', 'option'), static=calculation('helper', 'option', lr='b = a;'))

        (role,) = TestParameterRoles.roles(self, product, row(14, fixed_selector=True, source='parameter_calculation'))

        assert role['role'] == 'derived'

    def test_the_roles_keep_the_order_of_the_report(self, product):
        roles = self.roles(product, row(3), row(1), row(2))

        assert [r['id'] for r in roles] == [f'{APP}_R-3', f'{APP}_R-1', f'{APP}_R-2']


class TestLoadOperations:
    """The inventory lists the steps of the product's load procedures, without running them."""

    def test_every_element_below_a_procedure_is_an_operation(self):
        procedure = ('<LoadProcedures><LoadProcedure MergeId="1"><LdCtrlConnect/><LdCtrlDelay MilliSeconds="30"/>'
                     '</LoadProcedure><LoadProcedure MergeId="2"><LdCtrlDisconnect/></LoadProcedure></LoadProcedures>')
        product = Product(static=procedure)

        result = evidence(product, reading(product))

        assert result['load_operations'] == [
            {'operation': 'LdCtrlConnect', 'attributes': {}},
            {'operation': 'LdCtrlDelay', 'attributes': {'MilliSeconds': '30'}},
            {'operation': 'LdCtrlDisconnect', 'attributes': {}}]

    def test_nested_elements_are_listed_too_but_not_the_procedure_itself(self):
        procedure = ('<LoadProcedures><LoadProcedure><choose ParamRefId="x"><when test="1"><LdCtrlConnect/></when>'
                     '</choose></LoadProcedure></LoadProcedures>')
        product = Product(static=procedure)

        operations = evidence(product, reading(product))['load_operations']

        assert [o['operation'] for o in operations] == ['choose', 'when', 'LdCtrlConnect']
        assert operations[0]['attributes'] == {'ParamRefId': 'x'}

    def test_a_product_without_procedures_has_no_operations(self, product):
        assert evidence(product, reading(product))['load_operations'] == []

    def test_a_load_image_property_without_an_object_index_leaves_a_gap(self):
        procedure = '<LoadProcedures><LoadProcedure><LdCtrlLoadImageProp PropId="4"/></LoadProcedure></LoadProcedures>'
        product = Product(static=procedure)

        result = evidence(product, reading(product))

        assert result['blockers'] and {'code': 'unresolved_load_property_targets', 'items': [
            {'operation': 'LdCtrlLoadImageProp', 'attributes': {'PropId': '4'}}]} in result['blockers']

    def test_a_load_image_property_with_its_object_index_is_no_unresolved_target(self):
        procedure = ('<LoadProcedures><LoadProcedure><LdCtrlLoadImageProp ObjIdx="2" PropId="4"/></LoadProcedure>'
                     '</LoadProcedures>')
        product = Product(static=procedure)

        result = evidence(product, reading(product))

        assert 'unresolved_load_property_targets' not in [b['code'] for b in result['blockers']]

    def test_another_operation_without_an_object_index_is_no_unresolved_target(self):
        procedure = '<LoadProcedures><LoadProcedure><LdCtrlConnect/></LoadProcedure></LoadProcedures>'
        product = Product(static=procedure)

        result = evidence(product, reading(product))

        assert 'unresolved_load_property_targets' not in [b['code'] for b in result['blockers']]


class TestTransformations:
    def test_formulas_scripts_fixups_and_extensions_are_listed_with_a_hash(self):
        static = (calculation('byte', 'word', lr='b = a;') + '<Fixups/><Extension Name="x"/>'
                  '<Script Language="js">1</Script>')
        product = Product(static=static)

        result = evidence(product, reading(product))

        first, extension, script = result['transformations']
        assert [first['kind'], extension['kind'], script['kind']] == ['ParameterCalculation', 'Extension', 'Script']
        assert first['attributes'] == {'Id': f'{APP}_PC-1'}
        assert extension['attributes'] == {'Name': 'x'}
        assert script['attributes'] == {'Language': 'js'}
        for entry in result['transformations']:
            assert len(entry['sha256']) == 64
        assert extension['sha256'] != script['sha256']

    def test_the_hash_follows_the_element_content(self):
        def sha(text):
            product = Product(static=f'<Script>{text}</Script>')
            return evidence(product, reading(product))['transformations'][0]['sha256']

        assert sha('1') == sha('1')
        assert sha('1') != sha('2')

    def test_a_product_without_any_has_none(self, product):
        assert evidence(product, reading(product))['transformations'] == []


class TestCalculationEffects:
    """Without running a formula the inventory says whether its result can reach the device."""

    def effects(self, product):
        return evidence(product, reading(product))['calculations']

    def test_a_rule_that_writes_a_stored_parameter_reaches_the_device(self):
        product = Product(names=STANDARD + ('helper',), static=calculation('helper', 'word', lr=' b = a * 2; '))

        (entry,) = self.effects(product)

        assert entry == {'id': f'{APP}_PC-1', 'direction': 'LRTransformation', 'inputs': [ref('helper')],
                         'outputs': [ref('word')], 'expression': 'b = a * 2;', 'language': None,
                         'effect': 'device_bytes_or_object_tables', 'execution_verified': False}

    def test_a_rule_that_writes_a_property_parameter_reaches_the_device(self):
        product = Product(names=STANDARD + ('helper', 'prop'), static=calculation('helper', 'prop', lr='b = a;'))

        (entry,) = evidence(product, with_property(reading(product)))['calculations']

        assert entry['effect'] == 'device_bytes_or_object_tables'

    def test_the_reverse_direction_swaps_inputs_and_outputs(self):
        product = Product(names=STANDARD + ('helper',), static=calculation('word', 'helper', rl='a = b;'))

        (entry,) = self.effects(product)

        assert (entry['direction'], entry['inputs'], entry['outputs']) == (
            'RLTransformation', [ref('helper')], [ref('word')])
        assert entry['effect'] == 'device_bytes_or_object_tables'

    def test_both_directions_make_two_entries_in_the_order_rl_then_lr(self):
        product = Product(names=STANDARD + ('helper',),
                          static=calculation('helper', 'word', lr='b = a;', rl='a = b;'))

        entries = self.effects(product)

        assert [e['direction'] for e in entries] == ['RLTransformation', 'LRTransformation']
        assert [e['effect'] for e in entries] == ['device_bytes_or_object_tables'] * 2

    def test_the_language_of_the_rule_is_kept(self):
        rule = calculation_rule('helper', 'word', lr='b = a;', language='JavaScript')
        product = Product(names=STANDARD + ('helper',), static=calculations(rule))

        assert self.effects(product)[0]['language'] == 'JavaScript'

    @pytest.mark.parametrize('formula', ['', '   ', '\n'])
    def test_an_empty_formula_makes_no_entry(self, formula):
        product = Product(names=STANDARD + ('helper',), static=calculation('helper', 'word', lr=formula))

        assert self.effects(product) == []

    def test_a_missing_formula_makes_no_entry(self):
        product = Product(names=STANDARD + ('helper',), static=calculation('helper', 'word'))

        assert self.effects(product) == []

    def test_a_rule_between_parameters_without_storage_is_only_a_display_matter(self):
        product = Product(names=STANDARD + ('helper', 'option'), static=calculation('helper', 'option', lr='b = a;'))

        assert self.effects(product)[0]['effect'] == 'ui_only_by_declarations'

    @pytest.mark.parametrize('logic', ['<Script/>', '<Extension/>', '<Fixups><Fixup FunctionRef="x" CodeSegment="y"/>'
                                                                     '</Fixups>'])
    def test_other_logic_in_the_product_leaves_the_effect_unknown(self, logic):
        product = Product(names=STANDARD + ('helper', 'option'),
                          static=calculation('helper', 'option', lr='b = a;') + logic)

        assert self.effects(product)[0]['effect'] == 'unknown_external_logic'

    def test_other_logic_does_not_hide_an_effect_on_stored_bytes(self):
        product = Product(names=STANDARD + ('helper',), static=calculation('helper', 'word', lr='b = a;') + '<Script/>')

        assert self.effects(product)[0]['effect'] == 'device_bytes_or_object_tables'

    def test_a_rule_whose_output_feeds_a_stored_parameter_reaches_the_device(self):
        static = calculations(calculation_rule('helper', 'option', lr='b = a;', number=1),
                              calculation_rule('option', 'word', lr='b = a;', number=2))
        product = Product(names=STANDARD + ('helper', 'option'), static=static)

        first, second = self.effects(product)

        assert first['effect'] == second['effect'] == 'device_bytes_or_object_tables'

    def test_a_rule_that_feeds_nothing_stored_stays_apart_from_one_that_does(self):
        static = calculations(calculation_rule('helper', 'option', lr='b = a;', number=1),
                              calculation_rule('byte', 'word', lr='b = a;', number=2))
        product = Product(names=STANDARD + ('helper', 'option'), static=static)

        first, second = self.effects(product)

        assert first['effect'] == 'ui_only_by_declarations'
        assert second['effect'] == 'device_bytes_or_object_tables'

    def test_an_assignment_to_a_stored_parameter_carries_the_effect_back_to_its_source(self):
        static = calculation('helper', 'option', lr='b = a;')
        dynamic = block(rr(14), rr(16), rr(1), assign(1, source=16))
        product = Product(names=STANDARD + ('helper', 'option'), static=static, dynamic=dynamic)

        assert self.effects(product)[0]['effect'] == 'device_bytes_or_object_tables'

    def test_an_assignment_without_a_source_adds_no_edge(self):
        static = calculation('helper', 'option', lr='b = a;')
        dynamic = block(rr(14), rr(16), rr(1), assign(1, value='3'))
        product = Product(names=STANDARD + ('helper', 'option'), static=static, dynamic=dynamic)

        assert self.effects(product)[0]['effect'] == 'ui_only_by_declarations'

    def test_an_assignment_without_a_target_adds_no_edge(self):
        static = calculation('helper', 'option', lr='b = a;')
        assignment = f'<Assign SourceParamRefRef="{rid(16)}"/>'
        dynamic = block(rr(14), rr(16), rr(1)) + assignment
        product = Product(names=STANDARD + ('helper', 'option'), static=static, dynamic=dynamic)

        assert self.effects(product)[0]['effect'] == 'ui_only_by_declarations'

    def test_a_selector_that_shows_a_group_object_reaches_the_device(self):
        static = calculation('helper', 'option', lr='b = a;')
        dynamic = block(rr(14), rr(16), choose(16, when('1', obj(1))))
        product = Product(names=STANDARD + ('helper', 'option'), static=static, dynamic=dynamic, objects=(1,))

        assert self.effects(product)[0]['effect'] == 'device_bytes_or_object_tables'

    def test_a_selector_that_only_shows_parameters_does_not(self):
        static = calculation('helper', 'option', lr='b = a;')
        dynamic = block(rr(14), rr(16), choose(16, when('1', rr(1))))
        product = Product(names=STANDARD + ('helper', 'option'), static=static, dynamic=dynamic)

        assert self.effects(product)[0]['effect'] == 'ui_only_by_declarations'

    def test_a_selector_that_shows_a_module_reaches_the_device(self):
        static = calculation('helper', 'option', lr='b = a;')
        module = f'<Module Id="{APP}_MD-1_M-1" RefId="{APP}_MD-1"/>'
        dynamic = block(rr(14), rr(16), choose(16, when('1', module)))
        product = Product(names=STANDARD + ('helper', 'option'), static=static, dynamic=dynamic)

        assert self.effects(product)[0]['effect'] == 'device_bytes_or_object_tables'

    def test_a_rule_inside_a_module_is_judged_by_the_stored_parameters_of_that_module(self):
        definition = f'{APP}_MD-1'
        module = f'{definition}_M-1'
        static = (f'<Parameters><Parameter Id="{definition}_P-1" ParameterType="{APP}_PT-Byte" Value="0">'
                  f'<Memory CodeSegment="{SEGMENT}" Offset="100" BitOffset="0"/></Parameter>'
                  f'<Parameter Id="{definition}_P-2" ParameterType="{APP}_PT-Byte" Value="0"/></Parameters>'
                  f'<ParameterRefs><ParameterRef Id="{definition}_R-1" RefId="{definition}_P-1"/>'
                  f'<ParameterRef Id="{definition}_R-2" RefId="{definition}_P-2"/></ParameterRefs>'
                  f'<ParameterCalculations><ParameterCalculation Id="{definition}_PC-1">'
                  f'<LParameters><ParameterRefRef RefId="{definition}_R-2" AliasName="a"/></LParameters>'
                  f'<RParameters><ParameterRefRef RefId="{definition}_R-1" AliasName="b"/></RParameters>'
                  f'<LRTransformation>b = a;</LRTransformation></ParameterCalculation></ParameterCalculations>')
        xml = Product(names=('byte',), dynamic=f'<Module Id="{module}" RefId="{definition}"/>'
                      f'<Module Id="{module}2" RefId="unknown"/>').xml.replace(
            '</ApplicationProgram>', f'<ModuleDefs><ModuleDef Id="{definition}" Name="m"><Arguments/>'
            f'<Static>{static}</Static><Dynamic/></ModuleDef></ModuleDefs></ApplicationProgram>')
        product = Product(xml)

        (entry,) = self.effects(product)

        assert entry['id'] == Application.instance_id(definition, module, f'{definition}_PC-1')
        assert entry['inputs'] == [Application.instance_id(definition, module, f'{definition}_R-2')]
        assert entry['outputs'] == [Application.instance_id(definition, module, f'{definition}_R-1')]
        assert entry['effect'] == 'device_bytes_or_object_tables'

    def test_a_parameter_in_a_union_with_storage_is_stored(self):
        xml = Product(names=STANDARD + ('helper', 'option'), static=calculation('helper', 'option', lr='b = a;')).xml
        # the option moves into a union that holds the memory
        xml = xml.replace(f'<Parameter Id="{APP}_P-16" ParameterType="{APP}_PT-Mode" Value="0" Text="Text option">',
                          f'<Union SizeInBit="8"><Memory CodeSegment="{SEGMENT}" Offset="13" BitOffset="0"/>'
                          f'<Parameter Id="{APP}_P-16" ParameterType="{APP}_PT-Mode" Value="0" Text="Text option">')
        xml = xml.replace(f'Text="Text option"></Parameter>', 'Text="Text option"></Parameter></Union>')
        product = Product(xml)

        assert self.effects(product)[0]['effect'] == 'device_bytes_or_object_tables'

    def test_the_inventory_of_a_product_without_formulas_has_none(self, product):
        assert evidence(product, reading(product))['calculations'] == []


class TestCandidateMcb:
    """A System 7 device keeps the CRC of its segments in the MCB property; the candidate carries the new CRC."""

    @pytest.fixture
    def product(self):
        return Product(mask=SYSTEM7_MASK, static=MCB_PROCEDURE)

    def crc_of(self, record):
        return int.from_bytes(bytes.fromhex(record['data_hex'])[6:], 'big')

    def test_an_unchanged_image_repeats_the_mcb_of_the_reading(self, product):
        snapshot = system7_reading(product)

        image = build(product, snapshot=snapshot)

        assert image['candidate_mcb'] == snapshot['layout_validation']['mcb_before']
        assert image['candidate_mcb'] is not snapshot['layout_validation']['mcb_before']

    def test_a_change_gives_the_mcb_the_crc_of_the_new_bytes(self, product):
        image = build(product, {ref('byte'): '200'}, snapshot=system7_reading(product))

        record = image['candidate_mcb']
        raw = bytes.fromhex(record['data_hex'])
        assert self.crc_of(record) == crc16_ccitt_false(segment_bytes(image))
        assert self.crc_of(record) != crc16_ccitt_false(device_data())
        assert raw[:6] == (256).to_bytes(4, 'big') + bytes([0, 0])
        assert record['sha256'] == hashlib.sha256(raw).hexdigest()
        assert segment_bytes(image) == changed((0, 200))

    def test_the_other_fields_of_the_record_stay(self, product):
        before = system7_reading(product)['layout_validation']['mcb_before']

        record = build(product, {ref('byte'): '200'}, snapshot=system7_reading(product))['candidate_mcb']

        assert {k: v for k, v in record.items() if k not in ('data_hex', 'sha256')} == {
            k: v for k, v in before.items() if k not in ('data_hex', 'sha256')}

    def test_the_reading_keeps_its_own_mcb(self, product):
        snapshot = system7_reading(product)
        original = copy.deepcopy(snapshot)

        build(product, {ref('byte'): '200'}, snapshot=snapshot)

        assert snapshot == original

    def test_the_segment_crc_of_the_candidate_matches_the_mcb(self, product):
        image = build(product, {ref('byte'): '200'}, snapshot=system7_reading(product))

        assert image['segments'][0]['candidate_crc16_ccitt_false'] == f'{self.crc_of(image["candidate_mcb"]):04x}'

    def test_the_mcb_of_the_reading_is_the_load_property_of_the_application_object(self, product):
        result = evidence(product, system7_reading(product))

        assert result['load_properties'] == [{'object_index': MCB_OBJECT, 'property_id': 27, 'status': 'captured'}]
        assert 'missing_load_properties' not in [b['code'] for b in result['blockers']]

    def test_a_reading_without_the_mcb_proof_has_no_candidate_mcb_and_a_missing_property(self, product):
        result = evidence(product, reading(product, mask='0x0705'))

        assert result['load_properties'] == [{'object_index': MCB_OBJECT, 'property_id': 27, 'status': 'missing'}]
        assert {'code': 'missing_load_properties', 'items': result['load_properties']} in result['blockers']

    def test_a_proof_of_another_mode_is_refused(self, product):
        snapshot = system7_reading(product)
        snapshot['layout_validation']['mode'] = 'other'

        with pytest.raises(ValueError):
            build(product, snapshot=snapshot)

    def test_a_crc_that_does_not_match_the_bytes_is_refused(self, product):
        snapshot = system7_reading(product, device_data())
        record = mcb_record(changed((0, 99)))
        snapshot['layout_validation'].update(mcb_before=record, mcb_after=dict(record))

        with pytest.raises(ValueError):
            build(product, snapshot=snapshot)

    def test_the_candidate_verifies(self, product):
        image = build(product, {ref('byte'): '200'}, snapshot=system7_reading(product))

        assert verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256) == image['checks']


class TestLoadProperties:
    """Load metadata properties must have been read as a whole before and after the memory."""

    @pytest.fixture
    def product(self):
        return Product(mask=SYSTEM7_MASK, static=LOAD_PROCEDURE)

    def result(self, product, change=None):
        snapshot = system7_reading(product, load_property=True)
        if change is not None:
            change(snapshot)
        return evidence(product, snapshot)

    def test_a_capture_without_elements_is_accepted(self, product):
        def change(snapshot):
            for key in ('before', 'after'):
                snapshot['load_properties'][0][key].update(count=0, data_hex='', sha256=hashlib.sha256(b'').hexdigest())

        assert self.result(product, change)['load_properties'][0]['status'] == 'captured'

    def test_a_complete_capture_is_listed_as_captured(self, product):
        result = self.result(product)

        assert result['load_properties'] == [{'object_index': 3, 'property_id': 7, 'status': 'captured'},
                                             {'object_index': MCB_OBJECT, 'property_id': 27, 'status': 'captured'}]

    @staticmethod
    def elements(snapshot, count, raw, data_type=2):
        for key in ('before', 'after'):
            snapshot['load_properties'][0][key].update(count=count, data_type=data_type, data_hex=raw.hex(),
                                                       sha256=hashlib.sha256(raw).hexdigest())
        for r in snapshot['audit']:
            if r['type'] == 'PropertyValueRead' and (r['object_index'], r['property_id']) == (3, 7):
                r['count'] = count

    @pytest.mark.parametrize('count', [1, 4095])
    def test_a_capture_of_one_byte_elements_up_to_4095_is_accepted(self, product, count):
        result = self.result(product, lambda s: self.elements(s, count, bytes(count)))

        assert result['load_properties'][0]['status'] == 'captured'

    def test_a_capture_of_4096_elements_is_refused(self, product):
        with refused():
            self.result(product, lambda s: self.elements(s, 4096, bytes(4096)))

    @staticmethod
    def read_again_after_the_memory(snapshot, drop):
        """A third description read of object 3 PID 7 with its value, between the memory and the last frame; the
        value read of the first (`drop=0`) or of the last frame (`drop=-1`) is removed."""
        values = [i for i, r in enumerate(snapshot['audit']) if r['type'] == 'PropertyValueRead'
                  and (r['object_index'], r['property_id']) == (3, 7)]
        frame = [{'type': 'PropertyDescriptionRead', 'object_index': 3, 'property_id': 7},
                 dict(snapshot['audit'][values[0]])]
        del snapshot['audit'][values[drop]]
        last = max(i for i, r in enumerate(snapshot['audit']) if r['type'] == 'PropertyDescriptionRead')
        snapshot['audit'][last - 1:last - 1] = frame

    def test_a_value_read_between_the_later_description_reads_covers_the_first_window(self, product):
        result = self.result(product, lambda s: self.read_again_after_the_memory(s, 0))

        assert result['load_properties'][0]['status'] == 'captured'

    def test_the_last_window_needs_its_own_value_read(self, product):
        with refused():
            self.result(product, lambda s: self.read_again_after_the_memory(s, -1))

    def test_a_property_without_a_capture_is_missing(self, product):
        def change(snapshot):
            del snapshot['load_properties']

        result = self.result(product, change)

        assert [p['status'] for p in result['load_properties']] == ['missing', 'captured']
        assert {'code': 'missing_load_properties', 'items': [
            {'object_index': 3, 'property_id': 7, 'status': 'missing'}]} in result['blockers']

    @pytest.mark.parametrize('change', [
        lambda r: r['before'].update(property_id=8) or r['after'].update(property_id=8),
        lambda r: r['after'].update(data_hex='01' * 8),
        lambda r: r['after'].update(count=2),
        lambda r: [x.update(count=0) for x in (r['before'], r['after'])],
        lambda r: [x.update(count=-1) for x in (r['before'], r['after'])],
        lambda r: [x.update(count=4096) for x in (r['before'], r['after'])],
        lambda r: [x.update(count='1') for x in (r['before'], r['after'])],
        lambda r: [x.update(count=True) for x in (r['before'], r['after'])],
        lambda r: [x.update(data_hex='00' * 7) for x in (r['before'], r['after'])],
        lambda r: [x.update(data_hex='') for x in (r['before'], r['after'])],
        lambda r: [x.update(data_type=None) for x in (r['before'], r['after'])],
        lambda r: [x.update(data_type=9999) for x in (r['before'], r['after'])],
        lambda r: [x.update(data_type=3) for x in (r['before'], r['after'])],
        lambda r: [x.update(sha256='00' * 32) for x in (r['before'], r['after'])],
        lambda r: [x.update(object_index=4) for x in (r['before'], r['after'])],
        lambda r: [x.update(object_reference=None) for x in (r['before'], r['after'])],
    ], ids=['not in the product', 'unstable', 'unstable count', 'count 0 with data', 'negative count',
            'count 4096', 'text count', 'bool count', 'short data', 'no data', 'no data type',
            'unknown data type', 'wrong data type', 'hash', 'object index', 'no reference'])
    def test_a_capture_that_does_not_match_is_refused(self, product, change):
        with refused():
            self.result(product, lambda s: change(s['load_properties'][0]))

    def test_the_same_property_twice_is_refused(self, product):
        def change(snapshot):
            snapshot['load_properties'].append(copy.deepcopy(snapshot['load_properties'][0]))

        with refused():
            self.result(product, change)

    def test_a_description_read_only_once_is_refused(self, product):
        def change(snapshot):
            descriptions = [i for i, r in enumerate(snapshot['audit'])
                            if r['type'] == 'PropertyDescriptionRead' and r['object_index'] == 3]
            del snapshot['audit'][descriptions[-1]]

        with refused():
            self.result(product, change)

    def test_a_description_that_is_not_before_all_memory_reads_is_refused(self, product):
        def change(snapshot):
            descriptions = [i for i, r in enumerate(snapshot['audit'])
                            if r['type'] == 'PropertyDescriptionRead' and r['object_index'] == 3]
            first = snapshot['audit'].pop(descriptions[0])
            values = [i for i, r in enumerate(snapshot['audit']) if r['type'] == 'MemoryRead']
            snapshot['audit'].insert(values[1], first)

        with refused():
            self.result(product, change)

    def test_a_description_that_is_not_after_all_memory_reads_is_refused(self, product):
        def change(snapshot):
            descriptions = [i for i, r in enumerate(snapshot['audit'])
                            if r['type'] == 'PropertyDescriptionRead' and r['object_index'] == 3]
            last = snapshot['audit'].pop(descriptions[-1])
            values = [i for i, r in enumerate(snapshot['audit']) if r['type'] == 'MemoryRead']
            snapshot['audit'].insert(values[-2], last)

        with refused():
            self.result(product, change)

    def test_a_value_that_was_not_read_before_the_memory_is_refused(self, product):
        def change(snapshot):
            snapshot['audit'] = [r for r in snapshot['audit'] if not (
                r['type'] == 'PropertyValueRead' and r['object_index'] == 3 and r['property_id'] == 7)][:]
            snapshot['audit'].append({'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 7,
                                      'start_index': 1, 'count': 1})

        with refused():
            self.result(product, change)

    def test_a_value_that_was_not_read_after_the_memory_is_refused(self, product):
        def change(snapshot):
            reads = [i for i, r in enumerate(snapshot['audit'])
                     if r['type'] == 'PropertyValueRead' and r['object_index'] == 3 and r['property_id'] == 7]
            del snapshot['audit'][reads[-1]]

        with refused():
            self.result(product, change)

    def test_a_value_read_that_stops_short_is_refused(self, product):
        def change(snapshot):
            for r in snapshot['audit']:
                if r['type'] == 'PropertyValueRead' and r['object_index'] == 3 and r['property_id'] == 7:
                    r['count'] = 0

        with refused():
            self.result(product, change)

    def test_without_memory_reads_the_order_of_the_reads_is_not_checked(self, product):
        def change(snapshot):
            snapshot['audit'] = [r for r in snapshot['audit'] if r['type'] != 'MemoryRead']
            snapshot['segments'] = []
            del snapshot['tables']

        result = self.result(product, change)

        assert result['load_properties'][0]['status'] == 'captured'


class TestTableConfiguration:
    """The tables are rebuilt from a complete link set; the memory and the change records follow."""

    CONFIGURATION = {'links': [[0, '1/0/1'], [1, '1/0/2']], 'flags': {}}

    @pytest.fixture
    def device(self):
        return linked_device()

    def rebuild(self, device, configuration=None, parameters=None, **options):
        product, snapshot = device
        return build(product, parameters, snapshot=snapshot,
                     table_configuration=configuration if configuration is not None else self.CONFIGURATION,
                     **options)

    def test_a_new_link_is_written_into_the_table_memory_and_recorded(self, device):
        image = self.rebuild(device)

        assert image['changes'] == [{'kind': 'communication_table_rebuild', 'target': ['tables', 1, 2, 3],
                                     'links': [[0, '1/0/1'], [1, '1/0/2']], 'flags': {}, 'active_objects': [0, 1]}]
        assert image['tables']['links'] == [[0, '1/0/1'], [1, '1/0/2']]
        assert image['tables']['address_hex'] == '03110508010802'
        assert image['tables']['association_hex'] == '0201000201'

    def test_the_segment_holds_the_new_tables_and_every_other_byte_as_before(self, device):
        before = bytes.fromhex(device[1]['segments'][0]['data_hex'])

        image = self.rebuild(device)

        after = segment_bytes(image)
        assert after[0x16:0x16 + 7] == bytes.fromhex('03110508010802')
        assert after[0x50:0x50 + 5] == bytes.fromhex('0201000201')
        assert after[0x11] == 0x50  # the pointer byte 0x111 names the association table
        assert after[:0x11] == before[:0x11] and after[0x12:0x16] == before[0x12:0x16]
        assert after[0x1d:0x50] == before[0x1d:0x50] and after[0x55:] == before[0x55:]

    def test_the_hashes_of_the_segment_follow_the_new_bytes(self, device):
        (segment,) = self.rebuild(device)['segments']

        raw = bytes.fromhex(segment['data_hex'])
        assert segment['sha256'] == hashlib.sha256(raw).hexdigest()

    def test_the_configuration_is_kept_as_a_copy(self, device):
        configuration = {'links': [[0, '1/0/1'], [1, '1/0/2']], 'flags': {}}

        image = self.rebuild(device, configuration)

        assert image['table_configuration'] == configuration
        assert image['table_configuration'] is not configuration
        assert image['table_resource_segments'] == []
        assert 'warnings' not in image

    def test_the_checks_stay_valid_and_no_effect_blocker_is_added_without_parameters(self, device):
        image = self.rebuild(device)

        assert image['checks'] == {'source_validated': True, 'scalar_roundtrip': True,
                                   'unrequested_bits_preserved': True}
        assert 'active_objects_and_link_tables_not_rebuilt' not in [b['code'] for b in image['blockers']]

    def test_the_captured_links_alone_change_nothing_in_the_tables(self, device):
        before = device[1]['tables']

        image = self.rebuild(device, {'links': [[0, '1/0/1']], 'flags': {}})

        assert image['tables'] == before

    def test_a_parameter_change_is_written_next_to_the_tables(self, device):
        image = self.rebuild(device, parameters={ref('byte'): '9'})

        assert segment_bytes(image)[0] == 9
        assert [c.get('kind') or c['id'] for c in image['changes']] == [ref('byte'), 'communication_table_rebuild']

    def test_changed_flags_are_written_into_the_object_table_and_recorded(self, device):
        wanted = flags('communication', 'write', 'read')

        image = self.rebuild(device, {'links': [[0, '1/0/1']], 'flags': {'0': wanted}})

        assert segment_bytes(image)[0x83] == 0x1f
        assert device[1]['segments'][0]['data_hex'][0x83 * 2:0x83 * 2 + 2] == '17'
        assert image['changes'][0]['flags'] == {'0': wanted}

    def test_a_link_of_an_unknown_object_is_refused(self, device):
        with pytest.raises(TableConfigurationError):
            self.rebuild(device, {'links': [[7, '1/0/1']], 'flags': {}})

    @pytest.mark.parametrize('configuration', [[], 'x', {'links': []}, {'links': [], 'flags': {}, 'more': 1},
                                               {'links': {}, 'flags': {}}, {'links': [], 'flags': []}])
    def test_a_malformed_configuration_is_refused(self, device, configuration):
        with pytest.raises(TableConfigurationError):
            self.rebuild(device, configuration)

    def test_a_configuration_together_with_link_additions_is_refused(self, device):
        with pytest.raises(ValueError):
            self.rebuild(device, table_additions=[[1, '1/0/2']])

    def test_a_configuration_for_a_reading_without_tables_is_refused(self):
        product, snapshot = linked_device()
        del snapshot['tables']

        with pytest.raises(TableConfigurationError):
            build(product, snapshot=snapshot, table_configuration=self.CONFIGURATION)

    def test_the_rebuilt_candidate_verifies(self, device):
        image = self.rebuild(device)

        assert verify_image(device[0].app, image, address=ADDRESS, product_sha256=device[0].sha256) == image['checks']

    def test_the_rebuilt_candidate_does_not_verify_after_a_changed_configuration(self, device):
        image = self.rebuild(device)
        image['table_configuration'] = {'links': [[0, '1/0/1']], 'flags': {}}

        with refused():
            verify_image(device[0].app, image, address=ADDRESS, product_sha256=device[0].sha256)


class TestLinkAdditions:
    def test_link_additions_to_memory_tables_are_refused(self, product):
        with refused():
            build(product, table_additions=[[1, '1/0/2']])

    def test_something_that_is_no_list_of_additions_is_refused(self):
        product, snapshot = linked_device()

        for additions in ([], 'x', None, {}):
            if additions is None:
                continue
            with refused():
                build(product, snapshot=snapshot, table_additions=additions)

    def test_additions_for_an_object_that_is_not_active_are_refused(self):
        product, snapshot = linked_device()

        with refused():
            build(product, snapshot=snapshot, table_additions=[[5, '1/0/9']])


class TestLegacyParameterImage:
    """The legacy parameter image of the product decides whether the load plan can bind its resources."""

    def test_an_unresolvable_policy_blocks_the_image_and_the_binding(self):
        product = Product(static='<Options DownloadInvisibleParameters="Invalid"/>', program=ETS5)

        image = build(product)

        assert image['legacy_parameter_image']['complete'] is False
        assert {'code': 'legacy_parameter_image_unresolved', 'items': 10} in image['blockers']
        assert image['bound_load_plan']['resource_binding_complete'] is False
        last = image['bound_load_plan']['blockers'][-1]
        assert last['code'] == 'parameter_contributions_unresolved'
        assert last['items'] == image['legacy_parameter_image']['blockers']

    def test_a_product_without_download_options_has_a_complete_image(self, product):
        image = build(product)

        assert image['legacy_parameter_image']['complete'] is True
        assert 'legacy_parameter_image_unresolved' not in codes(image)


class TestProjectPolicy:
    """A project's download policy decides which bytes of inactive parameters the candidate writes."""

    def policy_product(self, **options):
        names = tuple(n for n in STANDARD if n != 'text') + ('selector',)
        dynamic = block(*[rr(FIELDS[n][0]) for n in names if n != 'delay'], choose(13, when('2', rr(10))))
        return Product(names=names, dynamic=dynamic, program=ETS5, **options)

    def policy_image(self, options, parameters=None, product=None, **kwargs):
        product = product or self.policy_product()
        return build(product, parameters, project_application_xml=project_xml(options), **kwargs)

    def test_an_inactive_parameter_gets_the_policy_value_and_the_change_is_recorded(self):
        image = self.policy_image('DownloadInactiveParameters="DefaultValue"')

        assert segment_bytes(image) == changed((12, 0))
        assert image['changes'] == [{'kind': 'project_download_policy', 'id': SEGMENT, 'target': ['segment', SEGMENT],
                                     'offset': 12, 'before_hex': '1e', 'after_hex': '00', 'mask_hex': '1e'}]

    def test_the_candidate_hashes_follow_the_policy_bytes(self):
        (segment,) = self.policy_image('DownloadInactiveParameters="DefaultValue"')['segments']

        raw = bytes.fromhex(segment['data_hex'])
        assert segment['sha256'] == hashlib.sha256(raw).hexdigest()
        assert segment['candidate_crc16_ccitt_false'] == f'{crc16_ccitt_false(raw):04x}'

    def test_the_policy_is_recorded_with_the_project_xml(self):
        xml = project_xml('DownloadInactiveParameters="DefaultValue"')

        image = build(self.policy_product(), project_application_xml=xml)

        assert base64.b64decode(image['project_application_xml_base64']) == xml
        assert image['project_download_policy'] == {
            'source_application': APP, 'target_application': APP, 'source_xml_sha256': hashlib.sha256(xml).hexdigest(),
            'options': {'DownloadInactiveParameters': 'DefaultValue'}, 'product_options': {},
            'application_equivalence_proven': False, 'applied_to_candidate': True}

    def test_a_policy_that_changes_bytes_lowers_the_preservation_check_and_adds_a_blocker(self):
        image = self.policy_image('DownloadInactiveParameters="DefaultValue"')

        assert image['checks'] == {'source_validated': True, 'scalar_roundtrip': True,
                                   'unrequested_bits_preserved': False, 'project_parameter_policy_complete': True}
        assert 'project_parameter_policy_derived_effects_unverified' in codes(image)
        assert image['legacy_parameter_image']['applied_to_download'] is True

    def test_a_policy_that_changes_nothing_keeps_the_preservation_check(self):
        image = self.policy_image('DownloadInvisibleParameters="None"')

        assert image['changes'] == []
        assert segment_bytes(image) == device_data()
        assert image['checks']['unrequested_bits_preserved'] is True
        assert image['checks']['project_parameter_policy_complete'] is True
        assert 'project_parameter_policy_derived_effects_unverified' not in codes(image)
        assert image['project_download_policy']['applied_to_candidate'] is True

    def test_the_requested_changes_and_the_policy_work_together(self):
        image = self.policy_image('DownloadInactiveParameters="DefaultValue"', {ref('byte'): '3'})

        assert segment_bytes(image) == changed((0, 3), (12, 0))
        assert [c.get('kind') or c['id'] for c in image['changes']] == [ref('byte'), 'project_download_policy']

    def test_a_policy_with_an_equal_application_adds_no_equivalence_blocker(self):
        assert 'project_application_equivalence_unverified' not in codes(
            self.policy_image('DownloadInactiveParameters="DefaultValue"'))

    def test_a_project_application_of_another_version_of_the_family_leaves_a_blocker(self):
        xml = project_xml('DownloadInactiveParameters="DefaultValue"', application=f'{APP[:-4]}9999')

        image = build(self.policy_product(), project_application_xml=xml)

        assert 'project_application_equivalence_unverified' in codes(image)
        assert image['project_download_policy']['source_application'] == f'{APP[:-4]}9999'

    def test_an_incomplete_policy_changes_no_byte_and_blocks(self):
        product = Product(program=ETS5)

        image = build(product, project_application_xml=project_xml('DownloadInvisibleParameters="None"'))

        assert image['checks']['project_parameter_policy_complete'] is False
        assert image['project_download_policy']['applied_to_candidate'] is False
        assert segment_bytes(image) == device_data()
        blocker = next(b for b in image['blockers'] if b['code'] == 'project_parameter_policy_preparation_unresolved')
        assert blocker['items'] == len(image['legacy_parameter_image']['blockers']) >= 1
        assert image['legacy_parameter_image']['complete'] is False
        assert 'applied_to_download' not in image['legacy_parameter_image'] or not image[
            'legacy_parameter_image']['applied_to_download']

    def test_an_incomplete_policy_names_the_missing_original_context(self):
        product = Product(program=ETS5)

        image = build(product, project_application_xml=project_xml('DownloadInvisibleParameters="None"'))

        assert {'code': 'project_policy_original_context_missing'} in image['legacy_parameter_image']['blockers']

    def test_a_policy_without_requested_changes_is_still_applied(self):
        image = self.policy_image('DownloadInactiveParameters="DefaultValue"')

        assert image['parameters'] == {}
        assert image['project_download_policy']['applied_to_candidate'] is True

    def far_background(self, mask):
        data, mask = base64.b64encode(bytes(16)).decode(), base64.b64encode(mask).decode()
        return (f'<AbsoluteSegment Id="{FAR_SEGMENT}" Address="512" Size="16"><Data>{data}</Data><Mask>{mask}</Mask>'
                f'</AbsoluteSegment>')

    def far_policy_image(self, mask):
        names = tuple(n for n in STANDARD if n != 'text') + ('far', 'selector')
        dynamic = block(*[rr(FIELDS[n][0]) for n in names if n != 'far'], choose(13, when('2', rr(12))))
        product = Product(names=names, dynamic=dynamic, program=ETS5, code=CODE + self.far_background(mask))
        xml = project_xml('DownloadInvisibleParameters="Background"')
        return build(product, {ref('byte'): '3'}, project_application_xml=xml)

    def test_a_policy_for_a_segment_that_was_not_read_blocks_the_candidate(self):
        image = self.far_policy_image(bytes([255] * 16))

        assert image['legacy_parameter_image']['blockers'] == [
            {'code': 'project_policy_uncaptured_segment_unsupported'}]
        assert image['project_download_policy']['applied_to_candidate'] is False
        assert image['checks']['project_parameter_policy_complete'] is False
        assert segment_bytes(image) == changed((0, 3))
        assert {'code': 'project_parameter_policy_preparation_unresolved', 'items': 1} in image['blockers']

    def test_a_background_that_leaves_bytes_open_makes_a_sparse_transfer_and_blocks_the_candidate(self):
        image = self.far_policy_image(bytes([255] * 4 + [0] * 12))

        assert image['legacy_parameter_image']['blockers'] == [
            {'code': 'project_policy_sparse_transfer_unsupported'},
            {'code': 'project_policy_uncaptured_segment_unsupported'}]
        assert {'code': 'project_parameter_policy_preparation_unresolved', 'items': 2} in image['blockers']

    def test_a_segment_that_the_policy_does_not_touch_does_not_stop_the_ones_after_it(self):
        names = tuple(n for n in STANDARD if n not in ('text',)) + ('selector',)
        dynamic = block(*[rr(FIELDS[n][0]) for n in names if n != 'delay'], choose(13, when('2', rr(10))))
        product = Product(names=names, dynamic=dynamic, program=ETS5, code=FAR_CODE + CODE)
        far = bytes(range(16))
        snapshot = reading(product)
        snapshot['segments'].insert(0, {'id': FAR_SEGMENT, 'address': 512, 'size': 16, 'data_hex': far.hex(),
                                        'sha256': hashlib.sha256(far).hexdigest()})
        snapshot['audit'].append({'type': 'MemoryRead', 'address': 512, 'count': 16})

        image = build(product, snapshot=snapshot,
                      project_application_xml=project_xml('DownloadInactiveParameters="DefaultValue"'))

        assert [s['id'] for s in image['segments']] == [FAR_SEGMENT, SEGMENT]
        assert segment_bytes(image) == changed((12, 0))

    def test_a_policy_leaves_a_captured_segment_alone_that_it_does_not_touch(self):
        names = tuple(n for n in STANDARD if n != 'text')
        product = Product(names=names, program=ETS5, code=CODE + FAR_CODE)
        far = bytes(range(16))
        snapshot = reading(product)
        snapshot['segments'].append({'id': FAR_SEGMENT, 'address': 512, 'size': 16, 'data_hex': far.hex(),
                                     'sha256': hashlib.sha256(far).hexdigest()})
        snapshot['audit'].append({'type': 'MemoryRead', 'address': 512, 'count': 16})

        image = build(product, {ref('byte'): '3'}, snapshot=snapshot,
                      project_application_xml=project_xml('DownloadInvisibleParameters="None"'))

        assert image['project_download_policy']['applied_to_candidate'] is True
        assert bytes.fromhex(next(s for s in image['segments'] if s['id'] == FAR_SEGMENT)['data_hex']) == far

    @pytest.mark.parametrize('xml', [b'<broken', b'<a/>', 'text'])
    def test_an_unusable_project_xml_is_refused(self, xml):
        with refused():
            build(self.policy_product(), project_application_xml=xml)

    def test_the_policy_candidate_verifies(self):
        product = self.policy_product()
        image = build(product, project_application_xml=project_xml('DownloadInactiveParameters="DefaultValue"'))

        assert verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256) == image['checks']

    def test_the_policy_candidate_does_not_verify_after_another_policy_text(self):
        product = self.policy_product()
        image = build(product, project_application_xml=project_xml('DownloadInactiveParameters="DefaultValue"'))
        image['project_application_xml_base64'] = base64.b64encode(
            project_xml('DownloadInvisibleParameters="None"')).decode()

        with refused():
            verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256)

    def test_a_policy_candidate_survives_a_json_round_trip(self):
        product = self.policy_product()
        image = json.loads(json.dumps(build(
            product, project_application_xml=project_xml('DownloadInactiveParameters="DefaultValue"'))))

        assert verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256)


def allocations(result):
    return result['tables']['allocations']


class TestProductTableBlocks:
    """A table block that is a code segment of the product must be exactly the extent that the product names."""

    @pytest.fixture
    def device(self):
        return block_device()

    def test_blocks_that_match_the_product_are_reported_as_allocations(self, device):
        product, snapshot = device

        result = evidence(product, snapshot)

        assert allocations(result) == [
            {'object_index': 1, 'address': 278, 'bytes': 58, 'active_bytes': 7,
             'extent_source': 'product_code_segment'},
            {'object_index': 2, 'address': 336, 'bytes': 48, 'active_bytes': 5,
             'extent_source': 'product_code_segment'}]
        assert result['tables']['status'] == 'captured'

    def test_the_table_segments_of_the_product_are_regions_with_the_actual_extent(self, device):
        product, snapshot = device

        found = regions(evidence(product, snapshot))

        assert found[TABLE_A]['status'] == found[TABLE_B]['status'] == 'actual_table_extent'
        assert found[TABLE_A]['role'] == found[TABLE_B]['role'] == 'tables'

    def test_tables_at_their_product_places_leave_no_layout_gap(self, device):
        product, snapshot = device

        assert 'dynamic_table_layout_requires_download_adapter' not in [
            b['code'] for b in evidence(product, snapshot)['blockers']]

    @pytest.mark.parametrize('change', [
        lambda s: s[0].update(address=s[0]['address'] + 1),
        lambda s: s[0].update(size=s[0]['size'] - 1, data_hex=s[0]['data_hex'][:-2]),
        lambda s: s[0].update(code_segment=TABLE_B),
        lambda s: s[0].update(object_index=2),
        lambda s: s[0].update(object_index=3),
        lambda s: s[0].update(object_index=None),
        lambda s: s[1].update(object_index=1),
        lambda s: s[0].update(sha256='00' * 32),
        lambda s: s[0].update(data_hex=s[0]['data_hex'][:-2]),
        lambda s: s[0].update(extent_source='unknown'),
        lambda s: s[0].pop('extent_source'),
        lambda s: s.append(dict(s[0])),
    ], ids=['address', 'size', 'segment', 'object swapped', 'object 3', 'no object', 'duplicate object', 'hash',
            'short data', 'unknown source', 'no source', 'twice'])
    def test_a_block_that_does_not_match_is_refused(self, device, change):
        product, snapshot = device
        change(snapshot['table_segments'])

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_names_another_code_segment_of_the_product_is_refused(self, device):
        product, snapshot = device
        snapshot['table_segments'][0]['code_segment'] = TABLE_OBJECTS

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_does_not_hold_the_tables_that_were_read_is_refused(self, device):
        product, snapshot = device
        block = snapshot['table_segments'][0]
        raw = bytearray.fromhex(block['data_hex'])
        raw[1] ^= 1
        block.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_the_reads_do_not_cover_is_refused(self, device):
        product, snapshot = device
        snapshot['audit'] = [r for r in snapshot['audit'] if r['address'] >= 0x140]

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_the_reads_cover_exactly_is_accepted(self, device):
        product, snapshot = device
        snapshot['audit'] = [{'type': 'MemoryRead', 'address': 278, 'count': 58},
                             {'type': 'MemoryRead', 'address': 336, 'count': 48}]

        assert evidence(product, snapshot)['tables']['status'] == 'captured'

    def test_table_blocks_of_a_property_layout_are_refused(self):
        product = Product(mask=SYSTEM_B_MASK)
        snapshot = property_reading(product)
        snapshot['table_segments'] = [{'object_index': 1, 'extent_source': 'product_code_segment'}]

        with refused():
            evidence(product, snapshot)


class TestDeviceLocatedBlocks:
    """Under dynamic table management the device places the association table; the blocks follow from its pointer."""

    @pytest.fixture
    def device(self):
        return block_device(dynamic=True)

    def test_blocks_that_follow_from_the_recorded_places_are_allocations(self, device):
        product, snapshot = device

        result = evidence(product, snapshot)

        assert allocations(result) == [
            {'object_index': 1, 'address': 278, 'bytes': 7, 'active_bytes': 7, 'extent_source': 'device_pointer'},
            {'object_index': 2, 'address': 285, 'bytes': 99, 'active_bytes': 5, 'extent_source': 'device_pointer'}]

    def test_device_located_tables_need_no_download_adapter_gap(self, device):
        product, snapshot = device

        codes_found = [b['code'] for b in evidence(product, snapshot)['blockers']]

        assert 'dynamic_table_layout_requires_download_adapter' not in codes_found
        assert 'missing_full_table_allocations' not in codes_found

    def test_the_table_blocks_of_the_device_are_regions_with_the_actual_extent(self, device):
        product, snapshot = device

        found = regions(evidence(product, snapshot))

        assert found[TABLE_A]['status'] == found[TABLE_B]['status'] == 'actual_table_extent'

    def test_a_product_without_dynamic_management_refuses_device_located_blocks(self):
        product, snapshot = block_device()
        for block in snapshot['table_segments']:
            block['extent_source'] = 'device_pointer'

        with refused():
            evidence(product, snapshot)

    def test_an_extent_that_does_not_follow_from_the_places_is_refused(self, device):
        product, snapshot = device
        snapshot['table_segments'][1]['size'] -= 1
        snapshot['table_segments'][1]['data_hex'] = snapshot['table_segments'][1]['data_hex'][:-2]

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_names_another_code_segment_is_refused(self, device):
        product, snapshot = device
        snapshot['table_segments'][0]['code_segment'] = TABLE_OBJECTS

        with refused():
            evidence(product, snapshot)

    def test_a_pointer_byte_that_contradicts_the_table_place_is_refused(self, device):
        product, snapshot = device
        raw = bytearray.fromhex(snapshot['segments'][0]['data_hex'])
        raw[1] ^= 1
        snapshot['segments'][0].update(data_hex=raw.hex())

        with refused():
            evidence(product, snapshot)

    def test_a_pointer_byte_that_was_not_read_is_refused(self, device):
        product, snapshot = device
        snapshot['segments'] = []

        with refused():
            evidence(product, snapshot)


class TestMovedTables:
    def test_tables_away_from_the_product_places_without_proof_leave_gaps(self):
        product, snapshot = moved_tables_device()

        result = evidence(product, snapshot)

        assert {'code': 'dynamic_table_layout_requires_download_adapter', 'items': ['AssociationTable']} in result[
            'blockers']
        assert {'code': 'missing_full_table_allocations'} in result['blockers']

    def test_a_product_with_the_tables_at_their_places_has_no_such_gap(self, product):
        assert 'dynamic_table_layout_requires_download_adapter' not in [
            b['code'] for b in evidence(product, reading(product))['blockers']]

    def test_the_decoder_refuses_a_reading_with_moved_tables_without_a_proven_mapping(self):
        product, snapshot = moved_tables_device()

        with pytest.raises(decoding.SnapshotError):
            build(product, snapshot=snapshot)


class TestMcbTableBlocks:
    """A table block of a System 7 device is checked by the MCB property of its object (CRC of the whole block)."""

    @pytest.fixture
    def device(self):
        return mcb_table_device()

    def test_blocks_with_a_matching_mcb_are_allocations_and_their_properties_are_captured(self, device):
        product, snapshot = device

        result = evidence(product, snapshot)

        assert allocations(result) == [{'object_index': 1, 'address': 278, 'bytes': 16, 'active_bytes': 7},
                                       {'object_index': 2, 'address': 336, 'bytes': 16, 'active_bytes': 5}]
        assert result['load_properties'] == [{'object_index': 1, 'property_id': 27, 'status': 'captured'},
                                             {'object_index': 2, 'property_id': 27, 'status': 'captured'}]

    @pytest.mark.parametrize('change', [
        lambda s, p: s.update(address=s['address'] + 1),
        lambda s, p: s.update(size=s['size'] + 1),
        lambda s, p: s.update(sha256='00' * 32),
        lambda s, p: s.update(object_index=3),
        lambda s, p: s.update(object_index=2),
        lambda s, p: [r.update(data_type=9) for r in (p['before'], p['after'])],
        lambda s, p: [r.update(count=2) for r in (p['before'], p['after'])],
        lambda s, p: [r.update(property_id=28) for r in (p['before'], p['after'])],
        lambda s, p: [r.update(object_reference=7) for r in (p['before'], p['after'])],
    ], ids=['address', 'size', 'hash', 'object 3', 'duplicate object', 'data type', 'count', 'property',
            'reference'])
    def test_a_block_or_metadata_that_does_not_match_is_refused(self, device, change):
        product, snapshot = device
        change(snapshot['table_segments'][0], snapshot['load_properties'][0])

        with refused():
            evidence(product, snapshot)

    def test_a_block_whose_free_bytes_contradict_the_segment_is_refused(self, device):
        product, snapshot = device
        block = snapshot['table_segments'][0]
        raw = bytearray.fromhex(block['data_hex'])
        raw[10] ^= 0xff
        block.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
        crc = crc16_ccitt_false(bytes(raw)).to_bytes(2, 'big')
        self.mcb(snapshot, lambda record: record.__setitem__(slice(6, 8), crc))

        with refused():
            evidence(product, snapshot)

    def mcb(self, snapshot, edit):
        for key in ('before', 'after'):
            record = snapshot['load_properties'][0][key]
            raw = bytearray.fromhex(record['data_hex'])
            edit(raw)
            record.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())

    @pytest.mark.parametrize('edit', [
        lambda raw: raw.__setitem__(4, 1),
        lambda raw: raw.__setitem__(7, raw[7] ^ 1),
        lambda raw: raw.__setitem__(3, raw[3] + 1),
        lambda raw: raw.extend(b'\0'),
    ], ids=['upper size byte', 'crc', 'size', 'longer record'])
    def test_an_mcb_that_does_not_describe_the_block_is_refused(self, device, edit):
        product, snapshot = device
        self.mcb(snapshot, edit)

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_does_not_start_with_the_active_table_is_refused(self, device):
        product, snapshot = device
        block = snapshot['table_segments'][0]
        raw = bytearray.fromhex(block['data_hex'])
        raw[0] ^= 1
        block.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_the_reads_do_not_cover_is_refused(self, device):
        product, snapshot = device
        snapshot['audit'] = [r for r in snapshot['audit'] if r['type'] != 'MemoryRead'
                             ] + [{'type': 'MemoryRead', 'address': 0x140, 'count': 63}]

        with refused():
            evidence(product, snapshot)

    def test_a_table_without_its_metadata_is_refused(self, device):
        product, snapshot = device
        snapshot['load_properties'] = snapshot['load_properties'][1:]

        with refused():
            evidence(product, snapshot)

    def test_two_blocks_make_two_allocations_so_a_moved_table_needs_no_extra_gap(self):
        product, snapshot = mcb_table_device()
        snapshot['tables']['association_location'] = 0x150
        product = Product(mask=SYSTEM7_MASK, static=TABLE_PROCEDURE)
        product.app.program.find(f'.//{{{NS}}}AssociationTable').set('Offset', '96')

        result = evidence(product, snapshot)

        assert 'dynamic_table_layout_requires_download_adapter' in [b['code'] for b in result['blockers']]
        assert 'missing_full_table_allocations' not in [b['code'] for b in result['blockers']]


class TestEepromTableBlocks:
    """The table blocks of a System 7 product that sit in EEPROM segments: read twice, with their reference."""

    @pytest.fixture
    def device(self):
        return eeprom_table_device()

    def test_blocks_that_match_the_product_are_allocations_without_a_crc_proof(self, device):
        product, snapshot = device

        result = evidence(product, snapshot)

        assert allocations(result) == [
            {'object_index': 1, 'address': 278, 'bytes': 16, 'active_bytes': 7, 'extent_source': 'product_eeprom',
             'crc_verified': False},
            {'object_index': 2, 'address': 336, 'bytes': 16, 'active_bytes': 5, 'extent_source': 'product_eeprom',
             'crc_verified': False}]

    def test_a_reference_of_four_bytes_is_accepted(self, device):
        product, snapshot = device
        for block in snapshot['table_segments']:
            reference = block['address'].to_bytes(4, 'big').hex()
            block.update(reference_before_hex=reference, reference_after_hex=reference)

        assert evidence(product, snapshot)['tables']['status'] == 'captured'

    @pytest.mark.parametrize('change', [
        lambda b: b.update(address=b['address'] + 1),
        lambda b: b.update(code_segment=TABLE_OBJECTS),
        lambda b: b.update(size=15, data_hex=b['data_hex'][:-2]),
        lambda b: b.update(sha256='00' * 32),
        lambda b: b.update(data_hex=b['data_hex'][:-2]),
        lambda b: b.update(active_after_hex='00'),
        lambda b: b.update(reference_before_hex=''),
        lambda b: b.update(reference_before_hex='012345'),
        lambda b: b.update(reference_before_hex='0117'),
        lambda b: b.update(reference_after_hex='0117'),
        lambda b: b.pop('reference_before_hex'),
        lambda b: b.pop('reference_after_hex'),
        lambda b: b.pop('active_after_hex'),
        lambda b: b.update(object_index=3),
    ], ids=['address', 'segment', 'size', 'hash', 'short data', 'active table', 'no reference', 'three byte reference',
            'other reference before', 'other reference after', 'missing before', 'missing after', 'missing active',
            'object 3'])
    def test_a_block_that_does_not_match_is_refused(self, device, change):
        product, snapshot = device
        change(snapshot['table_segments'][0])

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_does_not_start_with_the_active_table_is_refused(self, device):
        product, snapshot = device
        block = snapshot['table_segments'][0]
        raw = bytearray.fromhex(block['data_hex'])
        raw[0] ^= 1
        block.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_was_read_only_once_is_refused(self, device):
        product, snapshot = device
        snapshot['audit'].remove({'type': 'MemoryRead', 'address': 278, 'count': 16})

        with refused():
            evidence(product, snapshot)

    def test_a_reference_that_was_read_only_once_is_refused(self, device):
        product, snapshot = device
        snapshot['audit'].remove({'type': 'PropertyValueRead', 'object_index': 1, 'property_id': 7,
                                  'start_index': 1, 'count': 1})

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_was_read_only_once_is_refused_even_if_other_memory_was_read_twice(self, device):
        product, snapshot = device
        snapshot['audit'].remove({'type': 'MemoryRead', 'address': 278, 'count': 16})
        snapshot['audit'].append({'type': 'MemoryRead', 'address': 0x200, 'count': 1})

        with refused():
            evidence(product, snapshot)

    def test_reference_reads_of_an_unknown_object_do_not_count(self, device):
        product, snapshot = device
        for r in snapshot['audit']:
            if r.get('object_index') == 1 and r.get('property_id') == 7:
                r['object_index'] = 3

        with refused():
            evidence(product, snapshot)

    @pytest.mark.parametrize('count', [None, 0])
    def test_reference_reads_without_a_count_do_not_count(self, device, count):
        product, snapshot = device
        for r in snapshot['audit']:
            if r.get('object_index') == 1 and r.get('property_id') == 7:
                r.pop('count', None)
                if count is not None:
                    r['count'] = count

        with refused():
            evidence(product, snapshot)

    @pytest.mark.parametrize('change', [
        lambda r: r.update(object_index=2),
        lambda r: r.update(property_id=8),
        lambda r: r.update(start_index=2),
    ], ids=['other object', 'other property', 'other start'])
    def test_reference_reads_of_another_property_do_not_count(self, device, change):
        product, snapshot = device
        reads = [r for r in snapshot['audit'] if r.get('object_index') == 1 and r.get('property_id') == 7]
        for r in reads:
            change(r)

        with refused():
            evidence(product, snapshot)

    def test_a_block_that_the_reads_do_not_cover_is_refused(self, device):
        product, snapshot = device
        snapshot['audit'] = [dict(r, count=15) if r.get('address') == 278 else r for r in snapshot['audit']]

        with refused():
            evidence(product, snapshot)

    def test_a_product_that_is_no_system_7_has_no_eeprom_extents(self):
        product, snapshot = eeprom_table_device()
        other = Product(names=(), code=product.xml.split('<Code>')[1].split('</Code>')[0],
                        tables=(f'<AddressTable CodeSegment="{TABLE_A}" MaxEntries="8"/>'
                                f'<AssociationTable CodeSegment="{TABLE_B}" MaxEntries="8"/>'),
                        object_table=f'CodeSegment="{TABLE_OBJECTS}"', static=EEPROM_PROCEDURE)

        with refused():
            evidence(other, snapshot)


class TestProcedureSegments:
    """Memory that the mask Load procedure writes from the image but no product segment holds."""

    RANGES = [(256, 1), (260, 9), (270, 9), (281, 230)]

    def device(self):
        code = f'<AbsoluteSegment Id="{APP}_AS-X" Address="1024" Size="16"/>'
        product = Product(mask='MV-0010', names=(), code=code, tables='',
                          object_table=f'CodeSegment="{APP}_AS-X" Offset="0"')
        records = []
        for address, size in self.RANGES:
            raw = bytes(range(size))
            records.append({'id': procedure_segment_id(address), 'kind': 'absolute', 'source': PROCEDURE_SOURCE,
                            'address': address, 'size': size, 'data_hex': raw.hex(),
                            'sha256': hashlib.sha256(raw).hexdigest()})
        snapshot = {'procedure_segments': records,
                    'audit': [{'type': 'MemoryRead', 'address': a, 'count': s} for a, s in self.RANGES]}
        return product, snapshot

    def test_a_reading_without_procedure_segments_contributes_nothing(self):
        product, _ = self.device()

        assert _procedure_segments(product.app, {'audit': []}) == []
        assert _procedure_segments(product.app, {'audit': [], 'procedure_segments': []}) == []

    def test_the_segments_of_the_mask_ranges_are_taken_over_as_copies(self):
        product, snapshot = self.device()

        taken = _procedure_segments(product.app, snapshot)

        assert taken == snapshot['procedure_segments']
        assert taken[0] is not snapshot['procedure_segments'][0]

    @pytest.mark.parametrize('change', [
        lambda r: r.pop(),
        lambda r: r.append(dict(r[0], address=9999)),
        lambda r: r[0].update(address=255),
        lambda r: r[0].update(size=2),
        lambda r: r.reverse(),
        lambda r: r[0].update(source='product'),
        lambda r: r[0].update(kind='relative'),
        lambda r: r[0].update(id='mask-procedure-0000'),
        lambda r: r[1].update(data_hex=r[1]['data_hex'][:-2]),
        lambda r: r[1].update(sha256='00' * 32),
    ], ids=['one fewer', 'one more', 'address', 'size', 'order', 'source', 'kind', 'id', 'short data', 'hash'])
    def test_segments_that_do_not_match_the_mask_file_are_refused(self, change):
        product, snapshot = self.device()
        change(snapshot['procedure_segments'])

        with refused():
            _procedure_segments(product.app, snapshot)

    def test_segments_that_the_reads_do_not_cover_are_refused(self):
        product, snapshot = self.device()
        snapshot['audit'] = snapshot['audit'][:-1]

        with refused():
            _procedure_segments(product.app, snapshot)


class TestFixups:
    """A product fixup writes the address of a mask entry into the segment; the image records it."""

    @pytest.fixture
    def product(self):
        fixup = f'<Fixups><Fixup FunctionRef="TestEntry" CodeSegment="{SEGMENT}"><Offset>20</Offset></Fixup></Fixups>'
        product = Product(static=fixup)
        ElementTree.SubElement(product.app.mask_definition, f'{{{NS}}}MaskEntry', Name='TestEntry', Address='0x1234')
        return product

    def test_the_entry_is_written_and_recorded(self, product):
        image = build(product)

        assert segment_bytes(image) == changed((20, 0x12), (21, 0x34))
        assert image['fixup_results'] == [{'segment': SEGMENT, 'offset': 20, 'before_hex': 'eeee',
                                           'data_hex': '1234', 'entry': 'TestEntry',
                                           'source': 'product_fixup_and_mask_entry'}]

    def test_the_checks_say_that_other_bits_changed_and_the_fixup_was_verified(self, product):
        assert build(product)['checks'] == {'source_validated': True, 'scalar_roundtrip': True,
                                            'unrequested_bits_preserved': False, 'fixup_ranges_verified': True}

    def test_the_hashes_follow_the_fixup_bytes(self, product):
        (segment,) = build(product)['segments']

        raw = bytes.fromhex(segment['data_hex'])
        assert segment['sha256'] == hashlib.sha256(raw).hexdigest()
        assert segment['candidate_crc16_ccitt_false'] == f'{crc16_ccitt_false(raw):04x}'

    def test_a_requested_change_is_written_next_to_the_fixup(self, product):
        image = build(product, {ref('byte'): '9'})

        assert segment_bytes(image) == changed((0, 9), (20, 0x12), (21, 0x34))

    def test_the_fixup_image_verifies(self, product):
        image = build(product, {ref('byte'): '9'})

        assert verify_image(product.app, image, address=ADDRESS, product_sha256=product.sha256) == image['checks']


class TestCouplerSnapshot:
    def test_it_holds_the_filter_table_next_to_the_identity(self):
        app = make_app('MV-091A')
        record = coupler_record(app, 1, 2)

        snapshot = coupler_snapshot(app, record, address='1.1.0', product_sha256='ab' * 32)

        assert {k: v for k, v in snapshot.items() if k not in ('started', 'finished')} == {
            'address': '1.1.0', 'application': APP, 'source_sha256': 'ab' * 32, 'mask': '0x091A', 'complete': True,
            'written': False, 'filter_table': record}
        assert snapshot['filter_table'] is not record

    def test_the_times_are_one_moment_in_utc(self):
        app = make_app('MV-091A')

        snapshot = coupler_snapshot(app, coupler_record(app), address='1.1.0', product_sha256='ab' * 32)

        assert snapshot['started'] == snapshot['finished']
        moment = datetime.fromisoformat(snapshot['started'])
        assert moment.utcoffset() == timedelta(0)
        assert abs(datetime.now(timezone.utc) - moment) < timedelta(minutes=1)


def coupler_record(app, *addresses, use=None):
    """The filter table record of a reading: a table with the given group addresses (numbers) set."""
    _, _, length = filter_resource(app)
    raw = format_filter(frozenset(addresses), length)
    return {'raw': raw.hex(), 'size': length, 'use': use,
            'group_addresses': [format_group_address(a) for a in sorted(addresses)]}


COUPLER = '1.1.0'


class TestCouplerImage:
    """A coupler image holds only the group filter table."""

    @pytest.fixture
    def app(self):
        return make_app('MV-091A')

    def build(self, app, record=None, address=COUPLER, parameters=None, **options):
        record = record if record is not None else coupler_record(app, 1, 10)
        snapshot = coupler_snapshot(app, record, address=address, product_sha256=PRODUCT)
        return build_image(app, snapshot, parameters or {}, address=address, product_sha256=PRODUCT, **options)

    def test_the_reading_holds_a_copy_of_the_filter_record(self, app):
        record = coupler_record(app, 1, 10)
        before = copy.deepcopy(record)

        scramble(coupler_snapshot(app, record, address=COUPLER, product_sha256=PRODUCT)['filter_table'])

        assert record == before

    def test_a_later_change_of_the_configuration_does_not_reach_the_candidate(self, app):
        configuration = {'filter': ['0/0/9']}

        image = self.build(app, table_configuration=configuration)
        configuration['filter'].append('0/0/8')

        assert image['table_configuration'] == {'filter': ['0/0/9']}

    def test_a_change_of_the_candidate_does_not_reach_the_reading(self, app):
        snapshot = coupler_snapshot(app, coupler_record(app, 1, 10), address=COUPLER, product_sha256=PRODUCT)
        before = copy.deepcopy(snapshot)

        image = build_image(app, snapshot, {}, address=COUPLER, product_sha256=PRODUCT)
        scramble(image['source_snapshot'])

        assert snapshot == before

    def test_the_unchanged_image_repeats_the_filter_table(self, app):
        record = coupler_record(app, 1, 10)

        image = self.build(app, record)

        (segment,) = image['segments']
        assert segment['id'] == 'group-filter-table'
        assert segment['data_hex'] == record['raw']
        assert segment['size'] == record['size']
        assert segment['sha256'] == hashlib.sha256(bytes.fromhex(record['raw'])).hexdigest()
        assert image['filter_table'] == {'group_addresses': ['0/0/1', '0/0/10']}
        assert image['changes'] == []

    def test_the_header_and_the_flags(self, app):
        image = self.build(app)

        assert (image['format'], image['version'], image['address'], image['application'],
                image['product_sha256']) == ('knxplain-offline-image-candidate', IMAGE_VERSION, COUPLER, APP, PRODUCT)
        assert image['parameters'] == {}
        assert image['properties'] == [] and image['table_segments'] == []
        assert image['tables'] is None and image['group_object_table'] is None
        assert (image['download_ready'], image['restore_ready'], image['written']) == (False, False, False)

    def test_the_checks_and_blockers_name_the_filter_proof(self, app):
        image = self.build(app)

        assert image['checks'] == {'source_validated': True, 'filter_roundtrip': True}
        assert codes(image) == ['hardware_identity_not_verified', 'load_procedure_not_verified']

    def test_the_embedded_reading_is_a_copy_named_by_its_digest(self, app):
        snapshot = coupler_snapshot(app, coupler_record(app, 1), address=COUPLER, product_sha256=PRODUCT)

        image = build_image(app, snapshot, {}, address=COUPLER, product_sha256=PRODUCT)

        assert image['source_snapshot'] == snapshot and image['source_snapshot'] is not snapshot
        assert image['snapshot_sha256'] == digest(snapshot)

    def test_the_candidate_is_bound_to_its_load_plan_and_digest(self, app):
        image = self.build(app)

        assert image['load_plan']['format'] == 'knxplain-offline-load-program'
        assert 'download_resources' in image
        assert isinstance(image['bound_load_plan'], dict) and 'operations' in image['bound_load_plan']
        assert image['sha256'] == digest({k: v for k, v in image.items() if k != 'sha256'})
        assert 'table_configuration' not in image

    def test_a_configuration_replaces_the_group_addresses(self, app):
        image = self.build(app, table_configuration={'filter': ['0/0/9', '0/0/1']})

        assert bytes.fromhex(image['segments'][0]['data_hex']) == format_filter(frozenset({1, 9}), 8192)
        assert image['filter_table'] == {'group_addresses': ['0/0/1', '0/0/9']}
        assert image['table_configuration'] == {'filter': ['0/0/9', '0/0/1']}
        assert image['changes'] == [{'kind': 'filter_table_rebuild', 'target': ['filter_table'],
                                     'group_addresses': ['0/0/1', '0/0/9'], 'added': ['0/0/9'],
                                     'removed': ['0/0/10']}]

    def test_a_configuration_equal_to_the_reading_records_no_change(self, app):
        image = self.build(app, table_configuration={'filter': ['0/0/10', '0/0/1']})

        assert image['changes'] == []
        assert image['table_configuration'] == {'filter': ['0/0/10', '0/0/1']}

    def test_an_empty_configuration_clears_the_table(self, app):
        image = self.build(app, table_configuration={'filter': []})

        assert set(image['segments'][0]['data_hex']) == {'0'}
        assert image['changes'][0]['removed'] == ['0/0/1', '0/0/10'] and image['changes'][0]['added'] == []

    def test_the_address_zero_is_dropped_like_in_the_table(self, app):
        image = self.build(app, table_configuration={'filter': ['0/0/0', '0/0/1', '0/0/10']})

        assert image['changes'] == []

    def test_the_last_address_of_the_table_fits(self, app):
        image = self.build(app, table_configuration={'filter': ['0/0/1', '8/0/255']})

        assert image['filter_table'] == {'group_addresses': ['0/0/1', '8/0/255']}

    @pytest.mark.parametrize('configuration', [[], 'filter', {}, {'filter': 'x'}, {'filter': []} | {'more': 1},
                                               {'filter': ['not an address']}, {'filter': [5]}])
    def test_a_malformed_configuration_is_refused(self, app, configuration):
        with refused(TableError):
            self.build(app, table_configuration=configuration)

    def test_the_image_changes_only_the_filter_table_not_parameters(self, app):
        with refused():
            self.build(app, parameters={'x': '1'})

    @pytest.mark.parametrize('option', [{'table_additions': [[1, '1/1/1']]}, {'project_application_xml': b'<x/>'},
                                        {'load_context': {}}])
    def test_the_other_intents_are_refused(self, app, option):
        with refused():
            self.build(app, **option)

    @pytest.mark.parametrize('address', ['1.1.5', '1.0.5', '1.1.1', 'x', '1.1', '1.1.0.0'])
    def test_an_address_that_is_no_coupler_is_refused(self, app, address):
        with refused(UnsupportedLayout):
            self.build(app, address=address)

    def test_an_area_coupler_is_accepted(self, app):
        assert self.build(app, address='1.0.0')['address'] == '1.0.0'

    @pytest.mark.parametrize('change', [
        lambda s: s.update(address='1.2.0'),
        lambda s: s.update(application='other'),
        lambda s: s.update(complete=False),
        lambda s: s.update(complete=1),
        lambda s: s.update(complete=None),
        lambda s: s.update(mask='0x091B'),
        lambda s: s.update(mask='0x091a'),
    ], ids=['device', 'application', 'incomplete', 'integer', 'unknown completeness', 'mask', 'lower case mask'])
    def test_a_reading_of_another_device_is_refused(self, app, change):
        snapshot = coupler_snapshot(app, coupler_record(app, 1), address=COUPLER, product_sha256=PRODUCT)
        change(snapshot)

        with refused():
            build_image(app, snapshot, {}, address=COUPLER, product_sha256=PRODUCT)

    @pytest.mark.parametrize('change', [
        lambda r: r.update(size=r['size'] + 1),
        lambda r: r.update(group_addresses=[]),
        lambda r: r.update(group_addresses=['0/0/10', '0/0/1']),
        lambda r: r.update(raw=r['raw'][:-2], size=r['size'] - 1),
        lambda r: r.update(raw=''),
        lambda r: r.pop('raw'),
    ], ids=['size', 'addresses', 'unsorted addresses', 'short table', 'no bytes', 'no raw'])
    def test_a_filter_table_that_contradicts_its_raw_bytes_is_refused(self, app, change):
        record = coupler_record(app, 1, 10)
        change(record)

        with refused():
            self.build(app, record)

    @pytest.mark.parametrize(('use', 'accepted'), [
        (None, True), ({'raw': '01', 'in_use': True}, True), ({'raw': '00', 'in_use': False}, False)])
    def test_a_table_that_the_device_switched_off_is_refused(self, app, use, accepted):
        record = coupler_record(app, 1, 10, use=use)

        if accepted:
            assert self.build(app, record)['filter_table']
        else:
            with refused():
                self.build(app, record)

    def test_the_candidate_verifies_with_its_configuration(self, app):
        image = self.build(app, table_configuration={'filter': ['0/0/9']})

        assert verify_image(app, image, address=COUPLER, product_sha256=PRODUCT) == image['checks']
        image['table_configuration'] = {'filter': ['0/0/8']}
        with refused():
            verify_image(app, image, address=COUPLER, product_sha256=PRODUCT)


def scramble(value):
    """Change every nested list and mapping in place."""
    if isinstance(value, dict):
        for item in list(value.values()):
            scramble(item)
        value['scrambled'] = True
    elif isinstance(value, list):
        for item in value:
            scramble(item)
        value.append('scrambled')


def system_b_device():
    product = Product(mask=SYSTEM_B_MASK)
    return product, property_reading(product)


class TestSourceIsolation:
    """The candidate is a copy: building it leaves the reading as it was, and a later change of the candidate does
    not reach the reading."""

    DEVICES = {'memory': lambda: (Product(), None), 'linked': linked_device, 'mcb': mcb_table_device,
               'system b': system_b_device}

    def device(self, name):
        product, snapshot = self.DEVICES[name]()
        return product, snapshot if snapshot is not None else reading(product)

    @pytest.mark.parametrize('name', ['memory', 'linked', 'mcb', 'system b'])
    def test_a_change_of_the_candidate_does_not_reach_the_reading(self, name):
        product, snapshot = self.device(name)
        before = copy.deepcopy(snapshot)
        image = build(product, snapshot=snapshot)

        for key in ('segments', 'properties', 'tables', 'group_object_table', 'table_segments', 'load_properties',
                    'supplemental_segments', 'source_snapshot'):
            scramble(image.get(key))

        assert snapshot == before

    def test_the_candidate_keeps_the_load_properties_of_the_reading(self):
        product, snapshot = mcb_table_device()

        image = build(product, snapshot=snapshot)

        assert image['load_properties'] == snapshot['load_properties'] != []

    def test_a_later_change_of_the_table_configuration_does_not_reach_the_candidate(self):
        product, snapshot = linked_device()
        configuration = copy.deepcopy(TestTableConfiguration.CONFIGURATION)

        image = build(product, snapshot=snapshot, table_configuration=configuration)
        configuration['links'].append([2, '1/0/3'])

        assert image['table_configuration'] == TestTableConfiguration.CONFIGURATION

    def test_an_edit_leaves_the_reading_unchanged(self, product):
        snapshot = reading(product)
        before = copy.deepcopy(snapshot)

        build(product, {ref('byte'): '3'}, snapshot=snapshot)

        assert snapshot == before

    def test_a_table_rebuild_leaves_the_reading_unchanged(self):
        product, snapshot = linked_device()
        before = copy.deepcopy(snapshot)

        image = build(product, snapshot=snapshot, table_configuration=TestTableConfiguration.CONFIGURATION)
        scramble(image['tables'])
        scramble(image['table_segments'])

        assert snapshot == before

    def test_a_property_edit_leaves_the_reading_unchanged(self):
        product = Product(names=STANDARD + ('prop',))
        snapshot = with_property(reading(product))
        before = copy.deepcopy(snapshot)

        image = build(product, {ref('prop'): '200'}, snapshot=snapshot)
        scramble(image['properties'])

        assert snapshot == before

    def test_a_later_change_of_the_load_context_does_not_reach_the_candidate(self, product):
        context = {'module_load_context': {'modules': [1]}}

        image = build(product, load_context=context)
        context['module_load_context']['modules'].append(2)

        assert image['load_context'] == {'module_load_context': {'modules': [1]}}

    def test_every_field_of_the_load_context_together_is_accepted(self, product):
        context = {'online_task_identity_hex': '01', 'text_encoding': 'ascii', 'load_selector_values': {},
                   'module_load_context': {}, 'sparse_transfer': True}

        assert build(product, load_context=context)['load_context'] == context
