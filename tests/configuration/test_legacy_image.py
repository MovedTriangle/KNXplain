"""The ETS download policy of a program and the scalar encoding of one parameter value.

The contribution of whole products to a memory image is tested in test_legacy_policy_image.py.
"""
import struct
from xml.etree import ElementTree as E

import pytest
from xknx.dpt import DPT2ByteFloat

from configuration.conftest import make_app, refused
from knxplain.configuration.legacy_image import ParameterContextMissing, _encoded, effective_parameter_policies


def policies(version=None, **options):
    program = f'MinEtsVersion="{version}"' if version is not None else ''
    return effective_parameter_policies(make_app(program=program), options)


class TestEffectiveParameterPolicies:
    """The ETS version decides whether DownloadInvisibleParameters applies or the background is forced."""

    @pytest.mark.parametrize('version', ['4.0.1', '4.9', '4.255.255.255', '4.0a', '0', '1'])
    def test_a_program_older_than_ets5_forces_the_background_policy(self, version):
        result = policies(version, DownloadInvisibleParameters='None')

        assert result['invisible'] == 'Background'
        assert result['inactive'] == 'Background'
        assert result['authority']

    def test_a_program_without_a_version_counts_as_older_than_ets5(self):
        result = policies(None, DownloadInvisibleParameters='None')

        assert result['inactive'] == 'Background'

    @pytest.mark.parametrize('version', ['5', '5.0', '5.0.0', '5.0.0.0', '5.0A', '5.0a', '6.1', '255.0',
                                         '255.255.255.255'])
    def test_ets5_and_later_use_the_download_invisible_parameters_option(self, version):
        result = policies(version, DownloadInvisibleParameters='None')

        assert result['invisible'] == 'None'
        assert result['inactive'] == 'None'
        assert result['authority']

    def test_the_two_kinds_of_policy_have_their_own_authority(self):
        assert policies('4.0')['authority'] != policies('5.0')['authority']

    def test_a_missing_option_defaults_to_the_default_value_policy(self):
        result = policies('5.0')

        assert result['invisible'] == 'DefaultValue'
        assert result['inactive'] == 'DefaultValue'

    @pytest.mark.parametrize('policy', ['None', 'Background', 'DefaultValue'])
    def test_every_known_policy_is_accepted(self, policy):
        assert policies('5.0', DownloadInvisibleParameters=policy)['invisible'] == policy

    @pytest.mark.parametrize('policy', ['Invalid', 'none', '', 'Value'])
    def test_an_unknown_policy_is_refused(self, policy):
        with refused(ValueError):
            policies('5.0', DownloadInvisibleParameters=policy)

    @pytest.mark.parametrize('policy', ['Invalid', 'none'])
    def test_an_unknown_policy_is_refused_even_for_an_old_program(self, policy):
        with refused(ValueError):
            policies('4.0', DownloadInvisibleParameters=policy)

    @pytest.mark.parametrize('version', ['not-a-version', '', '5.', '.5', '5.0.0.0.0', '5.0ab', '5 .0', '-1', '5.0.x'])
    def test_a_malformed_version_is_refused(self, version):
        with refused(ValueError):
            policies(version)

    @pytest.mark.parametrize('version', ['256.0.0', '5.256', '5.0.256', '5.0.0.256', '999'])
    def test_a_version_part_above_255_is_refused(self, version):
        with refused(ValueError):
            policies(version)


def integer_field(bits=8, width=1, bit_offset=0, low=0, high=255, kind='integer'):
    return {'info': {'kind': kind, 'min': str(low), 'max': str(high)}, 'bits': bits, 'width': width,
            'bit_offset': bit_offset, 'type': None}


def enum_field(values, bits=8, width=1, bit_offset=0):
    return {'info': {'kind': 'enum', 'options': [{'value': v} for v in values]}, 'bits': bits, 'width': width,
            'bit_offset': bit_offset, 'type': None}


