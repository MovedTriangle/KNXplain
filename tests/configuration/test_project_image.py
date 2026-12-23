"""The image of a project alone (first programming): the product's regions, filled with the project values.

No device was read, so every byte that the product and the project values do not give stays unresolved. The products
come from image_snapshots.py; the load plan compiler is the real one.
"""
import base64
import hashlib
import json

import pytest
from xknx.dpt import DPT2ByteFloat

from configuration.activation_xml import block, choose, otherwise, rr, when
from configuration.conftest import APP, SEGMENT, refused
from configuration.image_snapshots import PROGRAM, Product, calculation, ref
from knxplain.configuration.legacy_image import ParameterContextMissing
from knxplain.configuration.project_image import build_project_image, verify_project_image
from knxplain.configuration.table_formats import TableBytes

PRODUCT = 'cd' * 32
ALL = {ref('byte'): '200', ref('signed'): '-5', ref('high'): '3', ref('low'): '7', ref('mode'): '2',
       ref('flag'): '1', ref('word'): '300', ref('temp'): '20', ref('text'): 'ab', ref('delay'): '30'}


def build(product, values=None, **options):
    options.setdefault('text_encoding', 'ascii')
    return build_project_image(product.app, ALL if values is None else values, product_sha256=PRODUCT, **options)


def blockers(image):
    return [b['code'] for b in image['blockers']]


def segment(image, key=SEGMENT):
    return next(s for s in image['segments'] if s['id'] == key)


def code_with(*segments):
    """Code part of a product from (id, attributes, content) rows."""
    return ''.join(f'<{kind} Id="{key}" {attributes}>{content}</{kind}>' if content else
                   f'<{kind} Id="{key}" {attributes}/>' for kind, key, attributes, content in segments)


def background(data, mask=None):
    """Data and Mask elements of a code segment."""
    mask = f'<Mask>{base64.b64encode(mask).decode()}</Mask>' if mask is not None else ''
    return f'<Data>{base64.b64encode(data).decode()}</Data>{mask}'


