"""Stable historical inputs; never fall back to a user's live project."""
from functools import lru_cache
from pathlib import Path
import json


ROOT = Path(__file__).resolve().parent / 'fixtures' / 'evidence'
COMPILER = 'archives/download-compiler-v5'


def fixture_path(relative):
    path = ROOT / relative
    if not path.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError('Fixture path outside the evidence directory')
    return path


def ets_rules(name):
    """Expected values derived once from the pinned ETS release, see fixtures/README.md."""
    return json.loads((ROOT.parent / 'ets-rules' / f'{name}.json').read_text())


def current_project_document():
    """Build a current test envelope from the immutable historical house input.

    Only the schema envelope and empty new fields differ. The runtime deliberately
    rejects old formats; this test adapter never changes fixture bytes or readings.
    """
    from knxplain.projects.format import SCHEMA_VERSION
    document = json.loads(fixture_path('projects/haus/project-v5.json').read_text())
    document['schema_version'] = SCHEMA_VERSION
    document['addressing'] = {'scheme': 'trade-area-function', 'version': 1, 'areas': {}}
    document['function_units'] = {}
    return document


@lru_cache(maxsize=None)
def _current_directory():
    import atexit, shutil, tempfile
    directory = Path(tempfile.mkdtemp(prefix='knxplain-current-archives-'))
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    return directory


@lru_cache(maxsize=None)
def current_fixture_archive(source):
    """A historical offline archive (`source`, a path) rebuilt in the current image format, next to its image as
    `<name>.json`.

    The runtime refuses older image formats. Reading and product bytes stay unchanged; only the image is built
    again from them, with the same parameters and load context, in the test process. The fixture files and their
    manifest checksums stay unchanged.
    """
    import hashlib, io, zipfile
    from knxplain.configuration.archive import package_image
    from knxplain.configuration.image import build_image
    from knxplain.configuration.project_policy import decode_source
    from knxplain.products.application import Application
    source = Path(source)
    with zipfile.ZipFile(io.BytesIO(source.read_bytes())) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    old = json.loads(parts['offline-image.json'])
    with zipfile.ZipFile(io.BytesIO(parts['product.knxprod'])) as product:
        app = Application.from_archive(product, old['application'])
    options = {key: old[key] for key in ('table_additions', 'load_context', 'table_configuration') if key in old}
    if 'project_application_xml_base64' in old:
        options['project_application_xml'] = decode_source(old['project_application_xml_base64'])
    image = build_image(app, old['source_snapshot'], old['parameters'], address=old['address'],
                        product_sha256=hashlib.sha256(parts['product.knxprod']).hexdigest(), **options)
    directory = _current_directory() / hashlib.sha256(str(source.resolve().parent).encode()).hexdigest()[:12]
    directory.mkdir(exist_ok=True)
    path = directory / source.name
    path.write_bytes(package_image(image, parts['product.knxprod'], parts['reading.json']))
    path.with_suffix('.json').write_text(json.dumps(image, ensure_ascii=False))
    return path


def current_archive_path(address):
    """The historical compiler archive of `address` in the current image format (see current_fixture_archive)."""
    return current_fixture_archive(fixture_path(f'{COMPILER}/{address}.zip'))


def current_archive(address):
    """The bytes of current_archive_path(address)."""
    return current_archive_path(address).read_bytes()


def current_image(address):
    """The current-format image of a historical offline archive (see current_archive_path)."""
    return json.loads(current_archive_path(address).with_suffix('.json').read_text())


def current_compiler_directory():
    """A directory with every historical offline archive and its image in the current format."""
    paths = [current_archive_path(path.stem) for path in sorted(fixture_path(COMPILER).glob('*.zip'))]
    return paths[0].parent


def current_project():
    """Decode a fresh working model using the historical profiles read-only."""
    from knxplain.projects.format import decode_project
    return decode_project(current_project_document(), fixture_path('projects/haus/device-profiles'))


def current_project_file(directory):
    """Create a current temporary project with independent copies of its profiles."""
    import shutil
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    profiles = directory / 'device-profiles'
    shutil.copytree(fixture_path('projects/haus/device-profiles'), profiles, dirs_exist_ok=True)
    path = directory / 'project.json'
    path.write_text(json.dumps(current_project_document(), ensure_ascii=False))
    return path
