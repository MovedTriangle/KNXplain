"""FastAPI app: the project API, editing of the project, bus tools and a live bus stream over WebSocket.
The routes live in web/routes/ per subject; create_app builds the shared WebContext and registers them in a fixed
order."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from knxplain.devices.controls import SwitchControls
from knxplain.projects.context import ProjectContext
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.transport.monitor import BusEvent, BusMonitor
from knxplain.transport.plain_text import describe_telegram
from knxplain.web import i18n_route
from knxplain.web.context import Hub, WebContext
from knxplain.web.routes import (
    building as building_routes, bus as bus_routes, commissioning as commissioning_routes, devices as devices_routes,
    dummies as dummies_routes, functions as functions_routes, jobs as jobs_routes, links as links_routes,
    logic as logic_routes,
    programming as programming_routes, project as project_routes,
)

log = logging.getLogger("knxplain")
STATIC = Path(__file__).parent / "static"
# The interface v2: plain ES modules in frontend/ of the repository, served under /v2/ and the default at the root.
FRONTEND_V2 = Path(__file__).resolve().parents[3] / "frontend"
V2_PATH = "/v2"

# Major version of the contract between server and frontend (static/api-contract.json). Raise it with every change that
# breaks a field the frontend reads: an open browser tab with the old JavaScript then shows a version conflict.
API_VERSION = 1


class HtmlNoCache:
    """Pure ASGI middleware: an HTML answer carries `Cache-Control: no-cache`, so after an update the browser asks for
    the new
    index.html and with it loads the new versioned scripts. Every other answer stays as it is."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_without_cache(message) -> None:
            if message["type"] == "http.response.start":
                headers = message.get("headers", [])
                if any(name.lower() == b"content-type" and value.startswith(b"text/html") for name, value in headers):
                    message = {
                        **message,
                        "headers": [
                            *(h for h in headers if h[0].lower() != b"cache-control"),
                            (b"cache-control", b"no-cache"),
                        ],
                    }
            await send(message)

        await self.app(scope, receive, send_without_cache)


