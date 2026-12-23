"""Device routes: configuration, parameters, offline image, download preflight, readings, refresh, identity, product
data, object flags and device edits."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from xknx.exceptions import XKNXException

from knxplain.configuration.reader import compile_read_plan, ConfigurationReadError, read_configuration, save_reading
from knxplain.configuration.reading_reconcile import reconcile_project_with_reading
from knxplain.devices.acquisition import adoption_from_stored, AdoptionError
from knxplain.devices.identity import attach_serial_identity, read_serial_identity
from knxplain.downloads.preflight import inspect_archive
from knxplain.products.help_texts import info_texts, localized_text
from knxplain.products.manual_store import ManualStore
from knxplain.products.manuals import find_passages
from knxplain.products.parameters import describe_parameters
from knxplain.projects.editing import move_device, remove_device, rename_device
from knxplain.projects.object_flags import set_object_flags, settings_update
from knxplain.projects.object_texts import object_text_values
from knxplain.projects.parameter_channels import device_channel_copy, device_intent, device_intent_options
from knxplain.projects.parameter_objects import device_channel_objects
from knxplain.projects.parameter_search import device_parameter_search
from knxplain.projects.reading_age import reading_age, with_reading_age
from knxplain.transport.knxnetip_description import read_gateway_description
from knxplain.transport.monitor import BusMonitor
from knxplain.i18n import t, t_plural
from knxplain.web.context import Raw, WebContext, bus_busy_text
from knxplain.web.models import (
    ChannelCopyRequest,
    ChannelIntentRequest,
    ConfigurationReadRequest,
    ConfigurationRequest,
    DevicePatch,
    ObjectFlagsRequest,
    RefreshRequest,
)


def gateway_description_reader(bus: BusMonitor) -> Callable[[float], Awaitable[dict[str, Any]]]:
    """Reads the KNXnet/IP description of the configured gateway. Called only under the shared bus lock."""
    async def read(timeout: float) -> dict[str, Any]:
        endpoint = bus.gateway_endpoint
        return await read_gateway_description(endpoint["host"], endpoint["port"], timeout=timeout)
    return read


def register(app: FastAPI, web: WebContext) -> None:
    @app.get("/api/devices/{address}/configuration")
    def device_configuration(address: str) -> Raw:
        return web.configuration_call(lambda: with_reading_age(web.configuration.describe(address)))

    @app.get("/api/devices/{address}/parameters/search")
    def search_device_parameters(
        address: str, request: Request, q: str = "", changed: bool = False, relevant: bool = True
    ) -> Raw:
        """Read-only parameter search over the stored reading, the draft and the product data. Never the bus.
        `group` (repeated, the path parts of a tree node) is read from the query string."""
        group = request.query_params.getlist("group")
        return web.configuration_call(
            lambda: device_parameter_search(web.configuration, address, q, changed, relevant, group)
        )

    @app.get("/api/devices/{address}/parameters/help")
    def device_parameter_help(address: str, id: str) -> Raw:  # noqa: A002 (the query parameter is called id)
        """The help of one parameter: the info texts of the product near it and the passages about its text in the
        manuals the user
        assigned to the product. Read only. A passage is a text match, never claimed as official help."""
        def answer() -> Raw:
            app = web.configuration._catalog(address)[0]
            row = next((r for r in describe_parameters(app) if r["id"] == id), None)
            if row is None:
                raise ValueError(t("This device has no such parameter."))
            manuals = (
                ManualStore(web.ctx.store.manuals_folder).for_application(app.id) if web.ctx.store is not None else []
            )
            german = localized_text(
                app, id, "de-DE"
            )  # a German manual names the German text, the product data shows the English one
            terms = [row["text"], german or ""]
            passages = [{"manual_id": manual["sha256"], "manual": manual["name"], **passage}
                        for manual in manuals for passage in find_passages(manual["pages"], terms)]
            return {
                "text": row["text"],
                "text_de": german,
                "info_texts": info_texts(app, id),
                "passages": passages,
                "manuals": len(manuals),
            }

        return web.configuration_call(answer)

    @app.get("/api/devices/{address}/parameters/intents")
    def device_parameter_intents(address: str, request: Request) -> Raw:
        """The intents of a channel from the product file. `channel` (repeated) holds the path parts of a tree node.
        Read only."""
        channel = request.query_params.getlist("channel")
        return web.configuration_call(lambda: device_intent_options(web.configuration, address, channel))

    @app.get("/api/devices/{address}/parameters/objects")
    def device_parameter_objects(address: str, request: Request) -> Raw:
        """The communication objects of a channel from the product file, with their group addresses from the project.
        Read only."""
        channel = request.query_params.getlist("channel")
        return web.configuration_call(lambda: device_channel_objects(web.configuration, address, channel))

    @app.post("/api/devices/{address}/parameters/intent")
    def propose_parameter_intent(address: str, wanted: ChannelIntentRequest) -> Raw:
        """A proposal for PUT .../configuration. Computed only: nothing is saved, nothing reaches the bus."""
        return web.configuration_call(
            lambda: device_intent(web.configuration, address, wanted.channel, wanted.parameter_id, wanted.value)
        )

    @app.post("/api/devices/{address}/parameters/copy")
    def propose_parameter_copy(address: str, wanted: ChannelCopyRequest) -> Raw:
        """A proposal for PUT .../configuration from a channel copy. Computed only: nothing is saved, nothing reaches
        the bus."""
        return web.configuration_call(
            lambda: device_channel_copy(
                web.configuration, address, wanted.source, wanted.targets, wanted.include_delays
            )
        )

    @app.post("/api/devices/{address}/configuration/preview")
    def preview_configuration(address: str, proposal: ConfigurationRequest) -> Raw:
        return web.configuration_call(
            lambda: web.configuration.describe(
                address, proposal.parameters, proposal.fingerprint, proposal.download_options
            )
        )

    @app.post("/api/devices/{address}/configuration/offline-image")
    def download_offline_image(address: str, proposal: ConfigurationRequest) -> Response:
        with web.edit_lock:
            image = web.configuration_call(
                lambda: web.configuration.offline_image(
                    address, proposal.parameters, proposal.fingerprint, proposal.download_options
                )
            )
        return Response(
            (json.dumps(image, ensure_ascii=False, indent=2) + "\n").encode(),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="knxplain-{address}-offline-kandidat.json"'},
        )

    @app.post("/api/devices/{address}/configuration/offline-archive")
    def download_offline_archive(address: str, proposal: ConfigurationRequest) -> Response:
        with web.edit_lock:
            raw = web.configuration_call(
                lambda: web.configuration.offline_archive(
                    address, proposal.parameters, proposal.fingerprint, proposal.download_options
                )
            )
        return Response(
            raw,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="knxplain-{address}-offline-kandidat.zip"'},
        )

    @app.post("/api/devices/{address}/configuration/download-preflight")
    async def inspect_download_target(address: str, wanted: ConfigurationReadRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)  # same-origin guard; device reads only
        web.refuse_dummy(address)
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())

        def archive():
            with web.edit_lock:
                return web.configuration_call(
                    lambda: web.configuration.offline_archive(address, {}, wanted.fingerprint)
                )

        raw = await asyncio.to_thread(archive)
        try:
            local_factory = getattr(bus, 'local_management', None)
            report = await inspect_archive(
                raw,
                bus.management,
                bus_lock=web.bus_lock,
                address=web.ctx.model.individual_address(address),
                local_management_factory=local_factory,
                gateway_endpoint=bus.gateway_endpoint if local_factory is not None else None,
                connection_epoch=(lambda: bus.connection_epoch) if local_factory is not None else None,
                tunnel_address=lambda: bus.tunnel_address,
                description_reader=gateway_description_reader(bus) if local_factory is not None else None,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        def observe():
            with web.edit_lock:
                web.configuration_call(lambda: web.configuration.describe(address, {}, wanted.fingerprint))
                web.programming.observe_path(
                    address, report['path_capacity']
                )  # evidence for ACTIVE_PATH of a later preview

        await asyncio.to_thread(observe)
        return report

    @app.post("/api/devices/{address}/configuration/read")
    async def read_current_configuration(address: str, wanted: ConfigurationReadRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)  # persists a local acquisition, no device write
        web.refuse_dummy(address)
        return await read_and_store(address, wanted.fingerprint)

    def derive_objects(address: str, app_data: Any, values: dict[str, str], snapshot: dict[str, Any]) -> list[str]:
        """Bring objects, links and flags of the project device in line with a new reading. The device wins. Call with
        the edit lock."""
        try:
            new_raw, notes = reconcile_project_with_reading(web.ctx.store.data, address, app_data, snapshot, values)
            if notes and web.ctx.editable:
                # The pending flag changes live in the settings of the project meta, which a plain save keeps as they
                # are.
                web.change("derive_objects", notes, new_raw, settings_update(new_raw, web.ctx.store.settings))
            return notes
        except HTTPException as busy:
            return [t("The objects of the device could not be adjusted: {error}", error=busy.detail)]
        except (ValueError, KeyError) as error:
            return [t("The objects of the device could not be derived from the parameters: {error}", error=error)]

    def reading_target(address: str, fingerprint: str):
        """Product data and the identity a pending readdressing expects. Sync, runs in a worker thread."""
        with web.edit_lock:
            app_data, checksum = web.configuration_call(lambda: web.configuration.read_target(address, fingerprint))
            pending_identity = (
                web.ctx.store.data['devices'][address].get('knx_identity')
                if web.configuration.entries().get(address, {}).get('readdress_pending')
                else None
            )
            stored_serial = web.ctx.store.data['devices'][address].get('knx_serial_number')
        return app_data, checksum, pending_identity, stored_serial

    async def read_missing_serial(bus, address: str, app_data: Any, stored_serial) -> tuple[Raw | None, list[str]]:
        """The serial identity of a device without a stored one. A failed read never stops the configuration reading."""
        if stored_serial:
            return None, []
        plan = compile_read_plan(app_data)
        try:
            observed = await read_serial_identity(bus.management, web.ctx.model.individual_address(address),
                                                  expected_mask=plan["mask"], expected_program=plan["program"])
        except (ValueError, XKNXException, TimeoutError) as error:
            return None, [t("Serial number not read: {error}", error=error)]
        return observed, []

    def attach_read_serial(address: str, observed: Raw | None) -> list[str]:
        """Store a serial read together with the configuration. Runs under edit_lock."""
        if observed is None:
            return []
        try:
            new_raw = attach_serial_identity(web.ctx.store.data, address, observed)
            web.change(
                "read_serial_identity",
                [t("Serial number {serial} read.", serial=observed['serial_number'].upper())],
                new_raw,
            )
        except (ValueError, KeyError) as error:
            return [t("The serial number was read but not taken over. {error}", error=error)]
        except HTTPException as error:
            return [t("The serial number was read but not taken over. {error}", error=error.detail)]
        return [t("Serial number {serial} read and saved in the project.", serial=observed['serial_number'].upper())]

    def store_reading(address: str, fingerprint: str, snapshot: dict, app_data: Any,
                      serial: Raw | None = None, serial_notes: list[str] | None = None) -> Raw:
        """Store a fresh reading as the device's current state and describe it again. Sync, runs in a worker thread:
        decoding with the product formulas takes seconds and must not block the bus on the event loop."""
        from knxplain.configuration.decoding import decode_snapshot
        identity = web.ctx.model.device_configuration_identity(address)
        try:
            # Decode before taking the lock: the result lands in the decode cache, so save_reading and describe
            # below hold edit_lock only briefly and loop handlers waiting for it are not stalled for seconds
            decode_snapshot(app_data, snapshot, address=snapshot["address"], product_sha256=snapshot["source_sha256"])
        except ValueError:
            pass  # save_reading below reports the same refusal under the lock
        with web.edit_lock:
            try:
                web.configuration.read_target(address, fingerprint)
            except (ValueError, KeyError, OSError) as error:
                save_reading(web.configuration.profiles_directory, snapshot, app_data, device=identity, activate=False)
                raise HTTPException(
                    status_code=409,
                    detail=t(
                        "Project, product file or reading changed during the read. The new snapshot is only in the "
                        "history; please reload."
                    ),
                ) from error
            try:
                saved = save_reading(web.configuration.profiles_directory, snapshot, app_data, device=identity)
            except ValueError as error:
                save_reading(web.configuration.profiles_directory, snapshot, app_data, device=identity, activate=False)
                raise HTTPException(
                    status_code=422,
                    detail=t(
                        "The snapshot is saved in the history but could not be taken over as a valid state: {error}",
                        error=error,
                    ),
                ) from error
            web.configuration.take_notes()  # only the notes of this reading follow
            web.draft.take_notes()
            web.dropped_plans.clear()
            serial_notes = [*(serial_notes or []), *attach_read_serial(address, serial)]
            object_notes = serial_notes + derive_objects(address, app_data, saved["decoded"]["values"], snapshot)
            dropped = list(
                dict.fromkeys([*web.dropped_plans, *web.configuration.rebase(), *web.draft.rebase(web.ctx.model)])
            )
            current = web.configuration.describe(address)
            outcomes = web.configuration.take_outcomes()
            return {"configuration": current, "snapshot": saved["snapshot"], "saved": True,
                    "dropped_plans": dropped, "written": False, "draft_outcomes": outcomes,
                    "object_changes": object_notes + [note["text"] for note in outcomes] + web.draft.take_notes()}

    async def read_and_store(address: str, fingerprint: str, *, in_refresh: bool = False) -> Raw:
        """Read the configuration of one device and store it as the reading of its profile. Only reads from the
        device."""
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy_without_refresh() if in_refresh else web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        async with web.bus_lock:
            app_data, checksum, pending_identity, stored_serial = await asyncio.to_thread(
                reading_target, address, fingerprint
            )
            expected_serial = stored_serial if pending_identity else None

            async def check_pending_identity():
                if pending_identity:
                    observed = await read_serial_identity(bus.management, web.ctx.model.individual_address(address),
                        expected_mask=int(pending_identity['mask'], 16), expected_program=pending_identity['program'])
                    if (
                        observed['serial_number'] != expected_serial
                        or observed['serial_address_read']['status'] != 'confirmed_at_expected_address'
                    ):
                        raise ValueError(t("The serial number does not match the readdressed device."))
            snapshot = None
            try:
                await check_pending_identity()
                snapshot = await read_configuration(
                    bus.management, web.ctx.model.individual_address(address), app_data, checksum
                )
                await check_pending_identity()
            except (ConfigurationReadError, ValueError, XKNXException) as error:
                failed_snapshot = getattr(error, 'snapshot', None) or snapshot
                if failed_snapshot is not None:
                    await asyncio.to_thread(
                        save_reading,
                        web.configuration.profiles_directory,
                        failed_snapshot,
                        app_data,
                        device=web.ctx.model.device_configuration_identity(address),
                        activate=False,
                    )
                raise HTTPException(
                    status_code=422, detail=t("Reading failed; the previous reading stays. {error}", error=error)
                ) from error
            serial, serial_notes = await read_missing_serial(bus, address, app_data, stored_serial or pending_identity)
            return await asyncio.to_thread(
                store_reading, address, fingerprint, snapshot, app_data, serial, serial_notes
            )

    async def read_current(device_id: str) -> Raw:
        """Describe the device, then read its parameters. Raises HTTPException when the device cannot be read."""
        description = await asyncio.to_thread(locked_describe, device_id)
        if not description["read_support"]["supported"]:
            raise HTTPException(status_code=422, detail=description["read_support"]["reason"])
        return await read_and_store(device_id, description["fingerprint"])

    web.read_device_configuration = read_current

    def refresh_snapshot() -> dict[str, Any]:
        return {**web.refresh, "results": list(web.refresh["results"]), "bus_available": web.bus_available(),
                "bus_connected": web.connected_bus() is not None}

    def locked_describe(device_id: str) -> Raw:
        with web.edit_lock:
            return web.configuration.describe(device_id)

    async def run_refresh(device_ids: list[str]) -> None:
        """Read the devices one after the other. A failed or skipped device never stops the others."""
        try:
            for device_id in device_ids:
                name = web.ctx.model.device_name(device_id) if web.ctx.model.has_device(device_id) else device_id
                web.refresh.update(current=name)
                row: dict[str, Any] = {"device_id": device_id, "name": name}
                try:
                    description = await asyncio.to_thread(locked_describe, device_id)
                    if not description["read_support"]["supported"]:
                        row.update(status="skipped", detail=description["read_support"]["reason"])
                    else:
                        done = await read_and_store(device_id, description["fingerprint"], in_refresh=True)
                        row.update(
                            status="read",
                            detail=t_plural(
                                "Read. {count} parameter decoded.",
                                "Read. {count} parameters decoded.",
                                done['configuration']['reading']['decoded_count'],
                            ),
                        )
                except HTTPException as error:
                    row.update(status="failed", detail=str(error.detail))
                except (ValueError, KeyError, OSError, TimeoutError, XKNXException) as error:
                    row.update(status="skipped", detail=str(error.args[0] if error.args else error))
                web.refresh["results"].append(row)
                web.refresh["done"] += 1
        finally:
            web.refresh.update(state="finished", current=None, finished=datetime.now(timezone.utc).isoformat())

    @app.get("/api/refresh")
    def get_refresh() -> dict[str, Any]:
        return refresh_snapshot()

    @app.post("/api/refresh", status_code=202)
    async def start_refresh(wanted: RefreshRequest, request: Request) -> dict[str, Any]:
        """Read the configuration of all (or the chosen) devices and store it in their profiles. Only reads from the
        devices."""
        web.configuration_write_allowed(request)  # persists local readings, no device write
        web.refuse_dummy(*(wanted.device_ids or []))
        if await web.ensure_bus() is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        known = web.ctx.model.real_devices()  # a dummy device is never read
        chosen = known if wanted.device_ids is None else wanted.device_ids
        unknown = [device_id for device_id in chosen if device_id not in known]
        if unknown or not chosen:
            raise HTTPException(
                status_code=422, detail=t("Unknown device id.") if unknown else t("No devices are chosen.")
            )
        web.refresh.update(state="running", total=len(chosen), done=0, current=None, results=[],
                       started=datetime.now(timezone.utc).isoformat(), finished=None)
        web.refresh_tasks.add(task := asyncio.create_task(run_refresh(chosen)))
        task.add_done_callback(web.refresh_tasks.discard)
        return refresh_snapshot()

    @app.post("/api/devices/{address}/identity/read")
    async def read_device_identity(address: str, wanted: ConfigurationReadRequest, request: Request) -> Raw:
        """Read the KNX serial number (read-only) and store it as the device identity of the project."""
        web.configuration_write_allowed(request)  # stores the observation in the project, no device write
        web.refuse_dummy(address)
        bus = await web.ensure_bus()
        if bus is None:
            raise HTTPException(status_code=409, detail=t("The bus is not connected."))
        if web.bus_busy():
            raise HTTPException(status_code=409, detail=bus_busy_text())
        async with web.bus_lock:
            async with web.edit_lock_off_loop():
                app_data, _ = web.configuration_call(lambda: web.configuration.read_target(address, wanted.fingerprint))
                plan = compile_read_plan(app_data)
                target = web.ctx.model.individual_address(address)
            try:
                observed = await read_serial_identity(bus.management, target,
                                                      expected_mask=plan["mask"], expected_program=plan["program"])
            except (ValueError, XKNXException, TimeoutError) as error:
                raise HTTPException(
                    status_code=422,
                    detail=t("Reading the serial number failed. The project stays unchanged. {error}", error=error),
                ) from error
            async with web.edit_lock_off_loop():
                try:
                    new_raw = attach_serial_identity(web.ctx.store.data, address, observed)
                except (ValueError, KeyError) as error:
                    raise HTTPException(
                        status_code=409, detail=t("The serial number was read but not taken over. {error}", error=error)
                    ) from error
                result = web.change(
                    "read_serial_identity",
                    [t("Serial number {serial} read.", serial=observed['serial_number'].upper())],
                    new_raw,
                )
        return {**result, "serial_number": observed["serial_number"],
                "address_status": observed["serial_address_read"]["status"], "written": False}

    @app.get("/api/devices/{address}/configuration/reading")
    def download_current_reading(address: str) -> Response:
        raw = web.configuration.reading_bytes(address) if web.ctx.model.has_device(address) else None
        if raw is None:
            raise HTTPException(status_code=404, detail=t("No saved reading exists."))
        return Response(
            raw,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="knxplain-{address}-auslesung.json"',  # i18n-ok: filename
            },
        )

    @app.put("/api/devices/{address}/configuration")
    def save_configuration(address: str, proposal: ConfigurationRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            return web.configuration_call(
                lambda: web.configuration.save(
                    address, proposal.parameters, proposal.fingerprint, proposal.download_options
                )
            )

    @app.get("/api/configuration-draft")
    def configuration_draft() -> list[Raw]:
        return web.configuration.plans()

    @app.get("/api/configuration-draft/summary")
    def configuration_draft_summary() -> list[Raw]:
        return web.configuration.summary()

    @app.delete("/api/configuration-draft/{address}", status_code=204)
    def discard_configuration(address: str, request: Request) -> None:
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            web.configuration.remove(address)

    @app.delete("/api/configuration-draft", status_code=204)
    def discard_configurations(request: Request) -> None:
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            web.configuration.clear()

    @app.get("/api/draft/download-plan")
    def download_plan() -> Raw:
        # A review document, not an executable download or a device-state check.
        return {
            "download_ready": False,
            "written": False,
            "basis": "project_and_manufacturer_defaults",
            "configurations": web.configuration.plans(),
            "links": web.draft.plans(),
            "blockers": [
                t(
                    "This overall draft cannot be run directly. Supported devices are handled through a separately "
                    "reviewed programming job."
                ),
                t("The device state must be read and compared with the plan before a transfer."),
            ],
        }

    def with_product_data(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        index = web.configuration.product_index()
        return [
            {**row, "product_data": web.configuration.product_data(web.ctx.model._raw["devices"][row["id"]], index)}
            for row in rows
        ]

    def reading_state(device_id: str, now: datetime) -> str:
        """fresh, stale, missing or invalid: the age of the stored reading, the 24 hour rule of the programming
        (reading_age)."""
        record = web.configuration.reading(device_id) or {}
        return reading_age((record.get("snapshot") or {}).get("finished"), now)["state"]

    @app.get("/api/devices")
    def devices() -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        return [
            {**row, "reading": reading_state(row["id"], now)}
            for row in with_product_data(web.ctx.model.device_summaries())
        ]

    def with_fixed_flags(detail: dict[str, Any]) -> dict[str, Any]:
        return {**detail, "fixed_flags": sorted(web.configuration.fixed_flags(detail["id"]))}

    def device_detail(address: str) -> dict[str, Any] | None:
        """The device with its object texts filled from its text parameters like ETS (`{{0}}`)."""
        model = web.ctx.model
        return model.device_detail(address, object_text_values(web.configuration, model, address))

    @app.get("/api/devices/{address}")
    def device(address: str) -> dict[str, Any]:
        detail = device_detail(address)
        if detail is None:
            raise HTTPException(status_code=404, detail=t("Unknown device"))
        return with_fixed_flags(with_product_data([detail])[0])

    @app.post("/api/devices/{address}/product-data/adopt")
    def adopt_product_data(address: str, request: Request) -> dict[str, Any]:
        """Add the product data of a project device that was taken over without it. Changes only the project, no bus
        access."""
        web.configuration_write_allowed(request)
        if not web.ctx.model.has_device(address):
            raise HTTPException(status_code=404, detail=t("Unknown device"))
        with web.edit_lock:
            stored = web.configuration.reading(address)
            try:
                new_raw, messages = adoption_from_stored(
                    web.ctx.store.data, address, web.products or [], (stored or {}).get("snapshot")
                )
            except AdoptionError as invalid:
                raise HTTPException(status_code=422, detail=str(invalid)) from invalid
            result = web.change(
                "adopt_product_data", messages, new_raw, settings_update(new_raw, web.ctx.store.settings)
            )
        return {**result, "device": with_product_data([device_detail(address)])[0]}

    @app.patch("/api/devices/{address}/object-flags")
    def patch_object_flags(address: str, patch: ObjectFlagsRequest, request: Request):
        web.configuration_write_allowed(request)
        fixed = web.configuration.fixed_flags(address)

        def operation(raw):
            web.configuration_write_allowed(request)
            return set_object_flags(raw, address, patch.object_id, patch.flags, patch.expected, fixed)
        result = web.edit('edit_object_flags', operation, save_settings=True)
        return {**result, 'device': with_fixed_flags(device_detail(address))}

    @app.patch("/api/devices/{address}")
    def patch_device(address: str, patch: DevicePatch) -> dict[str, Any]:
        fields = patch.model_fields_set & {"name", "space_id"}
        if not fields:
            raise HTTPException(status_code=422, detail=t("There is nothing to change."))

        def operation(raw: Raw) -> tuple[Raw, list[str]]:
            messages: list[str] = []
            if "name" in fields:
                raw, done = rename_device(raw, address, patch.name or "")
                messages += done
            if "space_id" in fields:
                raw, done = move_device(raw, address, patch.space_id)
                messages += done
            return raw, messages

        return {**web.edit("edit_device", operation), "device": device_detail(address)}

    @app.delete("/api/devices/{address}")
    def delete_device(address: str) -> dict[str, Any]:
        return web.edit("remove_device", lambda raw: remove_device(raw, address))
