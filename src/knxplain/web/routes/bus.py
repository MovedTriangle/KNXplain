"""Bus routes: datapoint types, status, switch controls, bus test, scan, dry run, discovery and adoption, and the live
bus stream."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import asdict
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from knxplain.devices.acquisition import adoption_for_report, adoption_from_choice, DeviceReport, read_device_report
from knxplain.devices.controls import ControlNotFound, ControlUnavailable
from knxplain.devices.factory import candidates_for, check_same_device, is_factory_new, read_factory_identity
from knxplain.products.candidates import preselected
from knxplain.products.database import product_files
from knxplain.devices.datapoint_catalog import catalog_with_codec_support, datapoint_source_path
from knxplain.devices.scan import failure_reason, failure_text, ScanBusy
from knxplain.projects.dry_run import dry_run
from knxplain.projects.object_flags import settings_update
from knxplain.transport.test_send import (
    BusTestRefused,
    BusTestSendFailed,
    gateway_reachable,
    MonitorGroupWriter,
    resolve_dpt,
    send_test_value,
)
from knxplain.i18n import t, t_plural
from knxplain.web.context import Raw, WebContext, bus_busy_text
from knxplain.web.models import (
    AdoptRequest, BusTestSendRequest, DiscoveryRequest, ProductChoice, ScanRequest, SwitchRequest,
)

log = logging.getLogger("knxplain")


def _same_origin(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == websocket.headers.get("host")


def register(app: FastAPI, web: WebContext) -> None:
    @app.get("/api/datapoint-types")
    def datapoint_types() -> dict[str, Any]:
        return catalog_with_codec_support()

    @app.get("/api/datapoint-types/source")
    def datapoint_types_source() -> FileResponse:
        return FileResponse(datapoint_source_path(), media_type="application/pdf",
                            headers={"Content-Disposition": 'inline; filename="knx-datapoint-types-v02.02.01.pdf"'})

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        """available: a gateway is set, a bus action connects to it. connected: a connection stands now. Never
        connects."""
        return {
            "gateway": web.link["host"],
            "available": web.bus_available(),
            "connected": web.connected_bus() is not None,
        }

    @app.get("/api/controls")
    async def get_controls() -> dict[str, Any]:
        return {
            "available": web.bus_available(),
            "connected": web.connected_bus() is not None,
            "controls": web.controls.snapshots(),
        }

    def bus_flags() -> dict[str, bool]:
        return {"bus_available": web.bus_available(), "bus_connected": web.connected_bus() is not None}

    async def control_action(control_id: str, request: Request, value: bool | None = None) -> Raw:
        origin = request.headers.get("origin")
        if (origin is not None and urlsplit(origin).netloc != request.headers.get("host")) or request.headers.get(
            "sec-fetch-site"
        ) == "cross-site":
            raise HTTPException(status_code=403, detail=t("Control from another website is not allowed."))
        if await web.ensure_bus() is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        async with web.bus_lock:
            try:
                return (
                    await web.controls.read(control_id)
                    if value is None
                    else await web.controls.switch(control_id, value)
                )
            except ControlNotFound as unknown:
                raise HTTPException(status_code=404, detail=str(unknown)) from unknown
            except ControlUnavailable as invalid:
                raise HTTPException(status_code=409, detail=str(invalid)) from invalid
            except Exception as err:
                log.exception("Bus control %s failed", control_id)
                raise HTTPException(
                    status_code=502,
                    detail=(
                        t("The status request could not be sent.")
                        if value is None
                        else t(
                            "No reliable send confirmation. The command may have arrived. Check the state; nothing is "
                            "sent again automatically."
                        )
                    ),
                ) from err

    @app.post("/api/controls/{control_id}/switch")
    async def switch_control(control_id: str, command: SwitchRequest, request: Request) -> Raw:
        return await control_action(control_id, request, command.value)

    @app.post("/api/controls/{control_id}/read")
    async def read_control(control_id: str, request: Request) -> Raw:
        return await control_action(control_id, request)

    app.state.gateway_reachable = gateway_reachable  # the runtime probe of the gateway, replaced by tests only

    @app.post("/api/bus-test/send")
    async def send_bus_test(body: BusTestSendRequest, request: Request) -> Raw:
        """Send one group value test telegram over the connected bus. Released only for gateways in 10.10.0.0/16."""
        origin = request.headers.get("origin")
        if (origin is not None and urlsplit(origin).netloc != request.headers.get("host")) or request.headers.get(
            "sec-fetch-site"
        ) == "cross-site":
            raise HTTPException(status_code=403, detail=t("A test from another website is not allowed."))
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy() or web.commissioning.busy or web.commissioning.jobs() or web.programming.pending():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        async with web.bus_lock:  # taken right after the busy check without a pause: nothing else runs in between
            try:
                if (
                    body.gateway != web.link["host"] or body.gateway != bus.gateway_endpoint["host"]
                ):  # the name of the server and the open connection
                    raise BusTestRefused(
                        "gateway_not_selected", t("The chosen gateway is not the gateway connected to the server.")
                    )
                dpt = resolve_dpt(web.ctx.model, body.group_address)
                sent = await send_test_value(
                    MonitorGroupWriter(bus),
                    body.gateway,
                    body.group_address,
                    body.value,
                    body.confirmed_address,
                    app.state.gateway_reachable,
                    dpt=dpt,
                )
                return {**sent, "dpt": dpt}
            except BusTestRefused as refused:
                gateway_side = refused.reason in {
                    "outside_allowed_network",
                    "gateway_unreachable",
                    "gateway_not_selected",
                }
                raise HTTPException(status_code=409 if gateway_side else 422, detail=str(refused)) from refused
            except BusTestSendFailed as failed:  # only raised around the write itself: the telegram might have arrived
                log.exception("Bus test write to %s failed", body.group_address)
                raise HTTPException(status_code=502, detail=str(failed)) from failed
            except (
                Exception
            ) as err:  # anything else happened before the write: nothing was sent, no claim about arrival
                log.exception("Bus test to %s failed before sending", body.group_address)
                raise HTTPException(status_code=500, detail=t("The test was not sent.")) from err

    @app.get("/api/scan")
    def get_scan() -> dict[str, Any]:
        return {**web.scan.snapshot(), **bus_flags()}

    @app.post("/api/draft/dry-run")
    async def run_dry_run() -> dict[str, Any]:
        """Read the affected devices and compute their new tables. Writes nothing."""
        plans = web.draft.plans()
        if not plans:
            raise HTTPException(status_code=422, detail=t("No changes are planned."))
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        async with web.bus_lock:
            devices = await dry_run(bus.management, web.ctx.model, web.draft.model, plans)
        return {"devices": devices, "written": False}

    @app.post("/api/scan", status_code=202)
    async def start_scan(request: ScanRequest | None = None) -> dict[str, Any]:
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if not web.scan.running and web.bus_busy():  # a running scan has its own text below
            raise HTTPException(status_code=409, detail=bus_busy_text())
        try:
            web.scan.start(bus.management, request.devices if request else None)
        except ScanBusy as busy:
            raise HTTPException(status_code=409, detail=t("A scan is already running.")) from busy
        except ValueError as unknown:
            raise HTTPException(status_code=422, detail=str(unknown)) from unknown
        return {**web.scan.snapshot(), **bus_flags()}

    @app.get("/api/discovery")
    def get_discovery() -> dict[str, Any]:
        return {**web.discovery.snapshot(), **bus_flags()}

    @app.post("/api/discovery", status_code=202)
    async def start_discovery(request: DiscoveryRequest | None = None) -> dict[str, Any]:
        """Search a line for devices and read what they report. Only reads."""
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        wanted = request or DiscoveryRequest()
        try:
            web.discovery.start(bus.management, wanted.line, wanted.first, wanted.last)
        except ValueError as invalid:
            raise HTTPException(status_code=422, detail=str(invalid)) from invalid
        return {**web.discovery.snapshot(), **bus_flags()}

    def check_observation_id(observation_id: str) -> None:
        from knxplain.devices.keys import require_device_id
        try:
            require_device_id(observation_id)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    def known_observation(observation_id: str) -> Raw:
        check_observation_id(observation_id)
        try:
            return web.discovery.observation(observation_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error.args[0])) from error  # str(KeyError) adds quotes

    def factory_observation(observation_id: str) -> Raw:
        observation = known_observation(observation_id)
        if not is_factory_new(observation):
            raise HTTPException(status_code=409, detail=t("This device has an application. Adopt it without a choice."))
        return observation

    @app.get("/api/discovery/{observation_id}/products")
    async def factory_products(observation_id: str) -> dict[str, Any]:
        """The products a device without a loaded application can get: manufacturer of its serial number and its mask.
        Only reads the product files."""
        observation = factory_observation(observation_id)
        found = await asyncio.to_thread(candidates_for, observation, product_files(web.products or []))
        chosen = preselected(found, observation.get("order_info") or "")
        return {"candidates": [asdict(c) for c in found], "preselected": asdict(chosen) if chosen else None}

    async def adoption_bus() -> Any:
        if not web.ctx.editable:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        return bus

    async def adopt_factory(bus, observation: Raw, choice: ProductChoice) -> dict[str, Any]:
        """Take over a factory-new device with the chosen product. Reads mask and serial number again, changes only the
        project file."""
        files = product_files(web.products or [])
        found = await asyncio.to_thread(candidates_for, observation, files)
        if not any((c.file, c.application_id, c.order_number) == (choice.file, choice.application_id,
                                                                    choice.order_number) for c in found):
            raise HTTPException(status_code=422, detail=t("The chosen product does not fit this device."))
        path = next(p for p in files if p.name == choice.file)
        address = observation["address"]
        async with web.bus_lock:
            try:
                mask, serial = await read_factory_identity(bus.management, address)
                check_same_device(observation, mask, serial)
            except ValueError as invalid:
                raise HTTPException(status_code=422, detail=str(invalid)) from invalid
            except Exception as err:
                raise HTTPException(status_code=422, detail=failure_text(failure_reason(err))) from err
            async with web.edit_lock_off_loop():
                try:
                    new_raw, messages = await asyncio.to_thread(
                        adoption_from_choice, web.ctx.store.data, address, mask=mask,
                        order_info=observation.get("order_info") or "", path=path,
                        application_id=choice.application_id, order_number=choice.order_number,
                        device_id=observation.get("device_id"))
                except ValueError as invalid:
                    raise HTTPException(status_code=422, detail=str(invalid)) from invalid
                result = web.change("adopt_device", messages, new_raw, settings_update(new_raw, web.ctx.store.settings))
        device_id = web.ctx.model.device_id_at_address(address)
        return {**result, "device": web.ctx.model.device_detail(device_id)}

    @app.post("/api/discovery/adopt")
    async def adopt(request: AdoptRequest) -> dict[str, Any]:
        """Read one device over the bus and take it over into the project. Reads the device, changes only the project
        file. A device without a loaded application needs the chosen `product`."""
        check_observation_id(request.observation_id)
        bus = await adoption_bus()  # read-only project and missing bus come before the lookup, as before
        observation = known_observation(request.observation_id)
        if request.product is not None:
            if not is_factory_new(observation):
                raise HTTPException(
                    status_code=409, detail=t("This device has an application. Adopt it without a choice.")
                )
            return await adopt_factory(bus, observation, request.product)
        address = observation['address']
        async with web.bus_lock:
            try:
                from knxplain.devices.masks.catalog import MaskCatalog
                catalog = await asyncio.to_thread(MaskCatalog.from_products, product_files(web.products or []))
                report = await read_device_report(bus.management, address, catalog=catalog)
            except Exception as err:
                raise HTTPException(status_code=422, detail=failure_text(failure_reason(err))) from err
            async with web.edit_lock_off_loop():
                try:
                    new_raw, messages = adoption_for_report(
                        web.ctx.store.data, address, report, web.products or [], device_id=observation.get('device_id')
                    )
                except ValueError as invalid:  # AdoptionError, or an address held by another device (a dummy device)
                    raise HTTPException(status_code=422, detail=str(invalid)) from invalid
                result = web.change("adopt_device", messages, new_raw, settings_update(new_raw, web.ctx.store.settings))
        device_id = web.ctx.model.device_id_at_address(address)
        with_product = web.ctx.store.data["devices"][device_id].get("product_source") != "device"
        if isinstance(report, DeviceReport) and with_product:
            result = {**result, "messages": result["messages"] + await read_parameters_once(device_id)}
        return {**result, "device": web.ctx.model.device_detail(device_id)}

    async def read_parameters_once(device_id: str) -> list[str]:
        """After the adoption the device values replace the product defaults. A failed read keeps the adopted device."""
        if web.read_device_configuration is None:
            return []
        try:
            done = await web.read_device_configuration(device_id)
        except HTTPException as error:
            return [t("Parameters were not read: {error} Please run “Read parameters” again.", error=error.detail)]
        except (ValueError, KeyError, OSError, TimeoutError) as error:
            return [t("Parameters were not read: {error} Please run “Read parameters” again.", error=error)]
        decoded = done["configuration"]["reading"].get("decoded_count", 0)
        return [
            t_plural(
                "Parameters read: {count} parameter decoded.", "Parameters read: {count} parameters decoded.", decoded
            ),
            *done.get("object_changes", []),
        ]


def register_stream(app: FastAPI, web: WebContext) -> None:
    @app.websocket("/ws/bus")
    async def bus_stream(websocket: WebSocket) -> None:
        if not _same_origin(websocket):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        with contextlib.suppress(HTTPException):  # an unreachable gateway: the monitor stays empty, like without bus
            await web.ensure_bus()
        queue = web.hub.subscribe()
        try:
            while True:
                await websocket.send_json(await queue.get())
        except WebSocketDisconnect:
            pass
        finally:
            web.hub.unsubscribe(queue)
