"""The server of the app: a landing page to choose, create and import projects, and the one project that is open.

Every project is served by its own app (`create_app`) with its own bus connection. Opening another project closes
the open one first, so two projects never hold a tunnel to the same gateway. Requests that are not about the
landing page go to the open project.
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict

from knxplain.web import i18n_route
from knxplain.web.i18n_route import I18N_PATH

from knxplain.i18n import t
from knxplain.web.app import STATIC, HtmlNoCache, create_app
from knxplain.projects.editing import EditError
from knxplain.projects.model import ProjectModel
from knxplain.projects.catalog import (
    ProjectNotFound,
    create_project,
    import_file,
    import_folder,
    list_projects,
    project_file,
)
from knxplain.projects.storage import ProjectStore

log = logging.getLogger("knxplain")
LANDING_FILES = {"/projects": "landing.html", "/landing.js": "landing.js", "/style.css": "style.css",
                 "/api.js": "api.js", "/api-contract.json": "api-contract.json", "/translate.js": "translate.js",
                 "/logo.svg": "logo.svg", "/kit.js": "kit.js",
                 "/fonts/open-sans-latin-wght-normal.woff2": "fonts/open-sans-latin-wght-normal.woff2",
                 "/fonts/open-sans-latin-ext-wght-normal.woff2": "fonts/open-sans-latin-ext-wght-normal.woff2"}


def busy_text() -> str:
    return t("A job is running in the open project. Finish it first, then switch the project.")


Raw = dict[str, Any]


class NewProject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


class FolderImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str


@dataclass
class OpenProject:
    slug: str
    app: FastAPI
    stack: AsyncExitStack


def product_directories(store: ProjectStore) -> list[Path]:
    """Product databases live inside the selected project."""
    return store.product_directories()


def build_project_app(path: Path) -> FastAPI:
    store = ProjectStore.open(path)
    folder = path.parent
    return create_app(
        ProjectModel(store.data),
        os.environ.get("KNXPLAIN_GATEWAY") or None,  # overrides the project's communication setting
        Path(os.environ.get("KNXPLAIN_DRAFT", str(folder / "draft.json"))),
        Path(os.environ.get("KNXPLAIN_SCAN", str(folder / "scan.json"))),
        product_directories(store),
        Path(os.environ.get("KNXPLAIN_DISCOVERY", str(folder / "discovery.json"))),
        store=store,
        configuration_path=Path(
            os.environ.get("KNXPLAIN_CONFIGURATION_DRAFT", str(folder / "configuration-draft.json"))
        ),
    )


def _same_origin_only(request: Request) -> None:
    origin = request.headers.get("origin")
    if (origin is not None and urlsplit(origin).netloc != request.headers.get("host")) or request.headers.get(
        "sec-fetch-site"
    ) == "cross-site":
        raise HTTPException(status_code=403, detail=t("Changes from another website are not allowed."))


class Launcher:
    """ASGI application. `open_at_start` is a project file to open when the server starts."""

    def __init__(self, projects_dir: Path, open_at_start: Path | None = None, build=build_project_app) -> None:
        self.projects_dir = projects_dir
        self.open_at_start = open_at_start
        self._build = build
        self.active: OpenProject | None = None
        self._switching = asyncio.Lock()  # one change of the open project at a time
        self.api = self._routes()

    async def __call__(self, scope: Raw, receive, send) -> None:
        if scope["type"] == "lifespan":
            return await self._lifespan(receive, send)
        path = scope["path"]
        launcher_path = (
            path in LANDING_FILES or path == I18N_PATH or path == "/api/projects" or path.startswith("/api/projects/")
        )
        if self.active is None and path in ("/", "/index.html", "/v2", "/v2/", "/v2/index.html"):
            scope = {**scope, "path": "/projects", "raw_path": b"/projects"}
            launcher_path = True
        target = self.api if launcher_path or self.active is None else self.active.app
        await target(scope, receive, send)

    async def _lifespan(self, receive, send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    if self.open_at_start is not None:
                        await self._open(self.open_at_start)
                except Exception as failure:
                    log.exception("Cannot open the project at start")
                    return await send({"type": "lifespan.startup.failed", "message": str(failure)})
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                async with self._switching:
                    await self._close()
                return await send({"type": "lifespan.shutdown.complete"})

    async def _close(self) -> None:
        """Close the open project. The caller holds `_switching`."""
        active, self.active = self.active, None
        if active is not None:
            await active.stack.aclose()

    async def _close_idle(self) -> None:
        """Close the open project, but never one with a running job. The caller holds `_switching`."""
        if self.active is not None and self.active.app.state.busy():
            raise EditError(busy_text())
        await self._close()

    async def _open(self, path: Path) -> str:
        slug = path.parent.name
        async with self._switching:
            if self.active is not None and self.active.slug == slug:
                return slug
            ProjectStore.open(path)  # a project that cannot be read must not close the open one
            await self._close_idle()
            app = self._build(path)
            stack = AsyncExitStack()
            await stack.enter_async_context(app.router.lifespan_context(app))
            self.active = OpenProject(slug, app, stack)
            return slug

    def _routes(self) -> FastAPI:
        api = FastAPI(title="knxplain projects")
        api.add_middleware(HtmlNoCache)  # the project list too: after an update the new landing.html

        @api.exception_handler(EditError)
        async def refused(_: Request, invalid: EditError) -> JSONResponse:
            return JSONResponse(
                {"detail": str(invalid)}, status_code=404 if isinstance(invalid, ProjectNotFound) else 422
            )

        @api.get("/projects")
        @api.get("/landing.js")
        @api.get("/style.css")
        @api.get("/api.js")
        @api.get("/api-contract.json")
        @api.get("/translate.js")
        @api.get("/logo.svg")
        @api.get("/kit.js")
        @api.get("/fonts/open-sans-latin-wght-normal.woff2")
        @api.get("/fonts/open-sans-latin-ext-wght-normal.woff2")
        def landing_file(request: Request) -> FileResponse:
            return FileResponse(STATIC / LANDING_FILES[request.url.path])

        i18n_route.register(api)

        @api.get("/api/projects")
        def projects() -> Raw:
            return {"projects": list_projects(self.projects_dir), "active": self.active.slug if self.active else None}

        @api.post("/api/projects", status_code=201)
        def create(request: Request, wanted: NewProject) -> Raw:
            _same_origin_only(request)
            return {"slug": create_project(self.projects_dir, wanted.name)}

        @api.post("/api/projects/import/file", status_code=201)
        async def import_from_file(request: Request) -> Raw:
            _same_origin_only(request)
            return {"slug": import_file(self.projects_dir, await request.body())}

        @api.post("/api/projects/import/folder", status_code=201)
        def import_from_folder(request: Request, wanted: FolderImport) -> Raw:
            _same_origin_only(request)
            return {"slug": import_folder(self.projects_dir, Path(wanted.path))}

        @api.post("/api/projects/close")
        async def close(request: Request) -> Raw:
            _same_origin_only(request)
            async with self._switching:
                await self._close_idle()
            return {"active": None}

        @api.post("/api/projects/{slug}/open")
        async def open_project(slug: str, request: Request) -> Raw:
            _same_origin_only(request)
            path = project_file(self.projects_dir, slug)
            try:
                return {"active": await self._open(path)}
            except EditError:
                raise
            except (ValueError, OSError) as invalid:  # includes ProjectFormatError and broken JSON
                raise EditError(t("The project cannot be read: {error}", error=invalid)) from invalid

        @api.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
        def no_project(rest: str) -> Response:
            return JSONResponse({"detail": t("No project is open.")}, status_code=409)

        return api
