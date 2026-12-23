"""Decoding of a stored device snapshot into parameter values, and the checks that come before it."""
import base64
import hashlib
import struct
from xml.etree import ElementTree

import pytest

from configuration.activation_xml import (MD, MODULE, TYPES, choose, instance, memory, module_definition,
                                          module_ref, obj, parameter, reference, rid, rr, when, with_modules)
from configuration.conftest import APP, CODE, SEGMENT, application_xml, make_app, refused, translated
from configuration.decoding_snapshots import (ADDRESS, PRODUCT_SHA, PROGRAM, decode, free, held, image, product,
                                              property_read, property_record, reads, resolved, row,
                                              segment_record, snapshot, static_of, stored, union, with_properties)
from knxplain.configuration import decoding
from knxplain.downloads import evidence
from knxplain.i18n import using_language
from knxplain.products.application import Application
from knxplain.devices.security_mode import AUDIT_ROW as SECURITY_QUERY, security_record

SECURITY_OFF = security_record(0, b'\x00\x00')


@pytest.fixture(autouse=True)
def empty_cache():
    """The decoder keeps finished reports; every test starts without them (mutmut forks with a filled cache)."""
    decoding._CACHE.clear()
    yield
    decoding._CACHE.clear()


def field_row(kind, raw, offset=0, bit=0, **attributes):
    """The report row of one parameter of `kind` stored at `offset`/`bit`, read from the segment bytes `raw`."""
    app = product(stored(1, kind, offset, bit, **attributes))
    return row(decode(app, snapshot(image((offset, raw)))), 1)


class TestIntegerValues:
    @pytest.mark.parametrize(('kind', 'raw', 'value'), [
        ('U8', b'\x00', '0'), ('U8', b'\x05', '5'), ('U8', b'\xff', '255'),
        ('U16', b'\x01\x02', '258'), ('U16', b'\xff\xff', '65535'),
        ('U24', b'\x01\x02\x03', '66051'),
        ('S8', b'\xf0', '-16'), ('S8', b'\x64', '100'), ('S8', b'\x9c', '-100'), ('S8', b'\x00', '0'),
        ('S16', b'\xff\xfe', '-2'), ('S16', b'\x80\x00', '-32768'), ('S16', b'\x7f\xff', '32767'),
        ('U64', b'\xff' * 8, str(2 ** 64 - 1)), ('U64', b'\x00\x00\x00\x00\x00\x00\x01\x00', '256'),
    ])
    def test_the_bytes_give_the_unsigned_or_signed_number_big_endian(self, kind, raw, value):
        result = field_row(kind, raw)

        assert (result['status'], result['value']) == ('decoded', value)
        assert result['raw_hex'] == raw.hex()
        assert result['size'] == len(raw)

    def test_a_decoded_value_carries_its_location_and_no_reason(self):
        result = field_row('U16', b'\x00\x07', offset=10)

        assert result['address'] == 0x100 + 10
        assert result['parameter_id'] == f'{APP}_P-1'
        assert result['code_segment'].endswith('AS-0100')
        assert (result['size_in_bit'], result['bit_offset']) == (16, 0)
        assert result['reason'] is None
        assert result['memory_backed'] is True

    def test_the_value_is_read_at_the_offset_of_the_memory_element(self):
        app = product(stored(1, 'U8', 3), stored(2, 'U8', 4))

        report = decode(app, snapshot(image((3, b'\x11'), (4, b'\x22'))))

        assert (row(report, 1)['value'], row(report, 2)['value']) == ('17', '34')
        assert report['values'] == {rid(1): '17', rid(2): '34'}


class TestBitFields:
    @pytest.mark.parametrize(('kind', 'bit', 'byte', 'value'), [
        ('U1', 0, 0b10100000, '1'), ('U1', 1, 0b10100000, '0'), ('U1', 2, 0b10100000, '1'),
        ('U1', 7, 0b00000001, '1'), ('U1', 7, 0b11111110, '0'),
        ('U2', 0, 0b11000000, '3'), ('U2', 6, 0b00000011, '3'), ('U2', 3, 0b00011000, '3'),
        ('U3', 0, 0b10100000, '5'), ('U3', 5, 0b00000101, '5'), ('U3', 2, 0b00111000, '7'),
        ('U4', 0, 0xA7, '10'), ('U4', 4, 0xA7, '7'),
        ('U7', 1, 0b01111111, '127'), ('U7', 0, 0b11111110, '127'),
    ])
    def test_the_bits_count_from_the_most_significant_bit(self, kind, bit, byte, value):
        result = field_row(kind, bytes([byte]), bit=bit)

        assert (result['status'], result['value']) == ('decoded', value)
        assert result['bit_offset'] == bit
        assert result['raw_hex'] == f'{byte:02x}'
        assert result['size'] == 1

    def test_the_bit_width_is_reported(self):
        assert field_row('U3', b'\x00', bit=2)['size_in_bit'] == 3

    def test_two_fields_share_one_byte(self):
        app = product(stored(1, 'U4', 0, 0), stored(2, 'U4', 0, 4))

        report = decode(app, snapshot(image((0, b'\x3c'))))

        assert (row(report, 1)['value'], row(report, 2)['value']) == ('3', '12')


class TestEnumValues:
    def test_the_option_of_the_value_gives_the_display_text(self):
        result = field_row('E', b'\x01')

        assert (result['status'], result['value'], result['display']) == ('decoded', '1', 'b')

    def test_a_value_outside_the_options_is_invalid(self):
        result = field_row('E', b'\x03')

        assert result['status'] == 'invalid'
        assert result['value'] is None
        assert result['raw_value'] == '3'
        assert translated(result['reason'])
        assert 'display' not in result

    def test_an_invalid_value_is_no_decoded_value(self):
        app = product(stored(1, 'E', 0))

        report = decode(app, snapshot(image((0, b'\x09'))))

        assert report['values'] == {}
        assert report['decoded_count'] == 0
        assert report['reference_count'] == 1


class TestRanges:
    @pytest.mark.parametrize(('kind', 'raw'), [
        ('R12', b'\x0a'), ('R12', b'\x0c'), ('S8', b'\x9c'), ('S8', b'\x64'), ('Time', b'\xc8'), ('Time', b'\x00')])
    def test_a_value_on_a_limit_is_decoded(self, kind, raw):
        assert field_row(kind, raw)['status'] == 'decoded'

    @pytest.mark.parametrize(('kind', 'raw', 'shown'), [
        ('R12', b'\x09', '9'), ('R12', b'\x0d', '13'), ('S8', b'\x9b', '-101'), ('S8', b'\x65', '101'),
        ('Time', b'\xc9', '201'),
    ])
    def test_a_value_beside_a_limit_is_invalid_and_keeps_its_number(self, kind, raw, shown):
        result = field_row(kind, raw)

        assert result['status'] == 'invalid'
        assert result['value'] is None
        assert result['raw_value'] == shown
        assert translated(result['reason'])

    def test_a_duration_shows_its_unit(self):
        result = field_row('Time', b'\x1e')

        assert (result['value'], result['display']) == ('30', '30 s')

    def test_a_number_has_no_unit_in_its_display(self):
        assert field_row('R12', b'\x0b')['display'] == '11'


class TestFloatValues:
    @pytest.mark.parametrize(('raw', 'value'), [
        (bytes([0x0c, 0x1a]), '21.0'), (bytes([0x00, 0x00]), '0.0'), (bytes([0x85, 0xda]), '-5.5'),
        (bytes([0x0f, 0xd0]), '40.0'), (bytes([0x80, 0x30]), '-20.0'),
    ])
    def test_a_two_byte_float_is_read_as_dpt_9(self, raw, value):
        result = field_row('DPT9', raw)

        assert (result['status'], result['value']) == ('decoded', value)
        assert result['encoding'] == 'DPT 9'
        assert (result['size'], result['size_in_bit']) == (2, 16)
        assert result['raw_hex'] == raw.hex()

    @pytest.mark.parametrize('raw', [bytes([0x14, 0xe2]), bytes([0x0f, 0xe9]), bytes([0x8b, 0xff])])
    def test_a_dpt_9_value_outside_the_limits_is_invalid(self, raw):
        result = field_row('DPT9', raw)

        assert result['status'] == 'invalid'
        assert result['value'] is None
        assert result['raw_value'] is not None
        assert translated(result['reason'])

    def test_the_dpt_9_marker_for_an_invalid_float_is_invalid(self):
        result = field_row('DPT9', bytes([0x7f, 0xff]))

        assert result['status'] == 'invalid'
        assert result['value'] is None
        assert 'raw_value' not in result
        assert translated(result['reason'])
        assert 'encoding' not in result

    @pytest.mark.parametrize(('number', 'value'), [(21.5, '21.5'), (0.0, '0.0'), (-1.25, '-1.25'),
                                                  (40.0, '40.0'), (-20.0, '-20.0')])
    def test_a_four_byte_float_is_read_as_ieee_single(self, number, value):
        result = field_row('IEEE', struct.pack('>f', number))

        assert (result['status'], result['value']) == ('decoded', value)
        assert result['encoding'] == 'IEEE-754 Single'
        assert (result['size'], result['size_in_bit']) == (4, 32)

    @pytest.mark.parametrize('number', [40.5, -20.5, float('nan'), float('inf'), float('-inf')])
    def test_an_ieee_value_outside_the_limits_or_not_finite_is_invalid(self, number):
        result = field_row('IEEE', struct.pack('>f', number))

        assert result['status'] == 'invalid'
        assert result['value'] is None
        assert result['raw_value'] is not None
        assert translated(result['reason'])

    def test_a_float_shows_its_value_as_display(self):
        assert field_row('IEEE', struct.pack('>f', 21.5))['display'] == '21.5'


class TestFieldLayout:
    @pytest.mark.parametrize(('kind', 'bit'), [
        ('U8', 1), ('U8', 7), ('U16', 1), ('U4', 5), ('U4', 7), ('U3', 6), ('U1', 8), ('U1', -1), ('U12', 0),
        ('E0', 0), ('E65', 0), ('E72', 0), ('DPT9', 1), ('IEEE', 4),
    ])
    def test_a_field_that_the_bit_layout_cannot_hold_stays_unknown(self, kind, bit):
        result = field_row(kind, b'\x00\x00\x00\x00', bit=bit)

        assert (result['status'], result['value']) == ('unknown', None)
        assert translated(result['reason'])
        assert result['memory_backed'] is True
        assert 'raw_hex' not in result

    @pytest.mark.parametrize(('kind', 'bit'), [('U8', 0), ('U4', 4), ('U3', 5), ('U1', 7), ('U2', 6)])
    def test_a_field_up_to_the_end_of_its_byte_is_read(self, kind, bit):
        assert field_row(kind, b'\x00', bit=bit)['status'] == 'decoded'

    def test_an_offset_below_zero_stays_unknown(self):
        app = product(stored(1, 'U8', -1))

        result = row(decode(app), 1)

        assert (result['status'], result['value']) == ('unknown', None)
        assert translated(result['reason'])

    @pytest.mark.parametrize(('offset', 'kind', 'status'), [
        (254, 'U16', 'decoded'), (255, 'U16', 'unknown'), (255, 'U8', 'decoded'), (256, 'U8', 'unknown'),
        (253, 'U24', 'decoded'), (254, 'U24', 'unknown'), (255, 'U1', 'decoded'), (256, 'U1', 'unknown'),
        (300, 'U1', 'unknown'), (248, 'U64', 'decoded'), (249, 'U64', 'unknown'),
    ])
    def test_the_field_must_lie_inside_the_memory_region_that_was_read(self, offset, kind, status):
        app = product(stored(1, kind, offset))

        result = row(decode(app), 1)

        assert result['status'] == status
        if status == 'unknown':
            assert (result['value'], translated(result['reason'])) == (None, True)
            assert 'raw_hex' not in result

    def test_a_field_at_the_start_of_the_region_is_read(self):
        assert field_row('U8', b'\x07', offset=0)['value'] == '7'

    def test_a_segment_that_was_not_read_leaves_its_parameters_unknown(self):
        second = '<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0200" Address="512" Size="16"/>'
        app = product(stored(1, 'U8', 0), stored(2, 'U8', 0, segment='M-0083_A-00B0-32-0B5E_AS-0200'),
                      code=f'<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Address="256" Size="256"/>{second}')

        report = decode(app, snapshot(image((0, b'\x05'))))

        assert row(report, 1)['value'] == '5'
        assert (row(report, 2)['status'], translated(row(report, 2)['reason'])) == ('unknown', True)
        assert report['unread_segments'] == ['M-0083_A-00B0-32-0B5E_AS-0200']
        assert report['coverage_complete'] is False


