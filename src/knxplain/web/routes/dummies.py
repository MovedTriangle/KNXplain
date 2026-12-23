"""Dummy device routes: make, change and remove a dummy device and its objects (the stand-in for an outside system).

Every change goes through web.edit: saved at once with a backup and a log entry, 409 for a read-only project or a
running device job, 404 for an unknown device or object, 422 for a device that is not a dummy. The object in a path is
the part of its id after the slash ("O-1"): the device is the other part."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException

from knxplain.i18n import t
from knxplain.projects.dummies import (
    KEEP_SPACE, add_dummy, add_dummy_object, describe_dummy_object, remove_dummy, remove_dummy_object, update_dummy,
    update_dummy_object,
)
from knxplain.web.context import Raw, WebContext
from knxplain.web.models import DummyCreate, DummyObjectCreate, DummyObjectPatch, DummyPatch


def _nothing_to_change() -> HTTPException:
    return HTTPException(status_code=422, detail=t("There is nothing to change."))


def register(app: FastAPI, web: WebContext) -> None:
    def described(entry: Raw) -> Raw:
        return {**entry, **describe_dummy_object(entry["dpts"], entry["flags"])}

    def device_view(device_id: str) -> Raw | None:
        detail = web.ctx.model.device_detail(device_id)
        return detail and {**detail, "objects": [described(entry) for entry in detail["objects"]]}

    def object_view(device_id: str, object_id: str) -> Raw:
        detail = device_view(device_id) or {"objects": []}
        return next(entry for entry in detail["objects"] if entry["id"] == object_id)

    @app.post("/api/dummies", status_code=201)
    def create_dummy(request: DummyCreate) -> dict[str, Any]:
        created: dict[str, str] = {}

        def operation(raw: Raw) -> tuple[Raw, list[str]]:
            new_raw, messages, created["id"] = add_dummy(raw, request.name, request.space_id)
            return new_raw, messages

        result = web.edit("add_dummy", operation)
        return {**result, "device": device_view(created["id"])}

    @app.patch("/api/dummies/{device_id}")
    def patch_dummy(device_id: str, patch: DummyPatch) -> dict[str, Any]:
        fields = patch.model_fields_set & {"name", "space_id"}
        if not fields:
            raise _nothing_to_change()
        name = patch.name if "name" in fields else None
        space_id = patch.space_id if "space_id" in fields else KEEP_SPACE
        result = web.edit("edit_dummy", lambda raw: update_dummy(raw, device_id, name, space_id))
        return {**result, "device": device_view(device_id)}

    @app.delete("/api/dummies/{device_id}")
    def delete_dummy(device_id: str) -> dict[str, Any]:
        return web.edit("remove_dummy", lambda raw: remove_dummy(raw, device_id))

    @app.post("/api/dummies/{device_id}/objects", status_code=201)
    def create_dummy_object(device_id: str, request: DummyObjectCreate) -> dict[str, Any]:
        created: dict[str, str] = {}

        def operation(raw: Raw) -> tuple[Raw, list[str]]:
            new_raw, messages, created["id"] = add_dummy_object(
                raw, device_id, request.name, request.value_type, request.directions
            )
            return new_raw, messages

        result = web.edit("add_dummy_object", operation)
        return {**result, "object": object_view(device_id, created["id"])}

    @app.patch("/api/dummies/{device_id}/objects/{object_id}")
    def patch_dummy_object(device_id: str, object_id: str, patch: DummyObjectPatch) -> dict[str, Any]:
        if not patch.model_fields_set & {"name", "value_type", "directions"}:
            raise _nothing_to_change()
        full_id = f"{device_id}/{object_id}"
        result = web.edit("edit_dummy_object", lambda raw: update_dummy_object(
            raw, device_id, full_id, patch.name, patch.value_type, patch.directions
        ))
        return {**result, "object": object_view(device_id, full_id)}

    @app.delete("/api/dummies/{device_id}/objects/{object_id}")
    def delete_dummy_object(device_id: str, object_id: str) -> dict[str, Any]:
        full_id = f"{device_id}/{object_id}"
        return web.edit("remove_dummy_object", lambda raw: remove_dummy_object(raw, device_id, full_id))
