"""The server has no German text outside t() (plan 2026-12-01-i18n-server). The code holds English, German comes from de.json.

The same heuristic as for the interface finds German in the string literals of src/knxplain. Not counted: docstrings, literals in
t() and t_plural(), log calls and lines marked `i18n-ok` (log texts, identifiers, values that are stored or sent). Every file of
the server is checked.

Only the interface speaks two languages. Code that never reaches it (CLIs, the start of the server, the formula worker) is not
checked: it becomes English in a later step, without t()."""
import ast
import re
from pathlib import Path

from cross_cutting.test_i18n_interface import GERMAN, ROOT
from knxplain.i18n import language

SOURCE = ROOT / "src" / "knxplain"
TRANSLATING = {"t", "t_plural"}
LOGGERS = {"log", "logger", "logging"}


def _called(call: ast.Call) -> tuple[str, str]:
    """(owner, name) of the called function: ("", "t") for t(…), ("log", "info") for log.info(…)."""
    if isinstance(call.func, ast.Name):
        return "", call.func.id
    if isinstance(call.func, ast.Attribute):
        owner = call.func.value.id if isinstance(call.func.value, ast.Name) else ""
        return owner, call.func.attr
    return "", ""


def _skipped(tree: ast.AST, logs: bool = False) -> set[int]:
    """ids of the nodes whose literals do not count: docstrings, the texts of t() and t_plural(), log calls (unless `logs`)."""
    skipped: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node, clean=False):
            skipped.add(id(node.body[0].value))
        if not isinstance(node, ast.Call):
            continue
        owner, name = _called(node)
        if name in TRANSLATING:
            skipped.update(id(argument) for argument in node.args)
        elif owner in LOGGERS and not logs:
            skipped.add(id(node))
    return skipped


def _literals(node: ast.AST, skipped: set[int]):
    """(node, text) of every string literal; an f-string is one text with {} for each value."""
    if id(node) in skipped:
        return
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node, node.value
        return
    if isinstance(node, ast.JoinedStr):
        yield node, "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
        children = [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
    else:
        children = list(ast.iter_child_nodes(node))
    for child in children:
        yield from _literals(child, skipped)


def german_outside_t_py(path: Path, logs: bool = False) -> list[str]:
    """German literals outside t(). With `logs`, the texts of log calls count too."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)
    marked = lambda node: any("i18n-ok" in lines[number - 1] for number in {node.lineno, node.end_lineno})
    return [text for node, text in _literals(tree, _skipped(tree, logs)) if GERMAN.search(text) and not marked(node)]


NOT_INTERFACE = {"__main__.py", "settings.py", "configuration/formula_worker.py"}


def is_interface(name: str) -> bool:
    """False for code whose texts never reach the interface: the CLIs (cli.py, cli/) and NOT_INTERFACE."""
    parts = Path(name).parts
    return name not in NOT_INTERFACE and "cli" not in parts and parts[-1] != "cli.py"


def server_files() -> list[Path]:
    return sorted(path for path in SOURCE.rglob("*.py") if is_interface(str(path.relative_to(SOURCE))))


def test_no_file_of_the_server_has_german_text_outside_t() -> None:
    found = {str(path.relative_to(SOURCE)): german_outside_t_py(path)[:3] for path in server_files()}
    assert {name: texts for name, texts in found.items() if texts} == {}


ENGLISH = re.compile(r"[A-Za-z]{2,}(\s+[A-Za-z]{2,})+")


def _raised_texts(node: ast.AST) -> list[str]:
    """The literal parts of the text an exception is raised with: a string, an f-string, a + of them."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return ["".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)]
    if isinstance(node, ast.BinOp):
        return _raised_texts(node.left) + _raised_texts(node.right)
    return []


def english_in_raise(path: Path) -> list[str]:
    """Texts of `raise X("…")` outside t(): an error text reaches the interface, so it must be translated. `i18n-ok` on one of
    the lines of the raise marks a technical error (TypeError, protocol errors) or one that never leaves the server start."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args):
            continue
        if any("i18n-ok" in lines[number - 1] for number in range(node.lineno, node.end_lineno + 1)):
            continue
        found += [text for text in _raised_texts(node.exc.args[0]) if ENGLISH.search(text)]
    return found


def test_no_error_text_of_the_server_is_english_outside_t() -> None:
    found = {str(path.relative_to(SOURCE)): english_in_raise(path)[:3] for path in server_files()}
    assert {name: texts for name, texts in found.items() if texts} == {}


def test_the_raise_check_finds_english_and_skips_t_and_marked_lines(tmp_path) -> None:
    module = tmp_path / "a.py"
    module.write_text('def f(n):\n'
                      '    raise ValueError("Unknown group address")\n'
                      '    raise ValueError(f"Duplicate link {n}")\n'
                      '    raise ValueError(t("Duplicate link {n}", n=n))\n'
                      '    raise TypeError("CRC data must be bytes")  # i18n-ok: technical\n'
                      '    raise ValueError(n)\n'
                      '    raise KeyError("x")\n', encoding="utf-8")
    assert english_in_raise(module) == ["Unknown group address", "Duplicate link {}"]


def test_the_checker_finds_german_and_skips_t_docstrings_logs_and_marked_lines(tmp_path) -> None:
    module = tmp_path / "a.py"
    module.write_text('"""Modul für Geräte."""\n'
                      'def f(name):\n'
                      '    """Prüft das Gerät."""\n'
                      '    log.info("Gerät %s gelesen", name)\n'
                      '    a = t("Device missing")\n'
                      '    b = t_plural("{count} device", "{count} devices", 2)\n'
                      '    c = "Ein"  # i18n-ok: value sent to the bus\n'
                      '    d = t("Saved: {names}.", names=", ".join(["Küche"]))\n'
                      '    raise ValueError("Gerät fehlt")\n'
                      'e = f"Treffer für {n} Ebenen {m!r}"\n', encoding="utf-8")
    assert german_outside_t_py(module) == ["Küche", "Gerät fehlt", "Treffer für {} Ebenen {}"]


def translated_at_import(tree: ast.AST, inside: bool = False) -> list[int]:
    """Lines of t() and t_plural() calls that run at import, before the language is set: outside every function and lambda."""
    if isinstance(tree, ast.Call) and _called(tree)[1] in TRANSLATING and not inside:
        return [tree.lineno]
    inside = inside or isinstance(tree, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
    return [line for child in ast.iter_child_nodes(tree) for line in translated_at_import(child, inside)]


def test_no_text_is_translated_at_import() -> None:
    found = {str(path.relative_to(SOURCE)): translated_at_import(ast.parse(path.read_text(encoding="utf-8"))) for path in server_files()}
    assert {name: lines for name, lines in found.items() if lines} == {}


def test_the_import_check_finds_a_module_constant() -> None:
    tree = ast.parse('LIMIT = t("Too many functions at once")\n'
                     'class A:\n    TITLE = t("Devices")\n'
                     'def limit():\n    return t("Too many functions at once")\n'
                     'LABEL = lambda: t("Device")\n')
    assert translated_at_import(tree) == [1, 3]


def test_only_code_of_the_interface_is_checked() -> None:
    assert [is_interface(name) for name in ("programming/cli.py", "products/cli/collect.py", "settings.py", "__main__.py",
                                            "programming/service.py", "web/routes/projects.py")] == [False] * 4 + [True] * 2
