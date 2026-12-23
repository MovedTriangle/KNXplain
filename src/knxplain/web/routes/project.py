"""Project routes: the project tree and the project details with the gateway of the bus connection."""
from __future__ import annotations

import asyncio
import base64
import binascii
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from knxplain.products.application import read_manufacturer_name, read_products
from knxplain.products.manual_store import ManualStore
from knxplain.products.manuals import ManualError, suggest_products
from knxplain.products.overview import DeviceProduct, overview

from knxplain.products.database import (
    ProductDatabaseError,
    ProductFileMissing,
    add_product_file,
    list_product_files,
    product_file_path,
    remove_product_file,
)
from knxplain.projects.details import advanced_view, change_details, project_details
from knxplain.configuration.service import ConfigurationError
from knxplain.projects.adoption import project_digest
from knxplain.projects.editing import EditError
from knxplain.projects.fresh_start import discard_links
from knxplain.projects.setup import change_setup, setup_state
from knxplain.i18n import t, t_plural
from knxplain.web.context import WebContext, bus_busy_text
from knxplain.web.models import (
    DetailsRequest,
    ManualAssignment,
    ManualFileRequest,
    ProductFileRequest,
    SetupRequest,
    StartModeRequest,
)

NEXT_STEP = "building"

SETUP_TEXTS = {
    "running": "Setup: step {step}",
    "declined": "Setup declined",
    "done": "Setup finished",
}  # history only, never shown