class TestUnions:
    @staticmethod
    def union_app(*members, size=16, offset=10, bit=0):
        xml, refs = union(1, size, *members, offset=offset, bit=bit)
        return product((xml, refs))

    def test_members_are_read_at_their_offset_inside_the_union(self):
        app = self.union_app((1, 'U8', 0, 0), (2, 'U8', 1, 0))

        report = decode(app, snapshot(image((10, b'\x11\x22'))))

        assert (row(report, 1)['value'], row(report, 2)['value']) == ('17', '34')
        assert (row(report, 1)['address'], row(report, 2)['address']) == (0x100 + 10, 0x100 + 11)

    def test_members_are_read_at_their_bit_offset_inside_the_union(self):
        app = self.union_app((1, 'U4', 0, 0), (2, 'U4', 0, 4), (3, 'U1', 1, 7))

        report = decode(app, snapshot(image((10, b'\xa5\x01'))))

        assert [row(report, n)['value'] for n in (1, 2, 3)] == ['10', '5', '1']
        assert [row(report, n)['bit_offset'] for n in (1, 2, 3)] == [0, 4, 7]

    def test_the_bit_offset_of_the_union_adds_to_the_one_of_the_member(self):
        app = self.union_app((1, 'U4', 0, 2), bit=2, size=8)

        result = row(decode(app, snapshot(image((10, b'\x0f')))), 1)

        assert (result['bit_offset'], result['value']) == (4, '15')

    @pytest.mark.parametrize(('kind', 'at', 'bit_at', 'status'), [
        ('U8', 1, 0, 'decoded'), ('U8', 2, 0, 'unknown'), ('U16', 0, 0, 'decoded'), ('U16', 1, 0, 'unknown'),
        ('U1', 1, 7, 'decoded'), ('U1', 2, 0, 'unknown'),
    ])
    def test_a_member_must_end_inside_the_union(self, kind, at, bit_at, status):
        app = self.union_app((1, kind, at, bit_at))

        result = row(decode(app, snapshot(image((10, b'\x00\x00\x00\x00')))), 1)

        assert result['status'] == status
        if status == 'unknown':
            assert translated(result['reason'])

    def test_a_member_with_its_own_memory_keeps_it(self):
        own = '<Memory CodeSegment="M-0083_A-00B0-32-0B5E_AS-0100" Offset="20" BitOffset="0"/>'
        xml = (f'<Union SizeInBit="16"><Memory CodeSegment="M-0083_A-00B0-32-0B5E_AS-0100" Offset="10" BitOffset="0"/>'
               f'{parameter(1, "U8", None, "", Offset=0, BitOffset=0)}{parameter(2, "U8", None, own)}</Union>')
        app = product((xml, reference(1) + reference(2)))

        report = decode(app, snapshot(image((10, b'\x01'), (20, b'\x09'))))

        assert (row(report, 1)['value'], row(report, 2)['value']) == ('1', '9')
        assert row(report, 2)['address'] == 0x100 + 20

    def test_a_parameter_outside_a_union_has_no_union_offsets(self):
        app = product(stored(1, 'U8', 5, Offset=3))

        assert row(decode(app, snapshot(image((5, b'\x07'), (8, b'\x09')))), 1)['value'] == '7'

    def test_a_parameter_outside_a_union_has_no_union_bit_offset(self):
        app = product(stored(1, 'U1', 0, BitOffset=3))

        assert row(decode(app, snapshot(image((0, b'\x80')))), 1)['value'] == '1'

    def test_a_union_without_a_size_holds_no_member(self):
        xml = (f'<Union>{memory(10)}{parameter(1, "U8", None, "", Offset=0, BitOffset=0)}</Union>', reference(1))

        result = row(decode(product(xml), snapshot(image((10, b'\x05')))), 1)

        assert (result['status'], result['value']) == ('unknown', None)

    def test_offsets_that_are_not_written_are_zero(self):
        memory_xml = f'<Memory CodeSegment="{SEGMENT}"/>'
        members = parameter(1, "U8", None, "") + parameter(2, "U1", None, "")
        xml = (f'<Union SizeInBit="16">{memory_xml}{members}</Union>', reference(1) + reference(2))

        report = decode(product(xml), snapshot(image((0, b'\x81'))))

        assert (row(report, 1)['value'], row(report, 1)['address']) == ('129', 0x100)
        assert (row(report, 2)['value'], row(report, 2)['bit_offset']) == ('1', 0)

    def test_the_bit_offset_is_added_to_the_size_when_the_member_is_checked_against_the_union(self):
        xml, refs = union(1, 15, (1, 'U4', 1, 4), offset=10)

        result = row(decode(product((xml, refs)), snapshot(image((10, b'\x00\x0f')))), 1)

        assert (result['status'], result['value']) == ('unknown', None)

    def test_parameters_in_a_wrapper_element_are_decoded(self):
        pair = stored(1, 'U8', 3)
        app = product((f'<Wrapper>{pair[0]}</Wrapper>', pair[1]))

        assert row(decode(app, snapshot(image((3, b'\x09')))), 1)['value'] == '9'

    def test_a_wrapper_inside_a_union_of_a_module_keeps_the_union_and_the_argument(self):
        wrapped = f'<Wrapper>{parameter(1, "U8", None, "", Offset=1, BitOffset=0)}</Wrapper>'
        parameter_xml = wrapped.replace(f'{APP}_P-1', f'{MD}_P-1')
        union_xml = (f'<Union SizeInBit="16"><Memory CodeSegment="{SEGMENT}" Offset="2" BitOffset="0" '
                     f'BaseOffset="{MD}_A-1"/>{parameter_xml}</Union>')
        static = (f'<Parameters>{union_xml}</Parameters><ParameterRefs>'
                  f'<ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        app = module_product(module_ref(**{'A-1': '16'}), static=static)

        result = module_row(decode(app, snapshot(image((19, b'\x2a')))))

        assert (result['status'], result['value'], result['address']) == ('decoded', '42', 0x100 + 19)

    def test_an_application_without_parameters_has_an_empty_report(self):
        report = decode(make_app(program=PROGRAM), snapshot(image()))

        assert (report['values'], report['parameters'], report['reference_count']) == ({}, [], 0)
        assert report['visible_parameters_complete'] is False


class TestUnreadableTypes:
    @pytest.mark.parametrize('kind', ['Color', 'Huge', 'Text'])
    def test_a_type_that_is_not_decoded_stays_unknown(self, kind):
        result = field_row(kind, b'\x01\x02\x03\x04')

        assert (result['status'], result['value']) == ('unknown', None)
        assert translated(result['reason'])
        assert result['memory_backed'] is True
        assert 'raw_hex' not in result

    def test_a_parameter_type_that_does_not_exist_stays_unknown(self):
        parameter_xml = ('<Parameter Id="M-0083_A-00B0-32-0B5E_P-1" ParameterType="M-0083_A-00B0-32-0B5E_PT-Gone">'
                         '<Memory CodeSegment="M-0083_A-00B0-32-0B5E_AS-0100" Offset="0" BitOffset="0"/></Parameter>')
        app = product((parameter_xml, '<ParameterRef Id="M-0083_A-00B0-32-0B5E_R-1" '
                                      'RefId="M-0083_A-00B0-32-0B5E_P-1"/>'))

        result = row(decode(app), 1)

        assert (result['status'], result['value'], translated(result['reason'])) == ('unknown', None, True)

    def test_a_type_with_two_definitions_stays_unknown(self):
        app = product(stored(1, 'U8', 0), kinds=('U8',))
        double = app.program.find('.//{*}ParameterType')
        double.append(double[0].__class__(double[0].tag, dict(double[0].attrib)))

        assert row(decode(app), 1)['status'] == 'unknown'

    def test_a_parameter_without_storage_has_no_supported_memory(self):
        app = product(free(1, 'E'))

        result = row(decode(app), 1)

        assert (result['status'], result['value'], result['memory_backed']) == ('unknown', None, False)
        assert translated(result['reason'])
        assert result['fixed_selector'] is False
        assert 'raw_hex' not in result

    def test_a_parameter_without_a_type_has_no_value_and_no_storage(self):
        app = product(free(1, 'None'))

        result = row(decode(app), 1)

        assert (result['status'], result['memory_backed'], result['fixed_selector']) == ('unknown', False, True)

    def test_a_typeless_parameter_with_memory_is_no_fixed_selector(self):
        assert field_row('None', b'\x00')['fixed_selector'] is False

    def test_a_reference_to_a_missing_parameter_refuses_the_reading(self):
        app = product(('', '<ParameterRef Id="M-0083_A-00B0-32-0B5E_R-1" RefId="gone"/>'))

        with refused():
            decode(app)


def text_report(*texts, kind='Text', width=8, decode_text=True):
    """The report of text parameters 1..n of `kind`, stored one after the other, `width` bytes each."""
    app = product(*(stored(n, kind, (n - 1) * width) for n in range(1, len(texts) + 1)))
    data = image(*(((n - 1) * width, raw) for n, raw in enumerate(texts, 1)))
    return decode(app, snapshot(data), decode_text=decode_text)


class TestTextValues:
    def test_text_ends_at_the_first_zero_byte(self):
        report = text_report(b'Hello\x00\x00\x00')

        result = row(report, 1)
        assert (result['status'], result['value'], result['display']) == ('decoded', 'Hello', 'Hello')
        assert result['encoding'] == 'ascii'
        assert result['reason'] is None
        assert result['raw_hex'] == b'Hello\x00\x00\x00'.hex()
        assert (result['size'], result['size_in_bit']) == (8, 64)
        assert report['values'] == {rid(1): 'Hello'}

    def test_a_text_that_fills_its_field_has_no_terminator(self):
        assert row(text_report(b'12345678'), 1)['value'] == '12345678'

    def test_bytes_behind_the_terminator_are_no_part_of_the_value(self):
        assert row(text_report(b'ab\x00\xff\xfe\x00cd'), 1)['value'] == 'ab'

    def test_an_empty_text_is_a_decoded_empty_value(self):
        result = row(text_report(b'\x00' * 8), 1)

        assert (result['status'], result['value'], result['encoding']) == ('decoded', '', 'ascii')

    def test_the_field_width_follows_the_declared_size(self):
        assert row(text_report(b'ab', kind='Text16', width=2), 1)['value'] == 'ab'

    def test_a_text_is_decoded_only_on_request(self):
        report = text_report(b'Hello\x00\x00\x00', decode_text=False)

        result = row(report, 1)
        assert (result['status'], result['value']) == ('unknown', None)
        assert translated(result['reason'])
        assert report['values'] == {}

    def test_the_text_information_does_not_stay_in_the_row(self):
        assert 'text_info' not in row(text_report(b'abc'), 1)

    def test_a_text_is_stored_at_its_address(self):
        assert row(text_report(b'a', b'b'), 2)['address'] == 0x100 + 8


class TestTextEncoding:
    def test_plain_ascii_is_read_as_ascii(self):
        assert row(text_report(b'abc', b'xyz'), 2)['encoding'] == 'ascii'

    def test_bytes_that_only_iso_8859_1_reads_give_that_encoding(self):
        result = row(text_report(b'Gr\xfc\xdf'), 1)

        assert (result['status'], result['value'], result['encoding']) == ('decoded', 'Grüß', 'iso-8859-1')

    def test_bytes_that_only_utf_8_reads_give_that_encoding(self):
        result = row(text_report(b'a\xf0\x9f\x98\x80'), 1)

        assert (result['status'], result['value'], result['encoding']) == ('decoded', 'a😀', 'utf-8')

    def test_one_encoding_covers_every_text_of_the_reading(self):
        report = text_report(b'abc', b'Gr\xfc\xdf')

        assert [row(report, n)['encoding'] for n in (1, 2)] == ['iso-8859-1', 'iso-8859-1']
        assert [row(report, n)['value'] for n in (1, 2)] == ['abc', 'Grüß']

    def test_bytes_that_both_utf_8_and_iso_8859_1_read_are_ambiguous(self):
        result = row(text_report(b'Gr\xc3\xbc'), 1)

        assert (result['status'], result['value']) == ('invalid', None)
        assert result['raw_value'] == (b'Gr\xc3\xbc' + bytes(4)).hex()
        assert translated(result['reason'])

    def test_bytes_that_no_encoding_reads_have_another_reason_than_ambiguous_ones(self):
        nothing = row(text_report(b'\xc3\x28\x9f'), 1)
        ambiguous = row(text_report(b'Gr\xc3\xbc'), 1)

        assert (nothing['status'], nothing['value']) == ('invalid', None)
        assert translated(nothing['reason'])
        assert nothing['reason'] != ambiguous['reason']

    def test_a_control_character_is_no_text(self):
        assert row(text_report(b'a\x07b'), 1)['status'] == 'invalid'

    def test_one_undecodable_text_makes_the_shared_verdict_fail_for_the_others_with_non_ascii(self):
        report = text_report(b'Gr\xfc\xdf', b'\xc3\x28\x9f')

        assert [row(report, n)['status'] for n in (1, 2)] == ['invalid', 'invalid']

    def test_a_text_that_misses_its_pattern_is_invalid_with_its_own_reason(self):
        pattern = row(text_report(b'12ab', kind='Digits', width=4), 1)
        ambiguous = row(text_report(b'Gr\xc3\xbc'), 1)

        assert (pattern['status'], pattern['value']) == ('invalid', None)
        assert pattern['raw_value'] == b'12ab'.hex()
        assert translated(pattern['reason'])
        assert pattern['reason'] != ambiguous['reason']

    def test_the_pattern_of_the_type_selects_the_encoding_of_the_reading(self):
        result = row(text_report(b'\xc3\xbc', kind='Umlaut', width=4), 1)

        assert (result['status'], result['value'], result['encoding']) == ('decoded', 'ü', 'utf-8')

    def test_a_text_field_may_be_longer_than_eight_bytes(self):
        result = row(text_report(b'Hello world', kind='Text128', width=16), 1)

        assert (result['status'], result['value'], result['size']) == ('decoded', 'Hello world', 16)

    def test_a_text_that_fits_its_pattern_is_decoded(self):
        assert row(text_report(b'1234', kind='Digits', width=4), 1)['value'] == '1234'

    def test_the_reasons_of_the_failures_differ_from_each_other(self):
        reasons = {
            row(text_report(b'12ab', kind='Digits', width=4), 1)['reason'],
            row(text_report(b'\xc3\x28\x9f'), 1)['reason'],
            row(text_report(b'Gr\xc3\xbc'), 1)['reason'],
        }

        assert len(reasons) == 3


def without(reading, *names):
    return {k: v for k, v in reading.items() if k not in names}


def with_audit(*rows, keep=True):
    """A change of the reading: the read log gets `rows` (behind its own reads if `keep`)."""
    return lambda s: {**s, 'audit': [*(s['audit'] if keep else []), *rows]}


def read(start, count, kind='MemoryRead'):
    return {'type': kind, 'address': start, 'count': count}


def refuse(change, app=None, **options):
    """The default reading, changed by `change`, must be refused with a translated text."""
    app = app or product(stored(1, 'U8', 0))
    with refused(decoding.SnapshotError):
        decode(app, change(snapshot(image((0, b'\x05')))), **options)


def param(change, name):
    return pytest.param(change, id=name)


class TestIdentityChecks:
    @pytest.mark.parametrize(('program', 'number', 'version'), [
        ('', -1, -1), ('ApplicationNumber="176"', 176, -1), ('ApplicationVersion="50"', -1, 50)])
    def test_a_product_without_number_or_version_expects_minus_one(self, program, number, version):
        app = product(stored(1, 'U8', 0), program=program)
        reading = snapshot(image((0, b'\x05')), program={'manufacturer': 0x83, 'number': number, 'version': version})

        assert decode(app, reading)['values'] == {rid(1): '5'}

    @pytest.mark.parametrize('program', [{'manufacturer': 0x83, 'number': 0, 'version': -1},
                                         {'manufacturer': 0x83, 'number': -1, 'version': 0}])
    def test_a_product_without_number_or_version_matches_no_real_one(self, program):
        refuse(lambda s: {**s, 'program': program}, product(stored(1, 'U8', 0), program=''))

    def test_a_correct_reading_is_accepted(self):
        report = decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05'))))

        assert report['values'] == {rid(1): '5'}

    @pytest.mark.parametrize('change', [
        param(lambda s: {**s, 'address': '9.9.9'}, 'other address'),
        param(lambda s: without(s, 'address'), 'no address'),
        param(lambda s: {**s, 'application': 'M-0083_A-OTHER'}, 'other application'),
        param(lambda s: without(s, 'application'), 'no application'),
        param(lambda s: {**s, 'source_sha256': 'cd' * 32}, 'other product file'),
        param(lambda s: without(s, 'source_sha256'), 'no product hash'),
        param(lambda s: {**s, 'complete': False}, 'incomplete'),
        param(lambda s: {**s, 'complete': 'yes'}, 'complete is no truth value'),
        param(lambda s: without(s, 'complete'), 'no complete flag'),
        param(lambda s: {**s, 'written': True}, 'written'),
        param(lambda s: {**s, 'written': 0}, 'written is no truth value'),
        param(lambda s: without(s, 'written'), 'no written flag'),
        param(lambda s: [s], 'no object'),
    ])
    def test_a_reading_of_another_device_product_or_kind_is_refused(self, change):
        refuse(change)

    @pytest.mark.parametrize('change', [
        param(lambda s: {**s, 'program': {**s['program'], 'manufacturer': 0x84}}, 'other manufacturer'),
        param(lambda s: {**s, 'program': {**s['program'], 'number': 177}}, 'other number'),
        param(lambda s: {**s, 'program': {**s['program'], 'version': 51}}, 'other version'),
        param(lambda s: without(s, 'program'), 'no program'),
        param(lambda s: {**s, 'mask': '0x0021'}, 'other mask'),
        param(lambda s: {**s, 'mask': 0x20}, 'mask is no text'),
        param(lambda s: without(s, 'mask'), 'no mask'),
    ])
    def test_a_device_with_another_program_or_mask_is_refused(self, change):
        refuse(change)

    @pytest.mark.parametrize('mask', ['0x0020', '0X0020'])
    def test_the_mask_may_be_written_in_either_case(self, mask):
        report = decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05')), mask=mask))

        assert report['values'] == {rid(1): '5'}

    def test_the_hex_digits_of_the_mask_may_be_written_in_either_case(self):
        app = product(stored(1, 'U8', 0), mask='MV-07B0')

        report = decode(app, snapshot(image((0, b'\x05')), mask='0X07b0', application_load_state_before='01'))

        assert report['values'] == {rid(1): '5'}

    def test_a_product_without_a_mask_version_is_refused(self):
        app = product(stored(1, 'U8', 0), mask='MV-ZZZZ')

        with pytest.raises(decoding.SnapshotError):
            decode(app, snapshot(image()))

    @pytest.mark.parametrize('change', [
        param(lambda s: {**s, 'finished': ''}, 'empty time'),
        param(lambda s: {**s, 'finished': 5}, 'time is no text'),
        param(lambda s: without(s, 'finished'), 'no time'),
        param(lambda s: {**s, 'finished': '2026-01-01T00:00:00'}, 'no time zone'),
        param(lambda s: {**s, 'finished': 'yesterday'}, 'no date'),
    ])
    def test_the_time_of_the_reading_needs_a_zone(self, change):
        refuse(change)

    @pytest.mark.parametrize(('finished', 'source'), [
        ('2026-01-01T00:00:00', 'The time of the reading needs a time zone.'),
        ('yesterday', 'Invalid time of the reading.'),
    ], ids=['no time zone', 'no date'])
    def test_the_refusal_of_the_time_names_what_is_wrong(self, finished, source):
        with refused(decoding.SnapshotError) as caught:
            decode(product(stored(1, 'U8', 0)), snapshot(image(), finished=finished))

        assert caught.value.args[0].source == source

    @pytest.mark.parametrize('finished', ['2026-01-01T00:00:00+00:00', '2026-06-01T12:30:00-05:00',
                                          '2026-01-01T00:00:00Z'])
    def test_a_time_with_a_zone_is_accepted_and_reported(self, finished):
        report = decode(product(stored(1, 'U8', 0)), snapshot(image(), finished=finished))

        assert report['captured_at'] == finished


class TestReadLog:
    @pytest.mark.parametrize('change', [
        param(lambda s: without(s, 'audit'), 'no log'),
        param(lambda s: {**s, 'audit': []}, 'empty log'),
        param(lambda s: {**s, 'audit': 'MemoryRead'}, 'log is no list'),
        param(with_audit('MemoryRead'), 'row is no object'),
        param(with_audit({'type': 'MemoryWrite', 'address': 0, 'count': 1}), 'a write'),
        param(with_audit({'type': 'PropertyValueWrite'}), 'a property write'),
        param(with_audit({'address': 0}), 'a row without type'),
        param(with_audit({'type': 'AuthorizeRequest', 'key': 1}), 'a key other than the free one'),
        param(with_audit({'type': 'AuthorizeRequest'}), 'an authorization without a key'),
    ])
    def test_a_log_without_pure_reads_is_refused(self, change):
        refuse(change)

    @pytest.mark.parametrize('row_', [
        {'type': 'DeviceDescriptorRead'}, {'type': 'PropertyValueRead', 'object_index': 0, 'property_id': 1},
        {'type': 'PropertyDescriptionRead'}, {'type': 'AuthorizeRequest', 'key': 0xFFFFFFFF},
    ])
    def test_other_read_requests_are_allowed(self, row_):
        report = decode(product(stored(1, 'U8', 0)), snapshot(image(), audit=[*reads(), row_]))

        assert report['decoded_count'] == 1

    @pytest.mark.parametrize('change', [
        param(with_audit(read(0, 0)), 'no bytes'),
        param(with_audit(read(0, 64)), 'more bytes than a read holds'),
        param(with_audit(read(-1, 1)), 'start below zero'),
        param(with_audit(read(65536, 1)), 'start behind the address space'),
        param(with_audit(read(65500, 40)), 'end behind the address space'),
        param(with_audit(read(True, 1)), 'start is a truth value'),
        param(with_audit(read(0, True)), 'count is a truth value'),
        param(with_audit(read(1.0, 1)), 'start is a float'),
        param(with_audit(read(0, 1.0)), 'count is a float'),
        param(with_audit(read('0', 1)), 'start is text'),
        param(with_audit({'type': 'MemoryRead', 'count': 1}), 'no start'),
        param(with_audit({'type': 'MemoryRead', 'address': 0}), 'no count'),
        param(with_audit(read(0, 251, 'MemoryExtendedRead')), 'extended read of 251 bytes'),
        param(with_audit(read(0, 0, 'MemoryExtendedRead')), 'extended read without bytes'),
        param(with_audit(read(0x1000000, 1, 'MemoryExtendedRead')), 'extended start behind the address space'),
        param(with_audit(read(0xFFFFFF, 2, 'MemoryExtendedRead')), 'extended end behind the address space'),
        param(with_audit(read(-1, 1, 'MemoryExtendedRead')), 'extended start below zero'),
    ])
    def test_a_memory_read_outside_the_limits_of_its_service_is_refused(self, change):
        refuse(change)

    @pytest.mark.parametrize('row_', [
        read(0, 1), read(0, 63), read(65535, 1), read(65473, 63), read(0, 250, 'MemoryExtendedRead'),
        read(0xFFFFFF, 1, 'MemoryExtendedRead'), read(0x1000000 - 250, 250, 'MemoryExtendedRead'),
        read(0x10000, 100, 'MemoryExtendedRead'),
    ])
    def test_a_memory_read_up_to_the_limits_is_allowed(self, row_):
        report = decode(product(stored(1, 'U8', 0)), snapshot(image(), audit=[*reads(), row_]))

        assert report['decoded_count'] == 1

    def test_the_log_may_hold_an_extended_read_that_covers_the_segment(self):
        audit = [read(0x100, 250, 'MemoryExtendedRead'), read(0x100 + 250, 6, 'MemoryExtendedRead')]

        report = decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05')), audit=audit))

        assert report['values'] == {rid(1): '5'}


def segment_change(**record):
    """A change of the reading: the first memory region record gets other values."""
    return lambda s: {**s, 'segments': [{**s['segments'][0], **record}]}


def short_data():
    data = image()[:-1]
    return segment_change(data_hex=data.hex(), sha256=hashlib.sha256(data).hexdigest())


class TestMemoryRegions:
    @pytest.mark.parametrize('change', [
        param(lambda s: without(s, 'segments'), 'no regions'),
        param(segment_change(id='unknown'), 'unknown region'),
        param(lambda s: {**s, 'segments': [{k: v for k, v in s['segments'][0].items() if k != 'id'}]}, 'no id'),
        param(lambda s: {**s, 'segments': [s['segments'][0], s['segments'][0]]}, 'duplicate region'),
        param(segment_change(size=255), 'other size'),
        param(lambda s: {**s, 'segments': [{k: v for k, v in s['segments'][0].items() if k != 'size'}]}, 'no size'),
        param(segment_change(address=0x101), 'other address'),
        param(lambda s: {**s, 'segments': [{k: v for k, v in s['segments'][0].items() if k != 'address'}]},
              'no address'),
        param(segment_change(data_hex='zz'), 'data is no hex'),
        param(segment_change(data_hex=None), 'data is none'),
        param(segment_change(data_hex=5), 'data is a number'),
        param(lambda s: {**s, 'segments': [{k: v for k, v in s['segments'][0].items() if k != 'data_hex'}]},
              'no data'),
        param(short_data(), 'data shorter than the region'),
        param(segment_change(sha256='00' * 32), 'other checksum'),
        param(lambda s: {**s, 'segments': [{k: v for k, v in s['segments'][0].items() if k != 'sha256'}]},
              'no checksum'),
        param(lambda s: {**s, 'audit': reads(0x100, 255)}, 'last byte not read'),
        param(lambda s: {**s, 'audit': reads(0x101, 255)}, 'first byte not read'),
        param(lambda s: {**s, 'audit': [*reads(0x100, 0x50), *reads(0x151, 0xAF)]}, 'gap in the reads'),
        param(lambda s: {**s, 'audit': reads(0x80, 0x80)}, 'reads end where the region starts'),
        param(lambda s: {**s, 'audit': [{'type': 'DeviceDescriptorRead'}]}, 'no memory reads'),
    ])
    def test_a_region_that_does_not_match_the_product_or_the_log_is_refused(self, change):
        refuse(change)

    @pytest.mark.parametrize(('name', 'audit'), [
        ('reversed reads', lambda: list(reversed(reads(0xF0, 0x120)))),
        ('reads around the region', lambda: [*reads(0x100, 0x100), read(0x300, 10), read(0x10, 10)]),
        ('reads that end at the start', lambda: [*reads(0x80, 0x80), *reads(0x100, 0x100)]),
        ('overlapping reads', lambda: [read(0x100, 63), read(0x120, 63), *reads(0x150, 0xB0)]),
        ('a read inside another', lambda: [*reads(0x100, 0x100), read(0x120, 10)]),
        ('a single big extended read', lambda: [read(0x100, 250, 'MemoryExtendedRead'),
                                                read(0x1F0, 16, 'MemoryExtendedRead')]),
    ], ids=lambda value: value if isinstance(value, str) else '')
    def test_reads_that_cover_the_region_without_a_gap_are_enough(self, name, audit):
        report = decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05')), audit=audit()))

        assert report['values'] == {rid(1): '5'}

    @pytest.mark.parametrize('segments', ['x', None, ['x']], ids=['text', 'none', 'text as region'])
    def test_regions_of_the_wrong_shape_are_refused_as_a_snapshot_error(self, segments):
        with refused(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0)), snapshot(segments=segments))

    @pytest.mark.parametrize(('code', 'size'), [
        ('<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Address="256" Size="0"/>', 0),
        ('<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Address="256" Size="65537"/>', 65537),
        ('<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Address="16777216" Size="1"/>', 1),
        ('<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Address="16777215" Size="2"/>', 2),
        ('<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Size="1"/>', 1),
        ('<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Address="-5" Size="1"/>', 1),
        ('<AbsoluteSegment Id="M-0083_A-00B0-32-0B5E_AS-0100" Address="256"/>', 1),
    ])
    def test_a_region_with_impossible_bounds_is_refused(self, code, size):
        app = product(stored(1, 'U8', 0), code=code)
        record = {'id': SEGMENT, 'kind': 'absolute', 'address': 256, 'size': size, 'data_hex': '00' * size,
                  'sha256': hashlib.sha256(bytes(size)).hexdigest()}
        audit = [read(0x100, 1), read(0xFFFFFF, 1, 'MemoryExtendedRead')]

        with refused(decoding.SnapshotError):
            decode(app, snapshot(audit=audit, segments=[record]))

    @pytest.mark.parametrize(('start', 'size', 'kind'), [
        (0, 65536, 'MemoryRead'), (0xFFFFFF, 1, 'MemoryExtendedRead'), (0, 1, 'MemoryRead'),
        (0xFFFF00, 256, 'MemoryExtendedRead'),
    ])
    def test_a_region_up_to_the_limits_of_the_address_space_is_read(self, start, size, kind):
        code = f'<AbsoluteSegment Id="{SEGMENT}" Address="{start}" Size="{size}"/>'
        data = image((0, b'\x07'), size=size)
        step = 63 if kind == 'MemoryRead' else 250
        audit = [read(a, min(step, start + size - a), kind) for a in range(start, start + size, step)]
        reading = snapshot(audit=audit, segments=[segment_record(data, start=start)])

        report = decode(product(stored(1, 'U8', 0), code=code), reading)

        assert report['values'] == {rid(1): '7'}
        assert row(report, 1)['address'] == start

    def test_a_region_of_65537_bytes_is_too_big_even_when_the_reads_cover_it(self):
        size = 65537
        code = f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="{size}"/>'
        audit = [read(a, min(250, 256 + size - a), 'MemoryExtendedRead') for a in range(256, 256 + size, 250)]
        reading = snapshot(audit=audit, segments=[segment_record(image(size=size))])

        with refused(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0), code=code), reading)

    def test_a_declaration_that_is_no_segment_is_no_region(self):
        code = f'<Segment Id="{SEGMENT}" Address="256" Size="256"/>'

        with refused(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0), code=code), snapshot(image()))

    def test_a_product_without_code_has_no_regions(self):
        app = product(stored(1, 'U8', 0), code='')

        report = decode(app, snapshot())

        assert row(report, 1)['status'] == 'unknown'

    def test_a_reading_without_regions_decodes_nothing(self):
        report = decode(product(stored(1, 'U8', 0)), snapshot())

        assert report['values'] == {}
        assert report['unread_segments'] == [SEGMENT]
        assert report['coverage_complete'] is False


