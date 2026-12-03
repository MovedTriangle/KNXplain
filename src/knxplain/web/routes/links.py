"""Link and draft routes: link previews, connection batches, the draft of planned links and its removal."""
from __future__ import annotations

import hmac
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from knxplain.projects.custom_addresses import confirmations_complete
from knxplain.projects.draft import DraftConflict
from knxplain.projects.linking import plan_link, plan_to_dict
from knxplain.projects.linking_batch import plan_connections
from knxplain.i18n import t
from knxplain.web.context import Raw, WebContext
from knxplain.web.models import ConnectionsCommitRequest, ConnectionsRequest, LinkRequest


def register(app: FastAPI, web: WebContext) -> None:
    @app.post("/api/links/preview")
    def preview_link(request: LinkRequest) -> dict[str, Any]:
        return plan_to_dict(plan_link(web.draft.model, request.sender, request.receiver, request.name, request.group,
                                     custom_address=request.custom_address, dpt=request.dpt))

    @app.post("/api/connections/preview")
    def preview_connections(proposal: ConnectionsRequest) -> Raw:
        with web.edit_lock:
            return plan_connections(web.draft.model, [entry.model_dump() for entry in proposal.entries])[1]

    @app.post("/api/draft/connections", status_code=201)
    def add_connections(proposal: ConnectionsCommitRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        with web.edit_lock:
            web.configuration_write_allowed(request)
            plans, preview = plan_connections(web.draft.model, [entry.model_dump() for entry in proposal.entries])
            if not preview["ok"]:
                raise HTTPException(status_code=422, detail=preview)
            if not hmac.compare_digest(proposal.preview_token, preview["preview_token"]):
                raise HTTPException(
                    status_code=409, detail=t("The project state changed. Please create a new preview.")
                )
            if any(
                not confirmations_complete(plan.reservation_warnings, proposal.confirmed_reservations) for plan in plans
            ):
                raise HTTPException(
                    status_code=422, detail=t("Please confirm explicitly every exception in reserved blocks.")
                )
            return {"plans": web.draft.add_many(plans)}

    @app.get("/api/draft")
    def get_draft() -> list[dict[str, Any]]:
        return web.draft.plans()

    @app.post("/api/draft/links", status_code=201)
    def add_link(request: LinkRequest, http_request: Request) -> dict[str, Any]:
        with web.edit_lock:
            if request.custom_address is not None:
                web.configuration_write_allowed(http_request)
            if web.commissioning.busy or web.commissioning.jobs() or web.programming.busy or web.programming.pending():
                raise HTTPException(status_code=409, detail=t("Finish the address job first."))
            plan = plan_link(web.draft.model, request.sender, request.receiver, request.name, request.group,
                             custom_address=request.custom_address, dpt=request.dpt)
            if not plan.ok:
                raise HTTPException(status_code=422, detail=plan_to_dict(plan))
            if request.custom_address is not None:
                if request.preview_token is None or not hmac.compare_digest(request.preview_token, plan.preview_token):
                    raise HTTPException(status_code=409, detail=t("Please create a new preview for the own address."))
                if not confirmations_complete(plan.reservation_warnings, request.confirmed_reservations):
                    raise HTTPException(
                        status_code=422,
                        detail=t("Please confirm explicitly the use of the address in the reserved block."),
                    )
            return web.draft.add(plan)

    @app.delete("/api/draft/{plan_id}", status_code=204)
    def remove_plan(plan_id: str) -> None:
        with web.edit_lock:
            if web.commissioning.busy or web.commissioning.jobs() or web.programming.busy or web.programming.pending():
                raise HTTPException(status_code=409, detail=t("Finish the address job first."))
            try:
                found = web.draft.remove(plan_id)
            except DraftConflict as conflict:
                raise HTTPException(status_code=409, detail=str(conflict)) from conflict
            if not found:
                raise HTTPException(status_code=404, detail=t("Unknown plan"))

    @app.delete("/api/draft", status_code=204)
    def clear_draft() -> None:
        with web.edit_lock:
            if web.commissioning.busy or web.commissioning.jobs() or web.programming.busy or web.programming.pending():
                raise HTTPException(status_code=409, detail=t("Finish the address job first."))
            web.draft.clear()
