"""The language of KNXplain (spec 2026-11-30-i18n-design): read from knxplain.toml at the start, English without an entry. The code
holds English texts, a German catalog maps them to German."""
from pathlib import Path

import pytest

import knxplain.i18n as i18n
from knxplain.i18n import DEFAULT_LANGUAGE, LANGUAGES, Translated, catalog, english, language, set_language, t, t_plural
from knxplain.settings import SettingsError, ui_settings

GERMAN = {"Save": "Speichern", "Saved: {names}.": "Gespeichert: {names}.", "{count} device": "{count} Gerät",
          "{count} devices": "{count} Geräte"}


@pytest.fixture
def german(monkeypatch):
    monkeypatch.setattr(i18n, "_CATALOGS", {"de": GERMAN})
    set_language("de")
    yield
    set_language(DEFAULT_LANGUAGE)


def test_english_is_the_default_and_the_text_itself() -> None:
    assert (LANGUAGES, DEFAULT_LANGUAGE) == (("en", "de"), "en")
    set_language(DEFAULT_LANGUAGE)
    assert t("Save") == "Save" and catalog("en") == {}


def test_german_comes_from_the_catalog_with_named_placeholders(german) -> None:
    assert language() == "de"
    assert t("Save") == "Speichern"
    assert t("Saved: {names}.", names="A, B") == "Gespeichert: A, B."


def test_a_text_without_an_entry_stays_english(german) -> None:
    assert t("Not translated yet") == "Not translated yet"
    assert t("Open {name}", name="Haus") == "Open Haus"


def test_the_plural_form_follows_the_count(german) -> None:
    assert t_plural("{count} device", "{count} devices", 1) == "1 Gerät"
    assert t_plural("{count} device", "{count} devices", 3) == "3 Geräte"
    set_language("en")
    assert (t_plural("{count} device", "{count} devices", 1), t_plural("{count} device", "{count} devices", 0)) == ("1 device", "0 devices")


def test_an_unknown_language_is_refused() -> None:
    before = language()
    with pytest.raises(ValueError):
        set_language("fr")
    assert language() == before


def test_the_german_catalog_ships_with_the_package() -> None:
    de = catalog("de")
    assert isinstance(de, dict)
    assert len(de) > 100 and any("Licht" in key or "Device" in key for key in de.keys())


def write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "knxplain.toml"
    path.write_text(content, encoding="utf-8")
    return path


def test_the_language_is_read_from_the_ui_section(tmp_path) -> None:
    assert ui_settings(write(tmp_path, '[ui]\nlanguage = "de"\n'), {}) == {"language": "de"}
    assert ui_settings(write(tmp_path, "[server]\nport = 8480\n"), {}) == {"language": "en"}
    assert ui_settings(tmp_path / "missing.toml", {}) == {"language": "en"}


@pytest.mark.parametrize("content", ['[ui]\nlanguage = "fr"\n', "[ui]\nlanguage = 5\n"])
def test_an_unknown_language_in_the_file_stops_the_start(tmp_path, content) -> None:
    with pytest.raises(SettingsError, match="language"):
        ui_settings(write(tmp_path, content), {})


def test_the_example_configuration_names_the_language() -> None:
    example = Path(__file__).resolve().parents[2] / "knxplain.example.toml"
    assert ui_settings(example, {}) == {"language": DEFAULT_LANGUAGE}
    assert '\nlanguage = "' in example.read_text(encoding="utf-8")  # an explicit entry, not the fallback default


def test_english_rebuilds_the_source_with_its_values(german) -> None:
    saved, plain = t("Saved: {names}.", names="Küche"), t("Save")
    assert (saved, english(saved), plain, english(plain)) == ("Gespeichert: Küche.", "Saved: Küche.", "Speichern", "Save")


def test_english_puts_translated_values_in_english_too(german) -> None:
    nested = t("Saved: {names}.", names=t_plural("{count} device", "{count} devices", 2))
    assert (nested, english(nested)) == ("Gespeichert: 2 Geräte.", "Saved: 2 devices.")


def test_english_of_plural_forms(german) -> None:
    assert [english(t_plural("{count} device", "{count} devices", n)) for n in (1, 2)] == ["1 device", "2 devices"]


def test_english_leaves_plain_and_changed_texts_alone(german) -> None:
    upper = t("Save").upper()
    assert (english("Küche"), english(upper), type(upper)) == ("Küche", "SPEICHERN", str)


def test_english_does_not_format_a_source_without_values() -> None:
    assert english(Translated("a {b}", "a {b}", {})) == "a {b}"


def test_a_translated_text_survives_copy_and_pickle(german) -> None:
    import copy
    import pickle
    saved = t("Saved: {names}.", names=t("Save"))
    for again in (copy.deepcopy(saved), pickle.loads(pickle.dumps(saved))):
        assert (again, english(again)) == ("Gespeichert: Speichern.", "Saved: Save.")