class TestEvidenceChecks:
    """The checks that decoding hands to the evidence modules. Their refusals reach the user translated."""

    @pytest.mark.parametrize('change', [
        param(lambda s: {**s, 'application_load_state_before': '00'}, 'not loaded before'),
        param(lambda s: {**s, 'application_load_state_after': '00'}, 'not loaded after'),
        param(lambda s: without(s, 'application_load_state_before'), 'no load state'),
        param(lambda s: {**s, 'mask_family': 'system7'}, 'other mask family'),
        param(lambda s: {**s, 'application_state_evidence': {'resource': 'x', 'before': '01', 'after': '01'}},
              'family evidence beside the load state'),
    ])
    def test_a_state_that_does_not_prove_a_loaded_application_is_refused(self, change):
        with refused(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0)), change(snapshot(image())))

    def test_a_function_property_query_other_than_the_security_state_is_refused(self):
        audit = [*reads(), {'type': 'FunctionPropertyExtStateRead', 'property_id': 1}]

        with refused(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0)), snapshot(image(), audit=audit))

    def test_a_security_state_needs_a_secure_capable_product(self):
        reading = snapshot(image(), audit=[*reads(), SECURITY_QUERY], security_mode=SECURITY_OFF)

        with refused(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0)), reading)

    def test_a_security_state_of_a_secure_capable_product_is_accepted(self):
        reading = snapshot(image((0, b'\x05')), audit=[*reads(), SECURITY_QUERY], security_mode=SECURITY_OFF)
        app = product(stored(1, 'U8', 0), program=f'{PROGRAM} IsSecureEnabled="true"')

        assert decode(app, reading)['values'] == {rid(1): '5'}

    def test_a_security_state_that_the_reply_does_not_explain_is_refused(self):
        reading = snapshot(image(), audit=[*reads(), SECURITY_QUERY],
                           security_mode={**SECURITY_OFF, 'state': 'on'})
        app = product(stored(1, 'U8', 0), program=f'{PROGRAM} IsSecureEnabled="true"')

        with refused(decoding.SnapshotError):
            decode(app, reading)

    @pytest.mark.parametrize('change', [
        param(lambda s: {**s, 'tables': {'address_location': 0x117}}, 'address table elsewhere'),
        param(lambda s: {**s, 'tables': {'association_location': 0x151}}, 'association table elsewhere'),
        param(lambda s: {**s, 'layout_validation': {'mode': 'other'}}, 'layout proof of another kind'),
        param(lambda s: {**s, 'layout_validation': {'mode': 'mcb_crc16'}}, 'layout proof without tables'),
    ])
    def test_a_layout_that_the_mcb_evidence_does_not_prove_is_refused(self, change):
        with refused(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0)), change(snapshot(image())))

    @pytest.mark.parametrize('tables', [
        {}, {'address_location': 0x116}, {'association_location': 0x150},
        {'address_location': 0x116, 'association_location': 0x150}, {'address_location': None}])
    def test_tables_where_the_product_puts_them_need_no_evidence(self, tables):
        report = decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05')), tables=dict(tables)))

        assert report['values'] == {rid(1): '5'}

    def test_a_layout_proof_of_none_is_no_proof_that_is_checked(self):
        reading = snapshot(image((0, b'\x05')), layout_validation=None)

        assert decode(product(stored(1, 'U8', 0)), reading)['values'] == {rid(1): '5'}

    def test_moved_tables_in_the_device_bounds_need_no_mcb_evidence(self, monkeypatch):
        monkeypatch.setattr(decoding, 'device_located', lambda app, reading: True)
        reading = snapshot(image((0, b'\x05')), tables={'address_location': 0x117})

        assert decode(product(stored(1, 'U8', 0)), reading)['values'] == {rid(1): '5'}

    def test_the_mcb_evidence_is_checked_when_the_device_has_no_say_about_moved_tables(self, monkeypatch):
        calls = []
        monkeypatch.setattr(decoding, 'validate_mcb_evidence', lambda app, reading: calls.append(reading) or {})
        reading = snapshot(image((0, b'\x05')), tables={'address_location': 0x117})

        decode(product(stored(1, 'U8', 0)), reading)

        assert len(calls) == 1

    @pytest.mark.parametrize(('key', 'check'), [
        ('resource_properties', 'validated_identity_properties'),
        ('reference_properties', 'validated_reference_properties'),
        ('write_properties', 'validated_write_properties'),
        ('write_read_errors', 'validated_write_properties'),
    ])
    def test_stored_property_records_go_to_the_evidence_module_with_the_product_and_the_reading(self, monkeypatch, key,
                                                                                                check):
        calls = {name: [] for name in ('validated_identity_properties', 'validated_reference_properties',
                                       'validated_write_properties')}
        for name, seen in calls.items():
            monkeypatch.setattr(evidence, name, lambda app, reading, seen=seen: seen.append((app, reading)))
        app, reading = product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05')), **resolved(), **{key: [{'x': 1}]})

        decode(app, reading)

        assert [(a is app, r is reading) for a, r in calls[check]] == [(True, True)]
        assert sum(len(seen) for seen in calls.values()) == 1

    @pytest.mark.parametrize('empty', [None, [], {}])
    @pytest.mark.parametrize('key', ['resource_properties', 'reference_properties', 'write_properties',
                                     'write_read_errors'])
    def test_empty_property_records_are_not_checked(self, monkeypatch, key, empty):
        def fail(app, reading):
            raise ValueError('asked')
        for name in ('validated_identity_properties', 'validated_reference_properties', 'validated_write_properties'):
            monkeypatch.setattr(evidence, name, fail)

        report = decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05')), **{key: empty}))

        assert report['values'] == {rid(1): '5'}

    @pytest.mark.parametrize('error', [ValueError('x'), KeyError('x'), TypeError('x')])
    def test_a_failing_property_check_refuses_the_reading(self, monkeypatch, error):
        def fail(app, reading):
            raise error
        monkeypatch.setattr(evidence, 'validated_write_properties', fail)

        with pytest.raises(decoding.SnapshotError):
            decode(product(stored(1, 'U8', 0)), snapshot(image(), write_properties=[{'x': 1}]))

    def test_the_device_is_asked_about_the_product_and_the_reading_when_tables_moved(self, monkeypatch):
        calls = []
        monkeypatch.setattr(decoding, 'device_located', lambda app, reading: calls.append((app, reading)) or True)
        app, reading = product(stored(1, 'U8', 0)), snapshot(image(), tables={'address_location': 0x117})

        decode(app, reading)

        assert [(a is app, r is reading) for a, r in calls] == [(True, True)]

    def test_the_mcb_evidence_is_not_asked_for_when_nothing_moved(self, monkeypatch):
        def fail(app, reading):
            raise ValueError('asked')
        monkeypatch.setattr(decoding, 'validate_mcb_evidence', fail)

        report = decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05'))))

        assert report['values'] == {rid(1): '5'}


