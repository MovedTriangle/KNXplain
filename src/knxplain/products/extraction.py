"""Extract validated manufacturer resources, preserving provenance."""
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path, PurePosixPath

from knxplain.i18n import t
from knxplain.products.application import Application, list_applications
from knxplain.products.database import ProductDatabaseError

MAX_BYTES = 64 * 1024 * 1024
MANUFACTURER = re.compile(r"M-[0-9A-F]{4}")


def extract_product_data(source: Path, destination: Path, application_ids: list[str] | None = None) -> dict:
    """Write only validated manufacturer entries, refusing to replace any file."""
    if source.suffix.lower() != ".knxproj" or destination.suffix.lower() != ".knxprod":
        raise ProductDatabaseError(t("A .knxproj source and a .knxprod target are expected."))
    if destination.exists() or destination.with_suffix(".provenance.json").exists():
        raise ProductDatabaseError(t("The target file or the provenance file already exists."))
    if source.stat().st_size > MAX_BYTES:
        raise ProductDatabaseError(t("The source file is too large (at most 64 MiB)."))
    source_bytes = source.read_bytes()
    entries = {}
    requested = set(application_ids or [])
    if any(not re.fullmatch(r"M-[0-9A-F]{4}_A-[0-9A-F-]+(?:-O[0-9A-F]+)?", app) for app in requested):
        raise ProductDatabaseError(t("Invalid application id."))
    manufacturers = {app.split('_', 1)[0] for app in requested}
    with zipfile.ZipFile(io.BytesIO(source_bytes)) as archive:
        selected = [info for info in archive.infolist() if info.filename == "knx_master.xml"
                    or MANUFACTURER.fullmatch(info.filename.split("/", 1)[0])
                    or re.fullmatch(r"M-[0-9A-F]{4}\.signature", info.filename)]
        if requested:
            selected = [info for info in selected if info.filename == 'knx_master.xml'
                        or (info.filename.split('/', 1)[0].removesuffix('.signature') in manufacturers
                            and ('_A-' not in PurePosixPath(info.filename).name
                                 or PurePosixPath(info.filename).stem in requested))]
        if sum(info.file_size for info in selected) > MAX_BYTES:
            raise ProductDatabaseError(t("The product data is too large (at most 64 MiB unpacked)."))
        for info in selected:
            if info.is_dir():
                continue
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in info.filename or info.filename in entries:
                raise ProductDatabaseError(t("Invalid or duplicate archive entry."))
            entries[info.filename] = archive.read(info)  # checks each entry's CRC
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(entries.items()):
            archive.writestr(name, data)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="knxplain-product-check-") as temporary:
        candidate = Path(temporary) / "products.knxprod"
        candidate.write_bytes(output.getvalue())
        applications = list_applications(candidate)
        if not applications:
            raise ProductDatabaseError(t("No accessible application data found in the project."))
        if requested and {header['Id'] for header in applications} != requested:
            raise ProductDatabaseError(t("Not all requested applications are in the source."))
        for header in applications:
            app = Application.load(candidate, header["Id"])
            if app is None:
                raise ProductDatabaseError(t("An application in the file cannot be read."))
    provenance = {
        "source": source.name,
        "source_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "output_sha256": hashlib.sha256(output.getvalue()).hexdigest(),
        "applications": applications,
        "entries_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(entries.items())},
        "note": "Manufacturer entries preserved; project data excluded. No new signature generated or verified.",
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as stream:
        stream.write(output.getvalue())
    with destination.with_suffix(".provenance.json").open("x", encoding="utf-8") as stream:
        json.dump(provenance, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return provenance
