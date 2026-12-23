"""The offline load program: load attributes, load events, the manufacturer background and the compiled plan."""
import base64
import hashlib
from types import SimpleNamespace

import pytest

from configuration.activation_xml import MD, MODULE, instance, md_id
from configuration.conftest import APP, make_app, refused
from downloads.ids import safe_id
from downloads.plan_products import (DEFAULT, MERGED, PRODUCT, ctrl, interface_objects, load_procedures, mask_procedure,
                                     mask_xml, merge, module_definition, module_ref, on_error, otherwise, plan_app,
                                     procedure, resource, selector_dynamic, selector_static, when, with_mask,
                                     with_modules)
from knxplain.downloads.plan import (EFFECTS, MAX_IMAGE_BYTES, MAX_OPERATIONS, MAX_RECIPE_DELAY_MS, _number,
                                     _plan_result, compile_load_plan, delay_milliseconds, encode_load_event,
                                     manufacturer_background, progress_context)

INVALID = 'Invalid load attribute {name}.'
RANGE = 'Load attribute {name} is outside the value range.'
KEY = f'{APP}_R-1'
IDENTITY = 'ApplicationNumber="513" ApplicationVersion="7"'
SEGMENTS = (('a', 256, '00112233'), ('b', 260, '44556677'))


def image(*segments, **extra):
    """An image of absolute segments (id, address, data_hex); `extra` adds image keys."""
    return {'segments': [{'id': i, 'kind': 'absolute', 'address': a, 'size': len(d) // 2, 'data_hex': d}
                         for i, a, d in (segments or SEGMENTS)], **extra}


def selectors(policy):
    return {'load_context': {'load_selector_values': dict(policy)}}


def build(*procedures, style=PRODUCT, mode='full', picture=None, values=None, masked=None, **options):
    app = plan_app(*procedures, style=style, masked=mask_xml() if masked is None else masked,
                   **{k: v for k, v in options.items() if k in {'static', 'dynamic', 'program'}})
    return compile_load_plan(app, image() if picture is None else picture, mode=mode, values=values,
                             **{k: v for k, v in options.items() if k in {'partial_context', 'observations'}})


def names(result):
    return [o['operation'] for o in result['operations']]


def codes(result):
    return [b['code'] for b in result['blockers']]


def only(result):
    (operation,) = result['operations']
    return operation


def one(*controls, **options):
    return build(procedure(*controls), **options)


class TestNumber:
    def test_a_digit_string_is_converted(self):
        assert _number({'a': '17'}, 'a') == 17

    def test_a_number_is_accepted_as_it_is(self):
        assert _number({'a': 5}, 'a') == 5

    def test_the_default_is_used_for_a_missing_attribute(self):
        assert _number({}, 'a', 7) == 7
        assert _number({}, 'a', 0) == 0

    def test_a_missing_attribute_without_default_is_refused_as_invalid(self):
        with refused() as caught:
            _number({}, 'a')

        assert caught.value.args[0].source == INVALID

    @pytest.mark.parametrize('value', ['', 'x', '-1', '+1', '1.5', ' 1', '1 ', '0x10', '１２', '²', None, 1.5, -1],
                             ids=safe_id)
    def test_a_value_that_is_no_plain_ascii_number_is_refused_as_invalid(self, value):
        with refused() as caught:
            _number({'a': value}, 'a', 3)

        assert caught.value.args[0].source == INVALID

    def test_the_default_maximum_is_32_bits(self):
        assert _number({'a': '4294967295'}, 'a') == 0xFFFFFFFF
        with refused() as caught:
            _number({'a': '4294967296'}, 'a')
        assert caught.value.args[0].source == RANGE

    @pytest.mark.parametrize('maximum', [0, 1, 255, 65535])
    def test_the_maximum_is_inclusive(self, maximum):
        assert _number({'a': str(maximum)}, 'a', maximum=maximum) == maximum
        with refused() as caught:
            _number({'a': str(maximum + 1)}, 'a', maximum=maximum)
        assert caught.value.args[0].source == RANGE

    def test_a_default_beyond_the_maximum_is_refused_too(self):
        with refused() as caught:
            _number({}, 'a', 300, 255)

        assert caught.value.args[0].source == RANGE

    def test_a_value_with_leading_zeros_is_a_number(self):
        assert _number({'a': '007'}, 'a') == 7


class TestDelayMilliseconds:
    def test_the_milliseconds_are_read(self):
        assert delay_milliseconds({'MilliSeconds': '250'}) == 250

    def test_the_applies_to_attribute_is_allowed(self):
        assert delay_milliseconds({'MilliSeconds': '1', 'AppliesTo': 'auto'}) == 1

    def test_the_largest_delay_is_65535_milliseconds(self):
        assert delay_milliseconds({'MilliSeconds': '65535'}) == 65535
        with refused() as caught:
            delay_milliseconds({'MilliSeconds': '65536'})
        assert caught.value.args[0].source == RANGE

    def test_zero_is_a_valid_delay(self):
        assert delay_milliseconds({'MilliSeconds': '0'}) == 0

    def test_an_unknown_attribute_is_refused(self):
        with refused() as caught:
            delay_milliseconds({'MilliSeconds': '1', 'Other': '1'})

        assert caught.value.args[0].source == 'Unknown Delay attributes.'

    def test_a_delay_without_milliseconds_is_refused_as_invalid(self):
        with refused() as caught:
            delay_milliseconds({})

        assert caught.value.args[0].source == INVALID

    def test_an_unknown_attribute_is_refused_before_the_value_is_read(self):
        with refused() as caught:
            delay_milliseconds({'Other': '1'})

        assert caught.value.args[0].source == 'Unknown Delay attributes.'


class TestProgressContext:
    def test_a_progress_text_without_references_is_empty(self):
        assert progress_context({}) == {}
        assert progress_context({'AppliesTo': 'auto'}) == {}

    def test_the_text_id_and_the_message_reference_are_kept(self):
        assert progress_context({'TextId': '12', 'MessageRef': 'msg'}) == {'text_id': 12, 'message_ref': 'msg'}

    def test_all_three_known_attributes_together_are_allowed(self):
        attributes = {'TextId': '12', 'MessageRef': 'msg', 'AppliesTo': 'auto'}

        assert progress_context(attributes) == {'text_id': 12, 'message_ref': 'msg'}

    def test_the_text_id_alone_is_kept(self):
        assert progress_context({'TextId': '0'}) == {'text_id': 0}

    def test_the_message_reference_alone_is_kept(self):
        assert progress_context({'MessageRef': 'x'}) == {'message_ref': 'x'}

    def test_a_text_id_beyond_32_bits_is_refused(self):
        with refused() as caught:
            progress_context({'TextId': '4294967296'})

        assert caught.value.args[0].source == RANGE

    def test_a_text_id_that_is_no_number_is_refused(self):
        with refused() as caught:
            progress_context({'TextId': 'x'})

        assert caught.value.args[0].source == INVALID

    def test_an_unknown_attribute_is_refused(self):
        with refused() as caught:
            progress_context({'Other': '1'})

        assert caught.value.args[0].source == 'Unknown ProgressText attributes.'

    @pytest.mark.parametrize('reference', ['', 'x' * 1025, 5, None])
    def test_an_empty_too_long_or_untyped_message_reference_is_refused(self, reference):
        with refused() as caught:
            progress_context({'MessageRef': reference})

        assert caught.value.args[0].source == 'Invalid progress reference.'

    @pytest.mark.parametrize('length', [1, 1024])
    def test_a_reference_of_one_to_1024_characters_is_kept(self, length):
        assert progress_context({'MessageRef': 'y' * length}) == {'message_ref': 'y' * length}


class TestEncodeLoadEvent:
    @pytest.mark.parametrize(('operation', 'event'), [('LdCtrlUnload', 4), ('LdCtrlLoad', 1),
                                                      ('LdCtrlLoadCompleted', 2)])
    def test_a_load_state_event_is_one_byte_and_nine_zero_bytes(self, operation, event):
        result = encode_load_event(operation, {'LsmIdx': '3'})

        assert result['data_hex'] == f'{event:02x}' + '00' * 9
        assert result['target'] == {'kind': 'runtime_lsm_object', 'lsm_index': 3}

    def test_the_event_names_the_procedure_and_the_property_of_the_state_machine(self):
        assert encode_load_event('LdCtrlLoad', {'LsmIdx': '1'}) == {
            'procedure': 'DMP_LoadStateMachineWrite_RCo_IO', 'property_id': 5, 'start_index': 1, 'count': 1,
            'target': {'kind': 'runtime_lsm_object', 'lsm_index': 1}, 'data_hex': '01' + '00' * 9,
            'object_resolved': False, 'response_validation_required': True}

    def test_the_relative_segment_event_holds_size_mode_and_fill(self):
        result = encode_load_event('LdCtrlRelSegment', {'LsmIdx': '2', 'Size': '66051', 'Mode': '1', 'Fill': '255'})

        assert result['data_hex'] == '030b' '00010203' '01ff' '0000'

    def test_the_absolute_segment_event_holds_the_allocation(self):
        attrs = {'LsmIdx': '1', 'Address': '4660', 'Size': '16', 'SegType': '1', 'Access': '240', 'MemType': '2',
                 'SegFlags': '128'}

        assert encode_load_event('LdCtrlAbsSegment', attrs)['data_hex'] == '0301' '1234' '0010' 'f0' '02' '80' '00'

    def test_every_event_has_ten_bytes(self):
        assert len(bytes.fromhex(encode_load_event('LdCtrlLoad', {'LsmIdx': '0'})['data_hex'])) == 10
        assert len(bytes.fromhex(encode_load_event('LdCtrlRelSegment', {
            'LsmIdx': '0', 'Size': '0', 'Mode': '0', 'Fill': '0'})['data_hex'])) == 10

    def test_the_allocation_size_is_at_most_65535_even_at_address_zero(self):
        attrs = {'LsmIdx': '1', 'Address': '0', 'Size': '65536', 'SegType': '0', 'Access': '0', 'MemType': '1',
                 'SegFlags': '0'}

        with refused() as caught:
            encode_load_event('LdCtrlAbsSegment', attrs)

        assert caught.value.args[0].source == RANGE

    @pytest.mark.parametrize('operation', ['LdCtrlWriteMem', 'LdCtrlTaskSegment', 'LdCtrlConnect', 'Load', ''])
    def test_another_operation_has_no_event_and_needs_no_index(self, operation):
        assert encode_load_event(operation, {}) is None

    def test_the_state_machine_index_is_required(self):
        with refused() as caught:
            encode_load_event('LdCtrlLoad', {})

        assert caught.value.args[0].source == INVALID

    def test_the_state_machine_index_is_at_most_255(self):
        assert encode_load_event('LdCtrlLoad', {'LsmIdx': '255'})['target']['lsm_index'] == 255
        with refused() as caught:
            encode_load_event('LdCtrlLoad', {'LsmIdx': '256'})
        assert caught.value.args[0].source == RANGE

    @pytest.mark.parametrize(('key', 'maximum'), [('Size', 0xFFFFFFFF), ('Mode', 1), ('Fill', 255)])
    def test_the_relative_segment_values_are_bound_and_required(self, key, maximum):
        base = {'LsmIdx': '1', 'Size': '1', 'Mode': '0', 'Fill': '0'}

        assert encode_load_event('LdCtrlRelSegment', {**base, key: str(maximum)}) is not None
        with refused() as caught:
            encode_load_event('LdCtrlRelSegment', {**base, key: str(maximum + 1)})
        assert caught.value.args[0].source == RANGE
        with refused() as caught:
            encode_load_event('LdCtrlRelSegment', {k: v for k, v in base.items() if k != key})
        assert caught.value.args[0].source == INVALID

    @pytest.mark.parametrize(('key', 'maximum'), [('Address', 65535), ('Access', 255), ('SegType', 1), ('MemType', 3),
                                                  ('SegFlags', 128)])
    def test_the_absolute_segment_values_are_bound_and_required(self, key, maximum):
        base = {'LsmIdx': '1', 'Address': '0', 'Size': '1', 'SegType': '0', 'Access': '0', 'MemType': '1',
                'SegFlags': '0'}
        valid = {**base, key: str(maximum)} if key != 'SegFlags' else {**base, key: '128'}

        assert encode_load_event('LdCtrlAbsSegment', valid) is not None
        with refused() as caught:
            encode_load_event('LdCtrlAbsSegment', {**base, key: str(maximum + 1)})
        assert caught.value.args[0].source == RANGE
        with refused() as caught:
            encode_load_event('LdCtrlAbsSegment', {k: v for k, v in base.items() if k != key})
        assert caught.value.args[0].source == INVALID

    @pytest.mark.parametrize(('address', 'size', 'valid'), [
        (0, 65535, True), (1, 65535, True), (2, 65535, False), (65535, 1, True), (65535, 2, False), (0, 0, False),
        (65535, 0, False), (65534, 2, True)])
    def test_the_allocation_must_be_non_empty_and_inside_the_address_space(self, address, size, valid):
        attrs = {'LsmIdx': '1', 'Address': str(address), 'Size': str(size), 'SegType': '0', 'Access': '0',
                 'MemType': '1', 'SegFlags': '0'}
        if valid:
            assert encode_load_event('LdCtrlAbsSegment', attrs) is not None
        else:
            with refused() as caught:
                encode_load_event('LdCtrlAbsSegment', attrs)
            assert caught.value.args[0].source == 'Absolute load allocation exceeds the address space.'

    @pytest.mark.parametrize(('memory_type', 'flags', 'valid'), [
        (1, 0, True), (2, 128, True), (3, 0, True), (0, 0, False), (0, 128, False), (1, 1, False), (3, 127, False)])
    def test_reserved_memory_attributes_are_refused(self, memory_type, flags, valid):
        attrs = {'LsmIdx': '1', 'Address': '0', 'Size': '1', 'SegType': '0', 'Access': '0',
                 'MemType': str(memory_type), 'SegFlags': str(flags)}
        if valid:
            assert encode_load_event('LdCtrlAbsSegment', attrs) is not None
        else:
            with refused() as caught:
                encode_load_event('LdCtrlAbsSegment', attrs)
            assert caught.value.args[0].source == 'Reserved memory attributes in load allocation.'


def background(code, program='', static=''):
    return manufacturer_background(make_app(code=code, program=program, static=static))


def b64(raw):
    return base64.b64encode(raw).decode()


def piece(raw, mask=None, size=None, tag='AbsoluteSegment', identifier='x', spacing=''):
    size = len(raw) if size is None else size
    mask_xml_ = '' if mask is None else f'<Mask>{b64(mask)}</Mask>'
    return (f'<{tag} Id="{identifier}" Address="256" Size="{size}"><Data>{spacing}{b64(raw)}{spacing}</Data>'
            f'{mask_xml_}</{tag}>')


class TestManufacturerBackground:
    def test_a_segment_with_data_and_mask_is_decoded_with_its_digest(self):
        result = background(piece(b'\x01\x02\x03', b'\xff\x00\xff'))

        assert result['segments'] == [{
            'id': 'x', 'kind': 'AbsoluteSegment', 'size': 3, 'data_hex': '010203', 'mask_hex': 'ff00ff',
            'sha256': hashlib.sha256(b'\x01\x02\x03').hexdigest(), 'source': 'manufacturer_background'}]

    def test_a_segment_without_mask_has_no_mask_hex(self):
        assert background(piece(b'\x01'))['segments'][0]['mask_hex'] is None

    def test_the_kind_is_the_element_name_without_namespace(self):
        assert background(piece(b'\x01', tag='RelativeSegment'))['segments'][0]['kind'] == 'RelativeSegment'

    def test_whitespace_inside_the_encoded_data_is_ignored(self):
        text = b64(b'\x01\x02\x03\x04\x05')
        code = (f'<AbsoluteSegment Id="x" Address="256" Size="5"><Data>\n  {text[:4]}\n\t{text[4:]}  </Data>'
                '</AbsoluteSegment>')

        assert background(code)['segments'][0]['data_hex'] == '0102030405'

    def test_a_segment_without_data_is_skipped_and_the_next_one_is_read(self):
        code = '<AbsoluteSegment Id="a" Address="1" Size="2"/>' + f'<AbsoluteSegment Id="b" Size="2"><Mask>{b64(b"ab")}'
        code += '</Mask></AbsoluteSegment>' + piece(b'\x07', identifier='c')

        assert [s['id'] for s in background(code)['segments']] == ['c']

    def test_the_segments_are_listed_in_the_order_of_the_product(self):
        code = piece(b'\x01', identifier='a') + piece(b'\x02', identifier='b')

        assert [s['id'] for s in background(code)['segments']] == ['a', 'b']

    def test_a_product_without_code_has_no_segments(self):
        assert manufacturer_background(make_app(code=''))['segments'] == []

    def test_a_product_without_a_code_element_has_no_segments(self):
        app = make_app()
        app.program.find('.//{*}Static').remove(app.program.find('.//{*}Static/{*}Code'))

        assert manufacturer_background(app)['segments'] == []

    @pytest.mark.parametrize(('program', 'style', 'rule'), [
        ('PreEts4Style="true"', True, 'background'), ('PreEts4Style="false"', False, 'requires_native_rules'),
        ('', False, 'requires_native_rules'), ('PreEts4Style="True"', False, 'requires_native_rules')])
    def test_the_old_style_selects_the_rule_for_inactive_parameters(self, program, style, rule):
        result = background('', program=program)

        assert result['pre_ets4_style'] is style
        assert result['inactive_parameter_rule'] == rule

    def test_the_result_says_that_no_device_values_were_used(self):
        result = background('')

        assert result['device_values'] is False
        assert result['applied_to_snapshot'] is False

    def test_only_the_two_download_options_are_listed(self):
        static = ('<Options DownloadInvisibleParameters="DefaultValue" DownloadInactiveParameters="Zero" '
                  'Other="x"/>')

        assert background('', static=static)['options'] == {'DownloadInvisibleParameters': 'DefaultValue',
                                                            'DownloadInactiveParameters': 'Zero'}

    def test_a_product_without_options_has_none(self):
        assert background('')['options'] == {}

    def test_a_size_of_zero_is_refused(self):
        with refused() as caught:
            background(f'<AbsoluteSegment Id="x" Size="0"><Data>{b64(b"")}</Data></AbsoluteSegment>')

        assert caught.value.args[0].source == 'Empty manufacturer base image.'

    def test_a_missing_size_is_refused(self):
        with refused() as caught:
            background(f'<AbsoluteSegment Id="x"><Data>{b64(b"a")}</Data></AbsoluteSegment>')

        assert caught.value.args[0].source == INVALID

    def test_the_size_is_bound_to_the_image_limit(self):
        with refused() as caught:
            background(f'<AbsoluteSegment Id="x" Size="{MAX_IMAGE_BYTES + 1}"><Data>AA==</Data></AbsoluteSegment>')

        assert caught.value.args[0].source == RANGE

    def test_data_that_is_not_base64_is_refused(self):
        with refused() as caught:
            background('<AbsoluteSegment Id="x" Size="3"><Data>!!!!</Data></AbsoluteSegment>')

        assert caught.value.args[0].source == 'Invalid Base64 data in the manufacturer base image.'

    def test_a_mask_that_is_not_base64_is_refused(self):
        with refused() as caught:
            background(f'<AbsoluteSegment Id="x" Size="3"><Data>{b64(b"abc")}</Data><Mask>!!!!</Mask>'
                       '</AbsoluteSegment>')

        assert caught.value.args[0].source == 'Invalid Base64 data in the manufacturer base image.'

    def test_whitespace_inside_the_encoded_mask_is_ignored(self):
        text = b64(b'\xff\x00\xff\x00\xff')
        code = (f'<AbsoluteSegment Id="x" Address="256" Size="5"><Data>{b64(bytes(5))}</Data>'
                f'<Mask>\n  {text[:4]}\n\t{text[4:]}  </Mask></AbsoluteSegment>')

        assert background(code)['segments'][0]['mask_hex'] == 'ff00ff00ff'

    def test_a_data_element_without_text_does_not_fill_the_segment(self):
        with refused() as caught:
            background('<AbsoluteSegment Id="x" Size="1"><Data/></AbsoluteSegment>')

        assert caught.value.args[0].source == 'Manufacturer Data/Mask do not fit the segment size.'

    @pytest.mark.parametrize(('raw', 'mask'), [(b'ab', b'ab'), (b'abcd', b'abcd'), (b'abc', b'ab'), (b'abc', b'abcd'),
                                               (b'abc', b'')])
    def test_data_and_mask_must_have_the_size_of_the_segment(self, raw, mask):
        code = (f'<AbsoluteSegment Id="x" Size="3"><Data>{b64(raw)}</Data><Mask>{b64(mask)}</Mask></AbsoluteSegment>')

        with refused() as caught:
            background(code)

        assert caught.value.args[0].source in {'Manufacturer Data/Mask do not fit the segment size.',
                                              'Manufacturer base image is encoded too large.'}

    def test_data_of_the_wrong_size_that_still_encodes_short_enough_is_a_size_mismatch(self):
        with refused() as caught:
            background(piece(b'ab', size=3))

        assert caught.value.args[0].source == 'Manufacturer Data/Mask do not fit the segment size.'

    def test_a_mask_of_the_wrong_size_that_still_encodes_short_enough_is_a_size_mismatch(self):
        with refused() as caught:
            background(f'<AbsoluteSegment Id="x" Size="3"><Data>{b64(b"abc")}</Data><Mask>{b64(b"ab")}</Mask>'
                       '</AbsoluteSegment>')

        assert caught.value.args[0].source == 'Manufacturer Data/Mask do not fit the segment size.'

    @pytest.mark.parametrize('size', [1, 2, 3, 4, 5, 6, 7])
    def test_data_of_exactly_the_size_passes_the_encoding_bound(self, size):
        assert background(piece(bytes(range(size))))['segments'][0]['size'] == size

    @pytest.mark.parametrize(('size', 'longer'), [(1, 4), (3, 6), (4, 7), (6, 9)])
    def test_data_that_encodes_longer_than_the_size_allows_is_refused_before_it_is_decoded(self, size, longer):
        with refused() as caught:
            background(piece(bytes(longer), size=size))

        assert caught.value.args[0].source == 'Manufacturer base image is encoded too large.'

    def test_a_mask_that_encodes_longer_than_the_size_allows_is_refused_too(self):
        with refused() as caught:
            background(f'<AbsoluteSegment Id="x" Size="3"><Data>{b64(b"abc")}</Data><Mask>{b64(bytes(6))}</Mask>'
                       '</AbsoluteSegment>')

        assert caught.value.args[0].source == 'Manufacturer base image is encoded too large.'

    def test_the_total_of_all_segments_may_reach_the_image_limit(self):
        half = bytes(MAX_IMAGE_BYTES // 2)

        result = background(piece(half, identifier='a') + piece(half, identifier='b'))

        assert [s['size'] for s in result['segments']] == [MAX_IMAGE_BYTES // 2] * 2

    def test_data_of_nine_characters_for_five_bytes_is_encoded_too_large(self):
        with refused() as caught:
            background('<AbsoluteSegment Id="x" Size="5"><Data>AAAAAAAAA</Data></AbsoluteSegment>')

        assert caught.value.args[0].source == 'Manufacturer base image is encoded too large.'

    def test_an_empty_data_element_never_fills_a_segment(self):
        with refused() as caught:
            background('<AbsoluteSegment Id="x" Size="3"><Data/></AbsoluteSegment>')

        assert caught.value.args[0].source == 'Manufacturer Data/Mask do not fit the segment size.'

    def test_an_empty_mask_element_never_fills_a_segment(self):
        with refused() as caught:
            background(f'<AbsoluteSegment Id="x" Size="3"><Data>{b64(b"abc")}</Data><Mask/></AbsoluteSegment>')

        assert caught.value.args[0].source == 'Manufacturer Data/Mask do not fit the segment size.'

    def test_a_total_above_the_image_limit_is_refused(self):
        half = bytes(MAX_IMAGE_BYTES // 2)

        with refused() as caught:
            background(piece(half, identifier='a') + piece(half, identifier='b') + piece(b'x', identifier='c'))

        assert caught.value.args[0].source == 'Manufacturer base image exceeds the supported limit.'

    def test_one_segment_of_the_image_limit_is_valid(self):
        assert background(piece(bytes(MAX_IMAGE_BYTES)))['segments'][0]['size'] == MAX_IMAGE_BYTES


class TestPlanEnvelope:
    def test_the_plan_names_its_format_and_that_nothing_is_executable_or_written(self):
        result = one(ctrl('Connect'), style=PRODUCT)

        assert result['format'] == 'knxplain-offline-load-program'
        assert result['version'] == 1
        assert (result['executable'], result['written']) == (False, False)
        assert result['recipe_semantics'] == 'ets6.4.8718.0'

    def test_the_plan_carries_style_mode_and_the_master_data_digest(self):
        result = one(ctrl('Connect'), mode='par')

        assert (result['style'], result['mode'], result['master_data_sha256']) == (PRODUCT, 'par', 'ab' * 32)

    def test_a_product_without_a_style_attribute_uses_the_default_procedure(self):
        app = plan_app(style=None, masked=mask_xml(procedures=[mask_procedure(ctrl('Connect'))]))

        assert compile_load_plan(app, image())['style'] == DEFAULT

    def test_an_empty_procedure_is_a_complete_plan_without_operations(self):
        result = one()

        assert result['operations'] == []
        assert result['blockers'] == []
        assert result['instruction_graph_complete'] is True

    @pytest.mark.parametrize('mode', ['', 'FULL', 'par,', 'grp,par', 'all', 'full,par'])
    def test_a_download_variant_that_is_not_supported_is_refused(self, mode):
        with refused() as caught:
            one(ctrl('Connect'), mode=mode)

        assert caught.value.args[0].source == 'Download variant not supported.'

    @pytest.mark.parametrize('mode', ['full', 'par', 'grp', 'par,grp'])
    def test_each_supported_variant_compiles(self, mode):
        assert one(ctrl('Connect'), mode=mode)['mode'] == mode

    def test_the_default_variant_is_the_full_download(self):
        app = plan_app(procedure(ctrl('Connect')), masked=mask_xml())

        result = compile_load_plan(app, image())

        assert result['mode'] == 'full'
        assert 'partial_selection' not in result

    def test_the_operations_are_numbered_in_order_with_their_source_index(self):
        result = one(ctrl('Connect'), ctrl('Restart'), ctrl('Disconnect'))

        assert [(o['index'], o['source_operation_index']) for o in result['operations']] == [(0, 0), (1, 1), (2, 2)]

    def test_a_removed_control_leaves_the_numbers_of_the_source_and_the_plan_apart(self):
        result = one(ctrl('SetControlVariable', Name='EnableSegmentWrite', Value='false'), ctrl('Connect'))

        assert [(o['index'], o['source_operation_index']) for o in result['operations']] == [(0, 1)]
        assert result['native_execution_preparation'] == [
            {'source_operation_index': 0, 'rule': 'ets_control_variable', 'name': 'EnableSegmentWrite',
             'value': False}]

    def test_a_plain_plan_has_no_selection_policy_or_partial_part(self):
        result = one(ctrl('Connect'))

        assert not {'conditional_selection', 'load_selector_policy', 'partial_selection', 'partial_context',
                    'preliminaries'} & set(result)
        assert result['native_execution_preparation'] == []

    def test_an_operation_keeps_its_attributes_and_the_source_of_the_procedure(self):
        operation = only(one(ctrl('WriteMem', Address='256', Size='0', Verify='true')))

        assert operation['attributes'] == {'Address': '256', 'Size': '0', 'Verify': 'true'}
        assert (operation['source'], operation['merge_path']) == ('product', [])

    def test_the_input_image_and_the_product_are_not_changed(self):
        picture = image()
        before = repr(picture)
        app = plan_app(procedure(ctrl('WriteMem', Address='256', Size='4')), masked=mask_xml())

        compile_load_plan(app, picture)

        assert repr(picture) == before


EFFECT_CASES = (
    ('LoadImageProp', (('PropId', '1'),), 'read'), ('LoadImageMem', (), 'read'), ('LoadImageRelMem', (), 'read'),
    ('ReadFunctionProp', (), 'read'), ('WriteProp', (('PropId', '1'),), 'write'),
    ('WriteMem', (('Address', '0'), ('Size', '0')), 'write'), ('WriteRelMem', (('Size', '0'),), 'write'),
    ('InvokeFunctionProp', (), 'write'), ('CompareProp', (('PropId', '1'),), 'compare'),
    ('CompareMem', (('Address', '0'), ('Size', '0')), 'compare'), ('CompareRelMem', (('Size', '0'),), 'compare'),
    ('AbsSegment', (), 'allocate'), ('RelSegment', (), 'allocate'), ('MaxLength', (), 'allocate'),
    ('Load', (), 'state'), ('Unload', (), 'state'), ('LoadCompleted', (), 'state'), ('TaskSegment', (), 'state'),
    ('TaskPtr', (), 'state'), ('TaskCtrl1', (), 'state'), ('TaskCtrl2', (), 'state'),
    ('Connect', (), 'control'), ('Disconnect', (), 'control'), ('Restart', (), 'control'),
    ('Delay', (('MilliSeconds', '1'),), 'control'), ('MapError', (), 'control'), ('ProgressText', (), 'control'),
    ('ClearCachedObjectTypes', (), 'control'), ('DeclarePropDesc', (), 'control'),
    ('ClearLCFilterTable', (), 'control'))
NUMERIC = (('ObjIdx', 255), ('LsmIdx', 255), ('PropId', 255), ('ObjType', 65535), ('Occurrence', 255),
           ('Count', 65535), ('StartElement', 4095), ('Address', 0xFFFFFF), ('Offset', 0xFFFFFFFF),
           ('Size', 0xFFFFFFFF), ('Access', 255), ('MemType', 255), ('SegFlags', 255), ('SegType', 255),
           ('Mode', 255), ('Fill', 255))


class TestControlEmission:
    @pytest.mark.parametrize(('name', 'values', 'effect'), EFFECT_CASES)
    def test_each_control_gets_the_effect_of_its_kind(self, name, values, effect):
        operation = only(one(ctrl(name, **dict(values))))

        assert (operation['operation'], operation['effect']) == (f'LdCtrl{name}', effect)

    def test_the_effect_table_covers_every_control_that_the_cases_name(self):
        assert {name for name, _, _ in EFFECT_CASES} | {'SetControlVariable'} == set(EFFECTS)

    def test_a_control_of_an_unknown_kind_is_kept_as_unresolved_and_blocks_the_graph(self):
        result = one(ctrl('Unknown'))

        assert (only(result)['operation'], only(result)['effect']) == ('LdCtrlUnknown', 'unresolved')
        assert result['blockers'] == [{'code': 'unsupported_load_control', 'operation': 'LdCtrlUnknown'}]
        assert result['instruction_graph_complete'] is False

    @pytest.mark.parametrize(('key', 'maximum'), NUMERIC)
    def test_a_numeric_attribute_up_to_its_maximum_is_accepted(self, key, maximum):
        assert only(one(ctrl('MapError', **{key: str(maximum)})))['attributes'] == {key: str(maximum)}

    @pytest.mark.parametrize(('key', 'maximum'), NUMERIC)
    def test_a_numeric_attribute_beyond_its_maximum_is_refused(self, key, maximum):
        with refused() as caught:
            one(ctrl('MapError', **{key: str(maximum + 1)}))

        assert caught.value.args[0].source == RANGE

    @pytest.mark.parametrize(('key', 'maximum'), NUMERIC)
    def test_a_numeric_attribute_that_is_no_number_is_refused(self, key, maximum):
        with refused() as caught:
            one(ctrl('MapError', **{key: '0x1'}))

        assert caught.value.args[0].source == INVALID

    def test_attributes_that_are_not_numeric_are_not_checked(self):
        assert only(one(ctrl('MapError', Name='free text', Other='x')))['attributes'] == {'Name': 'free text',
                                                                                          'Other': 'x'}

    def test_a_control_with_handlers_keeps_them_and_blocks_the_graph_when_nothing_consumed_them(self):
        result = one(ctrl('WriteMem', on_error(Cause='Other', Ignore='true'), Address='0', Size='0'))

        assert only(result)['handlers'] == [{'operation': 'OnError', 'attributes': {'Cause': 'Other',
                                                                                    'Ignore': 'true'}}]
        assert result['blockers'] == [{'code': 'load_control_handlers_not_compiled',
                                       'operation': 'LdCtrlWriteMem'}]
        assert result['instruction_graph_complete'] is False

    def test_a_control_without_children_has_no_handlers(self):
        assert 'handlers' not in only(one(ctrl('Connect')))

    def test_handlers_that_ets_understands_are_taken_as_an_error_policy_and_block_nothing(self):
        result = one(ctrl('WriteMem', on_error(Cause='CompareMismatch', Ignore='true'), Address='0', Size='0'))

        assert only(result)['error_policy'] == [{'Cause': 'CompareMismatch', 'Ignore': 'true'}]
        assert result['blockers'] == []

    def test_inline_data_is_kept_as_lower_case_hex(self):
        operation = only(one(ctrl('WriteMem', Address='0', Size='2', InlineData='AB01')))

        assert operation['inline_data_hex'] == 'ab01'
        assert 'image_bindings' not in operation

    @pytest.mark.parametrize('data', ['zz', 'abc', '0x01'])
    def test_inline_data_that_is_no_hex_is_refused(self, data):
        with refused() as caught:
            one(ctrl('WriteMem', Address='0', Size='2', InlineData=data))

        assert caught.value.args[0].source == 'Invalid InlineData of the load procedure.'

    def test_inline_data_of_exactly_the_image_limit_is_accepted(self):
        data = '00' * MAX_IMAGE_BYTES

        operation = only(one(ctrl('WriteMem', Address='0', Size='0', InlineData=data)))

        assert len(operation['inline_data_hex']) == 2 * MAX_IMAGE_BYTES

    def test_inline_data_beyond_the_image_limit_is_refused(self):
        with refused() as caught:
            one(ctrl('WriteMem', Address='0', Size='0', InlineData='00' * (MAX_IMAGE_BYTES + 1)))

        assert caught.value.args[0].source == 'InlineData exceed the supported limit.'

    def test_empty_inline_data_is_an_empty_recipe(self):
        assert only(one(ctrl('WriteMem', Address='0', Size='0', InlineData='')))['inline_data_hex'] == ''

    def test_the_applies_to_attribute_stays_in_the_attributes(self):
        assert only(one(ctrl('Connect', AppliesTo='all')))['attributes'] == {'AppliesTo': 'all'}


class TestAppliesTo:
    @pytest.mark.parametrize('applies', ['full', 'all', 'auto', 'full,par', 'full,grp', 'full,par,grp'])
    def test_a_full_download_keeps_the_controls_that_apply_to_it(self, applies):
        assert names(one(ctrl('Connect', AppliesTo=applies))) == ['LdCtrlConnect']

    @pytest.mark.parametrize('applies', ['par', 'grp', 'par,grp'])
    def test_a_full_download_drops_the_controls_of_partial_downloads_without_a_trace(self, applies):
        result = one(ctrl('Connect', AppliesTo=applies), ctrl('Restart'))

        assert names(result) == ['LdCtrlRestart']
        assert 'conditional_selection' not in result

    def test_a_missing_applies_to_means_auto(self):
        assert names(one(ctrl('Connect'), mode='par')) == ['LdCtrlConnect']

    def test_an_unknown_condition_is_refused(self):
        with refused() as caught:
            one(ctrl('Connect', AppliesTo='sometimes'))

        assert caught.value.args[0].source == 'Unknown AppliesTo condition.'

    @pytest.mark.parametrize(('mode', 'kept'), [
        ('par', ('par', 'full,par', 'all')), ('grp', ('grp', 'full,grp', 'all')),
        ('par,grp', ('par', 'grp', 'par,grp', 'full,par', 'full,grp', 'all'))])
    def test_a_partial_download_keeps_only_the_controls_of_its_kind(self, mode, kept):
        every = ('full', 'par', 'grp', 'par,grp', 'full,par', 'full,grp', 'all')
        controls = [ctrl('Connect', AppliesTo=a) for a in every]

        result = one(*controls, mode=mode)

        assert [o['attributes']['AppliesTo'] for o in result['operations']] == [a for a in every if a in kept]

    def test_a_partial_download_records_each_dropped_control(self):
        result = one(ctrl('Connect', AppliesTo='full'), ctrl('Restart'), mode='par')

        assert result['partial_selection'][0] == {
            'operation': 'LdCtrlConnect', 'attributes': {'AppliesTo': 'full'}, 'source': 'product',
            'selected': False, 'rule': 'AppliesTo'}
        assert names(result) == ['LdCtrlRestart']


class TestProductProcedure:
    @pytest.mark.parametrize('procedures', [
        (), (procedure(merge_id='x'),), (procedure(), procedure(merge_id='x'))])
    def test_the_product_style_needs_exactly_one_procedure_without_a_merge_id(self, procedures):
        with refused() as caught:
            build(*procedures)

        assert caught.value.args[0].source == 'No unique product load procedure.'

    def test_a_partial_download_of_the_product_procedure_is_not_defined(self):
        result = one(ctrl('Connect'), mode='grp')

        assert 'product_partial_procedure_not_defined' in codes(result)
        assert result['instruction_graph_complete'] is False
        assert names(result) == ['LdCtrlConnect']

    def test_a_full_download_of_the_product_procedure_has_no_such_blocker(self):
        assert codes(one(ctrl('Connect'))) == []

    def test_a_procedure_style_that_nobody_knows_blocks_the_plan(self):
        result = build(procedure(ctrl('Connect')), style='Strange')

        assert result['blockers'] == [{'code': 'unknown_load_procedure_style', 'style': 'Strange'}]
        assert result['operations'] == []
        assert result['instruction_graph_complete'] is False


PROFILE = mask_xml(procedures=[mask_procedure(ctrl('Connect'), merge('slot'), ctrl('Disconnect'))])


def merged(*templates, masked=PROFILE, style=MERGED, **options):
    return build(*templates, style=style, masked=masked, **options)


class TestMergedProcedure:
    def test_the_profile_inserts_the_product_template_at_its_merge(self):
        result = merged(procedure(ctrl('Restart'), merge_id='slot'))

        assert names(result) == ['LdCtrlConnect', 'LdCtrlRestart', 'LdCtrlDisconnect']
        assert [(o['source'], o['merge_path']) for o in result['operations']] == [
            ('profile', []), ('product', ['slot']), ('profile', [])]
        assert result['merges'] == [{'id': 'slot', 'inserted': True}]
        assert result['blockers'] == []
        assert result['instruction_graph_complete'] is True

    def test_a_merge_without_a_product_template_inserts_nothing(self):
        result = merged()

        assert names(result) == ['LdCtrlConnect', 'LdCtrlDisconnect']
        assert result['merges'] == [{'id': 'slot', 'inserted': False}]
        assert result['blockers'] == []

    def test_a_template_may_merge_another_template(self):
        result = merged(procedure(merge('inner'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='inner'))

        restart = [o for o in result['operations'] if o['operation'] == 'LdCtrlRestart'][0]
        assert restart['merge_path'] == ['slot', 'inner']
        assert [m['id'] for m in result['merges']] == ['slot', 'inner']

    def test_a_template_that_merges_itself_is_refused(self):
        with refused() as caught:
            merged(procedure(merge('slot'), merge_id='slot'))

        assert caught.value.args[0].source == 'Cyclic or invalid load procedure link.'

    def test_a_template_that_leads_back_to_an_earlier_one_is_refused(self):
        with refused() as caught:
            merged(procedure(merge('a'), merge_id='slot'), procedure(merge('slot'), merge_id='a'))

        assert caught.value.args[0].source == 'Cyclic or invalid load procedure link.'

    def test_the_same_template_may_be_merged_twice_one_after_the_other(self):
        profile = mask_xml(procedures=[mask_procedure(merge('slot'), merge('slot'))])

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), masked=profile)

        assert names(result) == ['LdCtrlRestart', 'LdCtrlRestart']

    def test_a_merge_without_an_id_is_refused(self):
        profile = mask_xml(procedures=[mask_procedure(ctrl('Merge'))])

        with refused() as caught:
            merged(masked=profile)

        assert caught.value.args[0].source == 'Cyclic or invalid load procedure link.'

    def test_two_templates_with_the_same_merge_id_are_refused(self):
        with refused() as caught:
            merged(procedure(merge_id='slot'), procedure(merge_id='slot'))

        assert caught.value.args[0].source == 'Ambiguous manufacturer load procedure.'

    def test_two_templates_without_a_merge_id_are_refused_in_every_style(self):
        for style in (MERGED, DEFAULT):
            with refused() as caught:
                merged(procedure(), procedure(), style=style)
            assert caught.value.args[0].source == 'Ambiguous manufacturer load procedure.'

    def test_a_template_that_no_merge_inserts_blocks_the_plan(self):
        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='unused'))

        assert result['blockers'] == [{'code': 'unreferenced_product_merge', 'id': 'unused'}]
        assert result['instruction_graph_complete'] is False

    def test_the_templates_of_the_default_style_are_not_inserted_and_block_the_plan(self):
        result = merged(procedure(ctrl('Restart'), merge_id='slot'), style=DEFAULT)

        assert names(result) == ['LdCtrlConnect', 'LdCtrlDisconnect']
        assert result['merges'] == [{'id': 'slot', 'inserted': False}]
        assert result['blockers'] == [{'code': 'product_controls_without_merge_style'}]
        assert result['instruction_graph_complete'] is False

    @pytest.mark.parametrize('style', [MERGED, DEFAULT])
    def test_the_profile_alone_is_a_complete_plan(self, style):
        result = merged(style=style)

        assert names(result) == ['LdCtrlConnect', 'LdCtrlDisconnect']
        assert result['blockers'] == []

    def test_a_template_for_another_profile_mode_of_a_partial_plan_is_skipped_not_blocked(self):
        profile = mask_xml(procedures=[mask_procedure(merge('slot'), subtype='par'),
                                       mask_procedure(merge('slot'), merge('other'), subtype='grp')])

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='other'),
                        masked=profile, mode='par')

        assert 'unreferenced_product_merge' not in codes(result)
        assert {'operation': 'LdCtrlMerge', 'attributes': {'MergeId': 'other'}, 'source': 'product',
                'selected': False, 'rule': 'other_profile_mode'} in result['partial_selection']

    def test_every_template_of_another_profile_mode_is_skipped_not_only_the_first(self):
        profile = mask_xml(procedures=[mask_procedure(merge('slot'), subtype='par'),
                                       mask_procedure(merge('o1'), merge('o2'), merge('o3'), subtype='grp')])

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='o1'),
                        procedure(ctrl('Restart'), merge_id='o2'), procedure(ctrl('Restart'), merge_id='o3'),
                        masked=profile, mode='par')

        skipped = [s['attributes']['MergeId'] for s in result['partial_selection']
                   if s['rule'] == 'other_profile_mode']
        assert sorted(skipped) == ['o1', 'o2', 'o3']
        assert 'unreferenced_product_merge' not in codes(result)

    def test_a_template_that_no_profile_merges_blocks_a_partial_plan_too(self):
        profile = mask_xml(procedures=[mask_procedure(merge('slot'), subtype='par')])

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='lost'),
                        masked=profile, mode='par')

        assert {'code': 'unreferenced_product_merge', 'id': 'lost'} in result['blockers']

    def test_a_template_for_another_profile_mode_blocks_a_full_plan(self):
        profile = mask_xml(procedures=[mask_procedure(merge('slot')),
                                       mask_procedure(merge('other'), subtype='grp')])

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='other'),
                        masked=profile)

        assert {'code': 'unreferenced_product_merge', 'id': 'other'} in result['blockers']

    def test_a_legacy_profile_does_not_count_as_another_profile_mode(self):
        legacy = ('<HawkConfigurationData LegacyVersion="1"><Procedures>'
                  f'{mask_procedure(merge("other"), subtype="grp")}</Procedures></HawkConfigurationData>')
        profile = mask_xml(procedures=[mask_procedure(merge('slot'), subtype='par')], legacy=legacy)

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='other'),
                        masked=profile, mode='par')

        assert {'code': 'unreferenced_product_merge', 'id': 'other'} in result['blockers']

    def test_another_kind_of_mask_procedure_does_not_count_as_another_profile_mode(self):
        profile = mask_xml(procedures=[mask_procedure(merge('slot'), subtype='par'),
                                       mask_procedure(merge('other'), subtype='grp', kind='Unload')])

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='other'),
                        masked=profile, mode='par')

        assert {'code': 'unreferenced_product_merge', 'id': 'other'} in result['blockers']

    def test_a_nested_merge_of_another_profile_mode_is_found_too(self):
        profile = mask_xml(procedures=[
            mask_procedure(merge('slot'), subtype='par'),
            '<Procedure ProcedureType="Load" ProcedureSubType="grp" Access="remote"><LdCtrlConnect/>'
            '<choose><when>' + merge('other') + '</when></choose></Procedure>'])

        result = merged(procedure(ctrl('Restart'), merge_id='slot'), procedure(ctrl('Restart'), merge_id='other'),
                        masked=profile, mode='par')

        assert 'unreferenced_product_merge' not in codes(result)

    def test_a_missing_profile_procedure_blocks_the_plan(self):
        result = merged(masked=mask_xml(procedures=[mask_procedure(ctrl('Connect'), subtype='grp')]))

        assert result['operations'] == []
        assert 'profile_load_procedure_missing_or_ambiguous' in codes(result)
        assert result['instruction_graph_complete'] is False

    def test_the_chain_of_merges_may_be_16_templates_deep(self):
        assert names(merged(*chain(16))) == ['LdCtrlConnect', 'LdCtrlRestart', 'LdCtrlDisconnect']

    def test_the_chain_of_merges_is_refused_at_17_templates(self):
        with refused() as caught:
            merged(*chain(17))

        assert caught.value.args[0].source == 'Load procedure is nested too deep.'


