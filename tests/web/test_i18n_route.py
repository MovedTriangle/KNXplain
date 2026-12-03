"""/i18n.js: the language of KNXplain and the German catalog for the interface, served by the launcher for both pages."""
import json

import pytest
from fastapi.testclient import TestClient

import knxplain.i18n as i18n
from knxplain.i18n import set_language
from knxplain.web.launcher import Launcher


@pytest.fixture
def server(tmp_path):
    (tmp_path / "projects").mkdir()
    with TestClient(Launcher(tmp_path / "projects")) as client:
        yield client
    set_language("en")


def payload(response) -> dict:
    prefix = "globalThis.KNXPLAIN_I18N = "
    first = response.text.splitlines()[0]
    assert first.startswith(prefix) and first.endswith(";")
    return json.loads(first[len(prefix):-1])


def test_english_has_no_catalog(server) -> None:
    set_language("en")
    response = server.get("/i18n.js")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/javascript")
    assert payload(response) == {"language": "en", "locale": "en-US", "catalog": {}}
    assert "no-cache" in response.headers["cache-control"]


def test_german_brings_its_catalog_and_sets_the_page_language(server, monkeypatch) -> None:
    monkeypatch.setattr(i18n, "_CATALOGS", {"de": {"Save": "Speichern"}})
    set_language("de")
    response = server.get("/i18n.js")
    assert payload(response) == {"language": "de", "locale": "de-DE", "catalog": {"Save": "Speichern"}}
    assert "document.documentElement.lang" in response.text


def test_the_virtual_page_serves_the_language_and_translate_js(tmp_path) -> None:
    set_language("en")
    from knxplain.web.virtual import create_virtual_app
    with TestClient(create_virtual_app(tmp_path / "virtual")) as client:
        assert payload(client.get("/i18n.js"))["language"] == "en"
        script = client.get("/translate.js")
        assert script.status_code == 200 and script.headers["content-type"].startswith("text/javascript")
        assert "applyToPage" in script.text


def test_the_virtual_page_loads_the_language_before_its_script() -> None:
    from knxplain.web.app import STATIC
    scripts = [line.strip() for line in (STATIC / "virtual.html").read_text(encoding="utf-8").splitlines() if "<script" in line]
    assert scripts[0].startswith('<script src="/i18n.js') and scripts[1].startswith('<script src="/translate.js')
    assert scripts[2].startswith('<script type="module" src="/virtual.js')


def test_both_pages_load_it_before_every_other_script() -> None:
    from knxplain.web.app import STATIC
    for page in ("index.html", "landing.html"):
        html = (STATIC / page).read_text(encoding="utf-8")
        scripts = [line.strip() for line in html.splitlines() if "<script" in line]
        assert scripts[0].startswith('<script src="/i18n.js'), page
        assert '<script src="/translate.js' in scripts[1], page
