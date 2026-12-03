"""Locate XML product data, including explicitly registered ETS conversions.

Old VD archives are not XML. They must be converted by ETS before the application
reader can use them. The original archive stays untouched; a local conversion is
bound to its bytes, rather than guessed from a matching file name.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from knxplain.i18n import t, t_plural

PRODUCT_SUFFIXES = frozenset({".knxprod", ".vd4", ".vd5"})
LEGACY_SUFFIXES = frozenset({".vd4", ".vd5"})
_CACHE = ".knxplain-products"
_MAX_XML_BYTES = 64 * 1024 * 1024


class ProductDatabaseError(ValueError):
    """A product file cannot be used. The message can be shown to the user."""


class ProductFileMissing(ProductDatabaseError):
    """The project has no product database of this name."""


class LegacyConversionRequired(ProductDatabaseError):
    """An ETS2/3 database has not been converted to XML yet."""


def product_files(directories: list[Path]) -> list[Path]:
    """Folders retain priority; files inside each folder have a stable order."""
    return [p for directory in directories if directory.is_dir()
            for p in sorted(directory.iterdir()) if p.is_file() and p.suffix.lower() in PRODUCT_SUFFIXES]


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _application_entries(archive: zipfile.ZipFile) -> list[str]:
    return [name for name in archive.namelist()
            if "_A-" in name and name.endswith(".xml") and name.count("/") == 1]


def _is_xml_database(path: Path) -> bool:
    with zipfile.ZipFile(path) as archive:
        return bool(_application_entries(archive))


def _conversion_folder(source: Path) -> Path:
    return source.parent / _CACHE / file_hash(source)


def xml_database(path: Path) -> Path:
    """Resolve a VD file to XML, or explain why it cannot be read yet.

    XML containers bearing a VD suffix work directly. True legacy containers
    use a registered, checksum-checked conversion. No executable is run here.
    """
    if path.suffix.lower() not in LEGACY_SUFFIXES:
        return path
    try:
        if _is_xml_database(path):
            return path
        folder = _conversion_folder(path)
        manifest_path = folder / "conversion.json"
        if not manifest_path.exists():
            raise LegacyConversionRequired(t(
                "{name} is a legacy product database. Convert it to .knxprod and register it with {command}.",
                name=path.name, command="python -m knxplain.products.cli.register_conversion"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        converted = folder / "database.knxprod"
        if (not isinstance(manifest, dict) or manifest.get("format") != "knxplain-product-conversion"
                or manifest.get("schema_version") != 1 or manifest.get("source_sha256") != folder.name
                or manifest.get("converted_sha256") != file_hash(converted)):
            raise ProductDatabaseError(
                t("{name}: the checksums of the assigned conversion do not match.", name=path.name)
            )
        if not _is_xml_database(converted):
            raise ProductDatabaseError(t("{name}: the assigned conversion holds no application XML.", name=path.name))
        return converted
    except ProductDatabaseError:
        raise
    except (OSError, zipfile.BadZipFile, ValueError) as error:
        raise ProductDatabaseError(
            t(
                "{name}: the product file or its conversion cannot be read ({reason}).",
                name=path.name,
                reason=type(error).__name__,
            )
        ) from error


def register_conversion(source: Path, converted: Path) -> Path:
    """Validate and register an explicitly supplied ETS conversion, without overwriting.

    This checks XML structure and integrity, not KNX signatures or whether the
    user selected the correct source/result pair. That pairing is explicit.
    """
    if source.suffix.lower() not in LEGACY_SUFFIXES:
        raise ProductDatabaseError(t("The source file must be .vd4 or .vd5."))
    if converted.suffix.lower() != ".knxprod":
        raise ProductDatabaseError(t("The conversion result must be a .knxprod file."))
    # A source must really be a ZIP container; never execute enclosed installers.
    with zipfile.ZipFile(source) as archive:
        if not any(name.replace("\\", "/").lower().endswith("/ets.vd_")
                   or name.lower() == "ets.vd_" for name in archive.namelist()):
            raise ProductDatabaseError(t("The source file does not contain a legacy product database."))
    if converted.stat().st_size > _MAX_XML_BYTES:
        raise ProductDatabaseError(t("The conversion result is too large (at most 64 MiB)."))
    converted_bytes = converted.read_bytes()
    with zipfile.ZipFile(io.BytesIO(converted_bytes)) as archive:
        entries = _application_entries(archive)
        if not entries:
            raise ProductDatabaseError(t("The result holds no application XML."))
        if sum(info.file_size for info in archive.infolist()) > _MAX_XML_BYTES:
            raise ProductDatabaseError(t("The conversion result is too large (at most 64 MiB unpacked)."))
        if archive.testzip() is not None:
            raise ProductDatabaseError(t("The conversion result is damaged (ZIP checksum)."))
        applications = []
        for name in entries:
            root = ElementTree.fromstring(archive.read(name))
            programs = [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "ApplicationProgram"]
            if len(programs) != 1 or programs[0].get("Id") != Path(name).stem:
                raise ProductDatabaseError(
                    t("{name}: the application id is missing or does not match the XML entry.", name=name)
                )
            program = programs[0]
            try:
                int(program.attrib["ApplicationNumber"])
                int(program.attrib["ApplicationVersion"])
            except (KeyError, ValueError) as error:
                raise ProductDatabaseError(
                    t("{name}: the application number or version is missing.", name=name)
                ) from error
            applications.append(program.attrib["Id"])
    # Store the very bytes that were validated, not a second read of the input.
    cache = source.parent / _CACHE
    cache.mkdir(exist_ok=True)
    folder = _conversion_folder(source)
    with tempfile.TemporaryDirectory(prefix="conversion-", dir=cache) as temporary:
        staging = Path(temporary)
        target = staging / "database.knxprod"
        target.write_bytes(converted_bytes)
        digest = file_hash(target)
        manifest = {"format": "knxplain-product-conversion", "schema_version": 1,
                    "source_name": source.name, "source_sha256": folder.name,
                    "converted_sha256": digest, "applications": applications}
        if folder.exists():
            existing = xml_database(source)
            if file_hash(existing) == digest:
                return existing
            raise ProductDatabaseError(t("Another conversion is already assigned to this source file."))
        (staging / "conversion.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.rename(staging, folder)
        # TemporaryDirectory's cleanup tolerates the staging path having moved.
    return folder / "database.knxprod"


# --- adding a product database to a project ----------------------------------------------------------------------

MAX_PRODUCT_BYTES = 100 * 1024 * 1024


def _applications_in(data: bytes, name: str) -> int:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return len(_application_entries(archive))
    except (zipfile.BadZipFile, OSError, ValueError) as error:
        raise ProductDatabaseError(t("{name} is not a readable product database.", name=name)) from error


def _checked_name(filename: str) -> str:
    name = filename.strip() if isinstance(filename, str) else ""
    if not name or name != Path(name).name or name.startswith(".") or "\\" in name:
        raise ProductDatabaseError(t("Invalid file name."))
    if Path(name).suffix.lower() != ".knxprod":
        raise ProductDatabaseError(t("Please choose a product database (.knxprod)."))
    return name


def add_product_file(folder: Path, filename: str, data: bytes) -> dict:
    """Store a checked .knxprod in the product folder of a project, atomically. The same file again changes nothing;
    another
    file of the same name is refused, so a device never loses the product data it was adopted with."""
    from knxplain.storage.atomic import durable_write
    name = _checked_name(filename)
    if len(data) > MAX_PRODUCT_BYTES:
        raise ProductDatabaseError(
            t("{name} is too large (at most {size} MB).", name=name, size=MAX_PRODUCT_BYTES // (1024 * 1024))
        )
    applications = _applications_in(data, name)
    if not applications:
        raise ProductDatabaseError(t("{name} holds no application.", name=name))
    target = folder / name
    if target.exists():
        if hashlib.sha256(data).hexdigest() == file_hash(target):
            return {
                "name": name,
                "added": False,
                "applications": applications,
                "message": t("{name} is already there.", name=name),
            }
        raise ProductDatabaseError(t("Another file named {name} is already there.", name=name))
    durable_write(target, data)
    return {
        "name": name,
        "added": True,
        "applications": applications,
        "message": t_plural(
            "{name} added ({count} application).", "{name} added ({count} applications).", applications, name=name
        ),
    }


def product_file_path(folder: Path, filename: str) -> Path:
    """The path of a .knxprod in the product folder of a project. A name with a path part is refused, never resolved."""
    target = folder / _checked_name(filename)
    if not target.is_file():
        raise ProductFileMissing(t("This product database does not exist."))
    return target


def remove_product_file(folder: Path, filename: str) -> None:
    """Delete a .knxprod from the product folder of a project. Whether a device still needs it is the caller's check."""
    product_file_path(folder, filename).unlink()


def list_product_files(folder: Path) -> list[dict]:
    """The product databases of a project folder with size and number of applications (0 for a file that cannot be
    read)."""
    found = []
    for path in product_files([folder]):
        try:
            with zipfile.ZipFile(path) as archive:
                count = len(_application_entries(archive))
        except (zipfile.BadZipFile, OSError):
            count = 0
        found.append({"name": path.name, "size": path.stat().st_size, "applications": count})
    return found
