"""Shared state and helpers of the web routes: one WebContext per app, built by create_app."""
from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from knxplain.commissioning.service import AddressCommissioning, recover_local_files
from knxplain.configuration.service import ConfigurationDraft
from knxplain.devices.controls import SwitchControls
from knxplain.devices.discovery import DiscoveryService
from knxplain.devices.facts import dummy_device_text
from knxplain.devices.scan import ScanService
from knxplain.programming.service import Programming
from knxplain.projects.context import ProjectContext
from knxplain.projects.draft import DraftStore
from knxplain.i18n import t, using_language
from knxplain.i18n.validation import error_text
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.setup import NEW_LINK_STARTS, setup_state
from knxplain.projects.function_groups import GroupConflict
from knxplain.projects.model import ProjectModel
from knxplain.projects.object_flags import FlagConflict
from knxplain.projects.storage import ProjectStore
from knxplain.transport.monitor import BusMonitor

CLIENT_QUEUE_SIZE = 200


def bus_busy_text() -> str:
    return t("A scan, a bus search, a dry run or an adoption is running.")


Raw = dict[str, Any]
StartBus = Callable[
    [AsyncExitStack, str, ProjectContext, "Hub", dict[str, BusMonitor | None], SwitchControls], Awaitable[None]
]


class Hub:
    """Fan-out of bus messages to all connected WebSocket clients."""

    def __init__(self) -> None:
        self._clients: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(CLIENT_QUEUE_SIZE)
        self._clients.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._clients.discard(queue)

    def publish(self, message: dict[str, Any]) -> None:
        for queue in self._clients:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(message)


@asynccontextmanager
async def lock_off_loop(lock):
    """A threading lock for async handlers: wait for it in a thread, so a long holder (a preview, a reading being
    stored) never stalls the event loop that acknowledges tunnel frames."""
    waiting = asyncio.ensure_future(asyncio.to_thread(lock.acquire))
    try:
        await asyncio.shield(waiting)
    except asyncio.CancelledError:
        # The thread still takes the lock; hand it back as soon as it does
        waiting.add_done_callback(lambda done: lock.release() if not done.cancelled() and done.result() else None)
        raise
    try:
        yield
    finally:
        lock.release()