class TestMemoryLayoutCheck:
    @pytest.mark.parametrize('tables', [{}, {'address_location': 0x116}, {'association_location': 0x150},
                                        {'address_location': 0x116, 'association_location': 0x150, 'x': 1}])
    def test_tables_at_the_product_addresses_are_accepted(self, tables):
        decoding.validate_memory_layout(product(), dict(tables))

    @pytest.mark.parametrize('tables', [{'address_location': 0x115}, {'address_location': 0x117},
                                        {'association_location': 0x151}, {'association_location': 0x14F},
                                        {'address_location': 0x116, 'association_location': 0x200}])
    def test_a_table_at_another_address_is_refused(self, tables):
        with refused(decoding.SnapshotError):
            decoding.validate_memory_layout(product(), dict(tables))


def read_property(data, *, offset=0, kind='U8', bit=0, **record):
    """The row of one parameter that sits in property 52 of object 3, of which the reading holds `data`."""
    app = product(held(1, kind, 3, 52, offset, bit))
    return row(decode(app, with_properties(property_record(3, 52, data, **record))), 1)


class TestPropertyValues:
    def test_the_value_is_read_from_the_property_bytes(self):
        result = read_property(b'\x0a\x0b\x0c', offset=2)

        assert (result['status'], result['value']) == ('decoded', '12')
        assert (result['object_index'], result['property_id'], result['property_offset']) == (3, 52, 2)
        assert result['raw_hex'] == '0c'
        assert (result['size'], result['size_in_bit'], result['bit_offset']) == (1, 8, 0)
        assert 'address' not in result and 'code_segment' not in result
        assert result['reason'] is None

    @pytest.mark.parametrize(('kind', 'offset', 'bit', 'data', 'value'), [
        ('U16', 1, 0, b'\x00\x01\x02', '258'), ('U4', 0, 4, b'\xa7', '7'), ('S8', 1, 0, b'\x00\xfe', '-2'),
        ('E', 0, 0, b'\x02', '2'), ('DPT9', 0, 0, bytes([0x0c, 0x1a]), '21.0'),
    ])
    def test_every_scalar_kind_is_read_from_a_property(self, kind, offset, bit, data, value):
        assert read_property(data, offset=offset, kind=kind, bit=bit)['value'] == value

    @pytest.mark.parametrize(('offset', 'kind', 'status'), [
        (2, 'U8', 'decoded'), (3, 'U8', 'unknown'), (1, 'U16', 'decoded'), (2, 'U16', 'unknown'),
    ])
    def test_the_field_must_lie_inside_the_property_value(self, offset, kind, status):
        result = read_property(b'\x01\x02\x03', offset=offset, kind=kind)

        assert result['status'] == status
        if status == 'unknown':
            assert (result['value'], translated(result['reason'])) == (None, True)

    @pytest.mark.parametrize('attributes', ['PropertyId="52"', 'ObjectIndex="3"', ''])
    def test_a_property_element_without_its_numbers_matches_no_captured_property(self, attributes):
        inner = f'<Property {attributes} Offset="0" BitOffset="0"/>'
        app = product((parameter(1, 'U8', None, inner), reference(1)))

        result = row(decode(app, with_properties(property_record(3, 52, b'\x01'))), 1)

        assert (result['status'], result['value']) == ('unknown', None)

    def test_a_property_that_was_not_captured_leaves_its_parameter_unknown(self):
        app = product(held(1, 'U8', 4, 52))

        result = row(decode(app, with_properties(property_record(3, 52, b'\x01'))), 1)

        assert (result['status'], result['value'], translated(result['reason'])) == ('unknown', None, True)
        assert result['memory_backed'] is True

    def test_another_property_of_the_same_object_is_not_the_one_asked_for(self):
        app = product(held(1, 'U8', 3, 53))

        result = row(decode(app, with_properties(property_record(3, 52, b'\x01'))), 1)

        assert result['status'] == 'unknown'

    def test_a_property_without_bytes_has_no_field(self):
        result = read_property(b'', count=0)

        assert (result['status'], result['value']) == ('unknown', None)

    def test_members_of_a_union_in_a_property_follow_their_offsets(self):
        union_xml = ('<Union SizeInBit="16"><Property ObjectIndex="3" PropertyId="52" Offset="1" BitOffset="0"/>'
                     f'{parameter(1, "U8", None, "", Offset=0, BitOffset=0)}'
                     f'{parameter(2, "U8", None, "", Offset=1, BitOffset=0)}</Union>')
        app = product((union_xml, reference(1) + reference(2)))

        report = decode(app, with_properties(property_record(3, 52, b'\x01\x02\x03')))

        assert (row(report, 1)['value'], row(report, 2)['value']) == ('2', '3')
        assert (row(report, 1)['property_offset'], row(report, 2)['property_offset']) == (1, 2)

    def test_properties_need_no_memory_region(self):
        report = decode(product(held(1, 'U8', 3, 52)), with_properties(property_record(3, 52, b'\x01')))

        assert report['unread_segments'] == []
        assert report['coverage_complete'] is True
        assert report['visible_parameters_complete'] is True


