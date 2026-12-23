"""The encoding of text parameter values is read from the device bytes: only what the data proves is named."""
import pytest

from knxplain.configuration.text_encoding import (ALLOWED_ENCODINGS, EncodingVerdict, decode_text, decode_value,
                                                  determine_encoding, fits_pattern, text_bytes)

KUECHE_LATIN = 'Küche'.encode('iso-8859-1')
UEBER_UTF8 = 'Über'.encode('utf-8')  # 0xC3 0x9C: as ISO-8859-1 the second byte is a control character


class TestTextBytes:
    @pytest.mark.parametrize(('raw', 'text'), [(b'abc\0\xff\xff', b'abc'), (b'abc', b'abc'), (b'\0abc', b''),
                                               (b'', b'')])
    def test_the_value_ends_at_the_first_zero_byte(self, raw, text):
        assert text_bytes(raw) == text


class TestDecodeText:
    def test_a_valid_text_is_decoded(self):
        assert decode_text(UEBER_UTF8, 'utf-8') == 'Über'

    def test_bytes_that_the_encoding_cannot_decode_give_none(self):
        assert decode_text(KUECHE_LATIN, 'utf-8') is None

    @pytest.mark.parametrize('raw', [b'a\x01b', b'\x7f', b'tab\there'])
    def test_control_characters_are_not_text(self, raw):
        assert decode_text(raw, 'ascii') is None

    def test_a_latin_1_byte_in_the_c1_range_is_a_control_character(self):
        assert decode_text(UEBER_UTF8, 'iso-8859-1') is None


class TestFitsPattern:
    @pytest.mark.parametrize('pattern', [None, ''])
    def test_without_a_pattern_every_text_fits(self, pattern):
        assert fits_pattern('anything', pattern)

    def test_the_whole_text_must_match(self):
        assert fits_pattern('AB12', '[A-Z]+[0-9]+')
        assert not fits_pattern('AB12x', '[A-Z]+[0-9]+')
        assert not fits_pattern('xAB12', '[A-Z]+[0-9]+')

    def test_a_pattern_that_cannot_be_evaluated_excludes_nothing(self):
        assert fits_pattern('text', '([unclosed')


class TestDetermineEncoding:
    @pytest.mark.parametrize('make', [list, lambda: [b'', b'\0\0']])
    def test_without_filled_values_nothing_is_decided(self, make):
        verdict = determine_encoding(make())

        assert verdict == EncodingVerdict(None, ALLOWED_ENCODINGS, 'no_values')

    def test_plain_ascii_reads_alike_in_every_encoding(self):
        verdict = determine_encoding([b'Licht\0\0', b'Flur'])

        assert verdict == EncodingVerdict('ascii', ALLOWED_ENCODINGS, 'all_ascii')

    def test_a_latin_1_umlaut_leaves_only_iso_8859_1(self):
        verdict = determine_encoding([b'Flur', KUECHE_LATIN])

        assert verdict == EncodingVerdict('iso-8859-1', ('iso-8859-1',), 'only_candidate')

    def test_a_utf_8_umlaut_with_a_c1_byte_leaves_only_utf_8(self):
        verdict = determine_encoding([UEBER_UTF8 + b'\0'])

        assert verdict == EncodingVerdict('utf-8', ('utf-8',), 'only_candidate')

    def test_bytes_that_decode_in_two_encodings_stay_ambiguous(self):
        verdict = determine_encoding(['Küche'.encode('utf-8')])

        assert verdict == EncodingVerdict(None, ('utf-8', 'iso-8859-1'), 'ambiguous')

    def test_the_pattern_of_a_value_can_settle_an_ambiguity(self):
        verdict = determine_encoding(['Küche'.encode('utf-8')], ['[A-Za-zÄÖÜäöüß]+'])

        assert verdict == EncodingVerdict('utf-8', ('utf-8',), 'only_candidate')

    def test_each_pattern_applies_to_its_own_value_only(self):
        verdict = determine_encoding([b'123', 'Küche'.encode('utf-8')], ['[0-9]+', '[A-Za-zÄÖÜäöüß]+'])

        assert verdict.encoding == 'utf-8'

    def test_data_that_no_encoding_explains_has_no_candidate(self):
        verdict = determine_encoding([b'a\x01'])

        assert verdict == EncodingVerdict(None, (), 'no_candidate')

    def test_ascii_text_outside_its_pattern_is_not_reported_as_ascii(self):
        verdict = determine_encoding([b'abc'], ['[0-9]+'])

        assert verdict == EncodingVerdict(None, (), 'no_candidate')

    def test_values_of_different_encodings_exclude_each_other(self):
        verdict = determine_encoding([KUECHE_LATIN, UEBER_UTF8])

        assert verdict.encoding is None and verdict.reason == 'no_candidate'


class TestDecodeValue:
    def test_the_value_is_decoded_with_the_verdict_encoding_without_padding(self):
        verdict = EncodingVerdict('iso-8859-1', ('iso-8859-1',), 'only_candidate')

        assert decode_value(KUECHE_LATIN + b'\0\xff', verdict) == 'Küche'

    def test_without_an_encoding_only_ascii_is_certain(self):
        verdict = EncodingVerdict(None, ('utf-8', 'iso-8859-1'), 'ambiguous')

        assert decode_value(b'Flur', verdict) == 'Flur'
        assert decode_value('Küche'.encode('utf-8'), verdict) is None

    def test_a_value_outside_its_pattern_is_not_returned(self):
        verdict = EncodingVerdict('ascii', ALLOWED_ENCODINGS, 'all_ascii')

        assert decode_value(b'abc', verdict, '[0-9]+') is None
        assert decode_value(b'123', verdict, '[0-9]+') == '123'