def chain(length):
    """`length` templates: slot merges t2, t2 merges t3 and so on; the last one holds a Restart."""
    ids = ['slot'] + [f't{n}' for n in range(2, length + 1)]
    return [procedure(merge(ids[n + 1]) if n + 1 < length else ctrl('Restart'), merge_id=ids[n])
            for n in range(length)]


def selecting(*branches, tag='choose', attribute='ParamRefId', key=KEY):
    return f'<{tag} {attribute}="{key}">{"".join(branches)}</{tag}>'


def known(value='1', **options):
    return {'values': {KEY: value}, **options}


class TestSelectors:
    def compile(self, *branches, value='1', **choose_options):
        return one(selecting(*branches, **choose_options), values={KEY: value} if value is not None else None)

    def test_the_branch_of_the_known_value_is_inserted_and_the_choose_disappears(self):
        result = self.compile(when('1', ctrl('Restart')), when('2', ctrl('Connect')), value='2')

        assert names(result) == ['LdCtrlConnect']
        assert (only(result)['source'], only(result)['merge_path']) == ('product', [])
        assert result['blockers'] == []

    def test_a_test_with_several_values_matches_any_of_them(self):
        assert names(self.compile(when('0 2 3', ctrl('Restart')), value='3')) == ['LdCtrlRestart']

    def test_the_default_branch_is_used_when_no_test_matches(self):
        result = self.compile(when('1', ctrl('Restart')), otherwise(ctrl('Connect')), value='9')

        assert names(result) == ['LdCtrlConnect']

    def test_a_matching_test_wins_over_the_default_branch(self):
        result = self.compile(otherwise(ctrl('Connect')), when('1', ctrl('Restart')))

        assert names(result) == ['LdCtrlRestart']

    def test_a_branch_without_test_and_without_default_flag_is_ignored(self):
        result = self.compile('<when>' + ctrl('Connect') + '</when>', '<when default="false">' + ctrl('Connect')
                              + '</when>', otherwise(ctrl('Restart')), value='9')

        assert names(result) == ['LdCtrlRestart']

    def test_a_known_value_without_a_matching_branch_inserts_nothing_and_is_recorded(self):
        result = self.compile(when('1', ctrl('Restart')), value='9')

        assert result['operations'] == []
        assert result['blockers'] == []
        assert result['conditional_selection'] == [{
            'operation': 'choose', 'attributes': {'ParamRefId': KEY}, 'source': 'product', 'selected': False,
            'rule': 'known_selector_without_matching_branch', 'value': '9'}]
        assert result['instruction_graph_complete'] is True

    def test_an_empty_branch_inserts_nothing_and_is_no_missing_branch(self):
        result = self.compile(when('1'))

        assert result['operations'] == []
        assert 'conditional_selection' not in result

    def test_two_matching_branches_are_refused(self):
        with refused() as caught:
            self.compile(when('1', ctrl('Restart')), when('1 2', ctrl('Connect')))

        assert caught.value.args[0].source == 'Ambiguous selection branch of the load procedure.'

    def test_two_default_branches_are_refused_when_no_test_matches(self):
        with refused() as caught:
            self.compile(otherwise(ctrl('Restart')), otherwise(ctrl('Connect')), value='9')

        assert caught.value.args[0].source == 'Ambiguous selection branch of the load procedure.'

    def test_a_capital_choose_is_a_choose_and_keeps_its_name_when_unresolved(self):
        assert names(self.compile(when('1', ctrl('Restart')), tag='Choose')) == ['LdCtrlRestart']
        assert names(self.compile(when('1', ctrl('Restart')), tag='Choose', value=None)) == ['Choose']

    def test_the_old_attribute_name_names_the_selector_too(self):
        assert names(self.compile(when('1', ctrl('Restart')), attribute='RefId')) == ['LdCtrlRestart']

    def test_the_new_attribute_name_wins_over_the_old_one(self):
        node = f'<choose ParamRefId="{KEY}" RefId="other">{when("1", ctrl("Restart"))}</choose>'

        assert names(one(node, values={KEY: '1'})) == ['LdCtrlRestart']

    def test_a_selector_without_a_known_value_blocks_the_plan_and_stays_as_an_unresolved_operation(self):
        result = self.compile(when('1', ctrl('Restart')), value=None)

        assert result['blockers'] == [{'code': 'unknown_load_selector', 'id': KEY}]
        assert (only(result)['operation'], only(result)['effect'], only(result)['source']) == (
            'choose', 'unresolved', 'product')
        assert only(result)['attributes'] == {'ParamRefId': KEY}
        assert result['instruction_graph_complete'] is False

    def test_a_selector_with_a_value_of_another_selector_is_unknown(self):
        result = one(selecting(when('1', ctrl('Restart'))), values={'other': '1'})

        assert codes(result) == ['unknown_load_selector']

    def test_a_partial_download_records_the_missing_branch_in_its_selection_only(self):
        result = one(selecting(when('1', ctrl('Restart'))), mode='par', values={KEY: '9'})

        assert 'conditional_selection' not in result
        assert result['partial_selection'][0]['rule'] == 'known_selector_without_matching_branch'

    def test_choose_blocks_may_be_nested_16_deep(self):
        assert names(one(nested(16), values={KEY: '1'})) == ['LdCtrlRestart']

    def test_choose_blocks_nested_17_deep_are_refused(self):
        with refused() as caught:
            one(nested(17), values={KEY: '1'})

        assert caught.value.args[0].source == 'Load procedure is nested too deep.'

    def test_controls_of_the_branch_keep_the_applies_to_rules(self):
        result = self.compile(when('1', ctrl('Restart', AppliesTo='par'), ctrl('Connect')))

        assert names(result) == ['LdCtrlConnect']

    def test_an_explicit_choice_of_a_selector_that_the_dynamic_part_hides_is_skipped_and_recorded(self):
        second = f'{APP}_R-2'
        procedure_xml = procedure(selecting(when('0', ctrl('Restart'))), selecting(when('0', ctrl('Connect')),
                                                                                    key=second))
        app = plan_app(procedure_xml, masked=mask_xml(), static=selector_static(1, 2), dynamic=selector_dynamic(1))

        result = compile_load_plan(app, image(**selectors({KEY: '0'})))

        assert names(result) == ['LdCtrlRestart']
        assert result['blockers'] == []
        assert result['conditional_selection'] == [{
            'operation': 'choose', 'attributes': {'ParamRefId': second}, 'source': 'product', 'selected': False,
            'rule': 'explicit_policy_inactive_selector'}]
        assert result['load_selector_policy'] == [{
            'id': KEY, 'value': '0', 'source': 'explicit_download_policy', 'device_value_reconstructed': False}]

    def test_the_selector_policy_is_listed_in_the_order_of_the_ids(self):
        second = f'{APP}_R-2'
        procedure_xml = procedure(selecting(when('0', ctrl('Restart'))), selecting(when('1', ctrl('Connect')),
                                                                                    key=second))
        app = plan_app(procedure_xml, masked=mask_xml(), static=selector_static(1, 2),
                       dynamic=selector_dynamic(2, 1))

        result = compile_load_plan(app, image(**selectors({second: '1', KEY: '0'})))

        assert [p['id'] for p in result['load_selector_policy']] == [KEY, second]
        assert names(result) == ['LdCtrlRestart', 'LdCtrlConnect']

    def test_a_policy_that_is_not_allowed_is_refused(self):
        app = plan_app(procedure(selecting(when('0', ctrl('Restart')))), masked=mask_xml(),
                       static=selector_static(1), dynamic=selector_dynamic(1))

        with refused():
            compile_load_plan(app, image(**selectors({KEY: '7'})))

    def test_the_known_values_of_the_caller_join_the_policy(self):
        second = f'{APP}_R-2'
        procedure_xml = procedure(selecting(when('0', ctrl('Restart'))), selecting(when('1', ctrl('Connect')),
                                                                                    key=second))
        app = plan_app(procedure_xml, masked=mask_xml(), static=selector_static(1, 2),
                       dynamic=selector_dynamic(1, 2))

        result = compile_load_plan(app, image(**selectors({KEY: '0'})), values={second: '1'})

        assert names(result) == ['LdCtrlRestart', 'LdCtrlConnect']