@dataclass
class WebContext:
    """Project, draft and bus state that the routes share. Mutable fields are shared, never copied."""
    ctx: ProjectContext
    draft: DraftStore
    configuration: ConfigurationDraft
    products: list[Path] | None
    hub: Hub
    scan: ScanService
    discovery: DiscoveryService
    start_bus: StartBus
    link: dict[str, Any]
    state: dict[str, BusMonitor | None] = field(default_factory=lambda: {"bus": None})
    dropped_plans: list[str] = field(default_factory=list)
    bus_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    connect_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    edit_lock: threading.Lock = field(default_factory=threading.Lock)
    commissioning: AddressCommissioning = field(init=False)
    programming: Programming = field(init=False)
    controls: SwitchControls = field(init=False)
    refresh_tasks: set[asyncio.Task] = field(default_factory=set)
    # Set by the device routes: reads one device's parameters and stores the reading. The bus adoption reuses it.
    read_device_configuration: Callable[[str], Awaitable[Raw]] | None = None
    refresh: dict[str, Any] = field(default_factory=lambda: {
        "state": "idle", "total": 0, "done": 0, "current": None, "results": [], "started": None, "finished": None})

    @classmethod
    def create(
        cls,
        *,
        model: ProjectModel | None,
        gateway_ip: str | None,
        draft_path: Path | None,
        scan_path: Path | None,
        products: list[Path] | None,
        discovery_path: Path | None,
        store: ProjectStore | None,
        configuration_path: Path | None,
        profiles_directory: Path | None,
        project_application_source: Callable[[str], bytes | None] | None,
        start_bus: StartBus,
        bus: bool = True,
    ) -> WebContext:
        effective_configuration_path = configuration_path or (
            draft_path.with_name('configuration-draft.json') if draft_path is not None else None)
        if recover_local_files(store, effective_configuration_path, draft_path):
            model = ProjectModel(store.data)
        if model is None:
            if store is None:
                raise ValueError(
                    "create_app needs a model or a project store"
                )  # i18n-ok: server start only, a programming error of the caller
            model = ProjectModel(store.data)
        if store is not None:
            products = store.product_directories()
        ctx = ProjectContext(model, store)
        hub = Hub()
        draft = DraftStore(model, draft_path)
        configuration = ConfigurationDraft(
            lambda: ctx.model,
            products or [],
            effective_configuration_path,
            effective_model=lambda: draft.model,
            project_application_source=project_application_source,
            profiles_directory=profiles_directory
            if profiles_directory is not None
            else (store.device_profiles_folder if store is not None else None),
            # After a new start with new links (guided setup) a link only the device holds is stale and its job removes
            # it
            rewrite_stale_links=lambda: (
                ctx.store is not None and setup_state(ctx.store.meta)["start_mode"] in NEW_LINK_STARTS
            ),
        )
        stored_communication = ctx.store.settings.get("communication") if ctx.store is not None else None
        # Without bus (check servers) the gateway of the project is ignored and no later change can connect one.
        link: dict[str, Any] = {
            "stack": None, "locked": bool(gateway_ip) or not bus,
            "host": (gateway_ip or (stored_communication or {}).get("host")) if bus else None,
        }
        web = cls(ctx=ctx, draft=draft, configuration=configuration, products=products, hub=hub,
                  scan=ScanService(model, scan_path), discovery=DiscoveryService(model, products, discovery_path),
                  start_bus=start_bus, link=link)
        web.commissioning = AddressCommissioning(
            ctx, configuration, draft, draft_path, web.connected_bus, web.edit_lock, bus_available=web.bus_available
        )
        web.programming = Programming(
            ctx,
            configuration,
            draft_path,
            web.connected_bus,
            web.bus_lock,
            web.edit_lock,
            draft,
            bus_available=web.bus_available,
        )
        web.controls = SwitchControls(lambda: ctx.model, web.connected_bus)
        ctx.on_change(web.project_changed)
        return web

    def edit_lock_off_loop(self):
        return lock_off_loop(self.edit_lock)

    def connected_bus(self) -> BusMonitor | None:
        bus = self.state["bus"]
        return bus if bus and bus.connected else None

    def bus_busy_without_refresh(self) -> bool:
        return (self.scan.running or self.discovery.running or self.bus_lock.locked() or self.programming.busy
                or self.programming.batch_running)

    def bus_busy(self) -> bool:
        """Scan, search, dry run, adoption and refresh share the bus management, only one of them may run."""
        return self.bus_busy_without_refresh() or self.refresh["state"] == "running"

    def project_changed(self, new_model: ProjectModel) -> None:
        self.controls.reset()
        self.dropped_plans.extend(self.draft.rebase(new_model))
        self.dropped_plans.extend(self.configuration.rebase())
        self.scan.rebind(new_model)
        self.discovery.rebind(new_model)
        if self.state["bus"] is not None:
            self.state["bus"].set_group_address_dpts(new_model.dpt_mapping)

    def change(self, action: str, messages: list[str], new_raw: Raw, meta_update: Raw | None = None) -> Raw:
        """Save a changed project and report what happened to the plans in the draft."""
        commissioning, programming = self.commissioning, self.programming
        if commissioning.busy or commissioning.jobs() or programming.busy or programming.pending():
            raise HTTPException(status_code=409, detail=t("Finish the running or unresolved device job first."))
        self.dropped_plans.clear()
        try:
            self.ctx.apply(action, messages, new_raw, meta_update)
        except ValueError as invalid:
            raise HTTPException(status_code=422, detail=error_text(invalid)) from invalid
        return {"messages": messages, "dropped_plans": list(self.dropped_plans)}

    def edit(self, action: str, operation: Callable[[Raw], tuple[Raw, list[str]]], *, save_settings=False) -> Raw:
        if not self.ctx.editable:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        with self.edit_lock:
            try:
                new_raw, messages = operation(self.ctx.store.data)
            except NotFound as missing:
                raise HTTPException(status_code=404, detail=str(missing)) from missing
            except FlagConflict as conflict:
                raise HTTPException(status_code=409, detail=str(conflict)) from conflict
            except GroupConflict as conflict:
                raise HTTPException(status_code=409, detail=str(conflict)) from conflict
            except EditError as invalid:
                raise HTTPException(status_code=422, detail=str(invalid)) from invalid
            return self.change(action, messages, new_raw,
                               {'settings': new_raw['knxplain']['settings']} if save_settings else None)

    def bus_available(self) -> bool:
        """A gateway is set and the bus is allowed (a check server without bus has no host). Says nothing about a
        connection."""
        return bool(self.link["host"])

    async def ensure_bus(self) -> BusMonitor | None:
        """The connection for a bus action, built on first use and kept. Without gateway None; a gateway that does not
        answer is
        a 409 text and the next action tries again. Two actions at once connect once."""
        if self.connected_bus() is not None or not self.bus_available():
            return self.connected_bus()
        async with self.connect_lock:
            if self.connected_bus() is None:
                await self._connect(self.link["host"])
        bus = self.connected_bus()
        if bus is None:
            raise HTTPException(
                status_code=409, detail=t("The gateway {host} cannot be reached.", host=self.link['host'])
            )
        return bus

    async def _connect(self, host: str) -> None:
        await self.disconnect_bus()
        stack = AsyncExitStack()
        # The monitor outlives the request and serves the browser's event stream.
        with using_language(None):
            await self.start_bus(stack, host, self.ctx, self.hub, self.state, self.controls)
        if self.state["bus"] is None:
            await stack.aclose()
            return
        self.link["stack"] = stack

    async def set_gateway(self, host: str | None) -> None:
        """A new or removed gateway: the old connection ends, the next bus action connects to the new one."""
        await self.disconnect_bus()
        self.link["host"] = host

    async def disconnect_bus(self) -> None:
        stack, self.link["stack"], self.state["bus"] = self.link["stack"], None, None
        if stack is not None:
            await stack.aclose()

    def refuse_dummy(self, *device_ids: str) -> None:
        """A dummy device is no physical device: no read, no programming, no address job. Answers before the bus is
        asked."""
        if any(self.ctx.model.is_dummy(device_id) for device_id in device_ids):
            raise HTTPException(status_code=422, detail=dummy_device_text())

    def configuration_call(self, operation: Callable[[], Raw]) -> Raw:
        if self.commissioning.busy or self.programming.busy:
            raise HTTPException(status_code=409, detail=t("A device job is running. Please reload afterwards."))
        try:
            return operation()
        except KeyError as error:
            raise HTTPException(status_code=404, detail=t("Device not found.")) from error
        except (ValueError, OSError) as error:
            raise HTTPException(status_code=422, detail=error_text(error)) from error

    def configuration_write_allowed(self, request: Request, *, recovery=False) -> None:
        if not self.ctx.editable:
            raise HTTPException(status_code=409, detail=t("This project is read-only."))
        origin = request.headers.get("origin")
        if (origin is not None and urlsplit(origin).netloc != request.headers.get("host")) or request.headers.get(
            "sec-fetch-site"
        ) == "cross-site":
            raise HTTPException(status_code=403, detail=t("Changes from another website are not allowed."))
        commissioning, programming = self.commissioning, self.programming
        if (commissioning.busy or programming.busy or
                not recovery and (commissioning.jobs() or programming.pending())):
            raise HTTPException(status_code=409, detail=t("Finish the running or unresolved device job first."))
