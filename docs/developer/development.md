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

For reproducible interface work, start the showcase with its own temporary
project. Open the address printed in the terminal, normally
`http://127.0.0.1:8472`. This server uses fixture data and runs with the
bus disabled. It includes a parameter draft and function changes in
**Jobs**. Stop the server with **Ctrl+C**.

```sh
.venv/bin/python scripts/verification/serve_showcase.py --no-telegrams
```

The [launcher settings](web/contracts.md#project-launcher-configuration-and-import)
document the server environment. Changes to `knxplain.toml` take effect
on restart.

## Verify a change

Start with tests for the owning package. For example, when changing
project data or a Jobs view:

```sh
.venv/bin/python -m pytest -q tests/projects/test_project_format.py
node --test tests/js/jobs.test.mjs
```

Run the Python style check for source changes. The standard test run
skips both `e2e` and `research`.

```sh
.venv/bin/python -m pycodestyle src
.venv/bin/python -m pytest -q -n auto
node --test tests/js/*.test.mjs
```

Choose `-m e2e` to run end-to-end tests, or `-m research` for ETS
research tests. Limit the run to the affected path where possible.
Run the entire suite with `-m ""` only when explicitly requested.

For documentation and fixture changes, check local Markdown links and
anchors, run `--help` for changed CLI examples, and use the relevant
integrity checks:

```sh
.venv/bin/python -m pytest -q tests/diagnostics/test_specification_audit.py tests/cross_cutting/test_fixture_data.py
```

Use [stable fixtures](../../tests/fixtures/README.md) and temporary copies
for tests. For download changes, the
[offline verifier and source audit](../../scripts/README.md) give
additional checks. Write their reports to fresh temporary paths.

## Work with device-facing code

Use the [simulation adapters](source-structure.md#adapters) for development
and regression tests. Before any real bus work, check the selected server,
project, gateway, device and pending jobs. Real configuration writes,
restarts and device actions require explicit approval for that exact
operation. After a timeout, check the job status before any further action.
For the release checks and recovery behavior, see the
[programming service](programming/service.md) and [hardware release gate](programming/hardware-release-gate.md).
