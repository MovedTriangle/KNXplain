"""Logic routes: project documents, logic simulation and stored test cases. Computed from the project, never the bus."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from knxplain.projects.documents import build_document, document_csv, documents, documents_archive, MAX_SPACE_ID
from knxplain.projects.logic_cases import case_list, delete_case, put_case
from knxplain.simulation.logic import case_labels, run_test_case, senders as logic_senders, simulate
from knxplain.i18n import t
from knxplain.web.context import Raw, WebContext
from knxplain.web.models import LogicCaseRequest, LogicStimulusRequest


def document_head(web: WebContext) -> Raw:
    """What a printed page names: the change time of the project file, the project version and the project name."""
    if web.ctx.store is None:
        raise HTTPException(status_code=409, detail=t("This project is read-only."))
    stamp = datetime.fromtimestamp(web.ctx.store.path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    return {
        "as_of": stamp,
        "version": t("Change {number}", number=len(web.ctx.store.meta.get('history', []))),
        "project_name": web.ctx.model.info.get("name", ""),
    }


def _plan_devices(record: Raw) -> set[str]:
    """The devices whose objects an open plan links: an object id is `<device id>/<object>`."""
    return {
        change["object_id"].split("/", 1)[0]
        for change in record.get("changes", [])
        if isinstance(change.get("object_id"), str)
    }


def handover_facts(web: WebContext) -> dict[str, Raw]:
    """Per device the facts of the handover report that the project model does not hold: last reading, open plans,
    configuration draft."""
    plans = [_plan_devices(record) for record in web.draft.plans()]
    drafts = set(web.configuration.entries())
    facts = {}
    for device_id in web.ctx.model.project_data()["devices"]:
        stored = web.configuration.reading(device_id) or {}
        snapshot = stored.get("snapshot") or {}
        facts[device_id] = {
            "reading": snapshot.get("finished") or snapshot.get("started"),
            "plans": sum(device_id in devices for devices in plans),
            "configuration_draft": device_id in drafts,
        }
    return facts


def register(app: FastAPI, web: WebContext) -> None:
    def logic_call(operation: Callable[[], Raw]) -> Raw:
        try:
            return operation()
        except ValueError as invalid:
            raise HTTPException(status_code=422, detail=str(invalid)) from invalid

    def logic_cases_with_results() -> list[Raw]:
        return [
            {**case_labels(web.draft.model, case), "result": run_test_case(web.draft.model, case)}
            for case in case_list(web.ctx.model.project_data())
        ]

    @app.get("/api/documents-archive")
    def documents_zip() -> Response:
        """Every document as CSV in one ZIP, the same bytes as the single downloads. Read only."""
        archive = logic_call(
            lambda: documents_archive(web.draft.model, **document_head(web), facts=handover_facts(web))
        )
        return Response(
            archive,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="knxplain-dokumente.zip"'},
        )

    @app.get("/api/documents/{name}")
    def project_document(name: str, format: str = "json", space: str | None = None) -> Response:
        """Room book, bill of materials, terminal plan or address list, derived from the project (with the open plans)
        on every call.
        `as_of` is the change time of the project file. Read only."""
        entry = documents().get(name)
        if entry is None:
            raise HTTPException(status_code=404, detail=t("Document not found."))
        if format not in {"json", "csv"}:
            raise HTTPException(status_code=422, detail=t("The format must be json or csv."))
        if space is not None and len(space) > MAX_SPACE_ID:
            raise HTTPException(status_code=422, detail=t("Room or area not found."))
        facts = handover_facts(web) if entry.get("facts") else None
        document = logic_call(
            lambda: build_document(name, web.draft.model, **document_head(web), space_id=space, facts=facts)
        )
        if format == "json":
            return JSONResponse(document)
        return Response(document_csv(document), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="knxplain-{entry["file"]}.csv"'})

    @app.get("/api/logic-sim/senders")
    def logic_sim_senders(q: str = "", space: str | None = None) -> Raw:
        """Objects that can send, for the simulation, optionally only those of one room or area (`space`). Read only,
        never the bus."""
        if space is not None and len(space) > MAX_SPACE_ID:
            raise HTTPException(status_code=422, detail=t("Room or area not found."))
        return logic_call(lambda: logic_senders(web.draft.model, q, space_id=space))

    @app.post("/api/logic-sim/run")
    def logic_sim_run(stimulus: LogicStimulusRequest) -> Raw:
        """One value sent by one object through the project (with the open plans). Computed only: nothing is saved,
        nothing reaches the bus."""
        return logic_call(lambda: simulate(web.draft.model, stimulus.model_dump()))

    @app.get("/api/logic-sim/cases")
    def logic_sim_cases() -> list[Raw]:
        return logic_cases_with_results()

    @app.put("/api/logic-sim/cases/{case_id}")
    def logic_sim_put_case(case_id: str, proposal: LogicCaseRequest, request: Request) -> Raw:
        web.configuration_write_allowed(request)
        stored: Raw = {}

        def operation(raw):
            web.configuration_write_allowed(request)
            new_raw, messages, case = put_case(raw, case_id, **proposal.model_dump())
            stored.update(case)
            return new_raw, messages

        result = web.edit("put_test_case", operation)
        return {**result, "case": {**stored, "result": run_test_case(web.draft.model, stored)}}

    @app.delete("/api/logic-sim/cases/{case_id}")
    def logic_sim_delete_case(case_id: str, request: Request) -> Raw:
        web.configuration_write_allowed(request)

        def operation(raw):
            web.configuration_write_allowed(request)
            return delete_case(raw, case_id)

        return web.edit("delete_test_case", operation)
