"""The interface has no German text outside t() (plan 2026-11-30-i18n-interface). The code holds English, German comes from de.json.

German is found by a heuristic: an umlaut, ß or a German function word in a string literal of web/static (JS) or a text or a shown
attribute of an HTML page. Not counted: literals in t() and tPlural(), comments, HTML elements with data-i18n (attributes with
data-i18n-<name>) and lines marked `i18n-ok` (identifiers of the server such as the source word "gerät"). Every file of web/static is
checked; the heuristic misses single German words without umlaut or function word, so new texts go into t() from the start."""
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "src" / "knxplain" / "web" / "static"
WORDS = ("der die das und ist nicht ein eine einen mit für zu zum zur im den dem des von auf wird werden kein keine bitte noch oder "
         "nur sich bei nach aus sie bereits alle neu").split()
SUFFIXES = r"\w+(?:ung|ungen|keit|heit|lich|isch|ieren|iert)\b"
GERMAN = re.compile(r"[äöüÄÖÜß]|\b(?:" + "|".join(WORDS) + r")\b|\b" + SUFFIXES, re.IGNORECASE)
LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'|`((?:[^`\\]|\\.)*)`')
IN_T = re.compile(r"\b(?:t|tPlural)\(\s*$")
PLURAL_SECOND = re.compile(r"\btPlural\(\s*(?:\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*')\s*,\s*$")
SHOWN_ATTRIBUTES = ("title", "aria-label", "placeholder", "alt")


def _without_comments(source: str) -> str:
    """The source with // and /* */ comments blanked (same length, so offsets stay); quotes are respected."""
    out, i, quote = list(source), 0, None
    while i < len(source):
        char = source[i]
        if quote:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = None
        elif char in "\"'`":
            quote = char
        elif source.startswith("//", i) and (i == 0 or source[i - 1] not in "\\:"):
            end = source.find("\n", i)
            end = len(source) if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
            continue
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            end = len(source) if end < 0 else end + 2
            out[i:end] = [c if c == "\n" else " " for c in source[i:end]]
            i = end
            continue
        i += 1
    return "".join(out)


def _german_in_js(source: str) -> list[str]:
    clean = _without_comments(source)
    lines = source.splitlines()
    found = []
    for match in LITERAL.finditer(clean):
        text = next(group for group in match.groups() if group is not None)
        before = clean[:match.start()]
        line = lines[before.count("\n")] if lines else ""
        if not GERMAN.search(text) or "i18n-ok" in line or IN_T.search(before) or PLURAL_SECOND.search(before):
            continue
        found.append(text)
    return found


class _Page(HTMLParser):
    """Texts and shown attributes of a page, except the ones marked for translate.js (data-i18n, data-i18n-<attribute>)."""

    VOID = {"meta", "link", "img", "input", "br", "hr", "source"}

    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []
        self.marked: list[bool] = []
        self.script = False

    def handle_starttag(self, tag, attrs):
        names = dict(attrs)
        self.found += [value for name, value in attrs if name in SHOWN_ATTRIBUTES and value and f"data-i18n-{name}" not in names]
        if tag == "script":
            self.script = True
        if tag not in self.VOID:
            self.marked.append("data-i18n" in names or bool(self.marked and self.marked[-1]))

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = False
        if tag not in self.VOID and self.marked:
            self.marked.pop()

    def handle_data(self, data):
        if not self.script and data.strip() and not (self.marked and self.marked[-1]):
            self.found.append(data.strip())


def german_outside_t(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    if path.suffix == ".html":
        page = _Page()
        page.feed(source)
        return [text for text in page.found if GERMAN.search(text)]
    return _german_in_js(source)


def interface_files() -> list[Path]:
    return sorted(path for path in STATIC.iterdir() if path.suffix in (".js", ".html"))


def test_no_file_of_the_interface_has_german_text_outside_t() -> None:
    found = {path.name: german_outside_t(path)[:3] for path in interface_files()}
    assert {name: texts for name, texts in found.items() if texts} == {}


CSS_CONTENT = re.compile(r'^(?P<selector>[^{]*)\{[^}]*content:\s*"(?P<text>[^"]*)"', re.MULTILINE)


GERMAN_PAGE = 'html[lang="de"]'


def untranslated_css_content(path: Path) -> list[str]:
    """CSS cannot call t(): a `content` text with letters is English and needs a rule for the German page with the same selector
    (html[lang="de"] <selector>). Returns the selectors of texts without one."""
    source = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    rules = [(m["selector"].strip(), m["text"]) for m in CSS_CONTENT.finditer(source)]
    german = {selector[len(GERMAN_PAGE):].strip() for selector, _ in rules if selector.startswith(GERMAN_PAGE)}
    return [selector for selector, text in rules if re.search(r"[A-Za-zÄÖÜäöüß]", text)
            and not selector.startswith(GERMAN_PAGE) and selector not in german]


def test_every_css_content_text_has_its_german_rule() -> None:
    assert {path.name: untranslated_css_content(path) for path in STATIC.glob("*.css") if untranslated_css_content(path)} == {}


def test_the_css_checker_wants_a_german_rule_for_every_text(tmp_path) -> None:
    sheet = tmp_path / "a.css"
    sheet.write_text('.a::before { content: "Error: "; }\nhtml[lang="de"] .a::before { content: "Fehler: "; }\n.b::before { content: "Hinweis: "; }\n'
                     '.c::before { content: "↳ "; }\n', encoding="utf-8")
    assert untranslated_css_content(sheet) == [".b::before"]


def test_the_checker_finds_german_and_skips_t_and_comments(tmp_path) -> None:
    script = tmp_path / "a.js"
    script.write_text('const a = "Änderung speichern"; const b = t("Save"); // Kommentar für Fachleute\n'
                      '/* Hinweis für die Ansicht */ const c = "Save"; const d = tPlural("{count} device", "{count} Gerät", 2);\n'
                      'const e = { gerät: "Gerät gelesen" }; // i18n-ok: source word of the server\n'
                      "const f = `Treffer in den ${n} Ebenen`; const g = \"Planung\"; const h = \"the setting\";\n", encoding="utf-8")
    assert german_outside_t(script) == ["Änderung speichern", "Treffer in den ${n} Ebenen", "Planung"]


def test_the_checker_reads_texts_and_shown_attributes_of_a_page(tmp_path) -> None:
    page = tmp_path / "a.html"
    page.write_text('<html><body><a href="#main" title="Zum Inhalt">Zum Inhalt springen</a><p data-i18n>Skip</p>'
                    '<p data-i18n><b>Fett für alle</b></p><button aria-label="Schließen" data-i18n-aria-label>x</button>'
                    "<script>const a = 'Text für niemand';</script><img alt=\"Logo\" src=\"/x.svg\"></body></html>", encoding="utf-8")
    assert german_outside_t(page) == ["Zum Inhalt", "Zum Inhalt springen"]