class TestPropertyEvidence:
    DATA = b'\x01\x02\x03'

    def attempt(self, record=None, **overrides):
        app = product(held(1, 'U8', 3, 52))
        reading = with_properties(record or property_record(3, 52, self.DATA), **overrides)
        return decode(app, reading)

    def test_a_property_that_the_log_covers_is_accepted(self):
        assert self.attempt()['values'] == {rid(1): '1'}

    @pytest.mark.parametrize('overrides', [
        {'object_resolution': None}, {'object_resolution': 'io_list'}, {'object_types': []},
        {'object_types': [[3, 2]]},
    ])
    def test_a_reading_without_a_proven_object_resolution_is_refused(self, overrides):
        with refused(decoding.SnapshotError):
            self.attempt(**overrides)

    def test_a_reading_without_object_resolution_key_is_refused(self):
        reading = without(with_properties(property_record(3, 52, self.DATA)), 'object_resolution')

        with refused(decoding.SnapshotError):
            decode(product(held(1, 'U8', 3, 52)), reading)

    @pytest.mark.parametrize('record', [
        {**property_record(3, 52, DATA), 'object_index': 4}, {**property_record(3, 52, DATA), 'object_index': None},
        {**property_record(3, 52, DATA), 'object_reference': '3'},
    ])
    def test_a_property_read_at_another_index_than_the_resolution_gives_is_refused(self, record):
        with refused(decoding.SnapshotError):
            self.attempt(record)

    def test_a_property_that_appears_twice_is_refused(self):
        record = property_record(3, 52, self.DATA)
        reading = with_properties(record, record)

        with refused(decoding.SnapshotError):
            decode(product(held(1, 'U8', 3, 52)), reading)

    def test_the_same_property_number_of_two_objects_is_no_duplicate(self):
        app = product(held(1, 'U8', 3, 52), held(2, 'U8', 2, 52))

        report = decode(app, with_properties(property_record(3, 52, b'\x01'), property_record(2, 52, b'\x02')))

        assert report['values'] == {rid(1): '1', rid(2): '2'}

    @pytest.mark.parametrize('record', [
        {**property_record(3, 52, DATA), 'sha256': '00' * 32}, {**property_record(3, 52, DATA), 'sha256': None},
        {**property_record(3, 52, DATA), 'data_hex': '010203' + '04'},
    ])
    def test_a_property_that_does_not_match_its_checksum_is_refused(self, record):
        with refused(decoding.SnapshotError):
            self.attempt(record, reads_of=[property_read(3, 52, 3)])

    @pytest.mark.parametrize('count', [None, '3', 3.0, True, -1, 4096, 2 ** 40])
    def test_a_count_that_is_no_number_in_range_is_refused(self, count):
        record = {**property_record(3, 52, self.DATA), 'count': count}

        with refused(decoding.SnapshotError):
            self.attempt(record, reads_of=[property_read(3, 52, 3)])

    def test_a_read_without_a_count_covers_no_element(self):
        read_row = {'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 52, 'start_index': 1}

        with refused(decoding.SnapshotError):
            self.attempt(property_record(3, 52, b'\x01'), reads_of=[read_row])

    def test_a_count_of_4096_is_one_too_many(self):
        with refused(decoding.SnapshotError):
            self.attempt(property_record(3, 52, bytes(4096), count=4096), reads_of=[property_read(3, 52, 4096)])

    def test_a_property_without_data_and_without_elements_is_accepted(self):
        record = {k: v for k, v in property_record(3, 52, b'').items() if k != 'data_hex'}

        report = self.attempt(record, reads_of=[])

        assert report['reference_count'] == 1

    def test_a_count_that_does_not_divide_the_data_is_refused(self):
        with refused(decoding.SnapshotError):
            self.attempt(property_record(3, 52, b'\x01\x02\x03\x04', count=3), reads_of=[property_read(3, 52, 3)])

    def test_data_with_a_count_of_zero_is_refused(self):
        with refused(decoding.SnapshotError):
            self.attempt(property_record(3, 52, b'\x01', count=0), reads_of=[])

    @pytest.mark.parametrize(('data', 'count'), [(b'\x01\x02\x03\x04', 2), (b'\x01\x02\x03\x04', 4), (b'', 0),
                                                 (bytes(4095), 4095), (bytes(8), 4)])
    def test_a_count_that_divides_the_data_is_accepted(self, data, count):
        reads_of = [property_read(3, 52, count)] if count else []

        self.attempt(property_record(3, 52, data, count=count), reads_of=reads_of)

    @pytest.mark.parametrize(('name', 'reads_of'), [
        ('no read', []),
        ('too short', [property_read(3, 52, 2)]),
        ('from the second element', [property_read(3, 52, 2, start=2)]),
        ('with a gap', [property_read(3, 52, 1), property_read(3, 52, 1, start=3)]),
        ('another property', [property_read(3, 53, 3)]),
        ('another object', [property_read(2, 52, 3)]),
        ('the element count only', [property_read(3, 52, 3, start=0)]),
        ('the element count with a long count', [property_read(3, 52, 15, start=0)]),
        ('no start', [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 52, 'count': 3}]),
        ('no start with a long count', [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 52,
                                         'count': 15}]),
        ('no count', [{'type': 'PropertyValueRead', 'object_index': 3, 'property_id': 52, 'start_index': 1}]),
        ('a description', [{'type': 'PropertyDescriptionRead', 'object_index': 3, 'property_id': 52,
                            'start_index': 1, 'count': 3}]),
    ])
    def test_a_property_that_the_log_does_not_cover_is_refused(self, name, reads_of):
        with refused(decoding.SnapshotError):
            self.attempt(reads_of=reads_of)

    @pytest.mark.parametrize(('name', 'reads_of'), [
        ('one read', [property_read(3, 52, 3)]),
        ('two reads', [property_read(3, 52, 2), property_read(3, 52, 1, start=3)]),
        ('reads in reverse order', [property_read(3, 52, 1, start=3), property_read(3, 52, 2)]),
        ('overlapping reads', [property_read(3, 52, 2), property_read(3, 52, 2, start=2)]),
        ('a read that is longer', [property_read(3, 52, 15)]),
        ('reads and an element count', [property_read(3, 52, 1, start=0), property_read(3, 52, 3)]),
    ])
    def test_reads_without_a_gap_cover_the_property(self, name, reads_of):
        assert self.attempt(reads_of=reads_of)['values'] == {rid(1): '1'}


BASE = 0x400
RELATIVE = f'<RelativeSegment Id="{SEGMENT}" LoadStateMachine="3" Offset="16" Size="32"/>'


def relative_reading(data=None, base=BASE, kind='MemoryRead', **record):
    """A reading of the relative segment (object 3, offset 16, 32 bytes) whose base address the device reported."""
    data = image((4, b'\x2a'), size=32) if data is None else data
    start, step = base + 16, 63 if kind == 'MemoryRead' else 250
    entry = {'id': SEGMENT, 'kind': 'relative', 'address': start, 'size': 32, 'data_hex': data.hex(),
             'sha256': hashlib.sha256(data).hexdigest(), 'base_address': base, 'object_reference': 3, 'offset': 16,
             'object_index': 3, 'reference_hex': base.to_bytes(4, 'big').hex(), **record}
    audit = [*(read(a, min(step, start + 32 - a), kind) for a in range(start, start + 32, step)),
             property_read(3, 1, 1), property_read(3, 7, 1)]
    return snapshot(segments=[entry], object_resolution='object_type', object_types=[[3, 3]], audit=audit)


def relative_app(relative=RELATIVE):
    return product(stored(1, 'U8', 4), code=relative)


class TestRelativeSegments:
    def test_a_parameter_is_read_at_the_base_address_of_the_segment_plus_its_offset(self):
        report = decode(relative_app(), relative_reading())

        result = row(report, 1)
        assert (result['status'], result['value'], result['address']) == ('decoded', '42', BASE + 16 + 4)
        assert report['unread_segments'] == []

    def test_a_two_byte_reference_is_enough_for_a_base_below_64k(self):
        reading = relative_reading(reference_hex='0400')

        assert row(decode(relative_app(), reading), 1)['value'] == '42'

    @pytest.mark.parametrize('base', [1, 0x10000, 0xFFFFD0])
    def test_the_base_may_be_anywhere_in_the_address_space(self, base):
        reading = relative_reading(base=base, kind='MemoryExtendedRead')

        assert row(decode(relative_app(), reading), 1)['address'] == base + 16 + 4

    @pytest.mark.parametrize('base', [0xFFFFD1, 0x1000000, 0xFFFFFFFF])
    def test_a_segment_that_ends_behind_the_address_space_is_refused(self, base):
        with refused(decoding.SnapshotError):
            decode(relative_app(), relative_reading(base=base, kind='MemoryExtendedRead'))

    @pytest.mark.parametrize('record', [
        {'base_address': 0}, {'base_address': -1}, {'base_address': True}, {'base_address': '1024'},
        {'base_address': None}, {'object_reference': 2}, {'object_reference': None}, {'offset': 15},
        {'offset': None}, {'reference_hex': ''}, {'reference_hex': '000004'}, {'reference_hex': '00000401'},
        {'reference_hex': '0401'}, {'reference_hex': '0000000400'}, {'address': BASE + 15}, {'address': BASE + 17},
    ])
    def test_a_region_whose_resolution_does_not_match_the_product_is_refused(self, record):
        with refused(decoding.SnapshotError):
            decode(relative_app(), relative_reading(**record))

    @pytest.mark.parametrize('field', ['base_address', 'object_reference', 'offset', 'reference_hex'])
    def test_a_region_without_a_resolution_field_is_refused(self, field):
        reading = relative_reading()
        reading['segments'] = [{k: v for k, v in reading['segments'][0].items() if k != field}]

        with refused(decoding.SnapshotError):
            decode(relative_app(), reading)

    @pytest.mark.parametrize('record', [
        {'object_index': 4}, {'object_index': None}, {'object_index': '3'}, {'object_index': True},
    ])
    def test_a_region_read_at_another_object_index_than_resolved_is_refused(self, record):
        with refused(decoding.SnapshotError):
            decode(relative_app(), relative_reading(**record))

    @pytest.mark.parametrize('change', [
        param(lambda s: without(s, 'object_resolution'), 'no resolution procedure'),
        param(lambda s: {**s, 'object_resolution': 'io_list'}, 'other procedure'),
        param(lambda s: {**s, 'object_types': []}, 'object type not proven'),
    ])
    def test_a_region_without_the_object_resolution_is_refused(self, change):
        with refused(decoding.SnapshotError):
            decode(relative_app(), change(relative_reading()))

    @pytest.mark.parametrize('change', [
        param(lambda a: [r for r in a if r.get('property_id') != 7], 'no read of the base'),
        param(lambda a: [{**r, 'object_index': 2} if r.get('property_id') == 7 else r for r in a], 'other object'),
        param(lambda a: [{**r, 'property_id': 8} if r.get('property_id') == 7 else r for r in a], 'other property'),
        param(lambda a: [{**r, 'start_index': 2} if r.get('property_id') == 7 else r for r in a], 'other element'),
        param(lambda a: [{**r, 'type': 'PropertyDescriptionRead'} if r.get('property_id') == 7 else r for r in a],
              'a description'),
    ])
    def test_a_base_address_that_no_logged_read_covers_is_refused(self, change):
        reading = relative_reading()
        reading['audit'] = change(reading['audit'])

        with refused(decoding.SnapshotError):
            decode(relative_app(), reading)

    def test_a_relative_declaration_without_a_state_machine_matches_no_reference(self):
        code = f'<RelativeSegment Id="{SEGMENT}" Offset="16" Size="32"/>'

        with refused(decoding.SnapshotError):
            decode(relative_app(code), relative_reading())

    def test_a_relative_declaration_without_an_offset_starts_at_the_base(self):
        code = f'<RelativeSegment Id="{SEGMENT}" LoadStateMachine="3" Size="32"/>'
        reading = relative_reading(offset=0, address=BASE)
        reading['audit'] = [*reads(BASE, 32), *reading['audit'][-2:]]

        assert row(decode(relative_app(code), reading), 1)['address'] == BASE + 4

    def test_a_base_address_of_zero_is_refused(self):
        with refused(decoding.SnapshotError):
            decode(relative_app(), relative_reading(base=0))

    def test_the_bytes_of_the_region_must_match_their_checksum(self):
        with refused(decoding.SnapshotError):
            decode(relative_app(), relative_reading(sha256='00' * 32))


SECOND = 'M-0083_A-00B0-32-0B5E_AS-0200'
TWO_SEGMENTS = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                f'<AbsoluteSegment Id="{SECOND}" Address="512" Size="16"/>')


def internal_reading(raw=bytes(range(16)), **record):
    """A reading of the first segment with a supplemental raw region for the second one."""
    entry = {'id': SECOND, 'address': 512, 'data_hex': raw.hex(), 'sha256': hashlib.sha256(raw).hexdigest(), **record}
    return snapshot(image((0, b'\x05')), supplemental_segments=[entry])


@pytest.fixture
def mcb_proven(monkeypatch):
    """The MCB evidence that a supplemental region needs; its own checks have their tests with the layout."""
    monkeypatch.setattr(decoding, 'validate_mcb_evidence', lambda app, reading: {})


def internal_app(*pairs, code=TWO_SEGMENTS):
    return product(stored(1, 'U8', 0), *pairs, code=code)