def register(app: FastAPI, web: WebContext) -> None:
    @app.get("/api/project")
    def project() -> dict[str, Any]:
        return {"info": {"name": web.ctx.model.info["name"]}, "tree": web.ctx.model.tree, "editable": web.ctx.editable,
                "advanced_view": web.ctx.store is not None and advanced_view(web.ctx.store.meta)}

    @app.get("/api/project/details")
    def get_project_details() -> dict[str, Any]:
        if web.ctx.store is None:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        return {
            **project_details(web.ctx.store.meta),
            "gateway_fixed_by_environment": web.link["locked"],
            "connected": web.connected_bus() is not None,
        }

    @app.put("/api/project/details")
    async def put_project_details(request: DetailsRequest) -> dict[str, Any]:
        """Change name, address and bus connection of the project. A new gateway ends the old connection; the next bus
        action
        connects to it."""
        if not web.ctx.editable:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        previous_host = web.link["host"]
        async with web.edit_lock_off_loop():
            try:
                new_raw, meta_update, messages = change_details(
                    web.ctx.store.data, web.ctx.store.meta, request.name, request.address.model_dump(),
                    request.communication.model_dump() if request.communication else None, request.advanced_view)
            except EditError as invalid:
                raise HTTPException(status_code=422, detail=str(invalid)) from invalid
            if not messages:
                raise HTTPException(status_code=422, detail=t("There is nothing to change."))
            if web.bus_busy():
                raise HTTPException(status_code=409, detail=bus_busy_text())
            result = web.change("edit_details", messages, new_raw, meta_update)
        new_host = (meta_update["settings"].get("communication") or {}).get("host")
        if new_host != previous_host and not web.link["locked"]:
            async with web.bus_lock:
                await web.set_gateway(new_host)
        return {**result, **project_details(web.ctx.store.meta), "connected": web.connected_bus() is not None}

    @app.get("/api/project/product-data")
    def product_data_files() -> dict[str, Any]:
        """The product databases (.knxprod) of the project. Read only."""
        if web.ctx.store is None:
            return {"files": [], "editable": False}
        return {"files": list_product_files(web.ctx.store.product_data_folder), "editable": web.ctx.editable}

    @app.post("/api/project/product-data", status_code=201)
    async def add_product_data(body: ProductFileRequest, request: Request) -> dict[str, Any]:
        """Add a checked product database to the project. The bus search and the adoption use it at once, without a
        restart."""
        web.configuration_write_allowed(request)
        try:
            data = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError) as error:
            raise HTTPException(status_code=422, detail=t("The file could not be read.")) from error
        async with web.edit_lock_off_loop():
            try:
                added = add_product_file(web.ctx.store.product_data_folder, body.filename, data)
            except ProductDatabaseError as invalid:
                raise HTTPException(status_code=422, detail=str(invalid)) from invalid
        return {**added, "files": list_product_files(web.ctx.store.product_data_folder)}

    def counts(raw: dict[str, Any]) -> dict[str, int]:
        objects = raw.get("communication_objects", {}).values()
        return {
            "group_addresses": len(raw.get("group_addresses") or {}),
            "links": sum(len(o.get("group_address_links") or []) for o in objects),
            "functions": len(raw.get("function_units") or {}),
            "devices": len(raw.get("devices") or {}),
        }

    # --- technical manuals (spec Stufe 4, help texts): a full-text index per PDF, its products confirmed by the user
    # ---

    def manual_store() -> ManualStore:
        if web.ctx.store is None:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        return ManualStore(web.ctx.store.manuals_folder)

    def product_facts(product_file: Path, application_id: str, fallback: str) -> tuple[str, str, str]:
        """Label, order number and manufacturer name of an application, from its product database."""
        products = read_products(product_file, application_id)
        numbers = [p.order_number for p in products if p.order_number]
        manufacturer = read_manufacturer_name(product_file, application_id.split("_", 1)[0]) or ""
        return (products[0].product_text if products else fallback), (numbers[0] if numbers else ""), manufacturer

    def project_devices() -> list[DeviceProduct]:
        """Every real device of the project with its product. A device without readable product data has application
        id "". A dummy device has no product data and needs none."""
        facts: dict[str, tuple[str, str, str]] = {}
        devices = []
        for row in web.ctx.model.device_summaries():
            if web.ctx.model.is_dummy(row["id"]):
                continue
            try:
                application, product_file, _, _, _ = web.configuration._catalog(row["id"])
            except (ValueError, KeyError, OSError):
                devices.append(DeviceProduct(row["name"], "", None, "", "", ""))
                continue
            if application.id not in facts:
                facts[application.id] = product_facts(product_file, application.id, row["name"])
            label, order_number, manufacturer = facts[application.id]
            devices.append(
                DeviceProduct(row["name"], application.id, product_file.name, label, manufacturer, order_number)
            )
        return devices

    def project_products() -> list[dict[str, Any]]:
        """The products of the devices with product data: application id, a label and the order number (for the
        suggestion)."""
        found = {
            d.application_id: {"application_id": d.application_id, "label": d.label, "order_number": d.order_number}
            for d in project_devices()
            if d.application_id
        }
        return sorted(found.values(), key=lambda p: p["label"].casefold())

    def manual_row(manual: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
        labels = {p["application_id"]: p["label"] for p in products}
        return {
            "id": manual["sha256"],
            "name": manual["name"],
            "pages": len(manual["pages"]),
            "application_ids": manual["application_ids"],
            "products": [labels.get(a, a) for a in manual["application_ids"]],
        }

    @app.get("/api/project/manuals")
    def list_manuals() -> dict[str, Any]:
        products = project_products()
        return {
            "manuals": [manual_row(m, products) for m in manual_store().all()],
            "products": products,
            "editable": web.ctx.editable,
        }

    @app.post("/api/project/manuals", status_code=201)
    async def add_manual(body: ManualFileRequest, request: Request) -> dict[str, Any]:
        """Read and keep a manual (PDF). Suggests the products whose order number occurs in it; the user confirms
        them."""
        web.configuration_write_allowed(request)
        try:
            data = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError) as error:
            raise HTTPException(status_code=422, detail=t("The file could not be read.")) from error
        try:
            manual, added = await asyncio.to_thread(manual_store().add, data, body.filename)
        except ManualError as invalid:
            raise HTTPException(status_code=422, detail=str(invalid)) from invalid
        products = project_products()
        return {"manual": manual_row(manual, products), "added": added,
                "suggestions": [p["application_id"] for p in suggest_products(manual["pages"], products)]}

    @app.put("/api/project/manuals/{manual_id}")
    def assign_manual(manual_id: str, body: ManualAssignment, request: Request) -> dict[str, Any]:
        """The products the user confirmed for a manual: its passages help the parameters of these products."""
        web.configuration_write_allowed(request)
        known = {p["application_id"] for p in project_products()}
        unknown = [a for a in body.application_ids if a not in known]
        if unknown:
            raise HTTPException(status_code=422, detail=t("Unknown product."))
        try:
            return manual_row(manual_store().assign(manual_id, body.application_ids), project_products())
        except ManualError as missing:
            raise HTTPException(status_code=404, detail=str(missing)) from missing

    @app.get("/api/project/manuals/{manual_id}/file")
    def manual_file(manual_id: str) -> FileResponse:
        """The PDF itself, for the browser: #page=N opens it at the page of a passage."""
        try:
            path = manual_store().file(manual_id)
        except ManualError as missing:
            raise HTTPException(status_code=404, detail=str(missing)) from missing
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=manual_store().get(manual_id)["name"],
            content_disposition_type="inline",
        )

    # --- product files page: one block per device type with its product database and its manuals ---

    def product_data_folder() -> Path:
        if web.ctx.store is None:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        return web.ctx.store.product_data_folder

    @app.get("/api/project/product-files")
    def product_files() -> dict[str, Any]:
        names = [f["name"] for f in list_product_files(product_data_folder())]
        return {**overview(project_devices(), names, manual_store().all()), "editable": web.ctx.editable}

    def product_path(name: str) -> Path:
        try:
            return product_file_path(product_data_folder(), name)
        except ProductFileMissing as missing:
            raise HTTPException(status_code=404, detail=str(missing)) from missing
        except ProductDatabaseError as invalid:
            raise HTTPException(status_code=422, detail=str(invalid)) from invalid

    @app.get("/api/project/product-data/{name}/file")
    def product_data_file(name: str) -> FileResponse:
        """The product database itself, as a download: the browser cannot show a ZIP archive."""
        path = product_path(name)
        return FileResponse(path, media_type="application/zip", filename=path.name)

    @app.delete("/api/project/product-data/{name}")
    async def delete_product_data(name: str, request: Request) -> dict[str, Any]:
        """Delete a product database no device of the project needs (409 otherwise: the device would lose its
        parameters)."""
        web.configuration_write_allowed(request)
        async with web.edit_lock_off_loop():
            path = product_path(name)
            used = sum(d.product_file == path.name for d in await asyncio.to_thread(project_devices))
            if used:
                raise HTTPException(
                    status_code=409, detail=t_plural("Needed by {count} device.", "Needed by {count} devices.", used)
                )
            remove_product_file(web.ctx.store.product_data_folder, path.name)
        return {"files": list_product_files(web.ctx.store.product_data_folder)}

    @app.delete("/api/project/manuals/{manual_id}")
    def delete_manual(manual_id: str, request: Request) -> dict[str, Any]:
        web.configuration_write_allowed(request)
        try:
            manual_store().remove(manual_id)
        except ManualError as missing:
            raise HTTPException(status_code=404, detail=str(missing)) from missing
        return {}

    @app.get("/api/project/setup")
    def get_setup() -> dict[str, Any]:
        """The state of the guided setup, the digest of the project and what a new start would drop. A read-only project
        is never
        offered a setup (state done)."""
        if web.ctx.store is None or not web.ctx.editable:
            return {"state": "done", "step": None, "start_mode": None, "digest": "", "counts": {}}
        raw = web.ctx.store.data
        return {**setup_state(web.ctx.store.meta), "digest": project_digest(raw), "counts": counts(raw)}

    def reset_devices() -> list[str]:
        """Start mode fresh: every device to the defaults of its manufacturer; the names of the devices without product
        data."""
        missing = []
        for device in web.ctx.store.data["devices"]:
            try:
                web.configuration.reset_to_defaults(device)
            except (ConfigurationError, KeyError, ValueError, OSError):
                missing.append(web.ctx.model.device_name(device) or device)
        return missing

    @app.post("/api/project/setup/start-mode")
    async def post_start_mode(wanted: StartModeRequest, request: Request) -> dict[str, Any]:
        """Choose the start mode: adopt keeps everything, relink drops every link (E9), fresh drops them and sets every
        device to its
        defaults (E10). Saved with a backup; nothing reaches the bus."""
        web.configuration_write_allowed(request)
        if wanted.mode != "adopt" and not wanted.confirmed:
            raise HTTPException(status_code=422, detail=t("A new start deletes every link. Please confirm explicitly."))
        async with web.edit_lock_off_loop():
            raw, meta = web.ctx.store.data, web.ctx.store.meta
            if wanted.digest != project_digest(raw):
                raise HTTPException(status_code=409, detail=t("The project changed. Please reload."))
            if wanted.mode != "adopt" and web.draft.plans():
                raise HTTPException(
                    status_code=409,
                    detail=t(
                        "Transfer or discard the open changes first: they belong to addresses that a new start deletes."
                    ),
                )
            try:
                settings = change_setup(meta, {"state": "running", "step": NEXT_STEP}, start_mode=wanted.mode)
            except EditError as invalid:
                raise HTTPException(status_code=422, detail=str(invalid)) from invalid
            new_raw, messages = (
                (raw, [t("Start mode: {mode}", mode=wanted.mode)]) if wanted.mode == "adopt" else discard_links(raw)
            )
            web.change("setup_start_mode", messages, new_raw, {"settings": settings})
            missing = reset_devices() if wanted.mode == "fresh" else []
        return {"messages": messages, "without_product_data": missing, "state": setup_state(web.ctx.store.meta)}

    @app.put("/api/project/setup")
    async def put_setup(wanted: SetupRequest) -> dict[str, Any]:
        """Save a new state of the guided setup in the project file (settings.setup). Nothing reaches the bus."""
        if not web.ctx.editable:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        async with web.edit_lock_off_loop():
            try:
                settings = change_setup(web.ctx.store.meta, wanted.model_dump())
            except EditError as invalid:
                raise HTTPException(status_code=422, detail=str(invalid)) from invalid
            message = SETUP_TEXTS[wanted.state].format(step=settings["setup"].get("step"))
            web.change("edit_setup", [message], web.ctx.store.data, {"settings": settings})
        return get_setup()
