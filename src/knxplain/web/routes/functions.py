"""Function routes: room templates, function duplicates, functions and their previews and edits."""
from __future__ import annotations

import hmac
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from knxplain.projects.adoption import StaleAdoption, adopt, project_digest, propose_adoptions
from knxplain.projects.custom_addresses import confirmations_complete
from knxplain.projects.draft import DraftConflict
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.functions import (
    function_catalog,
    function_plan_to_dict,
    plan_function,
    plan_function_edit,
    remove_function,
)
from knxplain.projects.model import ProjectModel
from knxplain.projects.room_templates import (
    ApplyConflict,
    apply_duplicate,
    commit_template,
    create_template,
    delete_template,
    preview_apply,
    preview_duplicate,
    StalePreview,
    TooManyFunctions,
    template_catalog,
    update_template,
)
from knxplain.i18n import t
from knxplain.web.context import Raw, WebContext
from knxplain.web.models import (
    AdoptionRequest,
    FunctionCommitRequest,
    FunctionDuplicateCommitRequest,
    FunctionDuplicateRequest,
    FunctionEditCommitRequest,
    FunctionEditRequest,
    FunctionRequest,
    RoomTemplateApplyRequest,
    RoomTemplateCommitRequest,
    RoomTemplateDeleteRequest,
    RoomTemplateRequest,
    RoomTemplateUpdateRequest,
)


