# Develop the web interface

[Developer documentation](../README.md) · [API contract](contracts.md)

## Locate the request and view

- `web/launcher.py` serves the project picker and chooses the active app.
  `web/app.py` assembles that project's routes. Route modules in
  `web/routes/` share the services and locks in `WebContext`.
- `web/static/nav.js` defines Rooms, Jobs, Bus and Project. `app.js` defaults
  to `#rooms` and dispatches hashes to the view registry.
- Feature modules such as `jobs.js` compute view state and request bodies.
  Their `*-view.js` modules handle rendering, events and API calls. Shared
  DOM helpers and the change bar live in `kit.js`. After an asynchronous
  call, check `context.isCurrent()` before updating the view.
- Views call `Kit.api` or `Api.request` by the operation name in
  `web/static/api-contract.json`. Python request models are in `web/models.py`.
  [Change the API contract](contracts.md#adding-an-endpoint) when adding a
  browser operation.

| View | Start in `web/static/` | Backend route module |
| --- | --- | --- |
| Rooms and guided setup | `room-view.js`, `setup-view.js` | `building.py`, `functions.py`, `project.py` |
| Device parameters and reading | `parameters-view.js`, `reading-view.js` | `devices.py` |
| Function planning and links | `function-new-view.js`, `focus-view.js`, `matrix-view.js` | `functions.py`, `links.py` |
| Jobs | `jobs-view.js`, `jobs.js` | `jobs.py`, `programming.py` |
| Product data and manuals | `product-files-view.js` | `project.py` |
| Bus monitor and address assignment | `monitor-view.js`, `address-view.js` | `bus.py`, `commissioning.py` |

## Trace a Jobs review

1. `jobs-view.js` loads the change list from the jobs route.
2. `jobs.js` expands the selection to cover all open changes for the
   affected devices and prepares the batch request.
3. `programming.batch.preview` calls `Programming.prepare_batch` through
   the programming routes. A confirmation starts the reviewed batch via
   `programming.batch.execute`. The view reads status through the batch API.

Use [the bus-disabled showcase](../development.md#run-the-app-locally) to
try the workflow. For a change to the Jobs model, run
`node --test tests/js/jobs.test.mjs`. For an HTTP change, run
`tests/web/test_api_contracts.py`, `tests/web/test_api_version.py` and the
affected route tests. The route inventory test protects registrations
where FastAPI's route order matters.

## Texts and language

The interface speaks English or German. The language is set in `knxplain.toml` under `[ui] language` (`"en"` or `"de"`). Without an entry, English applies. A change takes effect after a restart.

- The code contains only English texts, inside `t("…")` or `tPlural("…", "…", n)`. Placeholders have names, for example `{count}`.
- The German text comes from `src/knxplain/i18n/de.json`. The file maps the English text to the German text. Server and interface use the same catalog.
- `/i18n.js` brings the language and the catalog into the page. `translate.js` translates with them.
- Fixed texts of an HTML page carry `data-i18n`, attributes carry `data-i18n-<attribute>`.
- Texts that CSS sets with `content` are English. Each of them needs a German rule with `html[lang="de"]`.
- Values for the server stay as the server knows them. One example is "Ein"/"Aus" of the logic simulation and the bus test. The interface translates only their label.

### Server

Every message of the server that reaches the interface goes through `t()` or `t_plural()` from `knxplain.i18n`. This includes error texts, notes, warnings and the steps of the simulation.

- `t()` runs at the place of use, never at import. A text that several places need is a small function, for example `identity_only_text()`.
- Each text in `t()` is one string literal on one line. The catalog test reads the calls with a pattern and does not join parts.
- A placeholder is never called `text`, because `t()` uses that name for its first parameter.
- A cache that holds translated text has the language in its key. One example is the decoding cache in `configuration/decoding.py`.
- The interface never reads the meaning of a server text. If it needs a kind, the server sends it as a field. One example is `draft_outcomes` of `configuration.read`.
- Texts of the product files stay as they are. These are parameter texts, options and manufacturer names.

Some German texts stay in the code. Each of them carries the comment `# i18n-ok` with the reason:

- data values that code compares or stores, for example the verdict `'unverändert'` of the coupler check
- values that the server sends or accepts, for example "Ein" and "Aus"
- a stored name that is recognized in every language, for example the placeholder "Unbenannt 1/2/3" of a group address

Only the interface speaks two languages. The command line (the `cli.py` modules and `cli/` packages of the feature packages), `__main__.py`, `settings.py`, the formula worker, log messages, scripts in `scripts/` and diagnostic reports use English. New entries in the project history are English too.

The programming CLI sends `?language=en` with every API request. This sets the language for newly generated API text, including error details. The browser and its bus monitor use `[ui] language`. Programming uses the preview language when checking approved archives, including those used as release evidence, and when preparing batch devices for execution. Text already stored in job reports is displayed in the language in which it was recorded. Project names and product text keep their original wording.

### Tests

Five tests check this:

- `tests/cross_cutting/test_i18n_catalog.py` finds texts without a German entry, unused entries, and placeholders that do not match.
- `tests/cross_cutting/test_i18n_interface.py` finds German texts outside of `t()` and CSS texts without a German rule.
- `tests/cross_cutting/test_i18n_server.py` finds German texts outside of `t()` in the Python files of the server, and texts that are translated at import.
- `tests/cross_cutting/test_i18n_outside.py` finds German texts and `t()` calls in the code outside the interface and in `scripts/`, and German texts in log calls everywhere under `src/knxplain`.
- The JS tests run in German through `tests/js/german.mjs` with the real catalog. `inEnglish()` checks individual texts in English. The Python tests also run in German and switch to English with `set_language("en")`.
