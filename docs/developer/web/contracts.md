# API contract of the web interface

The interface reads the server only through `Api.request` (`web/static/api.js`).
The file `web/static/api-contract.json` describes every endpoint that the interface uses.
The contract prevents a backend change from silently breaking the interface.

## Structure

- `version`: Major version of the contract. It has the same value as `API_VERSION` in
  `web/app.py`. The server sends it as `X-Knxplain-Api` in every handled
  HTTP response of the project app. Unhandled 500 errors and responses of the launcher
  do not carry it. They count as `unknown`.
- `endpoints.<name>`: `app` (`project` or `launcher`), `method`, `path`,
  `status`, `response` (shape, or `null` for 204), `example` (valid response).
  A `POST`, `PUT`, `PATCH`, or `DELETE` endpoint also has these fields.
  `request` is the shape of the body. `example_request` is an example body.
  `params` has example values for `{placeholder}` in the path.
  Optional `errors` maps a status code to the name of an error shape from the `errors` block.
  Example: `{"422": ["text", "list"]}` for an endpoint with both shapes.
  It is only documentation. A test checks it.
  Other parameters of `Api.request` without a placeholder go along as a query string
  (for example `matrix.get`: `space`, `only_unlinked`, `offset`, `limit`, `col_offset`).
- `errors`: Shapes of the error kinds `text`, `list`, and `plan`. For `plan`, the whole preview
  is the `detail` (for example 422 of `draft.connections.add`). The rows are in
  `detail.entries[].errors`. `Api.normalizeError` reads them.
- Shapes: `"string"`, `"number"`, `"boolean"`, `"object"`, `"array"`, `"any"`.
  The suffix `?` means optional or `null`. There are also `{"array": shape}`,
  `{"object": {field: shape}}`, `{"enum": [...], "open": true}` (unknown values
  are allowed), and `{"const": value}`. An object names only mandatory fields.
  Additional fields are always allowed. The suffix `?` exists only for primitive
  shapes as text. Optional arrays, objects, and enumerations cannot be
  expressed yet.
- Mandatory fields are only fields that the interface really reads.

## Rules

| Change | What to do |
| --- | --- |
| New field in a response | Free. Nothing needs to be adjusted. |
| Remove, rename, or retype a field, or change a status code or flow | In the same commit: contract, interface, and `API_VERSION` (raise contract and constant together by 1). |
| New endpoint that the interface uses | New entry in the contract, in the same commit. |
| New path in the JavaScript without an entry | `tests/web/test_api_contracts.py` turns red if a script calls `Api.request` or `kit.api` with an unknown name. |

`virtual.js` is not part of this. The page talks only to `/api/virtual/*` of the
separate server.

## Adding or removing a field

1. Change the entry in `api-contract.json`. The example (`example`) must match the
   shape.
2. Adjust the view. A view reads only fields that are in the contract.
3. Run `python -m pytest -q tests/web/test_api_contracts.py tests/web/test_api_version.py`
   and `node --test tests/js/*.test.mjs`.
4. For a break (removed, renamed, retyped), raise `API_VERSION` and `version`.
   Also raise the asset version `?v=` in `index.html` and `landing.html`.

## Adding an endpoint

1. Add an entry with `app`, `method`, `path`, `status`, `response`, `example`. For
   write calls, also add `request` and `example_request`.
2. In the JavaScript, use `Api.request("<name>", {params, body})`, never `fetch`.
3. The test compares path, status, request model, and example of each entry with
   the real route. It also calls the endpoint against the real app (fixture `client`
   for `project`, `launcher` for `launcher`). A `GET` endpoint without preparation
   needs no further work. For a write call, add a scenario to `TestWrites` in
   `tests/web/test_api_contracts.py`. If no answer is possible without a bus, add
   the name to `NO_LIVE_ANSWER`.

## Release fields

The calls `programming.execute` and `programming.batch.execute` require
`review_token` and `approval_digest` (or `batch_token` and `batch_digest`).
They also require `confirmed` with `{"const": true}`. A missing field means that
`Api.request` sends nothing. `programming.recover` has no body in the backend
(only the job identifier in the path). The server always enforces the release itself.
The contract does not replace it.

## Limits of the check for the programming calls

Five endpoints need a saved reading: `programming.preview`, `programming.execute`,
`programming.recover`, `programming.batch.preview`, and
`programming.batch.execute`. The normal test run checks only the request shapes.
They must match the Pydantic models of the backend.
Every mandatory field of the model is in the contract.
Every contract field exists in the model.
Only the `e2e` test checks the response shapes (`job_id`, `batch_id` …).
Anyone who touches these endpoints runs:
`pytest -q -m e2e tests/web/test_api_contracts.py` (3 tests, local device model only).
The answer of `programming.recover` has no contract test.

