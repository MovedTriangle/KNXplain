"""Address commissioning routes: preview, execution, rollback preview and recovery of individual address jobs."""
from __future__ import annotations

import contextlib

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from xknx.exceptions import XKNXException

from knxplain.commissioning.service import exclusive_bus
from knxplain.i18n import t
from knxplain.web.context import Raw, WebContext, bus_busy_text
from knxplain.web.models import (
    AddressExecuteRequest,
    AddressPreviewRequest,
    AddressRollbackRequest,
    NewDevicePreviewRequest,
)


def register(app: FastAPI, web: WebContext) -> None:
    @app.get('/api/address-commissioning')
    def address_capabilities():
        return web.commissioning.capabilities()

    @app.post('/api/devices/{address}/individual-address/preview')
    async def address_preview(address: str, wanted: AddressPreviewRequest, request: Request):
        web.configuration_write_allowed(request)
        web.refuse_dummy(address)
        if wanted.mode == 'real':  # the review is bound to this connection; a simulated preview never connects
            await web.ensure_bus()
        if not web.commissioning.is_coupler(address):
            async with web.edit_lock_off_loop():
                return web.configuration_call(
                    lambda: web.commissioning.prepare(address, wanted.target_address, wanted.mode)
                )
        inputs = await coupler_readings(address, wanted.mode)
        async with web.edit_lock_off_loop():
            return web.configuration_call(lambda: web.commissioning.prepare_coupler(
                address, wanted.target_address, wanted.mode, inputs,
                tunnel_strategy=wanted.tunnel_strategy, path=wanted.path))

    async def coupler_readings(address: str, mode: str) -> Raw:
        """Read-only inputs of a coupler plan. A real preview reads the bus under the shared bus lock."""
        if mode == 'simulation':
            return await web.commissioning.read_coupler_inputs(address, mode)
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        async with web.bus_lock:
            try:
                with exclusive_bus():
                    return await web.commissioning.read_coupler_inputs(address, mode)
            except KeyError as error:
                raise HTTPException(status_code=404, detail=t("Device not found.")) from error
            except (ValueError, OSError, TimeoutError, XKNXException) as error:
                raise HTTPException(status_code=422, detail=str(error)) from error

    @app.post('/api/address-commissioning/{job_id}/rollback-preview')
    async def address_rollback_preview(job_id: str, wanted: AddressRollbackRequest, request: Request):
        """Preview of the rollback of a job with a forwarding regression. It needs its own approval and is not run
        here."""
        web.configuration_write_allowed(request, recovery=True)
        if wanted.mode == 'real':
            await web.ensure_bus()

        def prepare():
            with web.edit_lock:
                return web.configuration_call(lambda: web.commissioning.prepare_rollback(job_id, wanted.mode))
        return await run_in_threadpool(prepare)

    @app.post('/api/devices/{address}/individual-address/execute')
    async def address_execute(address: str, wanted: AddressExecuteRequest, request: Request):
        web.configuration_write_allowed(request)
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        async with web.bus_lock:
            try:
                async with web.edit_lock_off_loop():
                    review = web.commissioning.consume(
                        address, wanted.review_token, wanted.approval_digest, wanted.confirmed, wanted.accept
                    )
                with exclusive_bus() if review['mode'] == 'real' else contextlib.nullcontext():
                    return await web.commissioning.run(review)
            except (ValueError, KeyError, OSError, TimeoutError, XKNXException) as error:
                raise HTTPException(
                    status_code=409,
                    detail=t("Address job not finished: {error}. Check the status before a new attempt.", error=error),
                ) from error

    async def new_device_read(read):
        """A read-only bus query for new devices: checked tunnel, shared bus lock and exclusive bus."""
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        await web.ensure_bus()
        if web.commissioning.connected_bus() is None:
            raise HTTPException(status_code=409, detail=t('For a real job, the bus is not connected.'))
        async with web.bus_lock:
            try:
                with exclusive_bus():
                    return await read()
            except (ValueError, OSError, TimeoutError, XKNXException) as error:
                raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post('/api/new-devices/factory-query')
    async def new_device_factory_query(request: Request):
        web.configuration_write_allowed(request)
        return await new_device_read(web.commissioning.query_factory)

    @app.post('/api/new-devices/programming-mode')
    async def new_device_programming_mode(request: Request):
        web.configuration_write_allowed(request)
        return await new_device_read(web.commissioning.detect_programming)

    @app.post('/api/new-devices/preview')
    async def new_device_preview(wanted: NewDevicePreviewRequest, request: Request):
        web.configuration_write_allowed(request)
        if wanted.mode == 'real':
            await web.ensure_bus()
            if web.commissioning.connected_bus() is None:
                raise HTTPException(status_code=409, detail=t('For a real job, the bus is not connected.'))
        async with web.edit_lock_off_loop():
            return web.configuration_call(lambda: web.commissioning.prepare_new_device(
                wanted.method, wanted.target_address, wanted.mode,
                serial_number=wanted.serial_number, detected_address=wanted.detected_address))

    @app.post('/api/new-devices/execute')
    async def new_device_execute(wanted: AddressExecuteRequest, request: Request):
        return await address_execute(None, wanted, request)

    @app.post('/api/address-commissioning/{job_id}/recover')
    async def address_recover(job_id: str, request: Request):
        web.configuration_write_allowed(request, recovery=True)
        if web.bus_busy() or web.programming.pending():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        await web.ensure_bus()  # recovery reads the device state of a real job
        async with web.bus_lock:
            try:
                with exclusive_bus():
                    return await web.commissioning.recover(job_id)
            except (ValueError, KeyError, OSError, TimeoutError, XKNXException) as error:
                raise HTTPException(
                    status_code=409, detail=t("State clarification not finished: {error}", error=error)
                ) from error