class TestInternalRegions:
    pytestmark = pytest.mark.usefixtures('mcb_proven')

    def test_a_parameter_without_access_in_a_region_without_checksum_shows_its_raw_value_only(self):
        app = internal_app(stored(2, 'U8', 4, segment=SECOND, Access='None'))

        report = decode(app, internal_reading())

        result = row(report, 2)
        assert (result['status'], result['value'], result['raw_hex']) == ('unknown', None, '04')
        assert result['ets_internal'] is True
        assert translated(result['reason'])
        assert 'address' not in result
        assert report['internal_segments'] == [SECOND]
        assert report['unread_segments'] == []
        assert report['coverage_complete'] is True

    @pytest.mark.parametrize(('kind', 'offset', 'shown'), [
        ('U8', 15, True), ('U8', 16, False), ('U16', 14, True), ('U16', 15, False), ('U24', 13, True),
        ('U24', 14, False), ('U4', 15, True), ('U1', 16, False),
    ])
    def test_the_raw_value_is_shown_only_inside_the_region(self, kind, offset, shown):
        app = internal_app(stored(2, kind, offset, segment=SECOND, Access='None'))

        result = row(decode(app, internal_reading()), 2)

        assert ('raw_hex' in result) is shown
        assert result['ets_internal'] is True
        assert result['value'] is None

    def test_the_raw_value_has_the_width_of_the_field(self):
        app = internal_app(stored(2, 'U16', 4, segment=SECOND, Access='None'))

        assert row(decode(app, internal_reading()), 2)['raw_hex'] == '0405'

    @pytest.mark.parametrize('access', [None, 'ReadWrite', 'Read', 'none'])
    def test_a_parameter_with_another_access_makes_the_region_a_normal_one(self, access):
        app = internal_app(stored(2, 'U8', 4, segment=SECOND, Access=access))

        report = decode(app, internal_reading())

        assert report['internal_segments'] == []
        assert report['unread_segments'] == [SECOND]
        assert 'ets_internal' not in row(report, 2)

    def test_one_parameter_with_access_in_the_region_is_enough_to_keep_it_a_normal_one(self):
        app = internal_app(stored(2, 'U8', 4, segment=SECOND, Access='None'),
                           stored(3, 'U8', 5, segment=SECOND))

        assert decode(app, internal_reading())['internal_segments'] == []

    def test_a_union_of_parameters_without_access_is_internal(self):
        members = ''.join(parameter(n, 'U8', None, '', Offset=n - 2, BitOffset=0, Access='None') for n in (2, 3))
        xml = (f'<Union SizeInBit="16">{memory(4, 0, SECOND)}{members}</Union>', reference(2) + reference(3))

        report = decode(internal_app(xml), internal_reading())

        assert report['internal_segments'] == [SECOND]
        assert (row(report, 2)['raw_hex'], row(report, 3)['raw_hex']) == ('04', '05')

    def test_a_union_with_one_member_that_has_access_is_no_internal_region(self):
        members = (parameter(2, 'U8', None, '', Offset=0, BitOffset=0, Access='None')
                   + parameter(3, 'U8', None, '', Offset=1, BitOffset=0))
        xml = (f'<Union SizeInBit="16">{memory(4, 0, SECOND)}{members}</Union>', reference(2) + reference(3))

        assert decode(internal_app(xml), internal_reading())['internal_segments'] == []

    def test_a_region_that_no_parameter_uses_is_ignored(self):
        report = decode(internal_app(), internal_reading())

        assert report['internal_segments'] == []
        assert report['unread_segments'] == []

    def test_an_internal_region_does_not_decode_to_a_value(self):
        app = internal_app(stored(2, 'U8', 4, segment=SECOND, Access='None'))

        assert decode(app, internal_reading())['values'] == {rid(1): '5'}

    @pytest.mark.parametrize('record', [{'sha256': '00' * 32}, {'sha256': None}, {'id': SEGMENT}])
    def test_a_raw_region_that_does_not_match_is_refused(self, record):
        app = internal_app(stored(2, 'U8', 4, segment=SECOND, Access='None'))

        with refused(decoding.SnapshotError):
            decode(app, internal_reading(**record))

    def test_a_raw_region_with_invalid_hex_is_refused_as_a_snapshot_error(self):
        app = internal_app(stored(2, 'U8', 4, segment=SECOND, Access='None'))

        with refused(decoding.SnapshotError):
            decode(app, internal_reading(data_hex='zz'))


class TestRawRegionEvidence:
    def test_a_raw_region_needs_the_mcb_evidence(self):
        app = internal_app(stored(2, 'U8', 4, segment=SECOND, Access='None'))

        with refused(decoding.SnapshotError):
            decode(app, internal_reading())


MODULE_PARAMETER = (f'<Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-U8">'
                    f'<Memory CodeSegment="{SEGMENT}" Offset="2" BitOffset="0" BaseOffset="{MD}_A-1"/></Parameter>')
MODULE_STATIC = (f'<Parameters>{MODULE_PARAMETER}</Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
MODULE_DYNAMIC = f'<ParameterRefRef RefId="{MD}_R-1"/>'
MODULE_FORMULA = (f'<Parameters>{MODULE_PARAMETER}<Parameter Id="{MD}_P-2" ParameterType="{APP}_PT-U8"/></Parameters>'
                  f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/>'
                  f'<ParameterRef Id="{MD}_R-2" RefId="{MD}_P-2"/></ParameterRefs>'
                  f'<ParameterCalculations><ParameterCalculation Id="{MD}_C-1"><LParameters>'
                  f'<ParameterRefRef RefId="{MD}_R-2" AliasName="a"/></LParameters><RParameters>'
                  f'<ParameterRefRef RefId="{MD}_R-1" AliasName="b"/></RParameters>'
                  '<RLTransformation>a = b + 1;</RLTransformation></ParameterCalculation></ParameterCalculations>')


def module_product(*instances, static=MODULE_STATIC, dynamic=MODULE_DYNAMIC, **parts):
    """An application whose definition has one byte parameter at offset 2 from the module argument A-1."""
    main = static_of(['U8'], stored(9, 'U8', 100))
    return with_modules(module_definition(static, dynamic), static=main, dynamic=''.join(instances),
                        program=PROGRAM, **parts)


def module_row(report, module=MODULE, key='R-1'):
    return {r['id']: r for r in report['parameters']}[instance(module, key)]


class TestModules:
    def test_the_base_offset_argument_moves_the_parameter(self):
        app = module_product(module_ref(**{'A-1': '16'}))

        report = decode(app, snapshot(image((18, b'\x2a'))))

        result = module_row(report)
        assert (result['status'], result['value'], result['address']) == ('decoded', '42', 0x100 + 18)

    def test_two_instances_read_their_own_bytes(self):
        second = f'{MD}_M-2'
        app = module_product(module_ref(**{'A-1': '16'}), module_ref(instance=second, **{'A-1': '32'}))

        report = decode(app, snapshot(image((18, b'\x01'), (34, b'\x02'))))

        assert module_row(report)['value'] == '1'
        assert module_row(report, second)['value'] == '2'

    def test_module_parameters_are_part_of_the_values(self):
        report = decode(module_product(module_ref(**{'A-1': '0'})), snapshot(image((2, b'\x07'))))

        assert report['values'][instance(MODULE, 'R-1')] == '7'
        assert report['reference_count'] == 2

    @pytest.mark.parametrize(('argument', 'status'), [
        ('0', 'decoded'), ('1', 'decoded'), ('253', 'decoded'), ('254', 'unknown'), ('-1', 'unknown'),
        ('16777216', 'unknown'), ('16777215', 'unknown'), ('x', 'unknown'), ('', 'unknown'), ('1.5', 'unknown'),
    ])
    def test_the_argument_must_be_a_number_that_puts_the_field_inside_the_memory(self, argument, status):
        report = decode(module_product(module_ref(**{'A-1': argument})), snapshot(image()))

        assert module_row(report)['status'] == status

    def test_an_unresolved_base_has_another_reason_than_a_field_outside_the_memory(self):
        unresolved = module_row(decode(module_product(module_ref(**{'A-1': 'x'})), snapshot(image())))
        outside = module_row(decode(module_product(module_ref(**{'A-1': '254'})), snapshot(image())))

        assert translated(unresolved['reason']) and translated(outside['reason'])
        assert unresolved['reason'] != outside['reason']

    @staticmethod
    def base_reason(argument):
        app = module_product(module_ref(**{'A-1': argument}))
        return module_row(decode(app, snapshot(image())))['reason']

    @pytest.mark.parametrize('argument', ['16777216', '-1', '99999999999'])
    def test_a_base_outside_the_address_space_is_unresolved(self, argument):
        assert self.base_reason(argument) == self.base_reason('x')

    @pytest.mark.parametrize('argument', ['16777215', '254'])
    def test_a_base_inside_the_address_space_is_resolved_whatever_the_memory_holds(self, argument):
        assert self.base_reason(argument) != self.base_reason('x')

    def test_an_argument_without_a_value_is_no_base(self):
        arguments = f'<NumericArg RefId="{MD}_A-1"/>'
        app = module_product(f'<Module Id="{MODULE}" RefId="{MD}">{arguments}</Module>')

        assert module_row(decode(app, snapshot(image())))['status'] == 'unknown'

    def test_an_instance_without_the_argument_has_no_base(self):
        report = decode(module_product(module_ref()), snapshot(image()))

        assert module_row(report)['status'] == 'unknown'

    def test_a_base_offset_needs_memory(self):
        parameter_xml = (f'<Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-U8"><Property ObjectIndex="3" '
                         f'PropertyId="52" Offset="0" BitOffset="0" BaseOffset="{MD}_A-1"/></Parameter>')
        static = (f'<Parameters>{parameter_xml}</Parameters><ParameterRefs><ParameterRef Id="{MD}_R-1" '
                  f'RefId="{MD}_P-1"/></ParameterRefs>')
        app = module_product(module_ref(**{'A-1': '1'}), static=static)

        report = decode(app, with_properties(property_record(3, 52, b'\x01\x02')))

        assert module_row(report)['status'] == 'unknown'

    def test_a_base_offset_on_a_parameter_of_the_main_program_has_no_argument(self):
        memory_xml = f'<Memory CodeSegment="{SEGMENT}" Offset="2" BitOffset="0" BaseOffset="{MD}_A-1"/>'
        app = product((parameter(1, 'U8', None, memory_xml), reference(1)))

        assert row(decode(app), 1)['status'] == 'unknown'

    def test_a_module_may_declare_its_own_parameter_types(self):
        own = f'<ParameterTypes><ParameterType Id="{MD}_PT-X">{TYPES["R50"]}</ParameterType></ParameterTypes>'
        parameter_xml = MODULE_PARAMETER.replace(f'{APP}_PT-U8', f'{MD}_PT-X')
        static = own + MODULE_STATIC.replace(MODULE_PARAMETER, parameter_xml)
        app = module_product(module_ref(**{'A-1': '0'}), static=static)

        report = decode(app, snapshot(image((2, b'\x32'), (3, b'\x31'))))

        assert (module_row(report)['status'], module_row(report)['value']) == ('decoded', '50')

    def test_a_module_that_is_resolved_leaves_the_visibility_reliable(self):
        report = decode(module_product(module_ref(**{'A-1': '0'})), snapshot(image()))

        assert report['visibility_reliable'] is True

    def test_a_module_without_definition_refuses_the_reading(self):
        app = module_product(module_ref(**{'A-1': '0'}), module_ref(instance='x', definition='gone'))

        with refused():
            decode(app, snapshot(image()))

    def test_a_module_that_holds_another_module_makes_the_visibility_unreliable(self):
        inner = f'{APP}_MD-2'
        inner_definition = module_definition(MODULE_STATIC.replace(MD, inner), MODULE_DYNAMIC.replace(MD, inner),
                                             definition=inner)
        outer = module_definition(MODULE_STATIC, MODULE_DYNAMIC + module_ref(f'{inner}_M-1', inner,
                                                                              **{'A-1': '0'}))
        app = with_modules(outer, inner_definition, static=static_of(['U8'], stored(9, 'U8', 100)),
                           dynamic=module_ref(**{'A-1': '0'}), program=PROGRAM)

        report = decode(app, snapshot(image()))

        assert report['visibility_reliable'] is False
        assert report['visible_parameters_complete'] is False

    def test_a_module_without_a_dynamic_part_is_resolved(self):
        definition = (f'<ModuleDef Id="{MD}" Name="m"><Arguments><Argument Id="{MD}_A-1" Name="A-1"/></Arguments>'
                      f'<Static>{MODULE_STATIC}</Static></ModuleDef>')
        app = with_modules(definition, static=static_of(['U8'], stored(9, 'U8', 100)),
                           dynamic=module_ref(**{'A-1': '0'}), program=PROGRAM)

        assert decode(app, snapshot(image()))['visibility_reliable'] is True


def calculation(left, right, rl=None, lr=None, name='C-1', language=None):
    """A ParameterCalculation of the form `left`/`right` = {alias: parameter number}."""
    def side(tag, aliases):
        return f'<{tag}>' + ''.join(f'<ParameterRefRef RefId="{rid(n)}" AliasName="{a}"/>'
                                    for a, n in aliases.items()) + f'</{tag}>'
    formulas = ''.join(f'<{tag}>{text}</{tag}>' for tag, text in (('LRTransformation', lr), ('RLTransformation', rl))
                       if text is not None)
    language = '' if language is None else f' Language="{language}"'
    return (f'<ParameterCalculations><ParameterCalculation Id="{APP}_{name}"{language}>'
            f'{side("LParameters", left)}{side("RParameters", right)}{formulas}'
            '</ParameterCalculation></ParameterCalculations>')


class TestDerivedValues:
    def derived_app(self, kind='U8', rl='a = b * 2;', **parts):
        """Parameter 1 is stored, parameter 2 has no storage and follows 1 through a formula."""
        return product(stored(1, 'U8', 0), free(2, kind), extra=calculation({'a': 2}, {'b': 1}, rl=rl), **parts)

    def test_a_storage_free_value_follows_the_read_values_through_the_formula(self):
        report = decode(self.derived_app(), snapshot(image((0, b'\x05'))))

        result = row(report, 2)
        assert (result['status'], result['value'], result['display']) == ('decoded', '10', '10')
        assert result['derivation'] == 'rl'
        assert result['value_source'] == 'derived'
        assert result['memory_backed'] is False
        assert result['reason'] is None
        assert report['values'] == {rid(1): '5', rid(2): '10'}
        assert report['decoded_count'] == 2

    def test_a_read_value_keeps_the_source_device(self):
        report = decode(self.derived_app(), snapshot(image((0, b'\x05'))))

        assert row(report, 1)['value_source'] == 'device'
        assert 'derivation' not in row(report, 1)

    def test_nothing_is_derived_from_a_value_that_is_invalid(self):
        app = product(stored(1, 'E', 0), free(2, 'U8'), extra=calculation({'a': 2}, {'b': 1}, rl='a = b * 2;'))

        result = row(decode(app, snapshot(image((0, b'\x09')))), 2)

        assert (result['status'], result['value']) == ('unknown', None)
        assert result['value_source'] == 'manufacturer_default'

    def test_a_formula_result_outside_the_type_gives_no_value(self):
        report = decode(self.derived_app(kind='R12'), snapshot(image((0, b'\x07'))))

        assert (row(report, 2)['status'], row(report, 2)['value']) == ('unknown', None)

    def test_a_formula_of_a_module_follows_the_values_of_the_module(self):
        app = module_product(module_ref(**{'A-1': '16'}), static=MODULE_FORMULA)

        report = decode(app, snapshot(image((18, b'\x09'))))

        assert module_row(report, key='R-2')['value'] == '10'
        assert module_row(report, key='R-2')['value_source'] == 'derived'

    def test_a_formula_of_a_module_is_derived_again_after_a_selector_was_proven(self):
        main = static_of(['U8', 'E'], free(1, 'E'), stored(9, 'U8', 100))
        dynamic = choose(1, when('1', obj(1))) + module_ref(**{'A-1': '16'})
        app = with_modules(module_definition(MODULE_FORMULA, MODULE_DYNAMIC), static=main, dynamic=dynamic,
                           program=PROGRAM, objects=[1])

        report = decode(app, snapshot(image((18, b'\x09')), **LINKED))

        assert row(report, 1)['value'] == '1'
        assert (module_row(report, key='R-2')['status'], module_row(report, key='R-2')['value']) == ('decoded', '10')
        assert module_row(report, key='R-1')['value'] == '9'


class TestValueSources:
    @pytest.mark.parametrize(('row_', 'source'), [
        ({'status': 'decoded'}, 'device'),
        ({'status': 'decoded', 'derivation': 'rl'}, 'derived'),
        ({'status': 'decoded', 'derivation': None}, 'device'),
        ({'status': 'decoded', 'derivation': ''}, 'device'),
        ({'status': 'no_device_effect'}, 'no_device_effect'),
        ({'status': 'inactive'}, 'inactive'),
        ({'status': 'unknown'}, 'manufacturer_default'),
        ({'status': 'invalid'}, 'manufacturer_default'),
        ({'status': 'pending_text'}, 'manufacturer_default'),
        ({'status': 'unknown', 'derivation': 'rl'}, 'manufacturer_default'),
    ])
    def test_the_source_of_a_row_follows_its_status(self, row_, source):
        assert decoding._value_source(row_) == source

    def test_the_sources_of_a_report_are_listed_by_reference(self):
        app = product(stored(1, 'U8', 0), stored(2, 'E', 1), free(3, 'E'))

        report = decode(app, snapshot(image((0, b'\x05'), (1, b'\x09'))))

        assert decoding.value_sources(report) == {rid(1): 'device', rid(2): 'manufacturer_default',
                                                  rid(3): 'manufacturer_default'}

    def test_rows_without_a_source_are_left_out(self):
        report = {'parameters': [{'id': 'a', 'value_source': 'device'}, {'id': 'b'}]}

        assert decoding.value_sources(report) == {'a': 'device'}

    @pytest.mark.parametrize('report', [{}, {'parameters': []}])
    def test_a_report_without_rows_has_no_sources(self, report):
        assert decoding.value_sources(report) == {}


class TestSettled:
    @pytest.mark.parametrize(('status', 'settled'), [
        ('decoded', True), ('no_device_effect', True), ('unknown', False), ('invalid', False), ('inactive', False),
        ('pending_text', False),
    ])
    def test_a_row_is_settled_when_it_is_known_or_has_no_device_effect(self, status, settled):
        assert decoding.settled({'status': status}) is settled


CHOICE = choose(2, when('1', rr(1)))


def choice_product(selector, *more, dynamic=None, **parts):
    """Parameter 1 (stored, byte 0) shows only when the selector parameter 2 has the value 1."""
    return product(stored(1, 'U8', 0), selector, *more, dynamic=rr(2) + CHOICE if dynamic is None else dynamic,
                   **parts)


class TestVisibility:
    @pytest.mark.parametrize(('selector', 'visible'), [(b'\x01', True), (b'\x00', False), (b'\x02', False)])
    def test_a_branch_shows_its_parameters_for_the_value_that_was_read(self, selector, visible):
        app = choice_product(stored(2, 'E', 1))

        report = decode(app, snapshot(image((0, b'\x05'), (1, selector))))

        assert row(report, 1)['visible'] is visible
        assert row(report, 2)['visible'] is True

    def test_a_parameter_that_no_page_shows_is_not_visible(self):
        report = decode(product(stored(1, 'U8', 0), dynamic=''), snapshot(image()))

        assert row(report, 1)['visible'] is False

    def test_names_texts_and_option_texts_come_from_the_product(self):
        app = product(stored(1, 'E', 0, Name='mode', Text='Operating mode'))

        result = row(decode(app, snapshot(image((0, b'\x02')))), 1)

        assert (result['name'], result['text'], result['display']) == ('mode', 'Operating mode', 'c')

    def test_a_value_without_an_option_text_shows_itself(self):
        assert row(decode(product(stored(1, 'U8', 0)), snapshot(image((0, b'\x07')))), 1)['display'] == '7'

    def test_a_row_without_a_value_has_no_display(self):
        assert 'display' not in row(decode(product(free(1, 'E'))), 1)


def bare_report(*pairs, data=None, **parts):
    return decode(product(*pairs, **parts), snapshot(image() if data is None else data))


class TestReport:
    def test_the_report_names_device_application_time_and_version(self):
        report = bare_report(stored(1, 'U8', 0))

        assert report['address'] == ADDRESS
        assert report['application'] == APP
        assert report['captured_at'] == '2026-01-01T00:00:00+00:00'
        assert report['decoder_version'] == decoding.DECODER_VERSION
        assert report['written'] is False

    def test_the_report_counts_values_and_references(self):
        report = bare_report(stored(1, 'U8', 0), stored(2, 'E', 1), free(3, 'E'), data=image((1, b'\x09')))

        assert (report['decoded_count'], report['reference_count']) == (1, 3)
        assert [r['id'] for r in report['parameters']] == [rid(1), rid(2), rid(3)]

    def test_a_reading_that_shows_every_parameter_is_complete(self):
        report = bare_report(stored(1, 'U8', 0), stored(2, 'E', 1))

        assert report['visible_parameters_complete'] is True
        assert report['visibility_reliable'] is True
        assert report['coverage_complete'] is True
        assert report['unverified_selectors'] == []

    @pytest.mark.parametrize('pairs', [
        (stored(1, 'U8', 0), free(2, 'E')),
        (stored(1, 'E', 0),),
        (stored(1, 'U8', 0), stored(2, 'Color', 1)),
        (stored(1, 'U8', 0), stored(2, 'U8', 300)),
    ])
    def test_a_visible_parameter_without_a_value_makes_the_reading_incomplete(self, pairs):
        data = image((0, b'\x09'))

        assert bare_report(*pairs, data=data)['visible_parameters_complete'] is False

    def test_a_visible_parameter_of_an_unsupported_type_without_storage_does_not_block(self):
        report = bare_report(stored(1, 'U8', 0), free(2, 'Color'))

        assert report['visible_parameters_complete'] is True

    def test_a_reading_without_visible_parameters_is_not_complete(self):
        report = decode(product(stored(1, 'U8', 0), dynamic=''), snapshot(image()))

        assert report['visible_parameters_complete'] is False

    def test_a_table_in_another_segment_is_no_unread_segment(self):
        code = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                f'<AbsoluteSegment Id="{SECOND}" Address="512" Size="16"/>')
        tables = f'<AddressTable CodeSegment="{SECOND}" Offset="0" MaxEntries="8"/>'

        report = bare_report(stored(1, 'U8', 0), code=code, tables=tables)

        assert report['unread_segments'] == []
        assert report['coverage_complete'] is True

    def test_a_hidden_parameter_without_value_does_not_block(self):
        app = product(stored(1, 'U8', 0), stored(2, 'U8', 1), stored(3, 'Color', 2),
                      dynamic=rr(1) + rr(2) + choose(1, when('99', rr(3))))

        assert decode(app, snapshot(image()))['visible_parameters_complete'] is True

    def test_segments_that_were_not_read_are_listed_in_order(self):
        third = 'M-0083_A-00B0-32-0B5E_AS-0300'
        code = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                f'<AbsoluteSegment Id="{third}" Address="768" Size="16"/>'
                f'<AbsoluteSegment Id="{SECOND}" Address="512" Size="16"/>')
        app = product(stored(1, 'U8', 0), stored(2, 'U8', 0, segment=third), stored(3, 'U8', 0, segment=SECOND),
                      code=code)

        report = decode(app, snapshot(image()))

        assert report['unread_segments'] == [SECOND, third]
        assert report['coverage_complete'] is False
        assert report['visible_parameters_complete'] is False

    def test_a_segment_that_no_parameter_uses_is_no_unread_segment(self):
        code = (f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"/>'
                f'<AbsoluteSegment Id="{SECOND}" Address="512" Size="16"/>')

        report = bare_report(stored(1, 'U8', 0), code=code)

        assert report['unread_segments'] == []

    def test_notes_name_product_logic_that_knxplain_does_not_run(self):
        app = product(stored(1, 'U8', 0), free(2, 'U8'),
                      extra=calculation({'a': 2}, {'b': 1}, rl='a = b;', language='Python'))

        notes = decode(app, snapshot(image()))['script_notes']

        assert len(notes) == 1 and translated(notes[0])

    def test_a_product_without_such_logic_has_no_notes(self):
        assert bare_report(stored(1, 'U8', 0))['script_notes'] == []


