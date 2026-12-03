"""The encoding of text parameter values follows from the data and the allowed encodings."""
import pytest

from knxplain.configuration.text_encoding import (ALLOWED_ENCODINGS, EncodingVerdict, decode_text, decode_value,
                                                  determine_encoding, fits_pattern, text_bytes)

LATIN1 = 'Gerätesperre'.encode('latin-1')
UTF8_UMLAUT = 'Küche'.encode('utf-8')


def verdict(*values, patterns=None):
    return determine_encoding(values, patterns)


def test_text_ends_at_the_first_zero_byte():
    assert text_bytes(b'Licht\0\0\xff') == b'Licht'
    assert text_bytes(b'') == b'' and text_bytes(b'\0abc') == b''


@pytest.mark.parametrize('data,encoding,expected', [
    (b'Licht', 'ascii', 'Licht'), (b'Licht', 'utf-8', 'Licht'), (b'Licht', 'iso-8859-1', 'Licht'),
    (LATIN1, 'iso-8859-1', 'Gerätesperre'), (LATIN1, 'utf-8', None), (LATIN1, 'ascii', None),
    (UTF8_UMLAUT, 'utf-8', 'Küche'), (UTF8_UMLAUT, 'iso-8859-1', 'KÃ¼che'),
    (b'Bad\x01', 'ascii', None), (b'Bad\x85', 'iso-8859-1', None), (b'Bad\x7f', 'utf-8', None)])
def test_decoding_is_strict_and_rejects_control_characters(data, encoding, expected):
    assert decode_text(data, encoding) == expected


@pytest.mark.parametrize('text,pattern,fits', [('Licht', None, True), ('Licht', '', True), ('Licht', '[A-Za-z]+', True),
                                               ('Licht 1', '[A-Za-z]+', False), ('x', '(', True)])
def test_pattern_lists_the_allowed_values_and_an_unusable_pattern_excludes_nothing(text, pattern, fits):
    assert fits_pattern(text, pattern) is fits


@pytest.mark.parametrize('values', [[], [b'\0\0\0'], [b'', b'\0']], ids=['no_values', 'only_zero_bytes', 'only_empty_values'])
def test_no_values_or_only_empty_values_determine_nothing(values):
    assert determine_encoding(values) == EncodingVerdict(None, ALLOWED_ENCODINGS, 'no_values')


def test_plain_ascii_is_certain_for_every_candidate():
    result = verdict(b'Licht\0\0', b'Jalousie', b'\0\0')
    assert result == EncodingVerdict('ascii', ALLOWED_ENCODINGS, 'all_ascii')


def test_bytes_that_are_no_utf8_leave_latin1():
    result = verdict(b'Licht', LATIN1)
    assert result == EncodingVerdict('iso-8859-1', ('iso-8859-1',), 'only_candidate')


def test_a_character_that_latin1_cannot_hold_as_text_leaves_utf8():
    result = verdict(b'Preis', 'Preis €'.encode('utf-8'))
    assert result == EncodingVerdict('utf-8', ('utf-8',), 'only_candidate')


def test_one_ambiguous_value_alone_stays_undetermined_but_another_value_can_decide():
    alone = verdict(b'Bad', UTF8_UMLAUT)
    assert alone.encoding is None and alone.reason == 'ambiguous' and alone.candidates == ('utf-8', 'iso-8859-1')
    decided = verdict(UTF8_UMLAUT, LATIN1)
    assert decided.encoding == 'iso-8859-1' and decided.reason == 'only_candidate'


def test_the_pattern_can_decide_between_candidates():
    pattern = '[a-zü]+'
    assert verdict(b'\xc3\xbc', patterns=[pattern]) == EncodingVerdict('utf-8', ('utf-8',), 'only_candidate')


def test_no_encoding_fits_when_the_values_contradict_each_other():
    result = verdict(b'Bad\x01')
    assert result.encoding is None and result.candidates == () and result.reason == 'no_candidate'
    assert verdict(LATIN1, 'Preis €'.encode('utf-8')).reason == 'no_candidate'
    assert verdict(b'Licht', patterns=['[0-9]+']).reason == 'no_candidate'


def test_values_are_read_under_the_verdict_and_ascii_stays_certain_without_one():
    determined = verdict(LATIN1)
    assert decode_value(LATIN1 + b'\0\0', determined) == 'Gerätesperre'
    assert decode_value(b'Licht\0', determined) == 'Licht'
    undetermined = verdict(UTF8_UMLAUT)
    assert decode_value(b'Licht\0', undetermined) == 'Licht'
    assert decode_value(UTF8_UMLAUT, undetermined) is None
    assert decode_value(b'Licht', determined, '[0-9]+') is None
