"""Parameter search of the board "Geräteparameter": hits across all manufacturer levels, filters, and the groups of the tree.

Read only. The rows come from `products.parameters.describe_parameters`, so the manufacturer's Choose/When logic is already
applied (`visible`); this module never evaluates it. Values come from the stored reading of the device (its actual state),
the configuration draft and the product data. Nothing here reaches the bus.

`search_parameters(rows, query, only_changed, only_relevant, group=())` answers:

- `hits`: at most `MAX_HITS`, sorted by path and label. Hit: `id`, `path` (the texts of the channel and blocks of the row),
  `path_ids` (their ids in the product file, the key of the path), `label`
  (the parameter text without `{{...}}` placeholders), `std` (the manufacturer default, the enum label for an enum, "" without
  one), `value` (the current value, shown like `std`), `changed` (value differs from the default, like VS Code `@modified`),
  `source` ("entwurf" a draft value | "gerät" a value of the stored reading | "abgeleitet" derived from read values |
  "standard" the manufacturer default | "ohne_wirkung" the manufacturer default of a switch the device does not store |
  "inaktiv" a parameter the read values prove inactive), `visible`.
- `group`: the path ids of a tree node. Only rows whose path ids start with these ids (element by element) count as matches, so
  `hits`, `total`, `truncated`, `levels` and `hidden` are those of the group. An unknown group is an empty answer, no error.
- `hidden`: with `only_relevant`, the rows that the query, `only_changed` and `group` would show but the manufacturer logic does
  not (the "n weitere Parameter ausgeblendet" of the view). 0 without `only_relevant`.
- `total` (matches before the cap), `truncated`, `levels` (distinct path depths of all matches).
- `groups`: `[{path, path_ids, count, changed}]`, the distinct first two path levels (by id) over the rows that pass `only_changed` and
  `only_relevant` but ignore query and group, sorted by path: the tree stays complete whatever node is chosen. The sum of the
  counts is what the root of the tree shows. Bounded by the group count of the product, so it is not capped.
- `notes`: German notes for the view, `[]` here; `device_parameter_search` adds one when it ignored a stale draft.

A hidden row that the manufacturer never places keeps the group "Allgemein" (id "general").
The query is plain text: case and umlaut insensitive (like the palette), split at whitespace, every term must occur in the
path or the label. No pattern is ever compiled from it.

`device_parameter_search` builds the rows like `GET .../configuration`: the saved draft counts only if `describe` still accepts
it (its fingerprint fits the product data and the stored reading, else a note says it is ignored), the saved download options
join the baseline and the download decision rows (`describe_selector_policy`) are left out. All through public calls of
`ConfigurationDraft` and the downloads package; only `_catalog` is private (see there).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from knxplain.configuration.decoding import value_sources
from knxplain.downloads.policy import describe_selector_policy
from knxplain.i18n import t
from knxplain.products.database import file_hash, xml_database
from knxplain.products.parameters import ROOT_ID, describe_parameters
# Private helper of the sibling module on purpose, like matrix.py and focus.py do: making it public is a later cleanup.
from knxplain.projects.focus import _fold

MAX_HITS = 200
MAX_QUERY = 80
MAX_GROUP_PARTS = 10  # a tree node has up to two parts, hit paths are a few levels deep: more is no request of the view
MAX_PART = 200
GROUP_LEVELS = 2
PATH_SEPARATOR = " › "
SOURCE_DRAFT, SOURCE_DEVICE, SOURCE_STANDARD = "entwurf", "gerät", "standard"  # i18n-ok: source ids of the API
# value_source of a decoded reading -> source of a hit
READING_SOURCES = {"device": SOURCE_DEVICE, "derived": "abgeleitet", "manufacturer_default": SOURCE_STANDARD,
                   "no_device_effect": "ohne_wirkung", "inactive": "inaktiv"}  # i18n-ok: source ids of the API
UNUSABLE_DRAFT_KEYS = ("readdress_pending", "review_required")  # as ConfigurationDraft.describe: retained, not an active draft
_PLACEHOLDER = re.compile(r"\{\{.*?\}\}")

Row = dict[str, Any]


@dataclass(frozen=True)
class _Entry:
    """One row prepared for matching: the hit as the view gets it, the folded text to search, the sort key."""
    hit: Row
    haystack: str
    sort_key: tuple


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _clean(text: Any) -> str:
    """The text without `{{...}}` placeholders and the whitespace or ": " they leave at the ends."""
    return " ".join(_PLACEHOLDER.sub("", _text(text)).split()).strip(": ")


def _steps(value: Any) -> list[str] | None:
    return list(value) if isinstance(value, list) and value and all(isinstance(step, str) and step for step in value) else None


def row_path(row: Row) -> list[str]:
    """The key of the group of a row: the ids of its channel and blocks (`group_ids` of describe_parameters), else ["general"].
    Texts are never keys: they change with the language and with a new product version."""
    return _steps(row.get("group_ids")) or [ROOT_ID]


def row_labels(row: Row) -> list[str]:
    """The texts of the steps of `row_path`, as many as it has: what the view shows."""
    labels = _steps(row.get("group_labels"))
    return labels if labels is not None and len(labels) == len(row_path(row)) else [t("General")] * len(row_path(row))


def row_label(row: Row) -> str:
    """The text of a row without placeholders, else its name, else its id."""
    return _clean(row.get("text")) or _clean(row.get("name")) or _text(row.get("id")) or t("Unnamed parameter")


def shown_value(row: Row, value: Any) -> str:
    """A value as text: the label of the matching enum option, else the raw value, "" for none."""
    if value is None:
        return ""
    options = row.get("options") if row.get("kind") == "enum" and isinstance(row.get("options"), list) else []
    for option in options:
        if isinstance(option, dict) and option.get("value") == value and isinstance(option.get("text"), str):
            return option["text"]
    return str(value)


def changed(row: Row) -> bool:
    """The value differs from the manufacturer default (both known): the "geändert" of the view."""
    default, value = row.get("default"), row.get("value")
    return default is not None and value is not None and str(value) != str(default)


def _source(row: Row) -> str:
    if row.get("proposed"):
        return SOURCE_DRAFT
    if row.get("value_source") in READING_SOURCES:
        return READING_SOURCES[row["value_source"]]
    return SOURCE_STANDARD if row.get("device_value") is None else SOURCE_DEVICE


def _edit(row: Row) -> Row | None:
    """How the view may edit a row: its kind, the value as stored (`raw`) and, where the product file has them, the options of an enum
    and the range. None for a row that is read only, has no known type or no value to start from (the view shows it without a field)."""
    value = row.get("value")
    kind = row.get("kind")
    if row.get("editable") is not True or not isinstance(kind, str) or value is None:
        return None
    found: Row = {"kind": kind, "raw": str(value)}
    options = row.get("options")
    if kind == "enum" and isinstance(options, list):
        found["options"] = [{"value": _text(o.get("value")), "text": _text(o.get("text")) or _text(o.get("value"))} for o in options if isinstance(o, dict)]
    for bound in ("min", "max"):
        if isinstance(row.get(bound), str):
            found[bound] = row[bound]
    return found


def _entry(row: Row) -> _Entry:
    path, label = row_labels(row), row_label(row)
    hit = {"id": _text(row.get("id")), "path": path, "path_ids": row_path(row), "label": label, "std": shown_value(row, row.get("default")),
           "value": shown_value(row, row.get("value")), "changed": changed(row), "source": _source(row),
           "visible": row.get("visible") is True, "local": row.get("local") is True, "edit": _edit(row),
           "default_raw": row["default"] if isinstance(row.get("default"), str) else None}  # for "Auf Standard"
    folded_path = tuple(_fold(part) for part in path)
    return _Entry(hit, _fold(f"{PATH_SEPARATOR.join(path)} {label}"), (folded_path, tuple(hit["path_ids"]), _fold(label), hit["id"]))


def _terms(query: Any) -> list[str]:
    return _fold(_text(query)).split()


def _matches(entry: _Entry, terms: list[str]) -> bool:
    return all(term in entry.haystack for term in terms)


def _group_rows(entries: list[_Entry]) -> list[Row]:
    groups: dict[tuple[str, ...], Row] = {}
    for entry in entries:
        ids = entry.hit["path_ids"][:GROUP_LEVELS]
        group = groups.setdefault(tuple(ids), {"path": entry.hit["path"][:GROUP_LEVELS], "path_ids": ids, "count": 0, "changed": 0})
        group["count"] += 1
        group["changed"] += entry.hit["changed"]
    return sorted(groups.values(), key=lambda group: (tuple(_fold(part) for part in group["path"]), tuple(group["path_ids"])))


def _passing(entries: list[_Entry], only_changed: bool, only_relevant: bool) -> list[_Entry]:
    return [e for e in entries if (e.hit["changed"] or not only_changed) and (e.hit["visible"] or not only_relevant)]


def _prefix(group: Any) -> list[str]:
    """The usable parts of a group path: trimmed texts, blanks dropped. Anything that is no list means no group."""
    parts = [part.strip() for part in group if isinstance(part, str)] if isinstance(group, (list, tuple)) else []
    return [part for part in parts if part]


def _selected(entries: list[_Entry], terms: list[str], prefix: list[str]) -> list[_Entry]:
    """The entries that match every term and lie in the group (its ids start the path ids, element by element)."""
    return [e for e in entries if e.hit["path_ids"][:len(prefix)] == prefix and _matches(e, terms)]


def search_parameters(rows: Any, query: Any, only_changed: bool, only_relevant: bool, group: Any = ()) -> Row:
    """Hits, counts and tree groups over rows of `describe_parameters`. Total: odd rows and input never raise."""
    entries = [_entry(row) for row in rows if isinstance(row, dict)] if isinstance(rows, (list, tuple)) else []
    terms, prefix = _terms(query), _prefix(group)
    passing = _passing(entries, only_changed, only_relevant)
    found = sorted(_selected(passing, terms, prefix), key=lambda e: e.sort_key)
    wanted = _selected(_passing(entries, only_changed, False), terms, prefix)
    return {"hits": [e.hit for e in found[:MAX_HITS]], "hidden": len(wanted) - len(found) if only_relevant else 0,
            "total": len(found), "truncated": len(found) > MAX_HITS, "levels": len({len(e.hit["path"]) for e in found}),
            "groups": _group_rows(passing), "notes": []}


def checked_query(query: str) -> str:
    """The query with whitespace trimmed and collapsed (like the focus filter), or ValueError with the German text of the 422."""
    collapsed = " ".join(query.split()) if isinstance(query, str) else ""
    if len(collapsed) > MAX_QUERY:
        raise ValueError(t("The search may be at most {count} characters long.", count=MAX_QUERY))
    return collapsed


def checked_group(group: Any) -> list[str]:
    """The group path ids of the request, or ValueError with a German text if there are too many or one is too long."""
    parts = _prefix(group)
    if len(parts) > MAX_GROUP_PARTS or any(len(part) > MAX_PART for part in parts):
        raise ValueError(t("The group may have at most {parts} parts of at most {length} characters each.",
                           parts=MAX_GROUP_PARTS, length=MAX_PART))
    return parts


def _draft(configuration: Any, device_id: str) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """(parameter values, download options, notes) of the saved draft of the device, as `describe` takes them.

    No entry, or one that only retains old intentions (readdress_pending, review_required): nothing, as `describe`. Otherwise the
    public `describe(device_id)` decides: it refuses a draft whose fingerprint no longer fits the product data and the stored
    reading (ValueError), then the draft is ignored and a note says so. It runs only when there is a draft to check."""
    entry = configuration.entries().get(device_id)
    if not isinstance(entry, dict) or any(entry.get(key) for key in UNUSABLE_DRAFT_KEYS):
        return {}, {}, []
    try:
        described = configuration.describe(device_id)
    except ValueError:
        return {}, {}, [t("An outdated configuration draft is not shown.")]
    return dict(described.get("proposals") or {}), dict(described.get("download_options") or {}), []


def _reading_values(configuration: Any, app: Any, path: Any, device: Row) -> tuple[dict[str, str], dict[str, str]]:
    """(decoded values, value_source per reference id) of the stored reading. Without a usable one the rows show the manufacturer
    defaults, like the configuration view does (it reports the reason, this search stays quiet about it)."""
    if configuration.profile_store is None:
        return {}, {}
    try:
        report, _ = configuration.profile_store.load(app, address=device["individual_address"],
                                                     product_sha256=file_hash(xml_database(path)), device=device)
    except (KeyError, TypeError, ValueError, OSError):
        return {}, {}
    return (report["values"] if isinstance(report.get("values"), dict) else {}), value_sources(report)


def device_parameter_search(configuration: Any, device_id: str, query: str, only_changed: bool, only_relevant: bool,
                            group: Any = ()) -> Row:
    """The search over the rows of one device, from its stored reading, draft and product data (no bus access).

    `configuration` is the app's `ConfigurationDraft`. Its `_catalog` is the one accessor of `GET .../configuration` (404 for an
    unknown device, a ConfigurationError, i.e. ValueError, for missing or unreadable product data); it is private there and
    that package must not change, so it is used here on purpose. The rows are those of `describe`: draft values as overrides,
    reading plus saved download options as baseline, download decision rows left out."""
    checked, prefix = checked_query(query), checked_group(group)
    device = device_rows(configuration, device_id)
    return {**search_parameters(device.rows, checked, only_changed, only_relevant, prefix), "notes": device.notes}


@dataclass(frozen=True)
class DeviceRows:
    """The rows of one device as the search shows them, with what built them: the application, the baseline (reading plus saved
    download options, as `describe` validates against) and the notes (a stale draft)."""
    app: Any
    rows: list[Row]
    baseline: dict[str, str]
    notes: list[str]


def device_rows(configuration: Any, device_id: str) -> DeviceRows:
    """Rows of `describe` for one device (see `device_parameter_search`): draft values as overrides, reading plus saved
    download options as baseline, download decision rows left out. Errors as `_catalog`: KeyError, ValueError."""
    app, path, device, _, _ = configuration._catalog(device_id)
    values, options, notes = _draft(configuration, device_id)
    baseline, sources = _reading_values(configuration, app, path, device)
    decisions = {field["id"] for field in describe_selector_policy(app, options, {**baseline, **values})}
    rows = [row for row in describe_parameters(app, values, baseline={**baseline, **options}) if row["id"] not in decisions]
    for row in rows:
        if row["id"] in sources and row["id"] not in options:
            row["value_source"] = sources[row["id"]]
    return DeviceRows(app, rows, {**baseline, **options}, notes)
