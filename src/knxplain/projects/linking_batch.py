"""Plan related connection entries against one evolving offline project."""
from knxplain.projects.custom_addresses import digest
from knxplain.projects.functions import plan_function, function_plan_to_dict
from knxplain.projects.linking import plan_link, plan_to_dict
from knxplain.projects.model import ProjectModel


def plan_connections(model: ProjectModel, entries: list[dict]) -> tuple[list, dict]:
    token = digest({"project": model.project_data(), "entries": entries})
    plans, previews = [], []
    for entry in entries:
        if entry["kind"] == "consumer":
            plan = plan_function(model, **entry["request"])
            preview = function_plan_to_dict(plan)
        else:
            request = entry["request"]
            plan = plan_link(model, request["sender"], request["receiver"], request.get("name"),
                             request.get("group"), custom_address=request.get("custom_address"), dpt=request.get("dpt"))
            preview = plan_to_dict(plan)
        previews.append({"kind": entry["kind"], **preview})
        plans.append(plan)
        if plan.ok:
            model = model.with_changes(list(plan.changes))
    return plans, {"ok": all(plan.ok for plan in plans), "entries": previews, "preview_token": token}
