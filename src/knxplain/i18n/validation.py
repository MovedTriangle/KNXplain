"""Validation errors of pydantic as short texts in the language of knxplain.

Pydantic writes its own English ("String should have at least 1 character", a link to its website). The interface shows
one
line per error instead: the field and a text of knxplain. The text of an own validator (a ValueError with a t() text)
stays.
"""
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from knxplain.i18n import t, t_plural

LOCATION_PREFIXES = {"body", "query", "path", "header", "cookie"}  # as LOCATION_PREFIXES in web/static/api.js


def _limit(ctx: dict[str, Any]) -> str | None:
    if "ge" in ctx:
        return t("At least {limit}.", limit=ctx["ge"])
    if "le" in ctx:
        return t("At most {limit}.", limit=ctx["le"])
    if "gt" in ctx:
        return t("Greater than {limit}.", limit=ctx["gt"])
    if "lt" in ctx:
        return t("Less than {limit}.", limit=ctx["lt"])
    return None


def _length(kind: str, ctx: dict[str, Any]) -> str | None:
    minimum, maximum = ctx.get("min_length"), ctx.get("max_length")
    if kind == "string_too_short" and minimum == 1:
        return t("Please enter a value.")
    if kind == "string_too_short" and isinstance(minimum, int):
        return t_plural("At least {count} character.", "At least {count} characters.", minimum)
    if kind == "string_too_long" and isinstance(maximum, int):
        return t_plural("At most {count} character.", "At most {count} characters.", maximum)
    if kind == "too_short" and isinstance(minimum, int):
        return t_plural("At least {count} entry.", "At least {count} entries.", minimum)
    if kind == "too_long" and isinstance(maximum, int):
        return t_plural("At most {count} entry.", "At most {count} entries.", maximum)
    return None


def _kind_text(kind: str) -> str | None:
    texts = {
        "missing": lambda: t("This field is required."),
        "int_parsing": lambda: t("A whole number is expected."),
        "int_type": lambda: t("A whole number is expected."),
        "int_from_float": lambda: t("A whole number is expected."),
        "float_parsing": lambda: t("A number is expected."),
        "float_type": lambda: t("A number is expected."),
        "string_type": lambda: t("A text is expected."),
        "bool_parsing": lambda: t("Yes or no is expected."),
        "bool_type": lambda: t("Yes or no is expected."),
        "literal_error": lambda: t("This value is not allowed."),
        "enum": lambda: t("This value is not allowed."),
        "string_pattern_mismatch": lambda: t("The format is not valid."),
        "extra_forbidden": lambda: t("This field is not known."),
        "list_type": lambda: t("The kind of value is not valid."),
        "dict_type": lambda: t("The kind of value is not valid."),
        "model_type": lambda: t("The kind of value is not valid."),
        "model_attributes_type": lambda: t("The kind of value is not valid."),
    }
    found = texts.get(kind)
    return found() if found else None


def message(error: dict[str, Any]) -> str:
    """The text of one pydantic error, without its field."""
    kind, ctx = error.get("type", ""), error.get("ctx") or {}
    if kind in ("value_error", "assertion_error") and ctx.get("error") is not None:
        return str(ctx["error"])
    return _length(kind, ctx) or _limit(ctx) or _kind_text(kind) or t("The value is not valid.")


def _field(error: dict[str, Any]) -> str:
    return ".".join(str(part) for part in error.get("loc", ()) if part not in LOCATION_PREFIXES)


def error_text(error: BaseException) -> str:
    """The text of an error for the interface: one line per field for a pydantic error, else the text of the error."""
    if not isinstance(error, ValidationError):
        return str(error)
    lines = []
    for item in error.errors():
        field = _field(item)
        lines.append(t("Field {field}: {message}", field=field, message=message(item)) if field else message(item))
    return "; ".join(lines)


def request_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The 422 list of a request in the form of FastAPI (type, loc, msg), with the text of knxplain as msg."""
    return [{"type": item.get("type", ""), "loc": list(item.get("loc", ())), "msg": message(item)} for item in errors]