def float_field(encoding='DPT 9', low=-20.0, high=20.0):
    width = 2 if encoding == 'DPT 9' else 4
    return {'info': {'kind': 'float', 'encoding': encoding, 'min': str(low), 'max': str(high)},
            'bits': width * 8, 'width': width, 'bit_offset': 0, 'type': None}


def typed_field(tag, width, bits=None):
    return {'info': {'kind': 'unsupported'}, 'bits': bits or width * 8, 'width': width, 'bit_offset': 0,
            'type': E.fromstring(f'<{tag}/>')}


class TestEncodedInteger:
    """Integers, enumerations and durations are placed in their bits, counted from the most significant bit."""

    @pytest.mark.parametrize(('field', 'value', 'expected'), [
        (integer_field(bits=8), 42, 42),
        (integer_field(bits=4, bit_offset=4, high=15), 7, 0x07),
        (integer_field(bits=4, bit_offset=0, high=15), 7, 0x70),
        (integer_field(bits=1, bit_offset=3, high=1), 1, 0x10),
        (integer_field(bits=16, width=2, high=65535), 0x1234, 0x1234),
        (integer_field(bits=8, width=2, bit_offset=0, high=255), 0x12, 0x1200),
        (integer_field(kind='duration', high=100), 50, 50),
    ])
    def test_the_value_is_shifted_into_place(self, field, value, expected):
        assert _encoded(field, value) == expected

    def test_a_numeric_text_is_converted(self):
        assert _encoded(integer_field(high=100), '50') == 50

    @pytest.mark.parametrize(('value', 'expected'), [(-1, 0xff), (-100, 0x9c), (100, 100), (0, 0)])
    def test_a_negative_number_is_stored_in_two_complement(self, value, expected):
        assert _encoded(integer_field(low=-100, high=100), value) == expected

    def test_a_negative_number_is_cut_to_its_bit_width_before_it_is_shifted(self):
        assert _encoded(integer_field(bits=4, bit_offset=4, low=-8, high=7), -1) == 0x0f

    @pytest.mark.parametrize('value', [9, 101, -1])
    def test_a_value_outside_the_range_is_refused(self, value):
        with refused(ValueError):
            _encoded(integer_field(low=10, high=100), value)

    @pytest.mark.parametrize('value', [10, 100])
    def test_the_limits_of_the_range_are_valid(self, value):
        assert _encoded(integer_field(low=10, high=100), value) == value

    def test_a_value_that_is_no_number_is_a_value_error(self):
        with pytest.raises(ValueError):
            _encoded(integer_field(), 'abc')

    def test_an_enumeration_value_is_stored(self):
        assert _encoded(enum_field([0, 1, 2], bits=2), 1) == 1 << 6

    @pytest.mark.parametrize('value', [3, '3', -1])
    def test_a_value_that_is_no_member_of_the_enumeration_is_refused(self, value):
        with refused(ValueError):
            _encoded(enum_field([0, 1, 2], bits=2), value)

    def test_an_enumeration_member_may_be_given_as_text_in_the_product(self):
        assert _encoded(enum_field(['7'], bits=3), 7) == 7 << 5
        assert _encoded(enum_field([7], bits=3), '7') == 7 << 5


class TestEncodedFloat:
    """Floats are stored in the encoding of their type."""

    def test_dpt9_is_stored_in_two_bytes(self):
        expected = int.from_bytes(bytes(DPT2ByteFloat.to_knx(10.5).value), 'big')

        assert _encoded(float_field(), 10.5) == expected

    def test_a_single_precision_float_is_stored_in_four_bytes(self):
        field = float_field('IEEE-754 Single', -1e6, 1e6)

        assert _encoded(field, 123.45) == int.from_bytes(struct.pack('>f', 123.45), 'big')

    def test_a_decimal_text_is_converted(self):
        assert _encoded(float_field(), '10.5') == _encoded(float_field(), 10.5)

    @pytest.mark.parametrize('value', [-20.1, 20.1])
    def test_a_value_outside_the_range_is_refused(self, value):
        with refused(ValueError):
            _encoded(float_field(low=-20, high=20), value)

    @pytest.mark.parametrize('value', [-20, 20])
    def test_the_limits_of_the_range_are_valid(self, value):
        assert _encoded(float_field(low=-20, high=20), value) > 0

    @pytest.mark.parametrize('value', ['abc', '', '1,5'])
    def test_a_text_that_is_no_number_is_refused(self, value):
        with refused(ValueError):
            _encoded(float_field(), value)

    @pytest.mark.parametrize('value', [float('inf'), float('-inf'), float('nan')])
    def test_a_value_that_is_not_finite_is_refused(self, value):
        with refused(ValueError):
            _encoded(float_field(low=-1e9, high=1e9), value)


