"""Job list route: one job per device with open changes or a real programming report. Read only, never the bus."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI

from knxplain.programming.orders import derive_orders, link_changes
from knxplain.projects.reading_age import reading_age
from knxplain.web.context import WebContext


def register(app: FastAPI, web: WebContext) -> None:
    @app.get('/api/jobs')
    def job_list() -> list[dict[str, Any]]:
        model = web.ctx.model
        configs = [config for config in web.configuration.plans() if not model.is_dummy(config["device"])]
        plans = web.draft.plans()
        before, after = web.ctx.model.objects, web.draft.model.objects
        changed: dict[str, dict] = {}  # one pass over the objects, not one per device
        for key, obj in after.items():
            if key not in before or before[key].group_addresses != obj.group_addresses:
                changed.setdefault(obj.device, {})[key] = obj
        names = {address: ga.name for address, ga in web.draft.model.group_addresses.items() if ga.name}
        links = {
            config["device"]: link_changes(before, changed.get(config["device"], {}), config["device"], plans, names)
            for config in configs
        }
        summaries = web.ctx.model.device_summaries()
        spaces = {row["id"]: row.get("space_id") for row in summaries}
        device_names = {row["id"]: row["name"] for row in summaries if row.get("name")}
        orders = derive_orders(configs, links, web.programming.jobs(), spaces, plans, device_names)
        readings = _readings(configs)
        addresses = {row["id"]: row.get("address") for row in summaries}  # two devices of one product differ by it
        return [
            {**asdict(order), "address": addresses.get(order.device), "reading": readings.get(order.device)}
            for order in orders
        ]


def _readings(configs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The age of the stored reading per device with a draft (the 24 hour rule of the backend): the job list reads stale
    ones again."""
    now = datetime.now(timezone.utc)
    return {config["device"]: reading_age((config.get("reading") or {}).get("captured_at"), now) for config in configs}