def nested(depth):
    body = ctrl('Restart')
    for _ in range(depth):
        body = selecting(when('1', body))
    return body


PARTIAL_MASK = mask_xml(objects=interface_objects(0, 1, 2, 3, 4))
PROGRAM_IDENTITY = {'manufacturer': 0x83, 'number': 513, 'version': 7}
SEEN = {'mask_compatible': True, 'ap1_state': 1, 'ap1': PROGRAM_IDENTITY, 'ap2_state': 0}


def partial(*controls, mode='par', **options):
    return build(procedure(*controls), mode=mode, masked=options.pop('masked', PARTIAL_MASK), **options)


def decisions(result):
    return [(s['operation'], s['selected'], s['unresolved']) for s in result['partial_selection']
            if s['rule'] == 'TransformAuto']


SYSTEM300 = 'MV-0300-01000001000000000000'
SYSTEM300_TABLES = {'tables': {'layout': 'property_compact', 'address_hex': '08010802', 'association_hex': '01010203'},
                    'group_object_table': {'data_hex': '009c00010001' * 2}}


class TestPartialObjectTable:
    """System 300: the object table write of a partial parameter load carries the count of the objects."""

    def compile(self, mode):
        control = ctrl('WriteProp', ObjType='9', PropId='52', Count='1', AppliesTo='all')
        app = plan_app(procedure(control), mask=SYSTEM300)

        return compile_load_plan(app, image(**SYSTEM300_TABLES), mode=mode, observations={})

    @pytest.mark.parametrize('mode', ['par', 'par,grp'])
    def test_a_download_of_parameters_gets_the_object_count_of_the_image(self, mode):
        result = self.compile(mode)

        assert [o['attributes']['Count'] for o in result['operations']] == ['2']
        assert result['operations'][0]['source_attributes']['Count'] == '1'

    @pytest.mark.parametrize('mode', ['full', 'grp'])
    def test_another_download_removes_the_write_and_records_it(self, mode):
        result = self.compile(mode)

        assert result['operations'] == []
        assert [r['rule'] for r in result['native_execution_preparation']] == ['ets_system300_partial_object_table']


