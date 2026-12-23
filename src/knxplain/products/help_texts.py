"""Info texts of a product near a parameter (spec Stufe 4, help texts). No I/O.

A product database can carry hints as separators with UIHint Information or Error between its parameters. They belong to
the
parameter block (or, without one, the channel) they stand in; a parameter shown in the same block gets them. Most
product databases
carry none, and a separator inside a hidden branch is shown too: the sidebar says these are hints of the product, not
checked rules."""

from __future__ import annotations

from xml.etree.ElementTree import Element

from knxplain.products.application import Application

SCOPES = {"ParameterBlock", "Channel"}
HINTS = {"Information", "Error"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _walk(
    node: Element, scope: int, texts: dict[int, list[str]], refs: dict[str, set[int]], counter: list[int]
) -> None:
    for child in node:
        tag = _local(child.tag)
        if tag in SCOPES:
            counter[0] += 1
            _walk(child, counter[0], texts, refs, counter)
            continue
        if tag == "ParameterSeparator" and child.get("UIHint") in HINTS and (child.get("Text") or "").strip():
            texts.setdefault(scope, []).append(child.get("Text").strip())
        elif tag == "ParameterRefRef" and child.get("RefId"):
            refs.setdefault(child.get("RefId"), set()).add(scope)
        _walk(child, scope, texts, refs, counter)


def localized_text(app: Application, parameter_id: str, language: str = "de-DE") -> str | None:
    """The text of a parameter in a language from the translations of the product file: of its ParameterRef, else of the
    Parameter
    it refers to. None without a translation. A manual in German finds the German text, not the English one of the
    product data."""
    root = getattr(app, "root", None)
    if root is None:
        return None
    refs = {e.get("Id"): e.get("RefId") for e in app.program.iter() if _local(e.tag) == "ParameterRef"}
    wanted = {parameter_id, refs.get(parameter_id)} - {None}
    for language_node in (n for n in root.iter() if _local(n.tag) == "Language" and n.get("Identifier") == language):
        texts = {
            element.get("RefId"): translation.get("Text")
            for element in language_node.iter()
            if _local(element.tag) == "TranslationElement"
            for translation in element
            if _local(translation.tag) == "Translation"
            and translation.get("AttributeName") == "Text"
            and element.get("RefId") in wanted
        }
        for key in (parameter_id, refs.get(parameter_id)):
            if texts.get(key):
                return texts[key].strip()
    return None


def info_texts(app: Application, parameter_id: str) -> list[str]:
    """The info texts of the blocks or channels that show the parameter, in their order, without repeats."""
    # The direct child: ModuleDefs come first in the schema and hold Dynamic parts of their own.
    dynamic = next((n for n in app.program if _local(n.tag) == "Dynamic"), None)
    if dynamic is None:
        return []
    texts: dict[int, list[str]] = {}
    refs: dict[str, set[int]] = {}
    _walk(dynamic, 0, texts, refs, [0])
    found: list[str] = []
    for scope in sorted(refs.get(parameter_id, set())):
        found += [text for text in texts.get(scope, []) if text not in found]
    return found
