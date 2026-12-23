"""Builders for the tests of the virtual configuration device and its adapters."""
import asyncio
import shutil
from contextlib import contextmanager
from types import SimpleNamespace

from downloads.ids import safe_id
from knxplain.simulation import virtual_device as vd

PARAMETERS = {'switch': '1', 'mode': '2', 'delay': '-2'}


def plain_id(value):
    """`safe_id` without braces."""
    return safe_id(value).replace('{', '(').replace('}', ')')


def device(tmp_path, name='device.json'):
    return vd.VirtualDevice(tmp_path / name)


@contextmanager
def session(model):
    owner = object()
    model.connect(owner)
    try:
        yield owner
    finally:
        model.disconnect(owner)


def prepared(tmp_path, parameters=PARAMETERS, table_additions=None):
    """A device with its saved reading and the reviewed candidate, as `run_journey` builds them."""
    from knxplain.configuration.reader import save_reading
    path = tmp_path / 'device.json'
    model = vd.VirtualDevice(path)
    before = asyncio.run(vd.capture(model))
    app, _, _ = vd.fixture_application()
    save_reading(tmp_path / 'device.json.readings', before, app, device=vd.VIRTUAL_DEVICE)
    image, archive, fingerprint = vd.prepare_candidate(path, parameters, table_additions=table_additions)
    return SimpleNamespace(path=path, image=image, archive=archive, fingerprint=fingerprint)


def copied(source, tmp_path):
    """The same candidate with its own copy of the unchanged device file."""
    path = tmp_path / 'device.json'
    shutil.copy(source.path, path)
    return SimpleNamespace(path=path, image=source.image, archive=source.archive, fingerprint=source.fingerprint)


def execute(job, **options):
    return asyncio.run(vd.execute_journey(job.path, job.image, job.archive, job.fingerprint, **options))
