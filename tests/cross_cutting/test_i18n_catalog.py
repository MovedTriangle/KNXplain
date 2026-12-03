"""The German catalog (src/knxplain/i18n/de.json) fits the code: every text in t() or t_plural() (Python) and t() or tPlural() (JS)
has a German entry, every entry is used, placeholders match. Only literal texts count: t(f"...") or t(name) are not found, so the
code passes texts as literals and the values as named placeholders."""
import ast
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "knxplain"
CATALOG = ROOT / "i18n" / "de.json"
STRING = r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\''
SINGLE = re.compile(r"\bt\(\s*(?:" + STRING + r")")
PLURAL = re.compile(r"\btPlural\(\s*(?:" + STRING + r")\s*,\s*(?:" + STRING + r")")
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _literal(double: str | None, single: str | None) -> str:
    return ast.literal_eval(f'"{double}"' if double is not None else f"'{single}'")


class _MarkedTexts(HTMLParser):
    """The texts translate.js translates in a page: the text of an element with data-i18n, an attribute named in data-i18n-<name>."""

    VOID = {"meta", "link", "img", "input", "br", "hr", "source"}

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []
        self.open: list[tuple[int, list[str]]] = []  # (depth of the marked element, its text parts)
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        names = dict(attrs)
        self.texts += [value for name, value in attrs if f"data-i18n-{name}" in names and value]
        if tag in self.VOID:
            return
        self.depth += 1
        if "data-i18n" in names:
            self.open.append((self.depth, []))

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self.open and self.open[-1][0] == self.depth:
            self.texts.append(" ".join("".join(self.open.pop()[1]).split()))
        self.depth -= 1

    def handle_data(self, data):
        if self.open:
            self.open[-1][1].append(data)


def _python_texts(source: str) -> list[str]:
    texts = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, (ast.Name, ast.Attribute)):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
        count = {"t": 1, "t_plural": 2}.get(name)
        if count is None or len(node.args) < count:
            continue
        arguments = node.args[:count]
        if all(isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in arguments):
            texts.extend(arg.value for arg in arguments)
    return texts


def _texts_of(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        return _python_texts(source)
    if path.suffix == ".html":
        page = _MarkedTexts()
        page.feed(source)
        return [text for text in page.texts if text]
    texts = [_literal(*m.groups()) for m in SINGLE.finditer(source)]
    for match in PLURAL.finditer(source):
        groups = match.groups()
        texts += [_literal(*groups[:2]), _literal(*groups[2:])]
    return texts


def translated_texts(root: Path) -> dict[str, set[str]]:
    """Literal text -> files that pass it to t(), t_plural() or tPlural() (*.py, *.js) or mark it with data-i18n (*.html), below `root`."""
    found: dict[str, set[str]] = {}
    for path in [*root.rglob("*.py"), *root.rglob("*.js"), *root.rglob("*.html")]:
        for text in _texts_of(path):
            found.setdefault(text, set()).add(str(path.relative_to(root)))
    return found


def german() -> dict[str, str]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def missing(root: Path, catalog: dict[str, str]) -> list[str]:
    return sorted(f"{', '.join(sorted(files))}: {text!r}" for text, files in translated_texts(root).items() if text not in catalog)


def test_every_text_in_t_has_a_german_entry() -> None:
    assert missing(ROOT, german()) == []


def test_every_german_entry_is_used() -> None:
    assert sorted(set(german()) - set(translated_texts(ROOT))) == []


def test_the_placeholders_match() -> None:
    assert [key for key, value in german().items() if set(PLACEHOLDER.findall(key)) != set(PLACEHOLDER.findall(value))] == []


def test_the_catalog_is_sorted_json() -> None:
    text = CATALOG.read_text(encoding="utf-8")
    assert text == json.dumps(german(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def test_the_marked_texts_of_a_page_count_too(tmp_path) -> None:
    (tmp_path / "a.html").write_text('<a href="#m" data-i18n>Skip  to\n content</a><input placeholder="Search" data-i18n-placeholder>'
                                     '<p data-i18n>Choose a <b>project</b>.</p><p>Free</p>', encoding="utf-8")
    assert set(translated_texts(tmp_path)) == {"Skip to content", "Search", "Choose a project."}


def test_the_checker_finds_a_text_without_an_entry(tmp_path) -> None:
    (tmp_path / "a.py").write_text(
        'message = t(\n    "Saved: " "{names}.", names=x\n)\n'
        'other = t_plural("{count} " "device", "{count} " "devices", n)\n',
        encoding="utf-8",
    )
    (tmp_path / "b.js").write_text("const x = Kit.t('Save'); const y = tPlural(\"one\", \"many\", 2); const z = get('no');\n", encoding="utf-8")
    assert set(translated_texts(tmp_path)) == {"Saved: {names}.", "{count} device", "{count} devices", "Save", "one", "many"}
    assert missing(tmp_path, {"Save": "Speichern"}) == ["a.py: 'Saved: {names}.'", "a.py: '{count} device'", "a.py: '{count} devices'",
                                                         "b.js: 'many'", "b.js: 'one'"]
    assert set(translated_texts(tmp_path)) >= {"Save"} and _literal(None, "it\\'s") == "it's"
