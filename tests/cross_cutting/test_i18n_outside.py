"""Code outside the interface speaks English only (plan 2026-12-02-english-outside-interface).

The command line, the log, the scripts and the reports have no German text and no t() or t_plural(). Only the interface is
bilingual. The log is English everywhere, also in code that the interface uses."""
import ast
from pathlib import Path

from cross_cutting.test_i18n_interface import ROOT
from cross_cutting.test_i18n_server import SOURCE, TRANSLATING, _called, german_outside_t_py, is_interface

SCRIPTS = ROOT / "scripts"


def outside_files() -> list[Path]:
    server = [path for path in SOURCE.rglob("*.py") if not is_interface(str(path.relative_to(SOURCE)))]
    return sorted(server + list(SCRIPTS.rglob("*.py")))


def _name(path: Path) -> str:
    return str(path.relative_to(ROOT))


def translating_lines(path: Path) -> list[int]:
    """Lines of the t() and t_plural() calls in the file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Call) and _called(node)[1] in TRANSLATING]


def test_code_outside_the_interface_has_no_german_text() -> None:
    found = {_name(path): german_outside_t_py(path, logs=True)[:3] for path in outside_files()}
    assert {name: texts for name, texts in found.items() if texts} == {}


def test_code_outside_the_interface_does_not_translate() -> None:
    found = {_name(path): translating_lines(path) for path in outside_files()}
    assert {name: lines for name, lines in found.items() if lines} == {}


def test_no_log_message_of_the_server_is_german() -> None:
    log_only = lambda path: [text for text in german_outside_t_py(path, logs=True) if text not in german_outside_t_py(path)]
    found = {str(path.relative_to(SOURCE)): log_only(path)[:3] for path in sorted(SOURCE.rglob("*.py"))}
    assert {name: texts for name, texts in found.items() if texts} == {}


def test_the_checker_counts_log_texts_only_when_asked(tmp_path) -> None:
    module = tmp_path / "a.py"
    module.write_text('def f(name):\n'
                      '    log.info("Gerät %s gelesen", name)\n'
                      '    log.info("Gerät %s gelesen", name)  # i18n-ok: test\n', encoding="utf-8")
    assert german_outside_t_py(module) == []
    assert german_outside_t_py(module, logs=True) == ["Gerät %s gelesen"]