class TestAutoTransform:
    def test_a_control_that_every_download_needs_is_kept_and_recorded(self):
        result = partial(ctrl('Connect'))

        assert names(result) == ['LdCtrlConnect']
        assert result['partial_selection'] == [{
            'operation': 'LdCtrlConnect', 'attributes': {}, 'source': 'product', 'selected': True,
            'rule': 'TransformAuto', 'unresolved': None}]

    def test_a_task_pointer_is_dropped_and_recorded(self):
        result = partial(ctrl('TaskPtr'), ctrl('Connect'))

        assert names(result) == ['LdCtrlConnect']
        assert decisions(result) == [('LdCtrlTaskPtr', False, None), ('LdCtrlConnect', True, None)]

    def test_an_explicit_applies_to_keeps_the_control_without_a_transform(self):
        result = partial(ctrl('TaskPtr', AppliesTo='par'))

        assert names(result) == ['LdCtrlTaskPtr']
        assert result['partial_selection'] == []

    def test_a_control_without_a_rule_for_partial_downloads_blocks_the_plan_and_stays(self):
        result = partial(ctrl('Unknown'))

        assert names(result) == ['LdCtrlUnknown']
        assert {'code': 'partial_auto_transform_unsupported', 'operation': 'LdCtrlUnknown'} in result['blockers']
        assert decisions(result) == [('LdCtrlUnknown', None, 'partial_auto_transform_unsupported')]
        assert result['instruction_graph_complete'] is False

    def test_a_control_whose_object_type_is_unknown_blocks_the_plan_and_stays(self):
        result = partial(ctrl('WriteProp', ObjIdx='9', PropId='1'))

        assert names(result) == ['LdCtrlWriteProp']
        assert {'code': 'partial_object_type_unresolved', 'operation': 'LdCtrlWriteProp'} in result['blockers']
        assert decisions(result) == [('LdCtrlWriteProp', None, 'partial_object_type_unresolved')]

    def test_a_group_table_write_is_dropped_for_parameters_and_kept_for_groups(self):
        control = ctrl('WriteProp', ObjIdx='1', PropId='23')

        assert names(partial(control, mode='par')) == []
        assert names(partial(control, mode='grp')) == ['LdCtrlWriteProp']

    def test_a_load_control_variable_is_applied_and_kept_in_the_context(self):
        result = partial(ctrl('SetControlVariable', Name='EnableSegmentWrite', Value='false'), ctrl('Connect'))

        assert names(result) == ['LdCtrlConnect']
        assert result['partial_context']['load_control_variables'] == {'EnableSegmentWrite': False}
        assert result['native_execution_preparation'][0]['rule'] == 'ets_control_variable'

    def test_an_invalid_load_control_variable_is_refused(self):
        with refused():
            partial(ctrl('SetControlVariable', Name='Other', Value='true'))

    def test_an_absolute_allocation_of_application_memory_becomes_a_memory_write(self):
        result = partial(ctrl('AbsSegment', LsmIdx='3', Address='256', Size='2', MemType='3', SegType='0'))

        operation = only(result)
        assert operation['operation'] == 'LdCtrlWriteMem'
        assert operation['attributes'] == {'AddressSpace': 'Standard', 'Address': '256', 'Size': '2',
                                           'Verify': 'true'}
        assert operation['effect'] == 'write'
        assert operation['transformed_from'] == {'operation': 'LdCtrlAbsSegment', 'attributes': {
            'LsmIdx': '3', 'Address': '256', 'Size': '2', 'MemType': '3', 'SegType': '0'}}
        assert operation['image_bindings'][0]['data_hex'] == '0011'
        assert decisions(result) == [('LdCtrlAbsSegment', None, None)]

    def test_an_allocation_that_is_not_application_memory_is_dropped(self):
        result = partial(ctrl('AbsSegment', LsmIdx='3', Address='256', Size='2', MemType='2'))

        assert result['operations'] == []

    def test_a_disabled_segment_write_drops_the_allocation(self):
        result = partial(ctrl('SetControlVariable', Name='EnableSegmentWrite', Value='false'),
                         ctrl('AbsSegment', LsmIdx='3', Address='256', Size='2', MemType='3'))

        assert result['operations'] == []

    def test_the_second_application_object_needs_the_context_of_the_caller(self):
        control = ctrl('AbsSegment', LsmIdx='4', Address='256', Size='2', MemType='3')

        assert {'code': 'partial_ap2_context_unknown', 'operation': 'LdCtrlAbsSegment'} in partial(control)['blockers']
        assert partial(control, partial_context={'expected_ap2': None})['operations'] == []

    def test_the_context_of_the_caller_is_part_of_the_plan(self):
        result = partial(ctrl('Connect'), partial_context={'custom': 5})

        assert result['partial_context']['custom'] == 5
        assert result['partial_context']['options'] == {}

    def test_the_options_of_the_product_are_part_of_the_context(self):
        result = partial(ctrl('Connect'), static='<Options DownloadInvisibleParameters="Zero"/>')

        assert result['partial_context']['options'] == {'DownloadInvisibleParameters': 'Zero'}

    def test_a_full_download_has_no_transform_stage(self):
        result = one(ctrl('TaskPtr'), ctrl('Unknown'))

        assert names(result) == ['LdCtrlTaskPtr', 'LdCtrlUnknown']
        assert 'partial_context' not in result
        assert codes(result) == ['unsupported_load_control']