def selector_product(dynamic, *pairs, objects=(1,), **parts):
    return product(*pairs, dynamic=dynamic, objects=list(objects), **parts)


LINKED = {'tables': {'links': [[1, 0]]}}


class TestSelectorEvidence:
    def test_a_selector_without_storage_that_no_branch_uses_has_no_device_effect(self):
        app = selector_product(choose(1, when('1', rr(2))), free(1), free(2))

        report = decode(app, snapshot(image()))

        result = row(report, 1)
        assert (result['status'], result['value'], result['value_source']) == ('no_device_effect', None,
                                                                              'no_device_effect')
        assert translated(result['reason'])
        assert report['unverified_selectors'] == []
        assert report['visibility_reliable'] is True

    def test_a_selector_whose_branch_reaches_a_group_object_stays_unverified(self):
        app = selector_product(choose(1, when('1', obj(1))), free(1))

        report = decode(app, snapshot(image()))

        assert row(report, 1)['status'] == 'unknown'
        assert report['unverified_selectors'] == [rid(1)]
        assert report['visibility_reliable'] is False
        assert report['visible_parameters_complete'] is False

    def test_a_selector_with_storage_is_never_a_switch_without_device_effect(self):
        app = selector_product(choose(1, when('1', rr(2))), stored(1, 'E', 0), free(2))

        report = decode(app, snapshot(image((0, b'\x09'))))

        assert row(report, 1)['status'] == 'invalid'
        assert report['unverified_selectors'] == [rid(1)]

    def test_a_selector_that_names_no_parameter_stays_unverified(self):
        unknown = f'{APP}_R-99'
        app = selector_product(f'<choose ParamRefId="{unknown}"><when test="1"/></choose>', free(1))

        report = decode(app, snapshot(image()))

        assert report['unverified_selectors'] == [unknown]
        assert report['visibility_reliable'] is False

    def test_a_selector_with_a_derived_value_keeps_it(self):
        app = selector_product(choose(1, when('1', rr(2))), free(1), free(2), stored(3, 'E', 0),
                               extra=calculation({'a': 1}, {'b': 3}, rl='a = b;'))

        result = row(decode(app, snapshot(image((0, b'\x01')))), 1)

        assert (result['status'], result['value'], result['value_source']) == ('decoded', '1', 'derived')

    def test_a_selector_that_was_read_is_verified(self):
        app = selector_product(choose(1, when('1', obj(1))), stored(1, 'E', 0))

        report = decode(app, snapshot(image((0, b'\x01'))))

        assert report['unverified_selectors'] == []
        assert report['visibility_reliable'] is True

    def test_selectors_that_were_not_read_are_listed_in_order(self):
        dynamic = choose(2, when('1', obj(1))) + choose(1, when('1', obj(1)))
        app = selector_product(dynamic, free(2), free(1))

        assert decode(app, snapshot(image()))['unverified_selectors'] == [rid(1), rid(2)]

    def test_a_fixed_selector_is_no_unverified_selector(self):
        app = selector_product(choose(1, when('1', obj(1))), free(1, 'None'))

        report = decode(app, snapshot(image()))

        assert row(report, 1)['fixed_selector'] is True
        assert report['unverified_selectors'] == []

    def test_a_choose_without_a_selector_reference_adds_no_selector(self):
        app = selector_product('<choose><when test="1"><ComObjectRefRef RefId="x"/></when></choose>', free(1))

        assert decode(app, snapshot(image()))['unverified_selectors'] == []

    def test_a_selector_that_the_links_of_the_reading_prove_gets_its_value(self):
        app = selector_product(choose(1, when('1', obj(1))), free(1))

        report = decode(app, snapshot(image(), **LINKED))

        result = row(report, 1)
        assert (result['status'], result['value']) == ('decoded', '1')
        assert (result['derivation'], result['evidence'], result['source']) == ('activation', 'objects',
                                                                                'selector_evidence')
        assert result['value_source'] == 'derived'
        assert report['values'] == {rid(1): '1'}
        assert report['unverified_selectors'] == []
        assert report['visibility_reliable'] is True

    def test_links_prove_nothing_when_the_selector_has_two_values_for_the_object(self):
        app = selector_product(choose(1, when('1', obj(1)), when('2', obj(1))), free(1))

        report = decode(app, snapshot(image(), **LINKED))

        assert (row(report, 1)['status'], report['unverified_selectors']) == ('unknown', [rid(1)])

    def test_a_value_that_was_read_is_never_replaced_by_a_proof(self):
        app = selector_product(choose(1, when('1', obj(1))), stored(1, 'E', 0))

        report = decode(app, snapshot(image((0, b'\x02'), ), **LINKED))

        assert (row(report, 1)['status'], row(report, 1)['value']) == ('decoded', '2')
        assert 'derivation' not in row(report, 1)

    def test_a_formula_is_derived_again_with_the_proven_selector(self):
        app = selector_product(choose(1, when('1', obj(1))), free(1), free(3, 'U8'),
                               extra=calculation({'a': 3}, {'b': 1}, rl='a = b * 10;'))

        report = decode(app, snapshot(image(), **LINKED))

        assert (row(report, 3)['status'], row(report, 3)['value']) == ('decoded', '10')
        assert row(report, 3)['derivation'] == 'rl'

    def test_a_formula_value_that_the_proof_contradicts_stays_unknown(self):
        app = selector_product(choose(1, when('1', obj(1))), free(1), stored(2, 'E', 0),
                               extra=calculation({'a': 1}, {'b': 2}, rl='a = b + 1;'))

        report = decode(app, snapshot(image((0, b'\x01')), **LINKED))

        assert row(report, 1)['evidence_conflict'] is True
        assert (row(report, 1)['status'], row(report, 1)['value']) == ('unknown', None)
        assert translated(row(report, 1)['reason'])
        assert report['unverified_selectors'] == [rid(1)]

    def test_a_formula_value_that_the_proof_confirms_is_replaced_by_the_proof(self):
        app = selector_product(choose(1, when('1', obj(1))), free(1), stored(2, 'E', 0),
                               extra=calculation({'a': 1}, {'b': 2}, rl='a = b + 1;'))

        report = decode(app, snapshot(image((0, b'\x00')), **LINKED))

        assert (row(report, 1)['status'], row(report, 1)['value']) == ('decoded', '1')
        assert 'evidence_conflict' not in row(report, 1)