class ApiVersionHeader:
    """Pure ASGI middleware: every HTTP answer carries `X-Knxplain-Api`. It changes nothing else."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_version(message) -> None:
            if message["type"] == "http.response.start":
                message = {
                    **message,
                    "headers": [*message.get("headers", []), (b"x-knxplain-api", str(API_VERSION).encode())],
                }
            await send(message)

        await self.app(scope, receive, send_with_version)


def enrich(model: ProjectModel, event: BusEvent) -> dict[str, Any]:
    service = event.service.removeprefix("GroupValue")
    ga = model.group_addresses.get(event.destination)
    reactions = (
        model.reactions(event.destination, exclude_device=model.device_id_at_address(event.source))
        if service == "Write"
        else []
    )
    return {
        "time": event.timestamp.isoformat(timespec="milliseconds"),
        "source": event.source,
        "source_device_id": model.device_id_at_address(event.source),
        "source_name": model.device_name(model.device_id_at_address(event.source)),
        "destination": event.destination,
        "destination_name": ga.name if ga else "",
        "service": service,
        "value": event.value,
        "unit": event.unit,
        "raw": event.raw,
        "reactions": reactions,
    }


PLAIN_FIELDS = ("function", "function_id", "room", "sender_name", "plain")


def enrich_plain(model: ProjectModel, event: BusEvent) -> dict[str, Any]:
    """`enrich` plus the plain text fields of the monitor. A failing description never stops the stream: its fields are
    None."""
    message = enrich(model, event)
    try:
        described = describe_telegram(model, message)
    except Exception:
        log.exception("Cannot describe telegram %s -> %s", event.source, event.destination)
        described = dict.fromkeys(PLAIN_FIELDS)
    return {**message, **described}


async def _pump(monitor: BusMonitor, current_model: Callable[[], ProjectModel], hub: Hub,
                controls: SwitchControls) -> None:
    async for event in monitor.events():
        controls.observe(event)
        hub.publish(enrich_plain(current_model(), event))


def create_app(
    model: ProjectModel | None = None,
    gateway_ip: str | None = None,
    draft_path: Path | None = None,
    scan_path: Path | None = None,
    products: list[Path] | None = None,
    discovery_path: Path | None = None,
    store: ProjectStore | None = None,
    configuration_path: Path | None = None,
    profiles_directory: Path | None = None,
    project_application_source: Callable[[str], bytes | None] | None = None,
    bus: bool = True,
) -> FastAPI:
    """Build the app. With a project store the project can be edited, without it the app is read-only.
    `bus=False` never connects a gateway, also not the one stored in the project (check servers)."""
    web = WebContext.create(
        model=model,
        gateway_ip=gateway_ip,
        draft_path=draft_path,
        scan_path=scan_path,
        products=products,
        discovery_path=discovery_path,
        store=store,
        configuration_path=configuration_path,
        profiles_directory=profiles_directory,
        project_application_source=project_application_source,
        start_bus=lambda *args: _start_bus(*args),
        bus=bus,
    )  # looked up on each call: tests replace _start_bus
    commissioning, programming = web.commissioning, web.programming

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            stack.callback(web.scan.cancel)
            stack.callback(web.discovery.cancel)
            stack.push_async_callback(
                web.disconnect_bus
            )  # the bus connects on the first action that needs it (web.ensure_bus)
            try:
                yield
            finally:
                await programming.close()

    app = FastAPI(title="knxplain", lifespan=lifespan)
    app.add_middleware(ApiVersionHeader)
    app.add_middleware(HtmlNoCache)
    app.state.address_commissioning = commissioning
    app.state.programming = programming
    app.state.ensure_bus = web.ensure_bus
    app.state.publish_bus_event = lambda event: web.hub.publish(
        enrich_plain(web.ctx.model, event)
    )  # synthetic telegrams of the demo and tests
    app.state.busy = lambda: bool(web.bus_busy() or commissioning.busy or commissioning.jobs() or programming.pending())
    # Registration order is routing order: with overlapping paths FastAPI takes the first match, so keep it.
    for routes in (
        bus_routes,
        project_routes,
        commissioning_routes,
        programming_routes,
        devices_routes,
        building_routes,
        dummies_routes,
        logic_routes,
        functions_routes,
        links_routes,
        jobs_routes,
    ):
        routes.register(app, web)
    bus_routes.register_stream(app, web)
    i18n_route.register(
        app
    )  # also without the launcher (demo and check servers): the language and the catalog of the page
    _mount_v2(app)
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app


class RevalidatedFiles(StaticFiles):
    """StaticFiles whose every answer carries `Cache-Control: no-cache`: the browser asks again (ETag, 304) before it
    uses a cached file. The v2 modules carry no version in their names: after an update no old module stays in use."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _mount_v2(app: FastAPI) -> None:
    """/v2/ serves the interface v2 when its folder is there (a checkout; an installed package has none).
    /v2 leads to /v2/: the page loads its scripts and styles by relative paths.
    The root leads to /v2/ too: v2 is the default interface. The classic interface stays at /index.html."""
    if not (FRONTEND_V2 / "index.html").is_file():
        return

    @app.get("/", include_in_schema=False)
    @app.get(V2_PATH, include_in_schema=False)
    def v2_with_slash() -> RedirectResponse:
        return RedirectResponse(f"{V2_PATH}/", status_code=307)

    app.mount(V2_PATH, RevalidatedFiles(directory=FRONTEND_V2, html=True), name="v2")


async def _start_bus(
    stack: AsyncExitStack, gateway_ip: str, ctx: ProjectContext, hub: Hub, state: dict[str, BusMonitor | None],
    controls: SwitchControls,
) -> None:
    try:
        monitor = await stack.enter_async_context(BusMonitor(gateway_ip, group_address_dpts=ctx.model.dpt_mapping))
    except Exception:
        log.exception("Cannot connect to KNX gateway %s, continuing without live bus", gateway_ip)
        return
    state["bus"] = monitor
    task = asyncio.create_task(_pump(monitor, lambda: ctx.model, hub, controls))
    stack.callback(task.cancel)