class TestPreliminaries:
    def run(self, observations, mode='par', program=IDENTITY, **options):
        return partial(ctrl('Connect'), mode=mode, program=program, observations=observations,
                       partial_context={'expected_ap2': None}, **options)

    def test_a_partial_plan_without_observations_requires_them(self):
        result = partial(ctrl('Connect'))

        assert 'partial_preliminaries_required' in codes(result)
        assert 'preliminaries' not in result

    def test_empty_observations_are_evaluated_and_block(self):
        result = self.run({})

        assert result['preliminaries']['decision'] == 'blocked'
        assert 'partial_preliminaries_failed' in codes(result)
        assert 'partial_preliminaries_required' not in codes(result)

    def test_observations_of_the_expected_application_allow_the_partial_download(self):
        result = self.run(dict(SEEN), program=IDENTITY)

        assert result['preliminaries']['decision'] == 'partial'
        assert result['preliminaries']['requested_mode'] == 'par'
        assert not {'partial_preliminaries_failed', 'partial_preliminaries_required',
                    'partial_expected_identity_unresolved'} & set(codes(result))

    @pytest.mark.parametrize('key', ['manufacturer', 'number', 'version'])
    def test_each_part_of_the_expected_identity_is_compared(self, key):
        wrong = {**SEEN, 'ap1': {**PROGRAM_IDENTITY, key: PROGRAM_IDENTITY[key] + 1}}

        result = self.run(wrong)

        assert result['preliminaries']['blockers'] == ['ap1_identity_mismatch']
        assert 'partial_preliminaries_failed' in codes(result)

    def test_the_manufacturer_of_the_identity_comes_from_the_application_id(self):
        app = plan_app(procedure(ctrl('Connect')), masked=PARTIAL_MASK, program=IDENTITY)
        app.id = 'M-1234_A-00B0_32_0B5E'
        seen = {**SEEN, 'ap1': {**PROGRAM_IDENTITY, 'manufacturer': 0x1234}}

        result = compile_load_plan(app, image(), mode='par', observations=seen,
                                   partial_context={'expected_ap2': None})

        assert result['preliminaries']['decision'] == 'partial'

    def test_the_default_manufacturer_of_the_test_product_is_0083(self):
        assert self.run(dict(SEEN))['preliminaries']['decision'] == 'partial'
        assert APP.startswith('M-0083')

    @pytest.mark.parametrize('program', ['', 'ApplicationNumber="1"', 'ApplicationVersion="1"',
                                         'ApplicationNumber="x" ApplicationVersion="1"',
                                         'ApplicationNumber="1" ApplicationVersion="x"'])
    def test_an_application_without_a_number_or_version_has_no_expected_identity(self, program):
        result = self.run(dict(SEEN), program=program)

        assert 'partial_expected_identity_unresolved' in codes(result)
        assert 'preliminaries' not in result

    def test_a_second_application_that_is_no_identity_is_an_unresolved_identity(self):
        result = partial(ctrl('Connect'), program=IDENTITY, observations=dict(SEEN),
                         partial_context={'expected_ap2': 'x'})

        assert 'partial_expected_identity_unresolved' in codes(result)
        assert 'preliminaries' not in result

    def test_a_full_download_ignores_the_observations(self):
        result = one(ctrl('Connect'), observations=dict(SEEN))

        assert 'preliminaries' not in result
        assert 'partial_selection' not in result

    def test_the_partial_plan_names_its_selection_and_context(self):
        result = self.run(dict(SEEN))

        assert [s['rule'] for s in result['partial_selection']] == ['TransformAuto']
        assert result['partial_context']['expected_ap2'] is None


