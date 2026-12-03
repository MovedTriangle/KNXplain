"""A history message keeps its English source (plan 2026-12-02-english-outside-interface, Task 3). The check itself is the autouse
fixture english_history in tests/conftest.py: every test that writes the history runs it."""
import pytest
from conftest import RAW, own_text

from knxplain.i18n import t, t_plural
from knxplain.projects.storage import ProjectStore


def test_own_text_keeps_t_and_its_t_values_and_drops_plain_values() -> None:
    nested = t("Saved: {messages}.", messages=t_plural("{count} device", "{count} devices", 2))
    assert [own_text(t("Devices")), own_text(nested), own_text(t("Saved: {messages}.", messages="Küche"))] == [
        "Devices", "Saved: {} devices.", "Saved: {}."]


def test_a_message_built_from_t_with_an_f_string_or_plus_is_refused(tmp_path) -> None:
    store = ProjectStore.create(tmp_path / "project.json", RAW, name="Haus")
    for lost in (f"{t('Devices')}: 2", t("Devices") + " 2"):
        with pytest.raises(AssertionError, match="without English source"):
            store.save("edit", [lost])
    store.save("edit", [t("Saved: {messages}.", messages="Küche")])
    assert store.meta["history"][-1]["detail"] == "Saved: Küche."