BACKGROUND = base64.b64encode(bytes([0x09] * 4 + [0x00] * 252)).decode()
INACTIVE_CODE = f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="256"><Data>{BACKGROUND}</Data></AbsoluteSegment>'


def inactive_product(*, dynamic, **parts):
    """Parameter 1 (byte 0) is hidden when parameter 2 (byte 1) has the value 1; the manufacturer background of
    byte 0 is the invalid value 9."""
    return product(stored(1, 'E', 0), stored(2, 'E', 1), dynamic=dynamic, code=INACTIVE_CODE, **parts)


HIDDEN_BY_SELECTOR = rr(2) + choose(2, when('0', rr(1)))


class TestInactiveEvidence:
    def test_an_invalid_value_that_equals_the_background_of_a_hidden_parameter_is_inactive(self):
        app = inactive_product(dynamic=HIDDEN_BY_SELECTOR)

        report = decode(app, snapshot(image((0, b'\x09'), (1, b'\x01'))))

        result = row(report, 1)
        assert (result['status'], result['value'], result['value_source']) == ('inactive', None, 'inactive')
        assert result['reason'] == decoding.inactive_reason()
        assert result['visible'] is False
        assert report['visible_parameters_complete'] is True
        assert report['values'] == {rid(2): '1'}

    def test_another_invalid_value_is_no_proof_of_inactivity(self):
        app = inactive_product(dynamic=HIDDEN_BY_SELECTOR)

        result = row(decode(app, snapshot(image((0, b'\x08'), (1, b'\x01')))), 1)

        assert result['status'] == 'invalid'
        assert result['reason'] != decoding.inactive_reason()

    def test_a_parameter_that_the_values_place_as_active_keeps_its_invalid_value(self):
        app = inactive_product(dynamic=HIDDEN_BY_SELECTOR)
        plain = row(decode(app, snapshot(image((0, b'\x08'), (1, b'\x00')))), 1)

        result = row(decode(app, snapshot(image((0, b'\x09'), (1, b'\x00')))), 1)

        assert result['status'] == 'invalid'
        assert result['reason'] == f'{plain["reason"]} {decoding.active_anyway_reason()}'

    def test_the_two_reasons_are_translated_texts(self):
        assert translated(decoding.inactive_reason())
        assert translated(decoding.active_anyway_reason())
        assert decoding.inactive_reason() != decoding.active_anyway_reason()

    def test_a_valid_value_is_never_inactive(self):
        app = inactive_product(dynamic=HIDDEN_BY_SELECTOR)

        result = row(decode(app, snapshot(image((0, b'\x01'), (1, b'\x01')))), 1)

        assert (result['status'], result['value']) == ('decoded', '1')

    def test_an_inactive_parameter_does_not_count_as_settled(self):
        app = inactive_product(dynamic=rr(1) + rr(2))

        report = decode(app, snapshot(image((0, b'\x09'), (1, b'\x00'))))

        assert row(report, 1)['status'] == 'invalid'
        assert report['visible_parameters_complete'] is False

    def test_inactive_parameters_prove_the_selector_together_with_the_links(self):
        dynamic = choose(1, when('1', obj(1)), when('2', obj(1), rr(2)))
        app = product(free(1), stored(2, 'E', 0), dynamic=dynamic, objects=[1], code=INACTIVE_CODE)

        report = decode(app, snapshot(image((0, b'\x09')), **LINKED))

        assert (row(report, 1)['status'], row(report, 1)['value']) == ('decoded', '1')
        assert row(report, 1)['evidence'] == 'inactive_parameters'
        assert row(report, 2)['status'] == 'inactive'
        assert report['unverified_selectors'] == []


@pytest.fixture
def decodes(monkeypatch):
    """The reports that were really decoded (not served from the cache), as (address, decode_text) calls."""
    calls = []
    original = decoding._decode_snapshot

    def counting(app, reading, **options):
        calls.append(options)
        return original(app, reading, **options)
    monkeypatch.setattr(decoding, '_decode_snapshot', counting)
    return calls


def byte_reading(value):
    return snapshot(image((0, bytes([value]))))


class TestCache:
    def test_the_same_reading_is_decoded_once(self, decodes):
        app = product(stored(1, 'U8', 0))

        first, second = decode(app, byte_reading(5)), decode(app, byte_reading(5))

        assert len(decodes) == 1
        assert first == second

    def test_every_call_gets_its_own_copy(self, decodes):
        app = product(stored(1, 'U8', 0))
        first = decode(app, byte_reading(5))
        first['values']['x'] = 'changed'
        first['parameters'][0]['value'] = 'changed'

        second = decode(app, byte_reading(5))
        second['parameters'].clear()
        third = decode(app, byte_reading(5))

        assert len(decodes) == 1
        assert second['values'] == {rid(1): '5'} and 'x' not in second['values']
        assert third['parameters'][0]['value'] == '5'

    def test_an_equal_application_from_the_same_xml_shares_the_result(self, decodes):
        decode(product(stored(1, 'U8', 0)), byte_reading(5))
        decode(product(stored(1, 'U8', 0)), byte_reading(5))

        assert len(decodes) == 1

    @pytest.mark.parametrize('other', [
        lambda: (product(stored(1, 'E', 0)), byte_reading(5), {}),
        lambda: (product(stored(1, 'U8', 0)), byte_reading(6), {}),
        lambda: (product(stored(1, 'U8', 0)), snapshot(image((0, b'\x05')), finished='2026-02-01T00:00:00+00:00'), {}),
        lambda: (product(stored(1, 'U8', 0)), byte_reading(5), {'decode_text': True}),
    ], ids=['product', 'reading', 'time', 'text on request'])
    def test_another_product_reading_or_option_is_decoded_again(self, decodes, other):
        decode(product(stored(1, 'U8', 0)), byte_reading(5))
        app, reading, options = other()

        decode(app, reading, **options)

        assert len(decodes) == 2

    def test_another_product_hash_is_decoded_again_and_refused(self, decodes):
        app = product(stored(1, 'U8', 0))
        decode(app, byte_reading(5))

        with pytest.raises(decoding.SnapshotError):
            decoding.decode_snapshot(app, byte_reading(5), address=ADDRESS, product_sha256='cd' * 32)

        assert len(decodes) == 2

    def test_another_address_is_decoded_again_and_refused(self, decodes):
        app = product(stored(1, 'U8', 0))
        decode(app, byte_reading(5))

        with pytest.raises(decoding.SnapshotError):
            decoding.decode_snapshot(app, byte_reading(5), address='2.2.2', product_sha256=PRODUCT_SHA)

        assert len(decodes) == 2

    def test_another_master_data_is_decoded_again(self, decodes):
        app = product(stored(1, 'U8', 0))
        app.master_data_sha256 = 'a'
        decode(app, byte_reading(5))
        decode(app, byte_reading(5))
        app.master_data_sha256 = 'b'

        decode(app, byte_reading(5))

        assert len(decodes) == 2

    def test_another_language_is_decoded_again(self, decodes):
        app = product(stored(1, 'U8', 0))
        with using_language('de'):
            decode(app, byte_reading(5))
        with using_language('en'):
            decode(app, byte_reading(5))
        with using_language('de'):
            decode(app, byte_reading(5))

        assert len(decodes) == 2

    def test_the_reasons_follow_the_language_of_the_call(self):
        app = product(free(1, 'E'))
        with using_language('de'):
            german = row(decode(app), 1)['reason']
        with using_language('en'):
            english = row(decode(app), 1)['reason']

        assert german != english

    def test_a_refused_reading_is_not_kept(self, decodes):
        app = product(stored(1, 'U8', 0))
        for _ in range(2):
            with pytest.raises(decoding.SnapshotError):
                decode(app, {**byte_reading(5), 'written': True})

        assert len(decodes) == 2

    def test_the_order_of_the_keys_of_a_reading_does_not_matter(self, decodes):
        app = product(stored(1, 'U8', 0))
        reading = byte_reading(5)

        decode(app, reading)
        decode(app, dict(reversed(list(reading.items()))))

        assert len(decodes) == 1

    def test_the_cache_keeps_the_sixteen_latest_readings_and_forgets_the_oldest(self, decodes):
        app = product(stored(1, 'U8', 0))
        for value in range(16):
            decode(app, byte_reading(value))
        decode(app, byte_reading(0))
        assert len(decodes) == 16

        decode(app, byte_reading(16))
        decode(app, byte_reading(0))
        assert len(decodes) == 17

        decode(app, byte_reading(1))
        assert len(decodes) == 18

    def test_a_reading_that_cannot_be_written_as_json_is_still_cached_by_its_text(self, decodes):
        app = product(stored(1, 'U8', 0))
        reading = {**byte_reading(5), 'note': object}

        decode(app, reading)

        assert len(decodes) == 1


def reasons_by_cause():
    """The reason that the report gives for each cause that leaves a row without a usable value."""
    second_segment = row(decode(product(stored(2, 'U8', 4, segment=SECOND), code=TWO_SEGMENTS),
                                snapshot(image())), 2)
    internal = row(decode(internal_app(stored(2, 'U8', 4, segment=SECOND, Access='None')), internal_reading()), 2)
    inactive = row(decode(inactive_product(dynamic=HIDDEN_BY_SELECTOR),
                          snapshot(image((0, b'\x09'), (1, b'\x01')))), 1)
    no_effect = row(decode(selector_product(choose(1, when('1', rr(2))), free(1), free(2)), snapshot(image())), 1)
    conflict = row(decode(selector_product(choose(1, when('1', obj(1))), free(1), stored(2, 'E', 0),
                                           extra=calculation({'a': 1}, {'b': 2}, rl='a = b + 1;')),
                          snapshot(image((0, b'\x01')), **LINKED)), 1)
    unresolved_base = module_row(decode(module_product(module_ref(**{'A-1': 'x'})), snapshot(image())))
    return {
        'no storage': row(decode(product(free(1, 'E'))), 1),
        'type not decoded': field_row('Color', b'\x00'),
        'bit layout': field_row('U8', b'\x00', bit=1),
        'outside the union': row(decode(product(stored(1, 'U8', -1))), 1),
        'unresolved base': unresolved_base,
        'segment not read': second_segment,
        'outside the memory read': row(decode(product(stored(1, 'U8', 300))), 1),
        'internal region': internal,
        'value not defined': field_row('E', b'\x09'),
        'float marked invalid': field_row('DPT9', bytes([0x7f, 0xff])),
        'text pattern': row(text_report(b'12ab', kind='Digits', width=4), 1),
        'text ambiguous': row(text_report(b'Gr\xc3\xbc'), 1),
        'text unreadable': row(text_report(b'\xc3\x28\x9f'), 1),
        'no device effect': no_effect,
        'inactive': inactive,
        'contradicting calculations': conflict,
    }


class TestReasons:
    def test_every_cause_has_its_own_translated_reason(self, mcb_proven):
        rows = reasons_by_cause()

        assert all(translated(r['reason']) for r in rows.values())
        assert len({str(r['reason']) for r in rows.values()}) == len(rows)

    def test_the_causes_leave_the_value_empty_and_the_status_apart_from_decoded(self, mcb_proven):
        rows = reasons_by_cause()

        assert all(r['value'] is None and r['status'] != 'decoded' for r in rows.values())


class TestMissingElements:
    def source(self, **parts):
        return application_xml(program=PROGRAM, static=static_of(['U8'], stored(1, 'U8', 0)), **parts)

    def test_a_product_without_a_code_element_has_no_segment_to_read(self):
        xml = self.source().replace(f'<Code>{CODE}</Code>', '')

        report = decode(Application(ElementTree.fromstring(xml)), snapshot())

        assert row(report, 1)['status'] == 'unknown'
        assert report['unread_segments'] == [SEGMENT]

    def test_a_product_without_a_dynamic_part_shows_nothing(self):
        xml = self.source().replace('<Dynamic></Dynamic>', '')

        report = decode(Application(ElementTree.fromstring(xml)), snapshot(image((0, b'\x05'))))

        assert row(report, 1)['value'] == '5'
        assert row(report, 1)['visible'] is False
        assert report['visibility_reliable'] is True