class TestRecipeLimits:
    def delays(self, *milliseconds, **options):
        return one(*(ctrl('Delay', MilliSeconds=str(m), **options) for m in milliseconds))

    def test_the_total_wait_may_reach_the_local_limit(self):
        result = self.delays(65535, 65535, 65535, 65535, MAX_RECIPE_DELAY_MS - 4 * 65535)

        assert len(result['operations']) == 5

    def test_a_total_wait_one_millisecond_above_the_limit_is_refused(self):
        with refused() as caught:
            self.delays(65535, 65535, 65535, 65535, MAX_RECIPE_DELAY_MS - 4 * 65535 + 1)

        assert caught.value.args[0].source == 'Total recipe wait time exceeds the local limit.'

    def test_one_delay_above_16_bits_is_refused_by_its_own_range(self):
        with refused() as caught:
            self.delays(65536)

        assert caught.value.args[0].source == RANGE

    def test_the_waits_of_dropped_controls_do_not_count(self):
        controls = [ctrl('Delay', MilliSeconds='65535', AppliesTo='grp')] * 6

        assert names(one(*controls, mode='par')) == []

    def test_a_delay_with_an_unknown_attribute_is_refused(self):
        with refused() as caught:
            one(ctrl('Delay', MilliSeconds='1', Other='1'))

        assert caught.value.args[0].source == 'Unknown Delay attributes.'

    def test_a_delay_without_milliseconds_is_refused(self):
        with refused() as caught:
            one(ctrl('Delay'))

        assert caught.value.args[0].source == INVALID

    def test_a_progress_text_with_an_unknown_attribute_is_refused(self):
        with refused() as caught:
            one(ctrl('ProgressText', Other='1'))

        assert caught.value.args[0].source == 'Unknown ProgressText attributes.'

    def test_a_progress_text_with_an_empty_reference_is_refused(self):
        with refused() as caught:
            one(ctrl('ProgressText', MessageRef=''))

        assert caught.value.args[0].source == 'Invalid progress reference.'

    def test_a_valid_progress_text_and_delay_pass(self):
        assert names(one(ctrl('ProgressText', TextId='4', MessageRef='m'), ctrl('Delay', MilliSeconds='9'))) == [
            'LdCtrlProgressText', 'LdCtrlDelay']

    def test_the_plan_may_hold_4096_instructions(self):
        assert len(one(*[ctrl('Connect')] * MAX_OPERATIONS)['operations']) == MAX_OPERATIONS

    def test_a_plan_of_4097_instructions_is_refused(self):
        with refused() as caught:
            one(*[ctrl('Connect')] * (MAX_OPERATIONS + 1))

        assert caught.value.args[0].source == 'Too many load instructions.'

    def test_every_visited_element_counts_not_only_the_controls_that_remain(self):
        controls = [ctrl('Connect', AppliesTo='grp')] * (MAX_OPERATIONS + 1)

        with refused() as caught:
            one(*controls)

        assert caught.value.args[0].source == 'Too many load instructions.'


STATE_MACHINES = mask_xml(resources=[resource('GroupAddressTableLoadControl', space='SystemProperty',
                                              reference_to='1', prop='5', flavour='LoadControl_Bcu2')])


class TestLoadEvents:
    def event(self, *controls, masked=STATE_MACHINES):
        return one(*controls, masked=masked)

    def test_a_load_state_control_of_a_device_with_state_machines_gets_its_event(self):
        operation = only(self.event(ctrl('Load', LsmIdx='1')))

        assert operation['load_event']['data_hex'] == '01' + '00' * 9
        assert operation['load_event']['target'] == {'kind': 'runtime_lsm_object', 'lsm_index': 1}

    def test_a_segment_allocation_gets_its_event_too(self):
        operation = only(self.event(ctrl('RelSegment', LsmIdx='2', Size='4', Mode='0', Fill='255')))

        assert operation['load_event']['data_hex'] == '030b' '00000004' '00ff' '0000'

    def test_a_device_without_state_machines_gets_no_event(self):
        assert 'load_event' not in only(self.event(ctrl('Load', LsmIdx='1'), masked=mask_xml()))

    def test_a_control_without_a_state_machine_index_gets_no_event(self):
        assert 'load_event' not in only(self.event(ctrl('Load')))

    @pytest.mark.parametrize('name', ['TaskSegment', 'TaskPtr', 'MapError', 'Connect'])
    def test_a_control_that_has_no_load_state_event_gets_none(self, name):
        assert 'load_event' not in only(self.event(ctrl(name, LsmIdx='1')))

    def test_a_mask_resource_that_is_not_remote_is_no_state_machine(self):
        masked = mask_xml(resources=[resource('GroupAddressTableLoadControl', 'local1')])

        assert 'load_event' not in only(self.event(ctrl('Load', LsmIdx='1'), masked=masked))


def property_plan(*controls, **options):
    return one(*controls, **options)


class TestPropertyRequests:
    def test_a_property_control_gets_its_request_with_defaults(self):
        operation = only(property_plan(ctrl('WriteProp', ObjIdx='3', PropId='5')))

        assert operation['property_request'] == {'object_index': 3, 'object_type': None, 'occurrence': 0,
                                                 'property_id': 5, 'start_index': 1, 'count': 1}
        assert 'result' not in operation

    def test_start_element_and_count_are_taken_from_the_control(self):
        operation = only(property_plan(ctrl('CompareProp', ObjIdx='0', PropId='7', StartElement='9', Count='4')))

        assert operation['property_request']['start_index'] == 9
        assert operation['property_request']['count'] == 4

    def test_loading_an_image_property_marks_the_image_update(self):
        operation = only(property_plan(ctrl('LoadImageProp', ObjIdx='1', PropId='7')))

        assert operation['result'] == 'update_image_from_device'
        assert operation['property_request']['property_id'] == 7

    def test_a_control_without_an_object_index_has_none(self):
        assert only(property_plan(ctrl('WriteProp', PropId='5')))['property_request']['object_index'] is None

    def test_a_control_without_a_property_is_refused(self):
        with refused() as caught:
            property_plan(ctrl('WriteProp', ObjIdx='1'))

        assert caught.value.args[0].source == INVALID

    def test_an_object_type_that_the_mask_resolves_becomes_an_index_and_keeps_its_type(self):
        masked = mask_xml(objects=interface_objects(0, 2, 2))

        operation = only(property_plan(ctrl('WriteProp', ObjType='2', Occurrence='1', PropId='5'), masked=masked))

        assert operation['attributes'] == {'PropId': '5', 'ObjIdx': '2'}
        assert operation['source_target'] == {'ObjType': '2', 'Occurrence': '1', 'PropId': '5'}
        assert operation['property_request'] == {'object_index': 2, 'object_type': 2, 'occurrence': 1,
                                                 'property_id': 5, 'start_index': 1, 'count': 1}

    def test_the_first_occurrence_is_the_default_of_an_object_type(self):
        masked = mask_xml(objects=interface_objects(0, 2, 2))

        operation = only(property_plan(ctrl('WriteProp', ObjType='2', PropId='5'), masked=masked))

        assert operation['property_request']['object_index'] == 1
        assert operation['property_request']['occurrence'] == 0

    def test_an_object_type_that_the_mask_cannot_resolve_stays_symbolic(self):
        operation = only(property_plan(ctrl('WriteProp', ObjType='9', Occurrence='3', PropId='5')))

        assert operation['property_request'] == {'object_index': None, 'object_type': 9, 'occurrence': 3,
                                                 'property_id': 5, 'start_index': 1, 'count': 1}

    def test_a_write_of_zero_elements_blocks_the_operation_but_not_the_graph(self):
        result = property_plan(ctrl('Connect'), ctrl('WriteProp', ObjIdx='1', PropId='53', Count='0'))

        assert result['blockers'] == [{'code': 'property_write_without_elements', 'index': 1}]
        assert result['instruction_graph_complete'] is True

    def test_other_controls_get_no_request(self):
        assert 'property_request' not in only(property_plan(ctrl('WriteMem', Address='0', Size='0')))

    @pytest.mark.parametrize(('size', 'valid'), [(65535, True), (65536, False)])
    def test_the_element_count_that_a_rule_sets_is_bound_to_16_bits(self, size, valid):
        """System B: the count of the acknowledge table write is the size of the captured bitfield."""
        app = plan_app(procedure(ctrl('WriteProp', ObjIdx='1', PropId='53', Count='1')), mask='MV-17B0')
        picture = image(tables={'acknowledge_hex': 'ff' * size})

        if valid:
            assert only(compile_load_plan(app, picture))['property_request']['count'] == size
        else:
            with refused() as caught:
                compile_load_plan(app, picture)
            assert caught.value.args[0].source == RANGE

    def test_a_property_that_is_zero_is_valid(self):
        assert only(property_plan(ctrl('WriteProp', ObjIdx='0', PropId='0')))['property_request']['property_id'] == 0


