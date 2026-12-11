"""Isolated virtual configuration UI/API. No gateway, bus monitor or real store."""
from contextlib import asynccontextmanager
import asyncio
import copy
import json
from pathlib import Path
from urllib.parse import urlsplit
from typing import Literal
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr
from starlette.middleware.trustedhost import TrustedHostMiddleware

from knxplain.configuration.reader import save_reading
from knxplain.i18n import t
from knxplain.web import i18n_route
from knxplain.simulation.virtual_device import (
    DEVICE_ID,
    VIRTUAL_DEVICE,
    ADDRESS,
    PARAMETERS,
    PROFILE,
    VirtualDevice,
    capture,
    execute_journey,
    fixture_application,
    prepare_candidate,
    virtual_draft,
    virtual_operation,
)


class FingerprintBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    fingerprint: StrictStr


class PreviewBody(FingerprintBody):
    parameters: dict[StrictStr, StrictStr]
    table_additions: list[tuple[StrictInt, StrictStr]] | None = None
    download_mode: Literal['full','par','grp','par,grp'] = 'full'


class ExecuteBody(FingerprintBody):
    candidate_id: StrictStr
    image_sha256: StrictStr


def create_virtual_app(workspace: Path):
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    path = workspace / 'virtual-device.json'
    readings = workspace / (path.name + '.readings')
    VirtualDevice(path)
    app = FastAPI(title='KNXplain virtual configuration')
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]', 'testserver'])
    app.state.pending = None
    app.state.last_report = None
    app.state.device_path = path
    app.state.faults = ()  # Local test seam; never accepted in HTTP input.
    app.state.transport_faults = ()
    app.state.request_timeout = .25
    lock = asyncio.Lock()

    def draft():
        return virtual_draft(path, readings)

    def status():
        description = draft().describe(DEVICE_ID, {})
        stored = draft().reading(DEVICE_ID)
        if stored is not None:
            snapshot = stored['snapshot']
            current = VirtualDevice(path).state
            context = snapshot.get('virtual_context', {})
            if (context.get('epoch'), context.get('revision')) != (current['epoch'], current['revision']):
                description['reading'].update(available=False, stale=True)
                description['device_values_known'] = False
        return {'simulation_only': True, 'profile_sha256': PROFILE,
                'download_modes':['full','par','grp','par,grp'],
                'hardware_verified': False, 'written': False, 'download_ready': False, 'restore_ready': False,
                'configuration': description, 'report': app.state.last_report}

    def same_origin(request):
        origin = request.headers.get('origin')
        if request.headers.get('sec-fetch-site') == 'cross-site':
            raise HTTPException(403, t("Cross-site request rejected"))
        if origin:
            supplied = urlsplit(origin)
            if supplied.scheme != request.url.scheme or supplied.netloc != request.url.netloc:
                raise HTTPException(403, t("Foreign origin rejected"))

    @asynccontextmanager
    async def operation(request):
        same_origin(request)
        if lock.locked():
            raise HTTPException(409, t("A virtual operation is already running"))
        async with lock:
            try:
                with virtual_operation(path):
                    yield
            except FileExistsError as error:
                raise HTTPException(409, t("Virtual device/operation is busy")) from error
            except (ValueError, KeyError, OSError) as error:
                raise HTTPException(422, str(error)) from error

    @app.get('/')
    async def index():
        return FileResponse(Path(__file__).parent / 'static' / 'virtual.html')

    @app.get('/virtual.js')
    async def javascript():
        return FileResponse(Path(__file__).parent / 'static' / 'virtual.js', media_type='text/javascript')

    @app.get('/translate.js')
    async def translate_javascript():
        return FileResponse(Path(__file__).parent / 'static' / 'translate.js', media_type='text/javascript')

    i18n_route.register(app)  # the language and the German catalog, loaded first by virtual.html

    @app.get('/api/virtual/configuration')
    async def get_status():
        return status()

    @app.post('/api/virtual/read')
    async def read(body: FingerprintBody, request: Request):
        async with operation(request):
            draft().read_target(DEVICE_ID, body.fingerprint)
            app.state.pending = None
            snapshot = await capture(VirtualDevice(path))
            application, _, _ = fixture_application()
            save_reading(readings, snapshot, application, device=VIRTUAL_DEVICE)
            return status()

    @app.post('/api/virtual/preview')
    async def preview(body: PreviewBody, request: Request):
        async with operation(request):
            if body.download_mode == 'par' and body.table_additions or body.download_mode == 'grp' and body.parameters:
                raise HTTPException(422, t("The changes lie outside the chosen download scope"))
            links = [list(row) for row in body.table_additions] if body.table_additions is not None else None
            image, archive, fingerprint = prepare_candidate(path, body.parameters,
                table_additions=links, fingerprint=body.fingerprint)
            candidate_id = uuid.uuid4().hex
            app.state.pending = {'id': candidate_id, 'image': copy.deepcopy(image),
                                 'archive': archive, 'fingerprint': fingerprint,'download_mode':body.download_mode}
            directory = workspace / 'previews' / candidate_id
            directory.mkdir(parents=True)
            (directory / 'candidate.zip').write_bytes(archive)
            before = image['source_snapshot']
            old = {s['id']: s['data_hex'] for s in before['segments']}
            diffs = [{'object_index': s['object_index'], 'before_hex': old[s['id']], 'candidate_hex': s['data_hex']}
                     for s in image['segments']]
            result = {
                'simulation_only': True,
                'candidate_id': candidate_id,
                'download_mode': body.download_mode,
                'selected_objects': sorted(
                    {'full': {1, 2, 3, 4}, 'par': {4}, 'grp': {1, 2, 3}, 'par,grp': {1, 2, 3, 4}}[body.download_mode]
                ),
                'fingerprint': fingerprint,
                'image_sha256': image['sha256'],
                'parameters': body.parameters,
                'table_additions': links,
                'changes': image['changes'],
                'regions': diffs,
                'written': False,
                'download_ready': False,
                'restore_ready': False,
            }
            (directory / 'review.json').write_text(json.dumps(result, indent=2) + '\n')
            return result

    @app.post('/api/virtual/reset')
    async def reset(body: FingerprintBody, request: Request):
        async with operation(request):
            draft().describe(DEVICE_ID, {}, body.fingerprint)
            VirtualDevice(path).reset()  # Explicit local model reset only.
            app.state.pending = None
            app.state.last_report = None
            return status()

    @app.post('/api/virtual/execute')
    async def execute(body: ExecuteBody, request: Request):
        async with operation(request):
            pending = app.state.pending
            if (pending is None or pending['id'] != body.candidate_id
                    or pending['fingerprint'] != body.fingerprint
                    or pending['image']['sha256'] != body.image_sha256):
                raise HTTPException(409, t("Candidate missing, consumed or different from preview"))
            draft().describe(DEVICE_ID, pending['image']['parameters'], body.fingerprint)
            # Consume before any await/mutation: double requests and lost HTTP
            # responses cannot silently replay a device write.
            app.state.pending = None
            attempts = workspace / 'attempts'
            attempts.mkdir(exist_ok=True)
            with (attempts / (pending['id'] + '.json')).open('x') as stream:  # server-made UUID, not request input
                json.dump({'simulation_only': True, 'candidate_id': pending['id'],
                           'image_sha256': body.image_sha256, 'state': 'execution_attempted'}, stream)
            result = await execute_journey(path, pending['image'], pending['archive'], body.fingerprint,
                                            faults=app.state.faults, transport_faults=app.state.transport_faults,
                                            cemi=True, timeout=app.state.request_timeout,mode=pending['download_mode'])
            app.state.last_report = result
            return result

    return app