class TestEncodedColor:
    """TypeColor values are written as #RRGGBB."""

    @pytest.mark.parametrize(('value', 'expected'), [('#FF0000', 0xff0000), ('#abcdef', 0xabcdef),
                                                     ('#ABCDEF', 0xabcdef), ('#000001', 1)])
    def test_the_color_is_stored_in_three_bytes(self, value, expected):
        assert _encoded(typed_field('TypeColor', 3), value) == expected

    @pytest.mark.parametrize('value', ['#GGGGGG', 'FF0000', '#FF00000', '#FF00', '', '#FF 000', '#ff000g'])
    def test_a_malformed_color_is_refused(self, value):
        with refused(ValueError):
            _encoded(typed_field('TypeColor', 3), value)


class TestEncodedText:
    """TypeText values are stored in the project text encoding, padded with zero bytes."""

    def test_the_text_is_padded_to_the_width_of_the_field(self):
        assert _encoded(typed_field('TypeText', 5), 'hi', text_encoding='ascii') == int.from_bytes(b'hi\0\0\0', 'big')

    def test_the_encoding_of_the_project_is_used(self):
        assert _encoded(typed_field('TypeText', 2), 'ä', text_encoding='latin-1') == 0xe400
        assert _encoded(typed_field('TypeText', 2), 'ä', text_encoding='utf-8') == 0xc3a4

    def test_a_text_may_fill_the_whole_field(self):
        assert _encoded(typed_field('TypeText', 2), 'ab', text_encoding='ascii') == 0x6162

    def test_a_terminating_zero_needs_one_more_byte(self):
        assert _encoded(typed_field('TypeText', 3), 'ab', text_encoding='ascii', zero_terminate=True) == 0x616200

    def test_a_text_without_room_for_its_terminator_is_refused(self):
        with refused(ValueError):
            _encoded(typed_field('TypeText', 2), 'ab', text_encoding='ascii', zero_terminate=True)

    def test_a_text_longer_than_the_field_is_refused(self):
        with refused(ValueError):
            _encoded(typed_field('TypeText', 2), 'abc', text_encoding='ascii')

    def test_a_compatibility_character_is_written_in_its_normalized_form(self):
        result = _encoded(typed_field('TypeText', 2), '℃', text_encoding='latin-1')

        assert result == int.from_bytes('°C'.encode('latin-1'), 'big')

    @pytest.mark.parametrize('text', ['Ä', 'ä', '日本'])
    def test_a_character_that_the_encoding_lacks_is_refused_with_a_translated_text(self, text):
        with refused(ValueError) as caught:
            _encoded(typed_field('TypeText', 4), text, text_encoding='ascii')

        assert not isinstance(caught.value, UnicodeEncodeError)

    def test_the_text_encoding_of_the_project_is_required(self):
        with refused(ParameterContextMissing):
            _encoded(typed_field('TypeText', 4), 'hello')


class TestEncodedOtherTypes:
    def test_a_type_without_a_scalar_encoding_is_refused(self):
        field = {'info': {'kind': 'unsupported'}, 'bits': 8, 'width': 1, 'bit_offset': 0, 'type': None}

        with refused(ValueError):
            _encoded(field, '1')

    def test_a_field_of_another_type_element_is_refused(self):
        with refused(ValueError):
            _encoded(typed_field('TypePicture', 1), '1')