class TestProjectImageRecord:
    """The candidate says what it is built from and what it does not prove."""

    def test_the_header_names_the_application_the_product_and_the_mode(self):
        image = build(Product())

        assert image['format'] == 'knxplain-project-image-candidate'
        assert image['version'] == 1
        assert image['application'] == APP
        assert image['product_sha256'] == PRODUCT
        assert image['mask_version'] == 0x20
        assert image['generation_mode'] == 'product_project'

    def test_no_device_reading_is_claimed(self):
        image = build(Product())

        assert image['source_snapshot'] is None
        assert image['original_project_values_inferred'] is False
        assert image['written'] is False
        assert image['download_ready'] is False
        assert image['hardware_verified'] is False

    def test_the_project_values_and_the_text_encoding_are_kept(self):
        values = dict(ALL)

        image = build(Product(), values, text_encoding='utf-8')

        assert image['parameters'] == ALL
        assert image['parameters'] is not values
        assert image['text_encoding'] == 'utf-8'
        assert image['load_context'] == {}
        assert image['derived_parameters'] == {} and image['calculations'] == [] and image['fixups'] == []

    def test_the_text_encoding_defaults_to_none(self):
        image = build_project_image(Product(names=('byte',)).app, {ref('byte'): '1'}, product_sha256=PRODUCT)

        assert image['text_encoding'] is None

    def test_the_digest_covers_the_whole_candidate_as_compact_sorted_json(self):
        image = build(Product())

        rest = {k: v for k, v in image.items() if k != 'sha256'}
        expected = hashlib.sha256(json.dumps(rest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        assert image['sha256'] == expected

    def test_the_same_input_gives_the_same_candidate(self):
        assert build(Product()) == build(Product())

    def test_without_an_address_and_tables_the_candidate_has_neither(self):
        image = build(Product())

        assert 'address' not in image and 'tables' not in image

    def test_the_candidate_is_plain_json(self):
        image = build(Product())

        assert json.loads(json.dumps(image)) == image

    def test_the_other_values_are_what_the_standard_product_gives(self):
        image = build(Product())

        assert image['blockers'] == [{'code': 'project_region_values_unresolved', 'segment': SEGMENT}]


class TestProjectBytes:
    """A value goes into exactly its bits; the mask of the segment marks the bytes that were written."""

    def single(self, name, value, **options):
        product = Product(names=(name,))
        return segment(build(product, {ref(name): value}, **options))

    @pytest.mark.parametrize(('name', 'value', 'offset', 'data', 'mask'), [
        ('byte', '200', 0, 'c8', 'ff'),
        ('byte', '0', 0, '00', 'ff'),
        ('signed', '-5', 1, 'fb', 'ff'),
        ('signed', '100', 1, '64', 'ff'),
        ('high', '3', 2, '30', 'f0'),
        ('low', '7', 2, '07', '0f'),
        ('mode', '2', 3, '80', 'c0'),
        ('flag', '1', 3, '01', '01'),
        ('flag', '0', 3, '00', '01'),
        ('word', '300', 4, '012c', 'ffff'),
        ('delay', '30', 12, '1e', 'ff'),
    ])
    def test_the_value_is_encoded_into_its_bits(self, name, value, offset, data, mask):
        found = self.single(name, value)

        width = len(data) // 2
        assert found['data_hex'][offset * 2:(offset + width) * 2] == data
        assert found['write_mask_hex'][offset * 2:(offset + width) * 2] == mask
        assert found['source'] == 'product_and_explicit_project_values'

    def test_every_other_byte_stays_zero_and_unmasked(self):
        found = self.single('word', '300')

        assert found['data_hex'] == '00000000012c' + '00' * 250
        assert found['write_mask_hex'] == '00000000ffff' + '00' * 250

    def test_a_float_is_encoded_in_the_dpt9_form(self):
        found = self.single('temp', '20')

        assert bytes.fromhex(found['data_hex'])[6:8] == bytes(DPT2ByteFloat.to_knx(20.0).value)
        assert found['write_mask_hex'][12:16] == 'ffff'

    def test_a_text_is_padded_with_zero_bytes(self):
        found = self.single('text', 'ab')

        assert found['data_hex'][16:24] == '61620000'
        assert found['write_mask_hex'][16:24] == 'ffffffff'

    def test_the_encoding_decides_the_text_bytes(self):
        assert self.single('text', 'ä', text_encoding='utf-8')['data_hex'][16:24] == 'c3a40000'
        assert self.single('text', 'ä', text_encoding='cp1252')['data_hex'][16:24] == 'e4000000'

    def test_a_text_that_the_encoding_cannot_store_is_refused_like_any_unusable_value(self):
        with refused(ValueError):
            self.single('text', 'ä', text_encoding='ascii')

    def test_two_parameters_in_one_byte_fill_it_together(self):
        product = Product(names=('high', 'low'))

        found = segment(build(product, {ref('high'): '3', ref('low'): '7'}))

        assert found['data_hex'][4:6] == '37'
        assert found['write_mask_hex'][4:6] == 'ff'

    def test_all_values_of_the_standard_product_fill_their_bytes(self):
        found = segment(build(Product()))

        raw = bytes.fromhex(found['data_hex'])
        assert raw[:5] == bytes([200, 0xfb, 0x37, 0x81, 0x01])
        assert raw[5:8] == bytes([0x2c]) + bytes(DPT2ByteFloat.to_knx(20.0).value)
        assert raw[8:13] == b'ab\0\0' + bytes([30])

    def test_the_hash_of_the_segment_follows_its_bytes(self):
        found = segment(build(Product()))

        assert found['sha256'] == hashlib.sha256(bytes.fromhex(found['data_hex'])).hexdigest()

    def test_conflicting_values_for_one_bit_are_refused(self):
        product = Product(names=('high', 'overlap'))

        with refused():
            build(product, {ref('high'): '1', ref('overlap'): '32'})

    def test_values_that_agree_in_every_bit_are_accepted(self):
        product = Product(names=('mode', 'flag', 'overlap3'))

        found = segment(build(product, {ref('mode'): '2', ref('flag'): '0', ref('overlap3'): '128'}))

        assert found['data_hex'][6:8] == '80'

    @pytest.mark.parametrize(('mode', 'flag', 'overlap'), [
        ('2', '1', '128'),  # only bit 0 differs: the flag says 1, the byte says 0
        ('2', '0', '1'),  # bit 0 differs: the flag says 0, the byte says 1
        ('2', '0', '0'),  # only bit 7 differs: the mode says 1, the byte says 0
        ('1', '0', '128'),  # bits 7 and 6 differ
    ])
    def test_a_conflict_in_a_single_bit_is_found(self, mode, flag, overlap):
        product = Product(names=('mode', 'flag', 'overlap3'))

        with refused():
            build(product, {ref('mode'): mode, ref('flag'): flag, ref('overlap3'): overlap})

    def test_agreeing_values_for_one_bit_are_accepted(self):
        product = Product(names=('high', 'overlap'))

        found = segment(build(product, {ref('high'): '2', ref('overlap'): '32'}))

        assert found['data_hex'][4:6] == '20'

    def test_a_text_without_an_encoding_is_refused(self):
        product = Product(names=('text',))

        with refused(ParameterContextMissing):
            build_project_image(product.app, {ref('text'): 'ab'}, product_sha256=PRODUCT)

    @pytest.mark.parametrize(('name', 'value'), [('byte', '201'), ('byte', '-1'), ('signed', '101'),
                                                 ('mode', '3'), ('temp', '41'), ('delay', '101'), ('text', 'abcde')])
    def test_a_value_outside_the_declaration_is_refused(self, name, value):
        with refused():
            build(Product(names=(name,)), {ref(name): value})

    def test_a_parameter_that_ends_at_the_end_of_its_segment_is_accepted(self):
        code = code_with(('AbsoluteSegment', SEGMENT, 'Address="256" Size="13"', ''))

        found = segment(build(Product(names=('delay',), code=code), {ref('delay'): '30'}))

        assert found['data_hex'][24:26] == '1e'

    @pytest.mark.parametrize('size', [12, 11, 1])
    def test_a_parameter_that_ends_behind_its_segment_is_refused(self, size):
        code = code_with(('AbsoluteSegment', SEGMENT, f'Address="256" Size="{size}"', ''))

        with refused():
            build(Product(names=('delay',), code=code), {ref('delay'): '30'})

    def test_a_two_byte_parameter_that_ends_behind_its_segment_is_refused(self):
        code = code_with(('AbsoluteSegment', SEGMENT, 'Address="256" Size="5"', ''))

        with refused():
            build(Product(names=('word',), code=code), {ref('word'): '30'})

    def test_a_value_at_the_limit_is_accepted(self):
        assert segment(build(Product(names=('byte',)), {ref('byte'): '200'}))['data_hex'][:2] == 'c8'
        assert segment(build(Product(names=('signed',)), {ref('signed'): '-100'}))['data_hex'][2:4] == '9c'


BOUNDED_MAPPING = 'The project parameter values must be a mapping of at most 4096 entries.'
BOUNDED_STRINGS = 'Project values must be texts of at most 64 characters.'


class TestProjectValueChecks:
    """The project values must be a bounded mapping of strings to known parameters. Two refusals can meet the same
    input, so the tests at a bound name the check that answered."""

    @pytest.mark.parametrize('values', [[], None, 'x', (('a', 'b'),), 5])
    def test_something_that_is_no_mapping_is_refused(self, values):
        with refused():
            build_project_image(Product().app, values, product_sha256=PRODUCT)

    def test_a_subclass_of_dict_is_refused(self):
        class Values(dict):
            pass

        with refused():
            build_project_image(Product().app, Values(), product_sha256=PRODUCT)

    @pytest.mark.parametrize('values', [{1: '1'}, {ref('byte'): 1}, {ref('byte'): None}, {ref('byte'): ['1']},
                                        {ref('byte'): '1' * 65}])
    def test_keys_and_values_must_be_strings_of_at_most_64_characters(self, values):
        with refused() as caught:
            build_project_image(Product().app, values, product_sha256=PRODUCT)

        assert caught.value.args[0].source == BOUNDED_STRINGS

    def test_a_value_of_64_characters_passes_the_bound(self):
        product = Product(names=('text',))

        with refused() as caught:
            build(product, {ref('text'): 'a' * 64})

        assert caught.value.args[0].source != BOUNDED_STRINGS

    def test_a_parameter_that_is_unknown_is_refused(self):
        with refused():
            build(Product(), {f'{APP}_R-99': '1'})

    def test_more_than_4096_values_are_refused_before_their_names_are_checked(self):
        values = {f'k{n}': '1' for n in range(4097)}

        with refused() as caught:
            build(Product(), values)

        assert caught.value.args[0].source == BOUNDED_MAPPING

    def test_4096_values_pass_the_bound_and_fail_on_their_names(self):
        values = {f'k{n}': '1' for n in range(4096)}

        with refused() as caught:
            build(Product(), values)

        assert caught.value.args[0].source == 'The project contains an unknown parameter.'

    def test_an_empty_mapping_is_accepted(self):
        image = build(Product(), {})

        assert image['parameters'] == {}
        assert {'code': 'project_parameter_value_required', 'id': ref('byte')} in image['blockers']

    @pytest.mark.parametrize('context', [[], 'x', 5, {'other': 1}, {'module_load_context': 1, 'other': 1},
                                         {'text_encoding': 'ascii'}])
    def test_an_unsupported_load_context_is_refused(self, context):
        with refused():
            build(Product(), load_context=context)

    @pytest.mark.parametrize('context', [{}, {'module_load_context': {'a': [1]}}, None])
    def test_a_supported_load_context_is_kept(self, context):
        image = build(Product(), load_context=context)

        assert image['load_context'] == (context or {})


class TestProjectParameterStates:
    """Which parameters the project has to give, and which ones the candidate cannot write."""

    def selector_product(self, branch='1'):
        return Product(names=('byte', 'selector'), dynamic=block(rr(13), choose(13, when(branch, rr(1)))))

    def test_an_active_parameter_without_a_value_is_listed(self):
        image = build(Product(names=('byte', 'word')), {ref('byte'): '1'})

        assert {'code': 'project_parameter_value_required', 'id': ref('word')} in image['blockers']
        assert {'code': 'project_parameter_value_required', 'id': ref('byte')} not in image['blockers']

    def test_the_missing_values_are_listed_in_the_order_of_the_product(self):
        image = build(Product(names=('byte', 'signed', 'word')), {})

        assert [b['id'] for b in image['blockers'] if b['code'] == 'project_parameter_value_required'] == [
            ref('byte'), ref('signed'), ref('word')]

    def test_a_parameter_of_an_inactive_branch_needs_no_value_and_is_not_written(self):
        image = build(self.selector_product(), {ref('selector'): '2'})

        assert blockers(image) == ['project_region_values_unresolved']
        assert segment(image)['data_hex'][:2] == '00'

    def test_a_parameter_of_an_active_branch_needs_its_value(self):
        image = build(self.selector_product(), {ref('selector'): '1'})

        assert {'code': 'project_parameter_value_required', 'id': ref('byte')} in image['blockers']

    def test_a_parameter_of_an_active_branch_is_written(self):
        image = build(self.selector_product(), {ref('selector'): '1', ref('byte'): '5'})

        assert segment(image)['data_hex'][:2] == '05'
        assert blockers(image) == ['project_region_values_unresolved']

    def test_a_parameter_that_depends_on_an_unknown_selector_is_listed_with_the_selector(self):
        image = build(self.selector_product(), {})

        assert image['blockers'][:2] == [{'code': 'project_parameter_activation_unknown', 'id': ref('byte')},
                                         {'code': 'project_parameter_value_required', 'id': ref('selector')}]

    def test_a_parameter_without_storage_is_not_written(self):
        product = Product(names=('byte', 'helper'))

        image = build(product, {ref('byte'): '1', ref('helper'): '9'})

        assert segment(image)['data_hex'][:4] == '0100'
        assert blockers(image) == ['project_region_values_unresolved']

    def test_a_parameter_in_a_property_has_no_supported_storage(self):
        product = Product(names=('byte', 'prop'))

        image = build(product, {ref('byte'): '1', ref('prop'): '5'})

        assert {'code': 'project_parameter_storage_unsupported', 'id': ref('prop')} in image['blockers']

    def test_an_unsupported_parameter_does_not_stop_the_ones_after_it(self):
        product = Product(names=('prop', 'byte'))

        image = build(product, {ref('prop'): '5', ref('byte'): '7'})

        assert {'code': 'project_parameter_storage_unsupported', 'id': ref('prop')} in image['blockers']
        assert segment(image)['data_hex'][:2] == '07'

    def test_a_parameter_with_an_invalid_bit_layout_is_unsupported_and_the_others_stay(self):
        xml = Product(names=('delay', 'byte')).xml.replace('Offset="12" BitOffset="0"', 'Offset="12" BitOffset="9"')

        image = build(Product(xml), {ref('delay'): '5', ref('byte'): '7'})

        assert {'code': 'project_parameter_storage_unsupported', 'id': ref('delay')} in image['blockers']
        assert segment(image)['data_hex'][:2] == '07'

    def test_a_parameter_in_a_segment_that_the_product_does_not_declare_is_unsupported(self):
        xml = Product(names=('byte', 'delay')).xml.replace(
            f'<Memory CodeSegment="{SEGMENT}" Offset="12"', '<Memory CodeSegment="undeclared" Offset="12"')

        image = build(Product(xml), {ref('byte'): '1', ref('delay'): '5'})

        assert {'code': 'project_parameter_storage_unsupported', 'id': ref('delay')} in image['blockers']


class TestDerivedProjectValues:
    def test_a_formula_adds_the_value_of_a_stored_parameter(self):
        product = Product(names=('helper', 'word'), static=calculation('helper', 'word', lr='b = a * 2;'))

        image = build(product, {ref('helper'): '7'})

        assert image['derived_parameters'] == {ref('word'): '14'}
        assert image['parameters'] == {ref('helper'): '7'}
        assert segment(image)['data_hex'][8:12] == '000e'
        assert blockers(image) == ['project_region_values_unresolved']
        (record,) = image['calculations']
        assert record['inputs'] == [ref('helper')] and record['values'] == {ref('word'): '14'}

    def test_a_derived_value_does_not_count_as_missing(self):
        product = Product(names=('helper', 'word'), static=calculation('helper', 'word', lr='b = a * 2;'))

        image = build(product, {ref('helper'): '7'})

        assert 'project_parameter_value_required' not in blockers(image)


class TestProjectSegments:
    """The regions of the image are the code segments of the product."""

    def test_a_segment_without_a_background_is_unresolved_and_unmasked(self):
        found = segment(build(Product(names=('byte',)), {}))

        assert found['source'] == 'unresolved_product_region'
        assert found['data_hex'] == '00' * 256
        assert found['write_mask_hex'] == '00' * 256
        assert found['device_values'] is False
        assert (found['kind'], found['address'], found['size']) == ('absolute', 256, 256)

    def test_the_record_of_a_segment_has_these_fields(self):
        found = segment(build(Product(names=('byte',)), {}))

        assert sorted(found) == ['address', 'data_hex', 'device_values', 'id', 'kind', 'sha256', 'size', 'source',
                                 'write_mask_hex']

    def test_a_background_gives_the_bytes_and_is_fully_masked_without_a_mask(self):
        data = bytes(range(256))
        product = Product(names=('byte',), code=code_with(
            ('AbsoluteSegment', SEGMENT, 'Address="256" Size="256"', background(data))))

        image = build(product, {ref('byte'): '200'})

        found = segment(image)
        assert found['source'] == 'product_and_explicit_project_values'
        assert bytes.fromhex(found['data_hex']) == bytes([200]) + data[1:]
        assert found['write_mask_hex'] == 'ff' * 256
        assert 'project_region_values_unresolved' not in blockers(image)

    def test_an_unused_background_is_a_manufacturer_background_and_fully_masked(self):
        data = bytes(range(256))
        product = Product(names=(), code=code_with(
            ('AbsoluteSegment', SEGMENT, 'Address="256" Size="256"', background(data))))

        found = segment(build(product, {}))

        assert found['source'] == 'manufacturer_background'
        assert found['data_hex'] == data.hex()
        assert found['write_mask_hex'] == 'ff' * 256

    def test_a_partial_mask_of_the_background_leaves_the_region_unresolved(self):
        data, mask = bytes(256), bytes([255] * 8 + [0] * 248)
        product = Product(names=(), code=code_with(
            ('AbsoluteSegment', SEGMENT, 'Address="256" Size="256"', background(data, mask))))

        image = build(product, {})

        assert segment(image)['write_mask_hex'] == mask.hex()
        assert blockers(image) == ['project_region_values_unresolved']

    def test_a_value_widens_the_mask_of_the_background(self):
        data, mask = bytes(256), bytes([255] * 8 + [0] * 248)
        product = Product(names=('word',), code=code_with(
            ('AbsoluteSegment', SEGMENT, 'Address="256" Size="256"', background(data, mask))))

        found = segment(build(product, {ref('word'): '300'}))

        assert found['write_mask_hex'] == 'ff' * 8 + '00' * 248

    def test_every_segment_of_the_product_is_a_region_in_the_order_of_the_product(self):
        code = code_with(('AbsoluteSegment', SEGMENT, 'Address="256" Size="256"', ''),
                         ('AbsoluteSegment', f'{APP}_AS-0200', 'Address="512" Size="16"', ''))

        image = build(Product(names=('byte',), code=code), {ref('byte'): '1'})

        assert [(s['id'], s['address'], s['size']) for s in image['segments']] == [
            (SEGMENT, 256, 256), (f'{APP}_AS-0200', 512, 16)]
        assert blockers(image) == ['project_region_values_unresolved'] * 2

    def test_a_product_without_code_has_no_regions(self):
        xml = Product(names=('byte',)).xml.replace(f'<Code><AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                                                   '</Code>', '')

        image = build(Product(xml), {})

        assert image['segments'] == []
        assert 'project_region_values_unresolved' not in blockers(image)

    @pytest.mark.parametrize('attributes', ['Address="0" Size="65536"', 'Address="65535" Size="1"',
                                            'Address="0" Size="1"'])
    def test_a_segment_up_to_the_end_of_standard_memory_is_accepted(self, attributes):
        code = code_with(('AbsoluteSegment', SEGMENT, attributes, ''))

        image = build(Product(names=(), code=code), {})

        assert len(image['segments']) == 1

    @pytest.mark.parametrize('attributes', ['Address="1" Size="65536"', 'Address="65536" Size="1"',
                                            'Address="0" Size="0"', 'Address="0" Size="65537"',
                                            'Address="-1" Size="4"', 'Address="0"', 'Address="65535" Size="2"'])
    def test_a_segment_outside_standard_memory_or_without_size_is_refused(self, attributes):
        code = code_with(('AbsoluteSegment', SEGMENT, attributes, ''))

        with refused():
            build(Product(names=(), code=code), {})

    def test_all_segments_together_may_have_65536_bytes(self):
        code = code_with(('AbsoluteSegment', f'{APP}_AS-1', 'Address="0" Size="32768"', ''),
                         ('AbsoluteSegment', f'{APP}_AS-2', 'Address="32768" Size="32768"', ''))

        assert len(build(Product(names=(), code=code), {})['segments']) == 2

    def test_more_than_65536_bytes_in_all_are_refused(self):
        code = code_with(('AbsoluteSegment', f'{APP}_AS-1', 'Address="0" Size="32768"', ''),
                         ('AbsoluteSegment', f'{APP}_AS-2', 'Address="0" Size="32769"', ''))

        with refused():
            build(Product(names=(), code=code), {})

    def test_the_sizes_of_all_segments_are_added_up(self):
        code = code_with(('AbsoluteSegment', f'{APP}_AS-1', 'Address="0" Size="30000"', ''),
                         ('AbsoluteSegment', f'{APP}_AS-2', 'Address="0" Size="30000"', ''),
                         ('AbsoluteSegment', f'{APP}_AS-3', 'Address="0" Size="30000"', ''))

        with refused():
            build(Product(names=(), code=code), {})

    def test_two_segments_with_one_id_are_refused(self):
        code = code_with(('AbsoluteSegment', SEGMENT, 'Address="0" Size="4"', ''),
                         ('AbsoluteSegment', SEGMENT, 'Address="16" Size="4"', ''))

        with refused():
            build(Product(names=(), code=code), {})


class TestRelativeSegments:
    def relative(self, attributes, **options):
        code = code_with(('RelativeSegment', f'{APP}_RS-1', attributes, ''))
        return build(Product(names=(), code=code), {}, **options)

    def test_a_relative_segment_is_bound_to_its_object_and_offset(self):
        image = self.relative('LoadStateMachine="4" Offset="16" Size="32"')

        found = segment(image, f'{APP}_RS-1')
        assert (found['kind'], found['object_index'], found['offset'], found['size']) == ('relative', 4, 16, 32)
        assert 'address' not in found
        assert 'project_relative_object_mapping_required' not in blockers(image)

    def test_the_offset_defaults_to_zero(self):
        assert segment(self.relative('LoadStateMachine="4" Size="32"'), f'{APP}_RS-1')['offset'] == 0

    def test_a_relative_segment_without_an_object_needs_a_mapping(self):
        image = self.relative('Offset="0" Size="32"')

        assert {'code': 'project_relative_object_mapping_required', 'segment': f'{APP}_RS-1'} in image['blockers']
        assert segment(image, f'{APP}_RS-1')['object_index'] is None

    @pytest.mark.parametrize('attributes', ['LoadStateMachine="0" Size="4"', 'LoadStateMachine="255" Size="4"'])
    def test_the_object_index_may_be_0_to_255(self, attributes):
        assert len(self.relative(attributes)['segments']) == 1

    @pytest.mark.parametrize('attributes', ['LoadStateMachine="256" Size="4"', 'LoadStateMachine="-1" Size="4"'])
    def test_another_object_index_is_refused(self, attributes):
        with refused():
            self.relative(attributes)

    def test_a_segment_that_ends_at_one_mebibyte_is_accepted(self):
        assert len(self.relative(f'LoadStateMachine="1" Offset="{(1 << 20) - 4}" Size="4"')['segments']) == 1

    @pytest.mark.parametrize('attributes', [f'LoadStateMachine="1" Offset="{(1 << 20) - 3}" Size="4"',
                                            'LoadStateMachine="1" Offset="-1" Size="4"'])
    def test_a_segment_beyond_the_extent_is_refused(self, attributes):
        with refused():
            self.relative(attributes)

    def test_a_relative_segment_without_the_object_is_refused_when_its_index_is_invalid_even_if_other_given(self):
        with refused():
            self.relative('LoadStateMachine="999" Offset="0" Size="4"')


class TestFirstProgramming:
    """The device address of the project device, the tables of the project and the defaults of inactive parameters."""

    def test_the_device_address_is_kept(self):
        assert build(Product(), individual_address='1.1.5')['address'] == '1.1.5'

    @pytest.mark.parametrize('address', ['x', '1.1.0', '0.0.0', '16.0.1', 5, '1.1.05', ' 1.1.5'])
    def test_an_address_that_is_no_device_address_is_refused(self, address):
        with refused():
            build(Product(), individual_address=address)

    def test_the_tables_of_the_project_are_kept_as_hex(self):
        tables = TableBytes(bytes([1, 2]), bytes([3]), bytes([4, 5, 6]))

        image = build(Product(), tables=tables)

        assert image['tables'] == {'address_hex': '0102', 'association_hex': '03', 'objects_hex': '040506',
                                   'source': 'project'}

    def test_the_address_and_the_tables_are_part_of_the_digest(self):
        plain = build(Product())

        assert build(Product(), individual_address='1.1.5')['sha256'] != plain['sha256']
        assert build(Product(), tables=TableBytes(b'', b'', b''))['sha256'] != plain['sha256']

    def inactive_product(self, default='7'):
        names = ('byte', 'delay', 'selector')
        xml = Product(names=names, dynamic=block(rr(13), rr(1), choose(13, when('2', rr(10))))).xml
        return Product(xml.replace(f'ParameterType="{APP}_PT-Time" Value="0"',
                                   f'ParameterType="{APP}_PT-Time" Value="{default}"'))

    def test_an_inactive_parameter_stays_unwritten_by_default(self):
        found = segment(build(self.inactive_product(), {ref('selector'): '1', ref('byte'): '1'}))

        assert found['data_hex'][24:26] == '00'
        assert found['write_mask_hex'][24:26] == '00'

    def test_with_inactive_defaults_an_inactive_parameter_gets_the_default_of_its_parameter(self):
        values = {ref('selector'): '1', ref('byte'): '1'}

        found = segment(build(self.inactive_product(), values, inactive_defaults=True))

        assert found['data_hex'][24:26] == '07'
        assert found['write_mask_hex'][24:26] == 'ff'

    def test_the_active_value_wins_over_an_inactive_default(self):
        values = {ref('selector'): '1', ref('byte'): '1'}

        found = segment(build(self.inactive_product(), values, inactive_defaults=True))

        assert found['data_hex'][:2] == '01'

    def test_an_inactive_parameter_without_a_default_is_not_written(self):
        product = self.inactive_product()
        xml = product.xml.replace(f'ParameterType="{APP}_PT-Time" Value="7"', f'ParameterType="{APP}_PT-Time"')

        found = segment(build(Product(xml), {ref('selector'): '1', ref('byte'): '1'}, inactive_defaults=True))

        assert found['write_mask_hex'][24:26] == '00'

    def test_an_active_parameter_without_a_value_gets_no_default(self):
        product = Product(names=('byte', 'selector'), dynamic=block(rr(13), rr(1)))
        xml = product.xml.replace(f'{APP}_PT-Byte" Value="0"', f'{APP}_PT-Byte" Value="9"')

        image = build(Product(xml), {ref('selector'): '1'}, inactive_defaults=True)

        assert segment(image)['write_mask_hex'][:2] == '00'
        assert {'code': 'project_parameter_value_required', 'id': ref('byte')} in image['blockers']

    def test_an_inactive_parameter_in_an_undeclared_segment_is_skipped(self):
        xml = self.inactive_product().xml.replace(f'<Memory CodeSegment="{SEGMENT}" Offset="12"',
                                                  '<Memory CodeSegment="undeclared" Offset="12"')

        image = build(Product(xml), {ref('selector'): '1', ref('byte'): '1'}, inactive_defaults=True)

        assert segment(image)['write_mask_hex'][24:26] == '00'

    def test_an_inactive_parameter_with_an_invalid_layout_is_skipped(self):
        xml = self.inactive_product().xml.replace('Offset="12" BitOffset="0"', 'Offset="12" BitOffset="9"')

        image = build(Product(xml), {ref('selector'): '1', ref('byte'): '1'}, inactive_defaults=True)

        assert segment(image)['write_mask_hex'][24:26] == '00'
        assert 'project_parameter_storage_unsupported' not in blockers(image)

    def test_a_skipped_inactive_parameter_does_not_stop_the_later_ones(self):
        names = ('byte', 'delay', 'selector')
        dynamic = block(rr(13), choose(13, when('2', rr(1), rr(10))))
        xml = Product(names=names, dynamic=dynamic).xml
        xml = xml.replace(f'ParameterType="{APP}_PT-Time" Value="0"', f'ParameterType="{APP}_PT-Time" Value="7"')
        xml = xml.replace(f'ParameterType="{APP}_PT-Byte" Value="0"', f'ParameterType="{APP}_PT-Byte"')

        found = segment(build(Product(xml), {ref('selector'): '1'}, inactive_defaults=True))

        assert found['write_mask_hex'][:2] == '00'
        assert found['data_hex'][24:26] == '07'

    def test_an_inactive_parameter_in_an_undeclared_segment_does_not_stop_the_later_ones(self):
        names = ('byte', 'delay', 'selector')
        dynamic = block(rr(13), choose(13, when('2', rr(1), rr(10))))
        xml = Product(names=names, dynamic=dynamic).xml
        xml = xml.replace(f'ParameterType="{APP}_PT-Time" Value="0"', f'ParameterType="{APP}_PT-Time" Value="7"')
        xml = xml.replace(f'<Memory CodeSegment="{SEGMENT}" Offset="0"', '<Memory CodeSegment="undeclared" Offset="0"')

        found = segment(build(Product(xml), {ref('selector'): '1'}, inactive_defaults=True))

        assert found['write_mask_hex'][:2] == '00'
        assert found['data_hex'][24:26] == '07'

    def test_the_default_of_an_inactive_text_is_encoded_with_the_text_encoding(self):
        product = Product(names=('byte', 'text', 'selector'),
                          dynamic=block(rr(13), rr(1), choose(13, when('2', rr(9)))))

        found = segment(build(product, {ref('selector'): '1', ref('byte'): '1'}, inactive_defaults=True,
                              text_encoding='utf-8'))

        assert found['data_hex'][16:24] == '78787878'
        assert found['write_mask_hex'][16:24] == 'ffffffff'

    def test_the_default_of_an_inactive_text_needs_a_text_encoding(self):
        product = Product(names=('byte', 'text', 'selector'),
                          dynamic=block(rr(13), rr(1), choose(13, when('2', rr(9)))))

        with refused(ParameterContextMissing):
            build_project_image(product.app, {ref('selector'): '1', ref('byte'): '1'}, product_sha256=PRODUCT,
                                inactive_defaults=True)

    def test_an_active_parameter_is_not_written_as_default(self):
        found = segment(build(self.inactive_product(), {ref('selector'): '2', ref('byte'): '1', ref('delay'): '9'},
                              inactive_defaults=True))

        assert found['data_hex'][24:26] == '09'

    def test_an_inactive_parameter_without_storage_is_not_written(self):
        product = Product(names=('byte', 'helper', 'selector'),
                          dynamic=block(rr(13), rr(1), choose(13, when('2', rr(14)))))

        found = segment(build(product, {ref('selector'): '1', ref('byte'): '1'}, inactive_defaults=True))

        assert found['write_mask_hex'] == 'ff' + '00' * 12 + 'c0' + '00' * 242

    def test_the_default_of_an_inactive_parameter_in_a_property_is_not_written(self):
        product = Product(names=('byte', 'prop', 'selector'),
                          dynamic=block(rr(13), rr(1), choose(13, when('2', rr(17)))))

        image = build(product, {ref('selector'): '1', ref('byte'): '1'}, inactive_defaults=True)

        assert 'project_parameter_storage_unsupported' not in blockers(image)


class TestProjectLoadPlan:
    def test_the_load_plan_is_compiled_from_the_product(self):
        image = build(Product())

        assert image['load_plan']['format'] == 'knxplain-offline-load-program'
        assert image['load_plan']['executable'] is False

    def test_a_recipe_that_cannot_be_compiled_becomes_a_blocker_with_an_empty_plan(self):
        procedure = ('<LoadProcedures><LoadProcedure MergeId="2"/><LoadProcedure MergeId="2"/></LoadProcedures>')

        image = build(Product(names=('byte',), static=procedure), {ref('byte'): '1'})

        blocker = image['blockers'][-1]
        assert blocker['code'] == 'project_recipe_context_required'
        assert blocker['detail']
        assert image['load_plan'] == {'operations': [], 'blockers': [blocker], 'instruction_graph_complete': False,
                                      'executable': False, 'written': False}

    @pytest.mark.parametrize(('option', 'operation'), [('1', 'LdCtrlConnect'), ('0', 'LdCtrlDisconnect')])
    def test_the_values_of_the_project_decide_the_branches_of_the_recipe(self, option, operation):
        procedure = ('<LoadProcedures><LoadProcedure>' + choose(16, when('1', '<LdCtrlConnect/>'),
                                                                otherwise('<LdCtrlDisconnect/>')) +
                     '</LoadProcedure></LoadProcedures>')
        product = Product(names=('byte', 'option'), program=PROGRAM + ' LoadProcedureStyle="ProductProcedure"',
                          static=procedure)

        image = build(product, {ref('byte'): '1', ref('option'): option})

        assert [o['operation'] for o in image['load_plan']['operations']] == [operation]
        assert image['load_plan']['blockers'] == []

    def test_a_branch_without_the_value_stays_unknown(self):
        procedure = ('<LoadProcedures><LoadProcedure>' + choose(16, when('1', '<LdCtrlConnect/>')) +
                     '</LoadProcedure></LoadProcedures>')
        product = Product(names=('byte', 'option'), program=PROGRAM + ' LoadProcedureStyle="ProductProcedure"',
                          static=procedure)

        image = build(product, {ref('byte'): '1'})

        assert [b['code'] for b in image['load_plan']['blockers']] == ['unknown_load_selector']

    def test_a_compilable_recipe_adds_no_blocker(self):
        assert 'project_recipe_context_required' not in blockers(build(Product()))


class TestFixupsOfTheProject:
    def test_a_fixup_writes_its_entry_into_the_segment_and_is_recorded(self):
        from xml.etree import ElementTree
        from configuration.conftest import NS
        fixup = f'<Fixups><Fixup FunctionRef="TestEntry" CodeSegment="{SEGMENT}"><Offset>20</Offset></Fixup></Fixups>'
        product = Product(names=('byte',), static=fixup)
        ElementTree.SubElement(product.app.mask_definition, f'{{{NS}}}MaskEntry', Name='TestEntry', Address='0x1234')

        image = build(product, {ref('byte'): '1'})

        assert image['fixups'] == [{'segment': SEGMENT, 'offset': 20, 'before_hex': '0000', 'data_hex': '1234',
                                    'entry': 'TestEntry', 'source': 'product_fixup_and_mask_entry'}]
        assert segment(image)['data_hex'][40:44] == '1234'
        assert segment(image)['write_mask_hex'][40:44] == 'ffff'


class TestVerifyProjectImage:
    """The image is built again from the product and the explicit values; it must be the same."""

    def verify(self, product, image, **options):
        return verify_project_image(product.app, image, product_sha256=PRODUCT, **options)

    def test_a_fresh_image_verifies(self):
        product = Product()

        assert self.verify(product, build(product)) == {
            'product_source_verified': True, 'project_values_explicit': True, 'device_reading_synthesized': False}

    def test_an_image_with_address_encoding_and_context_verifies(self):
        product = Product()
        image = build(product, individual_address='1.1.5', text_encoding='utf-8',
                      load_context={'module_load_context': {'a': 1}})

        assert self.verify(product, image)

    def test_an_image_after_a_json_round_trip_verifies(self):
        product = Product()

        assert self.verify(product, json.loads(json.dumps(build(product))))

    @pytest.mark.parametrize('image', [None, [], 'x', 5])
    def test_something_that_is_no_image_is_refused(self, image):
        with refused():
            self.verify(Product(), image)

    def test_another_format_name_is_refused(self):
        product = Product()

        with refused():
            self.verify(product, build(product) | {'format': 'knxplain-offline-image-candidate'})

    def test_an_edited_byte_is_found(self):
        product = Product()
        image = build(product)
        image['segments'][0]['data_hex'] = 'ff' + image['segments'][0]['data_hex'][2:]

        with refused():
            self.verify(product, image)

    def test_a_changed_value_is_found(self):
        product = Product()
        image = build(product)
        image['parameters'][ref('byte')] = '100'

        with refused():
            self.verify(product, image)

    def test_a_changed_flag_is_found(self):
        product = Product()
        image = build(product)
        image['download_ready'] = True

        with refused():
            self.verify(product, image)

    def test_another_product_file_is_found(self):
        product = Product()
        image = build(product)

        with refused():
            verify_project_image(product.app, image, product_sha256='00' * 32)

    def test_the_tables_must_be_given_again(self):
        product = Product()
        tables = TableBytes(bytes([1, 2]), bytes([3]), bytes([4]))
        image = build(product, tables=tables)

        assert self.verify(product, image, tables=tables)
        with refused():
            self.verify(product, image)

    def test_the_address_of_the_image_is_applied_again(self):
        product = Product()
        image = build(product, individual_address='1.1.5')
        image['address'] = '1.1.6'

        with refused():
            self.verify(product, image)
