"""Programming routes: preview, start, status and recovery of single and batch programming jobs."""
from __future__ import annotations


from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from knxplain.i18n import t
from knxplain.web.context import WebContext, bus_busy_text
from knxplain.web.models import (
    AddressExecuteRequest,
    BatchExecuteRequest,
    BatchPreviewRequest,
    ProgrammingPreviewRequest,
)


def register(app: FastAPI, web: WebContext) -> None:
    @app.get('/api/programming')
    def programming_capabilities():
        return web.programming.capabilities()

    @app.get('/api/programming/{job_id}')
    def programming_status(job_id: str):
        try:
            return web.programming.report(job_id)
        except (ValueError, OSError, KeyError) as error:
            raise HTTPException(status_code=404, detail=t("Programming job not found.")) from error

    def locked(operation):
        with web.edit_lock:
            return web.configuration_call(operation)

    # A real preview connects the bus (its review is bound to that connection); a simulated one never does. The execute
    # that follows
    # uses the connection of its preview and never connects on its own.
    @app.post('/api/devices/{address}/programming/preview')
    async def programming_preview(address: str, wanted: ProgrammingPreviewRequest, request: Request):
        web.configuration_write_allowed(request)
        web.refuse_dummy(address)
        if wanted.mode == 'real':
            await web.ensure_bus()
        return await run_in_threadpool(locked, lambda: web.programming.prepare(address, wanted.fingerprint,
            wanted.parameters, wanted.mode, wanted.download_options, wanted.download_mode,
            first_hardware_trial=wanted.first_hardware_trial))

    @app.post('/api/devices/{address}/programming/execute', status_code=202)
    async def programming_execute(address: str, wanted: AddressExecuteRequest, request: Request):
        web.configuration_write_allowed(request)
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        try:
            async with web.edit_lock_off_loop():
                return web.programming.start(address, wanted.review_token, wanted.approval_digest, wanted.confirmed)
        except (ValueError, OSError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post('/api/programming/batch/preview')
    async def programming_batch_preview(wanted: BatchPreviewRequest, request: Request):
        """Check every device of a collection like a single preview. Nothing is sent to a device."""
        web.configuration_write_allowed(request)
        web.refuse_dummy(*(device.device_id for device in wanted.devices))
        if wanted.mode == 'real':
            await web.ensure_bus()
        return await run_in_threadpool(locked, lambda: web.programming.prepare_batch(
            [device.model_dump() for device in wanted.devices], wanted.mode))

    @app.post('/api/programming/batch/execute', status_code=202)
    async def programming_batch_execute(wanted: BatchExecuteRequest, request: Request):
        """One confirmation for the listed devices. The devices run one after the other, the first failure stops the
        rest."""
        web.configuration_write_allowed(request)
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        try:
            async with web.edit_lock_off_loop():
                return web.programming.start_batch(wanted.batch_token, wanted.batch_digest, wanted.confirmed)
        except (ValueError, OSError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get('/api/programming/batch/{batch_id}')
    def programming_batch_status(batch_id: str):
        try:
            return web.programming.batch_report(batch_id)
        except (ValueError, OSError, KeyError) as error:
            raise HTTPException(status_code=404, detail=t("Batch job not found.")) from error

    @app.post('/api/programming/{job_id}/recover', status_code=202)
    async def programming_recover(job_id: str, request: Request):
        web.configuration_write_allowed(request, recovery=True)
        if web.bus_busy() or web.commissioning.jobs():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        await web.ensure_bus()  # recovery reads the device state of a real job
        try:
            async with web.edit_lock_off_loop():
                return web.programming.recover(job_id)
        except (ValueError, OSError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