def profile_plan(*controls):
    """The controls come from the mask procedure of the profile, not from the product."""
    return merged(style=DEFAULT, masked=mask_xml(procedures=[mask_procedure(*controls)]))


class TestProfileProperties:
    @pytest.mark.parametrize('name', ['WriteProp', 'CompareProp'])
    def test_a_profile_property_without_prepared_data_is_unbound(self, name):
        result = profile_plan(ctrl('Connect'), ctrl(name, ObjIdx='1', PropId='7'))

        assert result['blockers'] == [{'code': 'profile_image_property_unbound', 'index': 1}]
        assert only_source(result, 1) == 'profile'

    def test_a_profile_image_load_is_no_unbound_write(self):
        assert profile_plan(ctrl('LoadImageProp', ObjIdx='1', PropId='7'))['blockers'] == []

    def test_a_product_property_write_is_not_checked_for_a_binding(self):
        assert one(ctrl('WriteProp', ObjIdx='1', PropId='7'))['blockers'] == []

    def test_the_inline_data_of_a_profile_write_is_written_as_given(self):
        assert profile_plan(ctrl('WriteProp', ObjIdx='1', PropId='7', InlineData='0102'))['blockers'] == []

    def test_the_inline_data_of_the_program_identity_is_a_placeholder_and_stays_unbound(self):
        result = profile_plan(ctrl('WriteProp', ObjIdx='1', PropId='13', InlineData='0102030405'))

        assert result['blockers'] == [{'code': 'profile_image_property_unbound', 'index': 0}]

    def test_the_inline_data_of_a_profile_comparison_is_no_written_value(self):
        result = profile_plan(ctrl('CompareProp', ObjIdx='1', PropId='7', InlineData='0102'))

        assert result['blockers'] == [{'code': 'profile_image_property_unbound', 'index': 0}]

    def test_a_comparison_with_prepared_data_is_bound(self):
        result = profile_plan(ctrl('CompareProp', ObjIdx='1', PropId='12', InlineData='0102'))

        assert result['blockers'] == []
        assert only(result)['prepared_data_hex'] == '0102'

    def test_a_write_with_inline_data_of_another_name_than_a_write_is_no_inline_write(self):
        result = profile_plan(ctrl('WriteProp', ObjIdx='1', PropId='7', InlineData='01'),
                              ctrl('WriteProp', ObjIdx='1', PropId='7'))

        assert result['blockers'] == [{'code': 'profile_image_property_unbound', 'index': 1}]


def only_source(result, index):
    return result['operations'][index]['source']


def memory(*controls, picture=None, **options):
    return one(*controls, picture=picture, **options)


class TestMemoryBindings:
    def test_a_write_inside_one_segment_binds_that_part_of_the_segment(self):
        result = memory(ctrl('WriteMem', Address='257', Size='2'))

        assert only(result)['image_bindings'] == [{'source_segment': 'a', 'offset': 257, 'size': 2,
                                                   'data_hex': '1122'}]
        assert only(result)['target'] == {'kind': 'absolute_memory', 'object_index': None}
        assert result['blockers'] == []

    def test_a_write_across_two_adjacent_segments_binds_both_parts(self):
        result = memory(ctrl('WriteMem', Address='258', Size='4'))

        assert [(b['source_segment'], b['offset'], b['size'], b['data_hex']) for b in
                only(result)['image_bindings']] == [('a', 258, 2, '2233'), ('b', 260, 2, '4455')]
        assert result['blockers'] == []

    def test_a_comparison_binds_like_a_write(self):
        operation = only(memory(ctrl('CompareMem', Address='256', Size='1')))

        assert operation['image_bindings'][0]['data_hex'] == '00'
        assert operation['target']['kind'] == 'absolute_memory'

    def test_an_image_load_binds_nothing(self):
        operation = only(memory(ctrl('LoadImageMem', Address='256', Size='4')))

        assert 'image_bindings' not in operation
        assert 'target' not in operation

    def test_the_address_defaults_to_zero(self):
        picture = image(('z', 0, 'aabb'))

        assert only(memory(ctrl('WriteMem', Size='2'), picture=picture))['image_bindings'][0]['data_hex'] == 'aabb'

    def test_the_size_is_required(self):
        with refused() as caught:
            memory(ctrl('WriteMem', Address='256'))

        assert caught.value.args[0].source == INVALID

    def test_a_write_of_zero_bytes_needs_no_image(self):
        result = memory(ctrl('WriteMem', Address='999', Size='0'))

        assert only(result)['image_bindings'] == []
        assert result['blockers'] == []

    def test_a_write_beyond_the_image_blocks_with_the_bound_bytes(self):
        result = memory(ctrl('Connect'), ctrl('WriteMem', Address='262', Size='4'))

        assert result['blockers'] == [{'code': 'incomplete_transfer_image', 'index': 1, 'requested_size': 4,
                                       'bound_bytes': 2}]
        assert result['instruction_graph_complete'] is True

    def test_a_write_outside_every_segment_binds_nothing(self):
        result = memory(ctrl('WriteMem', Address='900', Size='4'))

        assert only(result)['image_bindings'] == []
        assert result['blockers'] == [{'code': 'incomplete_transfer_image', 'index': 0, 'requested_size': 4,
                                       'bound_bytes': 0}]

    def test_a_gap_between_two_segments_blocks(self):
        picture = image(('a', 256, '0011'), ('c', 260, '4455'))

        result = memory(ctrl('WriteMem', Address='256', Size='6'), picture=picture)

        assert result['blockers'] == [{'code': 'incomplete_transfer_image', 'index': 0, 'requested_size': 6,
                                       'bound_bytes': 4}]

    def test_a_segment_that_ends_exactly_at_the_start_of_the_write_is_not_bound(self):
        result = memory(ctrl('WriteMem', Address='260', Size='1'), picture=image(('a', 256, '00112233')))

        assert only(result)['image_bindings'] == []
        assert codes(result) == ['incomplete_transfer_image']

    def test_a_segment_that_starts_exactly_at_the_end_of_the_write_is_not_bound(self):
        result = memory(ctrl('WriteMem', Address='256', Size='4'), picture=image(('b', 260, '44556677')))

        assert only(result)['image_bindings'] == []

    def test_overlapping_segments_block_even_when_the_range_is_covered(self):
        picture = image(('a', 256, '00112233'), ('c', 258, '22334455'))

        result = memory(ctrl('WriteMem', Address='256', Size='6'), picture=picture)

        assert result['blockers'] == [{'code': 'overlapping_transfer_sources', 'index': 0}]
        assert len(only(result)['image_bindings']) == 2

    def test_the_order_of_the_segments_does_not_matter_for_the_covered_bytes(self):
        picture = image(('b', 260, '44556677'), ('a', 256, '00112233'))

        result = memory(ctrl('WriteMem', Address='256', Size='8'), picture=picture)

        assert result['blockers'] == []

    def test_a_segment_inside_another_one_counts_as_an_overlap(self):
        picture = image(('a', 256, '00112233'), ('c', 257, '1122'))

        result = memory(ctrl('WriteMem', Address='256', Size='4'), picture=picture)

        assert result['blockers'] == [{'code': 'overlapping_transfer_sources', 'index': 0}]

    def test_a_write_mask_of_a_segment_is_cut_like_its_data(self):
        picture = image(('a', 256, '00112233'))
        picture['segments'][0]['write_mask_hex'] = 'ff00ffaa'

        binding = only(memory(ctrl('WriteMem', Address='257', Size='2'), picture=picture))['image_bindings'][0]

        assert binding['write_mask_hex'] == '00ff'

    def test_a_segment_without_a_write_mask_adds_none(self):
        assert 'write_mask_hex' not in only(memory(ctrl('WriteMem', Address='256', Size='1')))['image_bindings'][0]

    def test_a_write_mask_of_the_wrong_size_is_refused(self):
        picture = image(('a', 256, '00112233'))
        picture['segments'][0]['write_mask_hex'] = 'ff'

        with refused():
            memory(ctrl('WriteMem', Address='256', Size='1'), picture=picture)

    def test_a_segment_of_another_address_space_is_not_bound_to_standard_memory(self):
        picture = image(('a', 256, '00112233'))
        picture['segments'][0]['address_space'] = 'LcFilter'

        result = memory(ctrl('WriteMem', Address='256', Size='1'), picture=picture)

        assert only(result)['image_bindings'] == []
        assert codes(result) == ['incomplete_transfer_image']

    def test_an_address_space_of_the_control_binds_the_segments_of_that_space_and_is_kept_in_the_target(self):
        picture = image(('a', 256, '00112233'))
        picture['segments'][0]['address_space'] = 'LcFilter'

        operation = only(memory(ctrl('WriteMem', Address='256', Size='1', AddressSpace='LcFilter'), picture=picture))

        assert operation['image_bindings'][0]['data_hex'] == '00'
        assert operation['target'] == {'kind': 'absolute_memory', 'object_index': None, 'address_space': 'LcFilter'}

    def test_the_standard_address_space_named_by_the_control_is_the_default_and_not_listed(self):
        operation = only(memory(ctrl('WriteMem', Address='256', Size='1', AddressSpace='Standard')))

        assert operation['image_bindings'][0]['data_hex'] == '00'
        assert 'address_space' not in operation['target']

    def test_a_relative_segment_is_never_bound_to_an_absolute_write(self):
        picture = {'segments': [{'id': 'r', 'kind': 'relative', 'object_index': 1, 'offset': 0, 'size': 4,
                                 'address': 256, 'data_hex': '00112233'}]}

        assert only(memory(ctrl('WriteMem', Address='256', Size='1'), picture=picture))['image_bindings'] == []

    def test_a_skipped_segment_in_front_does_not_hide_the_matching_one_of_an_absolute_write(self):
        relative_first = {'id': 'r', 'kind': 'relative', 'object_index': 1, 'offset': 0, 'size': 4,
                          'address': 256, 'data_hex': 'ffffffff'}
        other_space = {'id': 's', 'kind': 'absolute', 'address': 256, 'size': 4, 'address_space': 'LcFilter',
                       'data_hex': 'eeeeeeee'}
        good = {'id': 'g', 'kind': 'absolute', 'address': 256, 'size': 4, 'data_hex': '00112233'}

        operation = only(memory(ctrl('WriteMem', Address='256', Size='4'),
                                picture={'segments': [relative_first, other_space, good]}))

        assert [b['source_segment'] for b in operation['image_bindings']] == ['g']

    def test_a_skipped_segment_in_front_does_not_hide_the_matching_one_of_a_relative_write(self):
        absolute_first = {'id': 'a', 'kind': 'absolute', 'object_index': 2, 'offset': 0, 'size': 4,
                          'address': 256, 'data_hex': 'ffffffff'}
        other_object = {'id': 'o', 'kind': 'relative', 'object_index': 9, 'offset': 0, 'size': 4,
                        'data_hex': 'eeeeeeee'}
        good = {'id': 'g', 'kind': 'relative', 'object_index': 2, 'offset': 0, 'size': 4, 'data_hex': '00112233'}

        operation = only(memory(ctrl('WriteRelMem', ObjIdx='2', Offset='0', Size='4'),
                                picture={'segments': [absolute_first, other_object, good]}))

        assert [b['source_segment'] for b in operation['image_bindings']] == ['g']

    def test_a_segment_that_is_not_marked_relative_is_never_bound_to_a_relative_write(self):
        result = memory(ctrl('WriteRelMem', ObjIdx='1', Offset='0', Size='1'))

        assert only(result)['image_bindings'] == []
        assert codes(result) == ['incomplete_transfer_image']

    def test_the_table_segments_of_the_capture_are_bound_under_their_own_id(self):
        table = {'object_index': 2, 'kind': 'absolute', 'address': 512, 'size': 2, 'data_hex': 'abcd',
                 'extent_source': 'product_code_segment'}

        operation = only(memory(ctrl('WriteMem', Address='512', Size='2'), picture=image(table_segments=[table])))

        assert [(b['source_segment'], b['data_hex']) for b in operation['image_bindings']] == [
            ('captured-table-2', 'abcd')]

    def test_a_table_segment_of_a_device_pointer_is_bound_too(self):
        table = {'object_index': 3, 'kind': 'absolute', 'address': 512, 'size': 2, 'data_hex': 'abcd',
                 'extent_source': 'device_pointer'}

        operation = only(memory(ctrl('WriteMem', Address='512', Size='2'), picture=image(table_segments=[table])))

        assert operation['image_bindings'][0]['source_segment'] == 'captured-table-3'

    @pytest.mark.parametrize('source', ['mcb', 'product_eeprom', None])
    def test_a_table_segment_that_reaches_the_device_by_absolute_transfers_is_not_bound_here(self, source):
        table = {'object_index': 2, 'kind': 'absolute', 'address': 512, 'size': 2, 'data_hex': 'abcd'}
        if source is not None:
            table['extent_source'] = source

        result = memory(ctrl('WriteMem', Address='512', Size='2'), picture=image(table_segments=[table]))

        assert only(result)['image_bindings'] == []

    def test_the_table_segments_of_the_image_are_not_changed_by_the_plan(self):
        table = {'object_index': 2, 'kind': 'absolute', 'address': 512, 'size': 2, 'data_hex': 'abcd',
                 'extent_source': 'device_pointer'}
        picture = image(table_segments=[table])

        memory(ctrl('WriteMem', Address='512', Size='2'), picture=picture)

        assert 'id' not in picture['table_segments'][0]

    def test_an_image_without_segments_binds_nothing(self):
        result = memory(ctrl('WriteMem', Address='1', Size='1'), picture={})

        assert codes(result) == ['incomplete_transfer_image']


