"""Portable offline candidates with their exact reading and product evidence.

ZIP files carry no executable load instructions. Verification reads members in
memory and regenerates the candidate with the embedded product description.
"""
import copy
import hashlib
import io
import json
import zipfile

from knxplain.i18n import t
from knxplain.products.application import Application
from knxplain.configuration.image import verify_image

MEMBERS = {"manifest.json", "reading.json", "product.knxprod", "offline-image.json"}
FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)


def _open_zip(raw: bytes, refusal=None) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as error:
        raise ValueError(refusal or t("The archive is not a ZIP file.")) from error


def _open_product(raw: bytes) -> zipfile.ZipFile:
    return _open_zip(raw, t("The product file in the archive is not a ZIP file."))


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


_VERIFIED: dict[str, dict] = {}
_VERIFIED_LIMIT = 16


def verify_archive(raw: bytes) -> dict:
    """The result depends only on the bytes, so a passed archive is verified once per content. Failures are never
    kept."""
    digest = hashlib.sha256(raw).hexdigest()
    if digest not in _VERIFIED:
        result = _verify_archive(raw)
        if len(_VERIFIED) >= _VERIFIED_LIMIT:
            _VERIFIED.clear()
        _VERIFIED[digest] = result
    return copy.deepcopy(_VERIFIED[digest])


def _verify_archive(raw: bytes) -> dict:
    with _open_zip(raw) as archive:
        if len(archive.namelist()) != len(MEMBERS) or set(archive.namelist()) != MEMBERS:
            raise ValueError(t("The offline archive has missing or unexpected parts."))
        parts = {name: archive.read(name) for name in MEMBERS}
    manifest = json.loads(parts["manifest.json"])
    hashes = {name:hashlib.sha256(data).hexdigest() for name,data in parts.items() if name != "manifest.json"}
    if (manifest.get("format") != "knxplain-offline-evidence-archive" or manifest.get("version") != 1
            or manifest.get("sha256") != hashes or manifest.get("restore_ready") is not False):
        raise ValueError(t("The archive checksums or the archive format do not match."))
    image = json.loads(parts["offline-image.json"])
    reading = json.loads(parts["reading.json"])
    if reading.get("snapshot", reading) != image["source_snapshot"]:
        raise ValueError(t("The reading and the image hold different raw data."))
    with _open_product(parts["product.knxprod"]) as product:
        app = Application.from_archive(product, image["application"])
        if app is None:
            raise ValueError(t("The product file does not contain the application of the image."))
    checks = verify_image(app, image, address=manifest["address"], product_sha256=hashes["product.knxprod"])
    return {"checks":checks, "address":manifest["address"], "restore_ready":False, "download_ready":False}


def package_image(image: dict, product_bytes: bytes, reading_bytes: bytes) -> bytes:
    parts = {"offline-image.json":_json(image), "product.knxprod":product_bytes, "reading.json":reading_bytes}
    manifest = {"format":"knxplain-offline-evidence-archive", "version":1, "address":image["address"],
                "sha256":{name:hashlib.sha256(data).hexdigest() for name,data in parts.items()}, "restore_ready":False}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer,"w",compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in {**parts, "manifest.json":_json(manifest)}.items():
            archive.writestr(zipfile.ZipInfo(name, date_time=FIXED_DATE_TIME), data, compress_type=zipfile.ZIP_DEFLATED)
    raw = buffer.getvalue()
    verify_archive(raw)
    return raw


PROJECT_MEMBERS={'manifest.json','project-image.json','product.knxprod','project-context.json'}


def verify_project_archive(raw):
    """A separate archive contract: project evidence never masquerades as a reading."""
    from knxplain.configuration.project_image import verify_project_image
    with _open_zip(raw) as archive:
        if len(archive.namelist())!=len(PROJECT_MEMBERS) or set(archive.namelist())!=PROJECT_MEMBERS:
            raise ValueError(t("Unexpected project image archive members"))
        if sum(n.file_size for n in archive.infolist()) > 256 * 1024 * 1024:
            raise ValueError(t("Project archive size limit exceeded"))
        parts={name:archive.read(name) for name in PROJECT_MEMBERS}
    manifest = json.loads(parts['manifest.json'])
    image = json.loads(parts['project-image.json'])
    context = json.loads(parts['project-context.json'])
    hashes={name:hashlib.sha256(data).hexdigest() for name,data in parts.items() if name!='manifest.json'}
    if (
        manifest.get('format') != 'knxplain-project-evidence-archive'
        or manifest.get('version') != 1
        or manifest.get('sha256') != hashes
    ):
        raise ValueError(t("Project archive digest/format mismatch"))
    if context != {
        'parameters': image['parameters'],
        'text_encoding': image.get('text_encoding'),
        'load_context': image.get('load_context'),
    }:
        raise ValueError(t("Project image context differs from explicit source values"))
    with _open_product(parts['product.knxprod']) as product:
        app=Application.from_archive(product,image['application'])
    if app is None:raise ValueError(t("Project application absent from product"))
    checks=verify_project_image(app,image,product_sha256=hashes['product.knxprod'])
    return {
        'checks': checks,
        'application': image['application'],
        'generation_mode': 'product_project',
        'download_ready': False,
        'write_authorized': False,
    }


def package_project_image(image,product_bytes):
    parts = {
        'project-image.json': _json(image),
        'product.knxprod': product_bytes,
        'project-context.json': _json(
            {
                'parameters': image['parameters'],
                'text_encoding': image.get('text_encoding'),
                'load_context': image.get('load_context'),
            }
        ),
    }
    manifest = {
        'format': 'knxplain-project-evidence-archive',
        'version': 1,
        'sha256': {k: hashlib.sha256(v).hexdigest() for k, v in parts.items()},
    }
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for key,value in {**parts,'manifest.json':_json(manifest)}.items():archive.writestr(key,value)
    raw=output.getvalue();verify_project_archive(raw)
    return raw
