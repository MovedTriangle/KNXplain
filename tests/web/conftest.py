"""Shared setup of the web tests."""
import pytest

from knxplain import i18n


@pytest.fixture(autouse=True)
def isolated_language(monkeypatch):
    """Each test starts in English, and a `set_language` in a test ends with it. mutmut runs all tests twice in one
    process, so a language that stays set changes the texts of the second run."""
    monkeypatch.setitem(i18n._state, 'language', i18n.DEFAULT_LANGUAGE)
