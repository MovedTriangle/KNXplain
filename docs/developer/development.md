# Work on KNXplain locally

[Developer documentation](README.md) · [Project working rules](../../AGENTS.md)

## Set up a checkout

From the repository root, use Python 3.12 or newer. Install Node.js if you
will run the JavaScript tests.

```sh
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

The Python package lives under `src/knxplain/`. Use the editable install
for development and set `PYTHONPATH=src` for CLI module calls from the
checkout. View changes can be tested directly from the served static files.

## Run the app locally

For the project picker, run the launcher script. It clears
`KNXPLAIN_PROJECT` and checks for an existing listener before starting.
Open the address printed in the terminal, normally
`http://127.0.0.1:5697`.

```sh
./knxplain.sh
```

For interface work without a bus, create a project in the project picker and set
no gateway. If `KNXPLAIN_GATEWAY` is not set either, the server connects to no bus.

The [launcher settings](web/contracts.md#project-launcher-configuration-and-import)
document the server environment. Changes to `knxplain.toml` take effect
on restart.

## Verify a change

Start with tests for the owning package. For example, when changing
project data or a Jobs view:

```sh
.venv/bin/python -m pytest -q tests/projects/test_format.py
node --test tests/js/v2-jobs.test.mjs
```

Run the Python style check for source changes. The standard test run
skips the `e2e` tests.

```sh
.venv/bin/python -m pycodestyle src
.venv/bin/python -m pytest -q -n auto
node --test tests/js/*.test.mjs
```

Choose `-m e2e` to run end-to-end tests. Limit the run to the affected path where possible.
Run the entire suite with `-m ""` only when explicitly requested.

For documentation and fixture changes, check local Markdown links and
anchors, and run `--help` for changed CLI examples.

Build the data of a test in memory or in `tmp_path`. See the conventions in
[mutation testing](../../tests/MUTATION.md). For download changes, also
run the programming flows with `-m e2e tests/programming`.

## Work with device-facing code

Use the [simulation adapters](source-structure.md#adapters) for development
and regression tests. Before any real bus work, check the selected server,
project, gateway, device and pending jobs. Real configuration writes,
restarts and device actions require explicit approval for that exact
operation. After a timeout, check the job status before any further action.
For the release checks and recovery behavior, see the
[programming service](programming/service.md) and [hardware release gate](programming/hardware-release-gate.md).
