import pickle
import string

import pytest

from knxplain import i18n
from knxplain.i18n import Translated, english, language, message, set_language, t, t_plural, using_language

GERMAN = {
    '{count} device found.': '{count} Gerät gefunden.',
    '{count} devices found.': '{count} Geräte gefunden.',
    'Device {address} in room {room}.': 'Raum {room}: Gerät {address}.',
    'Kitchen': 'Küche',
}


@pytest.fixture(autouse=True)
def isolated_language(monkeypatch):
    # Language and catalog are process-wide; every test starts in English with a known catalog.
    monkeypatch.setitem(i18n._state, 'language', 'en')
    monkeypatch.setitem(i18n._CATALOGS, 'de', GERMAN)


def placeholders(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


class TestLanguage:
    def test_english_is_default_and_returns_the_source_text(self):
        assert language() == 'en'
        assert t('Kitchen') == 'Kitchen'

    def test_set_language_switches_translation_and_refuses_unknown_codes(self):
        set_language('de')
        assert t('Kitchen') == 'Küche'
        with pytest.raises(ValueError, match="'fr'"):
            set_language('fr')
        assert language() == 'de'

    @pytest.mark.parametrize('code, expected',
                             [('de', 'Küche'), ('en', 'Kitchen'), ('fr', 'Kitchen'), (None, 'Kitchen')])
    def test_using_language_overrides_for_one_block_only(self, code, expected):
        with using_language(code):
            assert t('Kitchen') == expected
        assert language() == 'en'

    def test_text_without_catalog_entry_stays_english(self):
        set_language('de')
        assert t('Unknown text {x}.', x=3) == 'Unknown text 3.'


class TestPlaceholders:
    def test_translation_may_reorder_named_placeholders(self):
        set_language('de')
        assert t('Device {address} in room {room}.', address='1.1.4', room='Bad') == 'Raum Bad: Gerät 1.1.4.'

    @pytest.mark.parametrize('count, expected', [(0, '0 Geräte gefunden.'), (1, '1 Gerät gefunden.'),
                                                 (2, '2 Geräte gefunden.'), (-1, '-1 Geräte gefunden.')])
    def test_plural_picks_the_singular_only_for_exactly_one(self, count, expected):
        set_language('de')
        assert t_plural('{count} device found.', '{count} devices found.', count) == expected

    def test_english_rebuilds_the_source_also_for_nested_translations(self):
        set_language('de')
        text = t('Device {address} in room {room}.', address='1.1.4', room=t('Kitchen'))
        assert text == 'Raum Küche: Gerät 1.1.4.'
        assert english(text) == 'Device 1.1.4 in room Kitchen.'
        assert english(t('Kitchen')) == 'Kitchen'

    def test_english_keeps_plain_strings_and_non_text_values(self):
        set_language('de')
        assert english('already plain') == 'already plain'
        assert english(t_plural('{count} device found.', '{count} devices found.', 3)) == '3 devices found.'

    def test_translated_text_survives_pickling_with_its_source(self):
        set_language('de')
        copy = pickle.loads(pickle.dumps(t('Device {address} in room {room}.', address='1.1.4', room='Bad')))
        assert copy == 'Raum Bad: Gerät 1.1.4.'
        assert english(copy) == 'Device 1.1.4 in room Bad.'

    def test_plural_passes_extra_placeholders_through(self):
        assert t_plural('{count} device in {room}.', '{count} devices in {room}.', 2, room='Bad') == '2 devices in Bad.'

    def test_text_with_literal_braces_is_left_alone_when_no_values_are_given(self):
        assert t('Use {braces} as they are.') == 'Use {braces} as they are.'


class TestMessage:
    def test_a_translated_text_keeps_its_source(self):
        text = message(ValueError(t('Reading aborted.')))

        assert isinstance(text, Translated)
        assert text.source == 'Reading aborted.'

    def test_a_plain_text_stays_plain(self):
        assert message(ValueError('disk gone')) == 'disk gone'

    @pytest.mark.parametrize('make', [lambda: KeyError(5),lambda: ValueError(), lambda: ValueError('a', 'b')])
    def test_an_error_without_one_text_gives_its_string(self, make):
        error = make()

        assert message(error) == str(error)

    def test_a_text_is_returned_as_it_is(self):
        text = t('Reading aborted.')

        assert message(text) is text


class TestShippedCatalog:
    def test_catalog_for_english_is_empty_and_unknown_language_has_none(self):
        assert i18n.catalog('en') == {}
        assert i18n._read('xx') == {}

    def test_catalog_falls_back_to_the_shipped_file(self, monkeypatch):
        monkeypatch.delitem(i18n._CATALOGS, 'de')
        assert i18n.catalog('de') == i18n._read('de')

    def test_unknown_language_message_lists_the_possible_codes(self):
        with pytest.raises(ValueError, match="Possible: en, de"):
            set_language('fr')

    def test_every_german_entry_keeps_the_placeholders_of_its_english_source(self):
        # A missing or renamed placeholder raises KeyError in t() at run time, so it is a defect in the data.
        shipped = i18n._read('de')
        assert shipped
        broken = {source: target for source, target in shipped.items() if placeholders(source) != placeholders(target)}
        assert broken == {}