def relative(*segments):
    return {'segments': [{'id': i, 'kind': 'relative', 'object_index': o, 'offset': off, 'size': len(d) // 2,
                          'data_hex': d} for i, o, off, d in segments]}


RELATIVE = (('r1', 2, 8, 'aabbccdd'), ('r2', 3, 0, '11223344'))


class TestRelativeBindings:
    def test_a_relative_write_binds_the_segment_of_its_object_by_offset(self):
        operation = only(memory(ctrl('WriteRelMem', ObjIdx='2', Offset='9', Size='2'), picture=relative(*RELATIVE)))

        assert operation['image_bindings'] == [{'source_segment': 'r1', 'offset': 9, 'size': 2, 'data_hex': 'bbcc'}]
        assert operation['target'] == {'kind': 'runtime_table_reference', 'object_index': 2}

    def test_the_segment_of_another_object_is_not_bound(self):
        result = memory(ctrl('CompareRelMem', ObjIdx='3', Offset='0', Size='4'), picture=relative(*RELATIVE))

        assert [b['source_segment'] for b in only(result)['image_bindings']] == ['r2']
        assert result['blockers'] == []

    def test_a_segment_without_an_offset_starts_at_zero(self):
        picture = {'segments': [{'id': 'r', 'kind': 'relative', 'object_index': 1, 'size': 2, 'data_hex': 'abcd'}]}

        operation = only(memory(ctrl('WriteRelMem', ObjIdx='1', Offset='1', Size='1'), picture=picture))

        assert operation['image_bindings'] == [{'source_segment': 'r', 'offset': 1, 'size': 1, 'data_hex': 'cd'}]

    def test_the_offset_of_the_write_defaults_to_zero(self):
        operation = only(memory(ctrl('WriteRelMem', ObjIdx='3', Size='2'), picture=relative(*RELATIVE)))

        assert operation['image_bindings'][0]['data_hex'] == '1122'

    def test_a_write_without_an_object_index_binds_the_segments_without_one(self):
        picture = {'segments': [{'id': 'r', 'kind': 'relative', 'offset': 0, 'size': 2, 'data_hex': 'abcd'},
                                *relative(*RELATIVE)['segments']]}

        operation = only(memory(ctrl('WriteRelMem', Size='2'), picture=picture))

        assert [b['source_segment'] for b in operation['image_bindings']] == ['r']
        assert operation['target'] == {'kind': 'runtime_table_reference', 'object_index': None}

    def test_a_relative_write_beyond_the_segment_blocks(self):
        result = memory(ctrl('WriteRelMem', ObjIdx='2', Offset='10', Size='4'), picture=relative(*RELATIVE))

        assert result['blockers'] == [{'code': 'incomplete_transfer_image', 'index': 0, 'requested_size': 4,
                                       'bound_bytes': 2}]

    def test_the_address_space_of_a_relative_write_is_not_part_of_its_target(self):
        operation = only(memory(ctrl('WriteRelMem', ObjIdx='2', Offset='8', Size='1', AddressSpace='LcFilter'),
                                picture=relative(*RELATIVE)))

        assert 'address_space' not in operation['target']
        assert operation['image_bindings'][0]['source_segment'] == 'r1'

    def test_a_relative_write_with_inline_data_binds_its_own_bytes(self):
        operation = only(memory(ctrl('WriteRelMem', ObjIdx='2', Offset='4', Size='3', InlineData='010203')))

        assert operation['target'] == {'kind': 'runtime_table_reference', 'object_index': 2}
        assert operation['image_bindings'] == [{'offset': 4, 'size': 3, 'data_hex': '010203'}]

    def test_the_offset_of_inline_data_defaults_to_zero(self):
        operation = only(memory(ctrl('WriteRelMem', ObjIdx='2', Size='1', InlineData='ff')))

        assert operation['image_bindings'] == [{'offset': 0, 'size': 1, 'data_hex': 'ff'}]

    def test_inline_data_of_another_size_is_refused(self):
        with pytest.raises(ValueError):
            memory(ctrl('WriteRelMem', ObjIdx='2', Size='2', InlineData='ff'))

    def test_inline_data_of_a_relative_write_needs_an_object_index(self):
        with refused() as caught:
            memory(ctrl('WriteRelMem', Size='1', InlineData='ff'))

        assert caught.value.args[0].source == INVALID

    def test_inline_data_of_an_absolute_write_binds_nothing(self):
        operation = only(memory(ctrl('WriteMem', Address='256', Size='1', InlineData='ff')))

        assert 'image_bindings' not in operation
        assert operation['inline_data_hex'] == 'ff'


GRAPH_BLOCKERS = ('unsupported_load_control', 'unknown_load_selector', 'product_controls_without_merge_style',
                  'load_control_handlers_not_compiled', 'unreferenced_product_merge', 'module_load_context_missing',
                  'product_partial_procedure_not_defined', 'partial_auto_transform_unsupported',
                  'partial_object_type_unresolved', 'partial_ap2_context_unknown')
OTHER_BLOCKERS = ('incomplete_transfer_image', 'overlapping_transfer_sources', 'property_write_without_elements',
                  'profile_image_property_unbound', 'partial_preliminaries_required', 'partial_preliminaries_failed',
                  'partial_expected_identity_unresolved', 'management_style_unresolved',
                  'unknown_load_procedure_style')


def result_of(blockers, selected='procedure'):
    emitter = SimpleNamespace(blockers=blockers, merges=[{'id': 'm', 'inserted': True}])
    return _plan_result(plan_app(masked=mask_xml()), PRODUCT, 'full', [{'operation': 'x'}], emitter, selected)


class TestGraphCompleteness:
    def test_a_plan_without_blockers_and_with_a_procedure_is_complete(self):
        result = result_of([])

        assert result['instruction_graph_complete'] is True
        assert result['merges'] == [{'id': 'm', 'inserted': True}]
        assert result['operations'] == [{'operation': 'x'}]

    def test_a_plan_without_a_selected_procedure_is_not_complete(self):
        assert result_of([], selected=None)['instruction_graph_complete'] is False

    @pytest.mark.parametrize('code', GRAPH_BLOCKERS)
    def test_each_blocker_of_the_instruction_graph_makes_the_plan_incomplete(self, code):
        result = result_of([{'code': 'incomplete_transfer_image'}, {'code': code}])

        assert result['instruction_graph_complete'] is False
        assert [b['code'] for b in result['blockers']] == ['incomplete_transfer_image', code]

    @pytest.mark.parametrize('code', OTHER_BLOCKERS)
    def test_a_blocker_of_a_single_operation_does_not_make_the_graph_incomplete(self, code):
        assert result_of([{'code': code}])['instruction_graph_complete'] is True


MARKER = f'__module__:{APP}_MD-1_M-1'


def module_plan(*, procedures=None, picture=None, masked=PROFILE, style=MERGED, mode='full', values=None):
    """A product whose module instance holds a load procedure that the profile merges at `slot`."""
    template = procedures or procedure(ctrl('WriteMem', Address='16', Size='0'), merge_id='slot')
    definition = module_definition(static=load_procedures(template))
    app = with_modules(definition, program=f'LoadProcedureStyle="{style}"', dynamic=module_ref())
    app.master_data_sha256 = 'ab' * 32
    return compile_load_plan(with_mask(app, masked), picture if picture is not None else image(), mode=mode,
                             values=values)


def nested_module_procedure(depth):
    """A module template of `depth` nested choose blocks on the module selector, with a Restart inside."""
    body = ctrl('Restart')
    for _ in range(depth):
        body = f'<choose ParamRefId="{md_id(MD, "R-1")}">{when("1", body)}</choose>'
    return procedure(body, merge_id='slot')


def module_context(offset=32, **extra):
    return image(load_context={'module_load_context': {MARKER: {'offset': offset}}, **extra})


class TestModules:
    def test_the_module_procedure_is_inserted_at_the_merge_of_the_profile_with_its_offset(self):
        result = module_plan(picture=module_context(32))

        assert names(result) == ['LdCtrlConnect', 'LdCtrlWriteMem', 'LdCtrlDisconnect']
        module_write = result['operations'][1]
        assert module_write['attributes']['Address'] == '48'
        assert (module_write['source'], module_write['merge_path']) == (MARKER, ['slot'])
        assert result['merges'] == [{'id': 'slot', 'inserted': False},
                                    {'id': 'slot', 'inserted': True, 'instance': MARKER, 'offset': 32}]
        assert result['blockers'] == []

    def test_a_module_without_its_relocation_blocks_the_plan(self):
        result = module_plan()

        assert names(result) == ['LdCtrlConnect', 'LdCtrlDisconnect']
        assert result['blockers'] == [{'code': 'module_load_context_missing', 'instance': MARKER}]
        assert result['instruction_graph_complete'] is False

    def test_a_module_procedure_that_the_profile_never_merges_blocks_the_plan(self):
        result = module_plan(procedures=procedure(ctrl('Connect'), merge_id='orphan'), picture=module_context())

        assert result['blockers'] == [{'code': 'unreferenced_product_merge', 'id': 'orphan'}]
        assert result['instruction_graph_complete'] is False

    def test_a_module_procedure_is_not_inserted_without_a_merge_in_the_default_style_either(self):
        result = module_plan(procedures=procedure(ctrl('Connect'), merge_id='orphan'), picture=module_context(),
                             style=DEFAULT)

        assert {'code': 'unreferenced_product_merge', 'id': 'orphan'} in result['blockers']

    def test_a_module_relocation_outside_the_range_is_refused(self):
        with pytest.raises(ValueError):
            module_plan(picture=module_context(65536))

    def test_a_module_procedure_may_nest_15_choose_blocks_below_the_merge(self):
        selected = {instance(MODULE, 'R-1'): '1'}

        result = module_plan(procedures=nested_module_procedure(15), picture=module_context(), values=selected)

        assert 'LdCtrlRestart' in names(result)

    def test_a_module_procedure_with_16_nested_choose_blocks_below_the_merge_is_refused(self):
        selected = {instance(MODULE, 'R-1'): '1'}

        with refused() as caught:
            module_plan(procedures=nested_module_procedure(16), picture=module_context(), values=selected)

        assert caught.value.args[0].source == 'Load procedure is nested too deep.'

    def test_the_module_procedure_is_inserted_in_the_default_style_too(self):
        result = module_plan(picture=module_context(), style=DEFAULT)

        assert names(result) == ['LdCtrlConnect', 'LdCtrlWriteMem', 'LdCtrlDisconnect']


class TestApplicationAllocation:
    def test_an_absolute_allocation_of_application_memory_is_no_blocker(self):
        assert codes(one(ctrl('AbsSegment', MemType='3'))) == []
