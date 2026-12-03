"""/i18n.js: the language of KNXplain and the catalog for the interface, loaded first by both pages (translate.js reads
it).
The launcher serves it before a project is open; a project app (also without the launcher, as in the demo server) serves
it too.
Both also answer an invalid request body in that language (`invalid_request`)."""
from __future__ import annotations

import json
import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import QueryParams

from knxplain.i18n import LOCALES, catalog, language, using_language
from knxplain.i18n.validation import request_errors

I18N_PATH = "/i18n.js"
_PROGRAMMING_PATH = re.compile(r"^/api/(?:programming(?:/|$)|devices/[^/]+/(?:configuration$|programming/))")


class ApiLanguage:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and _PROGRAMMING_PATH.match(scope["path"]):
            if QueryParams(scope["query_string"]).get("language") == "en":
                with using_language("en"):
                    return await self.app(scope, receive, send)
        await self.app(scope, receive, send)


def i18n_javascript() -> str:
    """globalThis.KNXPLAIN_I18N = {language, locale, catalog}; and the language of the page."""
    code = language()
    data = json.dumps({"language": code, "locale": LOCALES[code], "catalog": catalog(code)}, ensure_ascii=False)
    return (f"globalThis.KNXPLAIN_I18N = {data};\n"
            f'if (typeof document !== "undefined") document.documentElement.lang = "{code}";\n')


def register(app: FastAPI) -> None:
    app.add_middleware(ApiLanguage)

    @app.get(I18N_PATH)
    def i18n_script() -> Response:
        return Response(i18n_javascript(), media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, invalid: RequestValidationError) -> JSONResponse:
        """The 422 list of FastAPI with the text of knxplain as msg instead of pydantic's English."""
        return JSONResponse({"detail": request_errors(invalid.errors())}, status_code=422)
