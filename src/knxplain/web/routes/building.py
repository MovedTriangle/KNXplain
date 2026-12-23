"""Building routes: spaces, group addresses, objects, matrix, focus graph, group ranges, the function catalog and
function groups."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request

from knxplain.projects.custom_addresses import digest as definition_digest
from knxplain.projects.editing import rename_group_address
from knxplain.projects.focus import focus_graph
from knxplain.projects.function_groups import create_group, delete_group, group_catalog, update_group
from knxplain.projects.functions import function_catalog
from knxplain.projects.matrix import build_matrix
from knxplain.projects.object_texts import object_text_values
from knxplain.projects.spaces import add_space, move_space, remove_space, rename_space, space_types
from knxplain.i18n import t
from knxplain.web.context import Raw, WebContext
from knxplain.web.models import (
    FunctionGroupDeleteRequest,
    FunctionGroupRequest,
    FunctionGroupUpdateRequest,
    NamePatch,
    SpaceCreate,
    SpacePatch,
)


def register(app: FastAPI, web: WebContext) -> None:
    @app.get("/api/space-types")
    def get_space_types() -> dict[str, Any]:
        return space_types()

    @app.post("/api/spaces", status_code=201)
    def create_space(request: SpaceCreate) -> dict[str, Any]:
        created: dict[str, str] = {}

        def operation(raw: Raw) -> tuple[Raw, list[str]]:
            new_raw, messages, created["id"] = add_space(raw, request.parent_id, request.name, request.type)
            return new_raw, messages

        return {**web.edit("add_space", operation), "id": created["id"]}

    @app.patch("/api/spaces/{space_id}")
    def patch_space(space_id: str, patch: SpacePatch) -> dict[str, Any]:
        """Rename and/or move a space with its devices and inner spaces (parent_id). Only the project file changes."""
        if patch.name is None and patch.parent_id is None:
            raise HTTPException(status_code=422, detail=t("Please give a new name or a target to move to."))

        def operation(raw: Raw) -> tuple[Raw, list[str]]:
            messages: list[str] = []
            if patch.name is not None:
                raw, renamed = rename_space(raw, space_id, patch.name)
                messages += renamed
            if patch.parent_id is not None:
                raw, moved = move_space(raw, space_id, patch.parent_id)
                messages += moved
            return raw, messages

        return web.edit("move_space" if patch.parent_id is not None else "rename_space", operation)

    @app.delete("/api/spaces/{space_id}")
    def delete_space(space_id: str) -> dict[str, Any]:
        return web.edit("remove_space", lambda raw: remove_space(raw, space_id))

    @app.get("/api/group-addresses")
    def group_addresses(effective: bool = False) -> list[dict[str, Any]]:
        return (web.draft.model if effective else web.ctx.model).group_address_list()

    @app.patch("/api/group-addresses/{address:path}")
    def patch_group_address(address: str, patch: NamePatch) -> dict[str, Any]:
        return web.edit("rename_group_address", lambda raw: rename_group_address(raw, address, patch.name))

    @app.get("/api/objects")
    def objects() -> list[dict[str, Any]]:
        model = web.draft.model
        return model.object_list(object_text_values(web.configuration, model))

    @app.get("/api/matrix")
    def matrix(space: str | None = None, only_unlinked: bool = False, offset: int = 0, limit: int = 30,
               col_offset: int = 0, trade: int | None = None) -> Raw:
        try:
            return build_matrix(
                web.draft.model, space, only_unlinked, offset, limit, col_offset=col_offset, trade=trade
            )
        except ValueError as invalid:
            raise HTTPException(status_code=422, detail=str(invalid)) from invalid

    @app.get("/api/focus/{function_id}")
    def focus(function_id: str, depth: int = 1, q: str = "") -> Raw:
        try:
            return focus_graph(web.draft.model, function_id, depth, q)
        except LookupError as unknown:
            raise HTTPException(status_code=404, detail=str(unknown)) from unknown
        except ValueError as invalid:
            raise HTTPException(status_code=422, detail=str(invalid)) from invalid

    @app.get("/api/groups")
    def groups() -> list[dict[str, Any]]:
        return web.draft.model.group_range_options()

    @app.get("/api/functions/catalog")
    def get_function_catalog() -> Raw:
        return function_catalog(web.draft.model)

    @app.get("/api/function-groups")
    def get_function_groups() -> list[Raw]:
        return group_catalog(web.ctx.model.project_data())

    @app.post("/api/function-groups", status_code=201)
    def create_function_group(proposal: FunctionGroupRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        created = {}

        def operation(raw):
            web.configuration_write_allowed(request)
            new_raw, messages, group = create_group(raw, **proposal.model_dump())
            created.update(group)
            return new_raw, messages

        result = web.edit("create_function_group", operation)
        return {**result, "group": {**created, "fingerprint": definition_digest(created)}}

    @app.patch("/api/function-groups/{group_id}")
    def update_function_group(group_id: str, proposal: FunctionGroupUpdateRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        updated = {}

        def operation(raw):
            web.configuration_write_allowed(request)
            new_raw, messages, group = update_group(raw, group_id, **proposal.model_dump())
            updated.update(group)
            return new_raw, messages

        result = web.edit("update_function_group", operation)
        return {**result, "group": {**updated, "fingerprint": definition_digest(updated)}}

    @app.delete("/api/function-groups/{group_id}")
    def delete_function_group(group_id: str, proposal: FunctionGroupDeleteRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)

        def operation(raw):
            web.configuration_write_allowed(request)
            return delete_group(raw, group_id, expected=proposal.expected)

        return web.edit("delete_function_group", operation)