## Behavior of `Api.request`

The call never throws. It returns `{ok, status, data, error, contractIssues}`.
Errors become a text in the language of KNXplain ([Texts and language](README.md#texts-and-language)). These are 409, a 422 field list, 5xx,
HTML of a proxy, and network errors.
A difference between `X-Knxplain-Api` and `version` shows the banner
"Interface and server do not match. Reload the page." with the
button "Reload the page". A missing header (project list of the launcher)
counts as unknown. The interface treats it as fine.

## `matrix.get` (notes for the view)

- Trades and link details (task 15): `trade` is a trade number from 0 to 31. It keeps only the objects that bind function units of this trade. A number outside 0 to 31 gives 422 with text. A trade without functions gives an empty matrix. `trades` lists all trades of the project (the functional groups). It also lists every trade that a function uses. Each entry has `functions` (number of function units, also 0). This is for the sidebar. `links` gives the shared address and the owning function for each linked cell of the page (`function_id`, empty without a function). Both are optional. Without them, the view shows no trades and no focus link. Trades apply to objects in functions. Objects without a function do not appear under a trade.
- Custom address: `connections.preview` and `draft.connections.add` accept optional `custom_address` and `name` in the `request`. For a custom address, the server requires a name. The name has at most 120 characters. The server keeps the check of the reservations. It also keeps the duty to acknowledge them.
- `possible` is an upper limit. The preview of `plan_link` stays authoritative. It can still reject the link. The join to an address of a function can cause this. The communication flag on the path with a custom address can also cause it. The view shows preview errors in readable form.
- `model.is_actuator` (regex on the hardware name) separates rows and columns. A "blind push button" becomes a column. A relay without a keyword becomes a row. A separation based on flags is possible follow-up work.
- `tag` is `""` for an object without a datapoint type. Treat it as "none".
- 422 has two shapes: text (range check, unknown room) and list (type errors such as `limit=abc`).

## `focus.get` (notes for the view)

- `{function_id}` is the identifier of a function unit (`functions.list`), not a function group. An unknown identifier gives 404 with text.
- `depth` is 1 or 2. Another number gives 422 with text. A value that is not a number gives 422 as a list. Both shapes are under `errors`.
- Neighbors are the objects at the group addresses of the function. The server reads them from the links of the draft. An object that you link later also appears.
- Query parameters: `depth` and `q`. The shape of the contract has no query parameters. For this reason, the description is in the field `note` of the entry and here.
- `q` filters the candidates on the server. It ignores case and umlauts (`Küche` finds `kuche`). It matches as a substring over device name, object text, and room path. The server trims the text. More than 80 characters give 422 with text. Empty means no filter. The cap of 50 applies after the filter. `candidates_total` counts the hits.
- `also` is always empty for `depth=1`. For `depth=2`, it names the other addresses of the neighbor. A function can own the address. Then `also` names it (`function_id`, `function_name`).
- `neighbours` names the other objects at this address (`id`, `name`, `sub`). It excludes the object itself and the nodes of the graph. It has no duplicates. The limit is 5 per address and 50 per response. `others` counts the objects that are not in the list ("and N more").
- `hidden` counts links (object, group address) of the project that the view does not show. For `depth=2`, the other addresses of the nodes count as shown. The named neighbors also count as shown.
- `candidates` are free objects (without address). The limit is 50 per page. `candidates_total` has the full number.
- `partner_of_senders` and `partner_of_receivers` are the objects that the preview (`connections.preview`) connects a candidate to. The preview attaches a candidate to the FIRST address of the partner. The partner must therefore have an address of the function as its first address.
- The partner is the first neighbor (sorted) with a command address of the function as its first address. Otherwise it is a neighbor with the feedback address (role `status`) as its first address. `center.addresses[].direction` (`command` or `status`) tells which address this is. The view shows the role of the address in the preview. It warns for a feedback address.
- No fitting neighbor on this page gives `null` for both fields. This does not mean that there is no neighbor. The view checks the list of neighbors and names the real reason. A function with several roles reaches only the address of the partner. Link the other roles in the matrix.

## `parameters.search` (notes for the view)

- `GET /api/devices/{address}/parameters/search`: `{address}` is the device identifier (32 hex characters), never a KNX address. The errors are the same as for `GET .../configuration`. These are 404 "Device not found." and 409 "A device job is running …". A 422 is a text or a list. The text covers missing or unreadable product data and `q` over 80 characters. The list covers a type error of a flag.
- The search only reads and never uses the bus. Its rows come from `products/parameters.py`. They use the saved reading (actual state), the configuration draft, and the `.knxprod`. The manufacturer logic (Choose/When) is already in `visible`. The search does not evaluate it again.
- Query parameters (the description is also in the field `note`): `q` is the search text. The server first collapses whitespace. It then keeps at most 80 characters. Empty or only whitespace means all. `changed` selects only changed parameters (default `false`). `relevant` selects only relevant parameters (default `true`). With `false`, the list also has the hidden ones. `group` is optional and repeatable (see below).
- `q` is plain text. It ignores case and umlauts (`ß` = `ss`). The server splits it into words at whitespace. All words must appear in the path or in the label.
- `group` contains the `path_ids` of a tree node, for example `group=M-0083_A-006E-43-AEDC_PB-22&group=M-0083_A-006E-43-AEDC_PB-1`. Only parameters below this path count. The server compares part by part. A text path matches nothing. An unknown group gives an empty response, not an error. The limit is 10 parts of 200 characters each. More gives 422 with text.
- `path_ids` are the keys of a path, never the texts. An identifier is the `Id` from the product file. In a module, it is the instance identifier. Without `Id`, it is the position in the document as `pos:<parent>/<position>`. The root "General" is called `general`.
- Each hit has `path` (manufacturer levels, text for display), `path_ids`, and `label`. `std` is the default according to the manufacturer. For a selection, it is the text of the option. `value` is the current value, likewise. `changed` means that the value differs from the default, like `@modified`. Each hit also has `source` and `visible`.
- `source` has three values. `entwurf` means a value in the draft. `gerät` means a value of the saved reading. `standard` means the default according to the manufacturer, with no reading for this parameter. The view shows an unknown word in a neutral way.
- A response has at most 200 hits, sorted by path and label. `truncated` marks a cut. `total` counts all hits of the group. `hidden` (only with `relevant=true`) counts hits that the manufacturer logic currently hides. It counts within search, `changed`, and `group`.
- `levels` lists the different path depths of the hits. `groups` lists the first two path levels (by identifier, with `path` and `path_ids`). Each entry has `count` and `changed`. They count the rows that pass `changed` and `relevant`. Search and `group` do not count. The tree stays complete. The root shows the sum of the `count` values. There is no `changed_total`. It was removed, because a number over other rows than the groups contradicts the tree.
- `notes`: Notes for the view in the language of KNXplain, as a list. An empty list means nothing to say. Today there is one note: "An outdated configuration draft is not shown." `GET .../configuration` must still accept the saved draft (its fingerprint matches product data and reading). Then the draft counts. Otherwise the search shows reading and default.
- Download options work as in the configuration view. Saved options belong to the base. The rows of the download decisions (`describe_selector_policy`) are missing from the search. The search reads only public calls for this. Only `ConfigurationDraft._catalog` stays private.
- A hidden parameter that the current selection never places keeps the path "General".
- Objects of a channel (`parameters.objects`, "Objects (automatic)"): The product file places every communication object in the dynamic part. It uses the same channels, blocks, and `choose` branches as for the parameters (`ComObjectRefRef`). The server walks the dynamic part with the same flow and the same path identifiers as `describe_parameters`. It uses the current values (reading plus draft). It keeps the objects whose path identifiers start with those of the channel (`projects/parameter_objects.py`, read only).
- Each object of a channel has a number and a label (object text of the project, otherwise the text of the product file). It also has a function text, `present` (the project has the object), and the group addresses. These come from the links of the project, including open plans. The server does not create addresses here. An object without a link shows "not yet linked". An object without an entry in the project shows "not yet created in the project". After an intent, the list changes with the values in the draft.
- Editing in the hit: `edit` is `null` or missing for a read only hit (no field). Otherwise it names `kind` (`enum`, `integer`, `float`, `duration`, `text`). It also names `raw` (the saved value: draft, otherwise device, otherwise default). For `enum`, it names the `options`. The product file can have `min` and `max`. Then `edit` names them.
- The view saves a value through `configuration.get` and `configuration.put` (whole draft plus new value, with the saved download options). The server checks the value. A 422 text appears at the hit, and the field jumps back. The view does not overwrite a retained draft. The server also rejects this.
- View `#parameters`: Selecting a tree node starts a new search with `group`. The server filters. The hits of the area are complete up to 200. `source` is an open enumeration. The view shows a new word as "Source unknown".
- `parameters-view.js` reads only `parameters.search` and `devices.list`. The editing field of a selected channel (`parameters-actions-view.js`) calls only `parameters.intents`, `parameters.intent`, `parameters.copy`, `configuration.get`, and `configuration.put`. It never calls a programming or execution route (checked in `test_api_contracts.py`). `Api.request` repeats a list parameter (`group`) in the query string.

## Documents (`documents.get`)

- One endpoint serves seven documents (`room-book`, `function-list`, `button-list`, `terminal-plan`, `address-list`, `bill-of-materials`, `handover`). Every call derives each document from the current project (draft state). Nothing is stored. A project change therefore shows without a further step. `as_of` is the modification time of the project file. `project_version` counts the entries of the project history ("Change n").
- The tables have `columns` (`key`, `label`) and `rows`. The view shows only columns that are in `columns`. It shows cells as text. The room book has `rooms`. Mandatory fields in the contract are only the shared header fields. `columns`, `rows`, and `rooms` are optional. This way, a new document can join without a contract break.
- CSV (`format=csv`): File download with byte order mark, semicolon, CRLF, and column headings in the language of KNXplain. The server puts separators, quotation marks, and line breaks in quotation marks. A cell with a leading `=`, `+`, `-`, `@`, or tab (not a pure number) gets an apostrophe against formula injection. The room book is flattened as a table (room, kind, name, details). The view loads the file through a simple link, not through `Api.request`.
- The terminal plan shows the communication objects of the actuators ("channels"). The project knows no physical terminal labels, so there are none.

## Logic simulation (`logic-sim.*`)

- `logic-sim.run` only calculates. It stores nothing and never reaches the bus. It calculates on the draft state (project plus open plans). The rules are: An object sends on its first group address and only with the flag Send. Every other object on it reacts with the flag Write. Without the flag, the object appears as "ignored" in the steps.
- Feedback exists only through a function unit with a command role and a status role (`switch` and `switch_status`). Objects of the reacting devices on the status address with the flag Send report the same value back. The simulation does not simulate reading (flag Read), because the model knows no current values.
- Test cases are in the project field `test_cases` (see [Project format](../projects/project-format.md)). `logic-sim.cases.list` runs every case again against the current state on every call. `result.status` is `passed` or `deviation`. The view shows a new word in a neutral way. A deviation has one of four reasons: "Object not assigned to a rocker" (the expected object has no link), "does not react, expected …", "expected … actual …", and "Object not found".
- `logic-sim.cases.list` also returns `stimulus_label` for each case and `label` for each expectation (device and object, "Unknown object" for an object that is gone). The server calculates them on every call and does not store them. If they are missing, the view shows the object identifier.
- `PUT .../cases/{case_id}` creates or replaces a case. The caller chooses the identifier (32 lowercase letters and digits, the view uses a random one). Only write permission of the project and the check against foreign web pages count. A device job does not block it.

## Retained configuration drafts

- `PUT /api/devices/{address}/configuration` never replaces a retained draft (`pending_address_proposal` in `configuration.get`: after an address change or for review). The server answers with 422 and a text, also for an empty `parameters`. The draft stays unchanged. You must discard it first on purpose (`configuration-draft.remove`). Before, the protection against `review_required` was only a protection of the view. As of 2026-11-18, `ConfigurationDraft.save` enforces it. This is an exception to stage 1 with the consent of the user. The tests are in `tests/configuration/test_service.py`.

## Job list (`jobs.list`, `programming.batch.*`)

- `jobs.list` (`GET /api/jobs`) is new (stage 2, November 29, 2026). The application does not store a job. It derives the job from the configuration drafts, the link plans, and the reports of the programming service (`programming/orders.py`). The route only reads and never calls the bus.
- Status: `running` means that a run of the device is running (real or virtual). `failed` means that the newest real run failed after the last save. `created` means open changes. `done` means that the newest real run succeeded and nothing is open. A virtual run never sets `done`. It sets only `job.checked`.
- The configuration draft stores `saved_at` (additive in format 2). `configuration-draft.list` returns it for each device. Without a value, it returns `null`.
- `programming.batch.status` has a contract entry. The view `#jobs` always programs through `programming.batch.preview` and `programming.batch.execute`, also for a single device. `Api.request` refuses `programming.batch.execute` without `confirmed: true`. A failed start uses up the review. The view repeats nothing.
- For each change, `jobs.list` returns `note` (function or text of the link plan) and the group addresses with names. The view groups by these. A link plan is one row across all its devices. Parameters stay per device. A selection takes along all open changes of the same devices (E7).
- For each job with a draft, `jobs.list` returns `reading` (like `reading_age` of `configuration.get`). Before `programming.batch.preview`, the view calls `configuration.read` for every selected device without `transfer_allowed`. It calls them one after the other. It stops at the first error without a review (E8). Without a bus, the review names these devices.

## Download (diff and send, replaced by the job list)

The views `#transfer/diff` and `#transfer/send` are removed since stage 2. The rules below still apply to the routes.

- New entries: `draft.dry-run`, `draft.download-plan`, `configuration-draft.list`, `configuration-draft.remove`, `programming.capabilities`, `programming.status`. `draft.list` and `programming.preview` have additional mandatory fields that the view reads (`descriptions`, `warnings`, or `address`, `download_mode`, `changes`). The request of `programming.preview` now knows `download_options`, `mode`, and `download_mode` (optional, as in the model).
- The view never starts a job on its own. `programming.execute` works only with `confirmed: true` and both release fields. Otherwise `Api.request` refuses it without a call to the server. A failed start uses up the review. The view requires a new one.
- `programming.status.status` is an open enumeration. The running values are `queued`, `reading_before`, `programming`, `reading_after`, `resolving`. Any other word counts as finished. The view shows it unchanged.
- The view locks only the **real** review for a reading older than 24 hours. The virtual review also runs on an old reading. The server also requires the fresh reading only for `mode: real`.
- Batch programming (`programming.batch.*`) is the interface of the job list.

## `/ws/bus` (event `bus.event`, monitor)

- The contract is under `events.bus.event` in `api-contract.json` (path, shape with mandatory fields, example). `tests/transport/test_plain_text.py` checks the example and the real message against the shape. The monitor only reads. It skips a message that is not a telegram (no destination) without an error line.
- New fields join the previous fields: `function`, `function_id`, `room`, `sender_name`, and `plain`. `function_id` is the identifier of the function, for the link into the focus. `plain` is plain text from `transport/plain_text.describe_telegram`. All previous fields keep the same value (test against `enrich`). A failure of the description does not stop the stream. The four fields are then `null`. The monitor builds a line from the raw fields. `plain` is added beyond the plan. Otherwise the browser must rebuild the plain text.
- `service` is an open enumeration. The monitor shows a new word unchanged. In the list, the enumeration `Write`/`Read`/`Response` appears as "writes", "reads", "answers" in the language of KNXplain (`monitor.js`).

## `configuration.get` (`reading_age`) and `configuration.read` (age of the reading)

- `reading_age` is an additional key of the response of `GET /api/devices/{address}/configuration`. All previous keys are unchanged (the tests are in `tests/projects/test_reading_age.py`). `state` has four values. `fresh` means at most 24 hours (the rule of `require_recent_reading`). Exactly 24 hours still count. `stale` means older. `missing` means no reading. `invalid` means a timestamp that is unreadable, without time zone, or in the future.
- `transfer_allowed` is true only for `fresh`. `age_hours` (number or `null`) and `captured_at` (text or `null`) are for display. The view shows a new state word in a neutral way ("The age of the reading is not known."). It locks for `transfer_allowed: false`. It also locks for a state that never downloads.
- The field only informs. The lock stays on the server: `POST .../programming/preview` rejects a real preview on a reading older than 24 hours with 422 and a text. This holds also for a preview that the interface did not lock.
- `configuration.read` (`POST /api/devices/{address}/configuration/read`) reads the device and saves the reading. It only reads and never writes. Without a bus, or during a running device job, it gives 409 with text. A failed reading gives 422 with text (the previous reading stays). `object_changes` are the notes of the server in the language of KNXplain, one line per note. `draft_outcomes` names the notes about the parameter draft as `{kind, text}`. `kind` is `fulfilled`, `open`, or `dropped`, and `text` is the same line as in `object_changes`. `dropped_plans` are the identifiers of the plans of the change bar that no longer apply.
- The view sorts the notes by the `kind` from `draft_outcomes` into three groups: "fulfilled", "stays open", and "dropped" (`reading.js`). It never reads the text for this, so the grouping works in every language. It shows all other notes unchanged, without a label. `test_reading_age.py` checks that every draft note carries its kind.
- The lock of the change bar applies only to the device whose view is open. The detail view of a job (`#jobs/<device>`) shows the age of the reading of the device.

## `parameters.intents`, `parameters.intent`, `parameters.copy` (intents and channel copy)

- Suggestions only: Both `POST` calls calculate, store nothing, and never reach the bus. A suggestion is adopted only through `configuration.put` (configuration draft). The errors are the same as for `parameters.search` (404, 409, 422 text, and 422 list for a wrong body).
- Channel: the `path_ids` of a tree node of the search (`channel=…&channel=…` for `GET`, list in the body). Its parameters are the visible rows below this path. A text path names no channel. A skipped parameter of "Copy channel" names its channel as text (`channel`) and as identifiers (`channel_ids`).
- Intent: The `.knxprod` has no named presets. The intent of a channel is its driver parameter. This is the parameter of the innermost `choose` of the manufacturer logic (Dynamic). This `choose` encloses all other visible parameters of the channel. The driver parameter must be a visible, editable enumeration. The options are its values with the manufacturer texts. Otherwise there is no intent (`options: []`, `parameter: null`) and the server guesses nothing. The evaluation uses the same logic as `describe_parameters` (`Application._select`/`_assign`, encapsulated in `parameter_channels._manufacturer_logic`).
- Apply intent: It sets the driver and the manufacturer defaults of the newly visible parameters (those whose value equals the default). Parameters of the channel whose value differs from the default (draft or reading) stay (`kept`) and are marked. A repeat of the current selection gives no value and the note "The channel is already set like this."
- Channel copy: The same definition means the same parameter name without an appended channel number (`OnDelay_0` ~ `OnDelay_1`). Module instances share the name of their definition. The target channel has exactly one match. The kind, the selection values, and the value range are the same. The server suggests only values that differ from the device value and from the current value of the target. It never copies labels (text parameters). A copy of the function itself shows its dependent parameters in the target only afterwards. After the adoption, calculate again.
- "Delays": Time parameters have the kind `duration` (TypeTime of the product file). A label with "Verzögerung", "Zeit", "delay", or "time" also marks them. With `include_delays: false` (default), the server does not copy them. It names them with a reason in `skipped`. The text rule is a heuristic. It errs on the safe side (rather not copy).
- Response: `values` has the parameter values for the draft. `changes` has `label`, `path`, and `from` → `to` (values as in the search). `removed` has the draft values that the suggestion hides. They must leave the draft. `kept` and `notes` are lists. `skipped` has a reason in the language of KNXplain. It also holds rejections of `validate_parameters`. New draft = saved draft without `removed`, then `values`. The server checks every suggestion together with the saved draft against `validate_parameters`.
- `configuration.get` / `configuration.put`: The view reads `fingerprint`, `proposals`, `download_options`, and `pending_address_proposal`. It writes `{fingerprint, parameters, download_options}`. `PUT` replaces the whole entry. For this reason, the view always sends the saved download options along. A set `pending_address_proposal` means a retained draft after an address change or for review. The view does not save over it. `PUT` saves only the configuration draft. An outdated `fingerprint` gives 422 with text (reload). A running or unresolved device job gives 409 with text. A write-protected project also gives 409 with text.
- Basis of a suggestion: Every response of `parameters.intent` and `parameters.copy` carries `fingerprint` and `draft` (`{parameters, download_options}`). This is the state of `configuration.get` on which the server calculated it. "Adopt into the draft" reads `configuration.get` fresh. It compares the fingerprint and the saved draft (values and options, flat comparison) with the suggestion. If both are still the same, it sends with the fingerprint of the suggestion. Otherwise the view shows "The data has changed. Please calculate the proposal again." and the suggestion lapses. (A comparison instead of a hash: it is pure and the browser can check it without asynchronous cryptography.) Every change of the selection (intent, target channels, delays) discards a calculated suggestion.
- Intent, delimitation: A `choose` can also enclose visible parameters outside the channel. Then it is not an intent of the channel, because an option also changes other groups. For several candidates, the position decides (innermost). The order is sorted and therefore fixed. `notes` names how many parameters of the channel an option hides ("'not active' hides the whole channel (N parameters).").
- Copy, reset draft values: The device can already hold the value of the source in the target channel. The draft can hold another value. Then the parameter is in `removed` with "is reset to the device value." The copy can make new parameters visible in the target. The server skips them. Then a note says: "Dependent parameters can be copied only after saving and clicking 'Calculate suggestion' again."
- `configuration-draft.summary` (`GET /api/configuration-draft/summary`) is the slim form of `configuration-draft.list`: per device only `device`, `edits` (number of parameter changes that reach the device, not project-only texts and not fields without device memory) and `saved_at`. The server runs `describe` only for devices that hold saved parameter values. The full list takes seconds and megabytes with many devices. The job view still reads the full list.
- Change bar: `Kit.refreshChangeBar` asks `draft.list` and `configuration-draft.summary` in parallel. It counts every plan and every `edits`. A device with only link changes has `edits: 0` and adds nothing extra, because its plans are already counted. A failure of one of the two requests shows the error message in the bar.

## Room view (`functions.adoption`, `functions.adopt`)

The room view `#rooms/<room identifier>` is the start page of a project. `#rooms/ohne-raum` shows what has no room. The view reads `project.get`, `functions.list`, `devices.list`, `functions.adoption`, `draft.list`, and `configuration-draft.summary`.

- `functions.adoption` suggests functions for the links that are in the devices. A suggestion is an actuator channel (device and object text). A role matches for a fitting datapoint type of the group address and a fitting direction of the actuator object. The room comes from the senders that are not actuators. Senders in several rooms or in none give `room_id` `null`. A blind actuator gets only templates of the shading trade. A channel that already has a function gets no second suggestion.
- `existing_links` are the linked addresses that match no function. An address that belongs to a function is in neither of the two lists.
- `functions.adopt` saves the selected suggestions as adopted functions (`origin: "adopted"`) in the project file. They have no address block. No group address, no link, and no device changes. An outdated `digest` or an unknown `key` gives 409 with text ("The project changed. Please reload the proposals.").
- An edit of an adopted function changes only name and room. Another address gives 422 with "Adopted functions keep their addresses." Removing releases only the assignment. The addresses and links remain.
- Navigation: Rooms, Jobs, Bus, and Project (`nav.js`). `functions`, `focus`, and `parameters` are sub-routes (`Nav.SUBROUTES`). They open from a room or a function and mark "Rooms". `#focus` without an identifier leads to `#rooms`. `#functions/new/<room identifier>` opens a new function with this room.

## Room templates and duplicates (notes for the view)

- Entries: `room-templates.list|create|update|delete|preview`, `draft.room-templates.add`, `functions.duplicate.preview`, and `draft.function-duplicates.add`. Domain logic and data model: [Project format, room templates](../projects/project-format.md#room-templates).
- Templates contain no objects (`bindings` or `sender` in a template function gives `422` as a list).
- Flow: First a preview (optionally with `bindings` for single rooms and functions). Then the adoption with the `bindings` of the response and its `preview_token`. The preview suggests missing objects (`suggested_bindings`, display texts in `objects`: `name`, `device`). `bindings` of the response is the complete assignment that the adoption must send. The user can change a suggestion. Then the view sends a new preview with the changed `bindings`. It adopts only with the token of that preview. The adoption suggests nothing. A different project state or a different assignment gives `409` with text.
- Shapes of `bindings`: template room → template function → role → objects, duplicate room → role → objects.
- Conflicts leave out only the affected combination of room and function. The conflicts are no free objects for a mandatory role, a planning error, and an object specified twice. `functions`, `addresses`, and `plans` count only the applicable ones.
- `422` has three shapes. The first is text. Its limits are: name 1 to 60 characters, at most 30 functions, and 1 to 200 different rooms of type Room, Corridor, or Stairway. `bindings` are allowed only for selected rooms. A preview or adoption has at most 60 planned entries (adding and removing). An adoption without entries gives "There is nothing to apply." The second is a list (type errors). The third is the new shape `preview` for an adoption with nothing applicable. It has the whole preview as `detail` with `conflicts` and the same rows in `errors`. `Api.normalizeError` then shows them without a change.
- `update` and `delete` send the loaded `version`. Another version gives `409`. `update` answers with `rooms`. After that, the view calls the preview for these rooms. This plans added and removed template functions.
- `plans[].action` is `add` or `remove` (open enumeration). `notes` begins with this text: "Objects are suggested to the rooms and linked only with 'Apply'." Then it names functions that already exist. It names functions that remain because of a deviation. It also says that changed fields of existing template functions are not transferred.
- `conflicts` are only errors of the plans (with room name). Warnings such as "already linked" are in `plans[].warnings`.

## `functions.catalog` and the room template view

- `functions.catalog` (`GET /api/functions/catalog`) is the catalog of the function types. The interface reads only these fields. `templates[].id|name|roles[].id|label` has the readable name of the function type and its roles (the keys are `template_id` and `role` of the other entries). `trades[].id|name` has the trades. `functions[].id|name|room_id|template_id` has the saved function units: own room and kind of the function that is duplicated. The interface does not read anything else of the response (`scheme`, `spaces`, `areas`, `allowed_trades`, role `offset` …).
- Role IDs are not named uniquely between function types (`switch` has another name in "Dim light" than in "Switch light"). The view therefore shows the role name only for a function type of the plan that it knows for certain. For a room template, this is the template function of the same name, unique. For a duplicate, this is the type of the copied function. Otherwise the view shows the role ID.
- `room-templates.list` also reads the optional fields `functions[].trade` and `functions[].dpts`. `room-templates.update` sends them back for every unchanged function, because an update replaces the whole list. An omitted field is lost.
- Flow of the view `#templates`: "Add function" and "Remove" save the template immediately (`update`). Then they call the preview (`room-templates.preview`) for the rooms named in `rooms`. Only "Adopt" (`draft.room-templates.add`, with the `bindings` and the token of the preview) puts plans into the draft. A cancel by the user leaves the template saved and the rooms unchanged. A later preview on these rooms shows the difference.
- Limit of 60: The view estimates the functions that are still to be created in the selected rooms. For each room, these are the template functions that are still missing there according to `applied[].template_function_id`. Pairs that already exist count 0. The view does not know removals. It locks "Preview" for an estimate over 60. Below that, only the server decides. It counts the planned entries (adding and removing) and answers with `422` and the text "Too many functions at once (at most 60) …". The view shows this text in the error box. After "Add function/Remove", the forwarding runs over the rooms of the `update` response, without an estimate. Duplicating estimates one pair for each selected room. The advice in the error box is: "Apply the template in smaller groups (right column, at most 60 functions at once)."
- A change of the template (`update`, `delete`) is saved immediately. It is not part of the draft. "Undo" cannot reverse it. The view says this in the form and in the acknowledgment dialogs. You cannot change objects in the interface. It adopts only the suggestion of the preview.

## Bus discovery (`discovery.get`, `discovery.start`, `discovery.adopt`)

- `discovery.start` answers with `202` and the state like `discovery.get`. While `state` is `running`, the view asks `discovery.get` every 2 s.
- `products` names the folders of the product data, not the files. The view reads from `project.product-data.list` whether product data exists.
- You cannot adopt a device without a loaded application (`program` 65535/255 or `reason` equal to `not_loaded`). The view locks the button and names the reason.
- `discovery.adopt` needs the bus and an editable project. The response carries `device.id`. The view links `#parameters/<id>` with it.
- Product data of the application can exist. Then `discovery.adopt` reads the parameters once directly afterwards, like `configuration.read`. The list then shows the values of the device instead of the default values. `messages` reports the result. A failed reading leaves the device adopted. A message names the reason.
- `devices[].serial_number` is the KNX serial number with 12 hex characters. The resource `DeviceSerialNumber` of the mask defines where the search reads it. The value is `null` for a mask without a serial number. It is also `null` for a device that returns none. The field is missing in results of older versions. The view shows the number as on the device label, for example `0083:7B821459`.

## Guided setup (`project.setup.*`, `refresh.*`)

- `project.setup.get` returns the state from `settings.setup` (additive), the digest of the project, and the numbers that a new start deletes. A write-protected project answers `done`.
- `project.setup.put` saves a state change with a backup. Only the changes from `projects/setup.py` (`ALLOWED`) are allowed. Others give 422.
- `project.setup.start-mode` needs the digest of `project.setup.get`. `relink` and `fresh` need `confirmed: true` and no open link plans. After that, the setup is in state `building`.
- After `relink` or `fresh`, `configuration-draft.list` returns `stale_links` for each device. These are links that only the device still has. Its job rebuilds the tables with the links of the project.
- `refresh.get` and `refresh.start` now have contract entries. The setup bar uses them in the step "Adopt devices". Without a bus, `refresh.start` answers with 409.

## Project launcher configuration and import

The launcher discovers project folders under `KNXPLAIN_PROJECTS` (default
`projects`). Set `KNXPLAIN_PROJECT` when invoking the Python module to open
a project file directly. `KNXPLAIN_GATEWAY` overrides the project's
connection settings. The paths in `KNXPLAIN_DRAFT`, `KNXPLAIN_SCAN`,
`KNXPLAIN_DISCOVERY` and `KNXPLAIN_CONFIGURATION_DRAFT` apply to any project
opened in that process. Use these path overrides with a single project.

- `POST /api/projects/import/file` accepts a current-format `project.json`
  as the request body and creates a project from that file.
- `POST /api/projects/import/folder` accepts a JSON body with the server-local
  `path` and copies the project, skipping `backups` and `*.tmp`.

Both endpoints return the slug of the new project. Source files are
preserved. The project list provides opening and creation.

## Device communication flags

`PATCH /api/devices/{device_id}/object-flags` takes the communication
object ID as `object_id`, all six desired booleans in `flags` and all six
displayed baseline booleans in `expected`. The field names are
`communication`, `read`, `write`, `transmit`, `update` and `read_on_init`.

The endpoint checks device and object membership, the baseline and the
project's editability and job state. `GET /api/devices/{device_id}` returns
`fixed_flags` for the device. Changing a fixed flag is rejected. The
initial project values are saved under
`metadata.settings.communication_flag_changes`. Restoring those values
clears the pending change. The edit is local. For candidate generation,
see [communication tables](../configuration/communication-tables.md#implementation-in-knxplain).
