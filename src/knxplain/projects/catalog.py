"""The projects of this installation: one folder each below the projects directory, with a `project.json` inside.

Listing, creating and importing. Opening a project is the launcher's job (launcher.py). Nothing here touches the bus.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

from knxplain.i18n import t
from knxplain.projects.details import ADDRESS_FIELDS
from knxplain.projects.editing import EditError, _clean_name
from knxplain.projects.format import META_KEY, ProjectFormatError, read_project
from knxplain.projects.storage import ProjectStore

Raw = dict[str, Any]
SLUG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")
PROJECT_FILE = "project.json"
MAX_IMPORT_BYTES = 50 * 1024 * 1024
_NOT_COPIED = shutil.ignore_patterns("backups", "*.tmp")


class ProjectNotFound(EditError):
    """There is no such project in the projects directory."""


def project_file(projects_dir: Path, slug: str) -> Path:
    """The project file of the project folder with exactly this name.

    The path comes from the folder listing, never from the request, so on every platform only an existing
    folder name matches: no `..`, no other letter case (macOS, Windows), no trailing dot (Windows).
    """
    folders = projects_dir.iterdir() if SLUG.fullmatch(slug) and projects_dir.is_dir() else ()
    path = next((folder / PROJECT_FILE for folder in folders if folder.name == slug), None)
    if path is None or not path.is_file():
        raise ProjectNotFound(t("This project does not exist."))
    return path


def _summary(slug: str, document: Raw) -> Raw:
    meta = document.get("metadata") or document.get(META_KEY) or {}
    info = document.get("info") or {}
    address = meta.get("address") or (meta.get("extensions") or {}).get("address") or {}
    return {"slug": slug, "name": meta.get("name") or info.get("name") or slug, "modified": meta.get("modified", ""),
            "devices": len(document.get("devices") or {}),
            "address": {field: address.get(field, "") for field in ADDRESS_FIELDS}}


def list_projects(projects_dir: Path) -> list[Raw]:
    """All projects, by name. A project file that cannot be read is listed with an `error` instead of hiding it."""
    found = []
    for path in sorted(projects_dir.glob(f"*/{PROJECT_FILE}")) if projects_dir.is_dir() else []:
        slug = path.parent.name
        if not SLUG.match(slug):
            continue
        try:
            found.append(_summary(slug, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError, AttributeError):
            found.append({"slug": slug, "name": slug, "modified": "", "devices": 0,
                          "address": dict.fromkeys(ADDRESS_FIELDS, ""), "error": t("The project file cannot be read.")})
    return sorted(found, key=lambda project: project["name"].casefold())


_GERMAN = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})  # i18n-ok: transliteration for folder names


def _slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name.translate(_GERMAN)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:60] or "projekt"


def _free_slug(projects_dir: Path, name: str) -> str:
    base, number = _slugify(name), 1
    slug = base
    while (projects_dir / slug).exists():
        number += 1
        slug = f"{base}-{number}"
    return slug


def _empty_project(name: str) -> Raw:
    from knxplain.projects.addressing import AddressingConfig
    from knxplain.projects.function_templates import trades
    from knxplain.projects.function_groups import default_function_groups

    return {"info": {"name": name, "group_address_style": "ThreeLevel"}, "devices": {}, "communication_objects": {},
            "group_addresses": {}, "group_ranges": {
                str(trade): {"name": label,
                             "group_ranges": {f"{trade}/7": {"name": t("Cross-area"), "group_ranges": {}}}}
                for trade, label in trades().items()}, "locations": {},
            "addressing": AddressingConfig().model_dump(), "function_units": {},
            "function_groups": default_function_groups()}


def create_project(projects_dir: Path, name: str) -> str:
    """Create an empty project and return its slug."""
    cleaned = _clean_name(name)
    slug = _free_slug(projects_dir, cleaned)
    ProjectStore.create(projects_dir / slug / PROJECT_FILE, _empty_project(cleaned), name=cleaned, source="")
    return slug


def _validated_name(path: Path) -> str:
    try:
        raw = read_project(path)
    except (ProjectFormatError, ValueError, KeyError, OSError) as invalid:
        raise EditError(t("This is not a readable knxplain project: {error}", error=invalid)) from invalid
    return raw.get(META_KEY, {}).get("name") or raw["info"].get("name") or t("Imported project")


def import_file(projects_dir: Path, content: bytes) -> str:
    """Take over the content of a `project.json` as a new project and return its slug. Reads nothing else."""
    if len(content) > MAX_IMPORT_BYTES:
        raise EditError(t("The file is too large for an import."))
    with tempfile.TemporaryDirectory() as scratch:
        candidate = Path(scratch) / PROJECT_FILE
        candidate.write_bytes(content)
        name = _validated_name(candidate)
        slug = _free_slug(projects_dir, name)
        target = projects_dir / slug
        target.mkdir(parents=True)
        shutil.copyfile(candidate, target / PROJECT_FILE)
    ProjectStore.open(target / PROJECT_FILE).ensure_folders()
    return slug


def import_folder(projects_dir: Path, source: Path) -> str:
    """Copy a project folder (without its backups) as a new project and return its slug."""
    source = source.expanduser().resolve()
    if not (source / PROJECT_FILE).is_file():
        raise EditError(t("There is no {file} in {folder}.", file=PROJECT_FILE, folder=source))
    root = projects_dir.resolve()
    if source == root or source in root.parents:
        raise EditError(t("This folder holds the project folder of this installation and cannot be copied."))
    name = _validated_name(source / PROJECT_FILE)
    slug = _free_slug(projects_dir, name)
    shutil.copytree(source, projects_dir / slug, ignore=_NOT_COPIED)
    ProjectStore.open(projects_dir / slug / PROJECT_FILE).ensure_folders()
    return slug