def register(app: FastAPI, web: WebContext) -> None:
    def live_units() -> set[str]:
        return set(web.draft.model.project_data().get("function_units", {}))

    def reviewed(operation: Callable[[], Any]) -> Any:
        """Room templates and duplicates: 404 unknown, 409 stale preview, 422 conflicts (preview form), the limit
        ({errors, code: "too_many_functions"}) or a text."""
        try:
            return operation()
        except NotFound as missing:
            raise HTTPException(status_code=404, detail=str(missing)) from missing
        except StalePreview as stale:
            raise HTTPException(status_code=409, detail=str(stale)) from stale
        except ApplyConflict as conflict:
            raise HTTPException(status_code=422, detail=conflict.preview) from conflict
        except TooManyFunctions as limit:
            raise HTTPException(status_code=422, detail={"errors": [str(limit)], "code": limit.code}) from limit
        except EditError as invalid:
            raise HTTPException(status_code=422, detail=str(invalid)) from invalid

    @app.get("/api/room-templates")
    def get_room_templates() -> list[Raw]:
        return template_catalog(web.draft.model)

    @app.post("/api/room-templates", status_code=201)
    def create_room_template(proposal: RoomTemplateRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        created = {}

        def operation(raw):
            web.configuration_write_allowed(request)
            new_raw, messages, template = create_template(raw, **proposal.model_dump(), live=live_units())
            created.update(template)
            return new_raw, messages

        return {**web.edit("create_room_template", operation), "template": created}

    @app.patch("/api/room-templates/{template_id}")
    def update_room_template(template_id: str, proposal: RoomTemplateUpdateRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        updated = {}

        def operation(raw):
            web.configuration_write_allowed(request)
            new_raw, messages, template = update_template(raw, template_id, **proposal.model_dump(), live=live_units())
            updated.update(template)
            return new_raw, messages

        result = web.edit("update_room_template", operation)
        return {
            **result,
            "template": updated,
            "rooms": sorted({a["room_id"] for a in updated["applications"].values()}),
        }

    @app.delete("/api/room-templates/{template_id}")
    def delete_room_template(template_id: str, proposal: RoomTemplateDeleteRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)

        def operation(raw):
            web.configuration_write_allowed(request)
            return delete_template(raw, template_id, version=proposal.version, live=live_units())

        return web.edit("delete_room_template", operation)

    @app.post("/api/room-templates/{template_id}/preview")
    def preview_room_template(template_id: str, proposal: RoomTemplateApplyRequest) -> Raw:
        with web.edit_lock:
            return reviewed(lambda: preview_apply(web.draft.model, template_id, proposal.room_ids, proposal.bindings))

    @app.post("/api/draft/room-templates", status_code=201)
    def add_room_template(proposal: RoomTemplateCommitRequest, request: Request) -> Raw:
        """The index goes into the project first, then the plans into the draft (see commit_template)."""
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            new_raw, messages, plans = reviewed(
                lambda: commit_template(
                    web.draft.model,
                    web.ctx.store.data,
                    proposal.template_id,
                    proposal.room_ids,
                    proposal.preview_token,
                    live_units(),
                    proposal.bindings,
                )
            )
            result = web.change("apply_room_template", messages, new_raw)
            return {**result, "plans": web.draft.add_many(plans)}

    @app.post("/api/functions/{function_id}/duplicate/preview")
    def preview_function_duplicate(function_id: str, proposal: FunctionDuplicateRequest) -> Raw:
        with web.edit_lock:
            return reviewed(
                lambda: preview_duplicate(web.draft.model, function_id, proposal.room_ids, proposal.bindings)
            )

    @app.post("/api/draft/function-duplicates", status_code=201)
    def add_function_duplicates(proposal: FunctionDuplicateCommitRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            plans = reviewed(
                lambda: apply_duplicate(
                    web.draft.model, proposal.function_id, proposal.room_ids, proposal.preview_token, proposal.bindings
                )
            )
            return {"plans": web.draft.add_many(plans)}

    @app.get("/api/functions")
    def get_functions() -> list[Raw]:
        persisted = set(web.ctx.model.project_data().get("function_units", {}))
        return [
            {**unit, "planned": unit["id"] not in persisted} for unit in function_catalog(web.draft.model)["functions"]
        ]

    @app.get("/api/functions/adoption")
    def get_adoption() -> Raw:
        """Functions KNXplain proposes for the links it found in the devices, and the links that fit no function."""
        raw = web.ctx.store.data if web.ctx.store is not None else web.ctx.model.project_data()
        proposals, links = propose_adoptions(ProjectModel(raw))
        return {"digest": project_digest(raw), "proposals": [p.to_dict() for p in proposals],
                "existing_links": [link.to_dict() for link in links]}

    @app.post("/api/functions/adopt")
    def adopt_functions(proposal: AdoptionRequest, request: Request) -> Raw:
        """Saves the accepted proposals as adopted functions in the project file. No address, link or device changes."""
        web.configuration_write_allowed(request)

        def operation(raw):
            try:
                return adopt(raw, [pick.model_dump() for pick in proposal.accepted], proposal.digest)
            except StaleAdoption as stale:
                raise HTTPException(status_code=409, detail=str(stale)) from stale

        return web.edit("adopt_functions", operation)

    @app.delete("/api/functions/{function_id}")
    def delete_function(function_id: str, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        return web.edit("remove_function", lambda raw: remove_function(raw, function_id))

    @app.post("/api/functions/preview")
    def preview_function(proposal: FunctionRequest) -> Raw:
        return function_plan_to_dict(plan_function(web.draft.model, **proposal.model_dump()))

    def check_review(plan, token: str, confirmed: list[str]) -> None:
        if not plan.ok:
            raise HTTPException(status_code=422, detail=function_plan_to_dict(plan))
        if not hmac.compare_digest(token, plan.preview_token):
            raise HTTPException(status_code=409, detail=t("The project state changed. Please create a new preview."))
        if not confirmations_complete(plan.reservation_warnings, confirmed):
            raise HTTPException(
                status_code=422, detail=t("Please confirm explicitly the use of the addresses in reserved blocks.")
            )

    def function_edit_plan(function_id: str, proposal: FunctionEditRequest):
        if function_id not in web.draft.model.project_data().get("function_units", {}):
            raise HTTPException(status_code=404, detail=t("This function no longer exists."))
        saved = web.ctx.model.project_data().get("function_units", {}).get(function_id)
        original = saved or next((record["function"] for record in web.draft.plans()
                                  if record.get("function", {}).get("id") == function_id), None)
        bindings = {role: binding["objects"] for role, binding in original["roles"].items()} if original else None
        return plan_function_edit(web.draft.model, function_id, **proposal.model_dump(), bindings_override=bindings)

    @app.post("/api/functions/{function_id}/preview")
    def preview_function_edit(function_id: str, proposal: FunctionEditRequest) -> Raw:
        return function_plan_to_dict(function_edit_plan(function_id, proposal))

    @app.patch("/api/functions/{function_id}")
    def edit_function(function_id: str, proposal: FunctionEditCommitRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            wanted = FunctionEditRequest(
                **proposal.model_dump(exclude={"preview_token", "confirmed_reservations", "confirmed_address_move"})
            )
            plan = function_edit_plan(function_id, wanted)
            check_review(plan, proposal.preview_token, proposal.confirmed_reservations)
            if plan.address_move and not proposal.confirmed_address_move:
                raise HTTPException(
                    status_code=422, detail=t("Please confirm explicitly the change of every group address.")
                )
            if function_id in web.ctx.model.project_data().get("function_units", {}):
                new_model = web.ctx.model.with_changes(list(plan.changes))
                result = web.change(
                    "edit_function",
                    [t("Function “{name}” updated", name=plan.function['name'])],
                    new_model.project_data(),
                )
                return {**result, "function": plan.function}
            try:
                record = web.draft.replace_function(function_id, plan)
            except DraftConflict as conflict:
                raise HTTPException(status_code=409, detail=str(conflict)) from conflict
            return {"messages": [t("Function draft “{name}” updated", name=plan.function['name'])],
                    "dropped_plans": [], "function": plan.function, "plan": record}

    @app.post("/api/draft/functions", status_code=201)
    def add_function(proposal: FunctionCommitRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            wanted = proposal.model_dump(exclude={"preview_token", "confirmed_reservations"})
            plan = plan_function(web.draft.model, **wanted)
            check_review(plan, proposal.preview_token, proposal.confirmed_reservations)
            return web.draft.add(plan)
