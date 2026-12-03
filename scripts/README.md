# Development and diagnostic tools

The installable application lives in `src/knxplain/`. The web server runs independently of `scripts/`.
The regular commands below run as Python modules from their respective packages.

The scripts support targeted investigations, reproducible offline checks, and development.
Some tools with similar names cover different protocols or types of evidence.

| Directory | Purpose | Tools |
| --- | --- | --- |
| `diagnostics/` | Observe targeted bus traffic and inspect devices and tables | `scan_gateway`, `describe_gateway`, `scan_devices`, `scan_tables`, `inspect_device`, `dump_tables`, `read_app_versions`, `monitor_bus`, `explain_device`, `check_table_format`, `diagnose_gateway_property`, `diagnose_management_reachability`, `read_partial_baseline`, `read_production_configurations` |
| `offline/` | Inspect saved captures, ETS references, and candidates | `analyze_download_reference`, `compare_calculations_with_project`, `compare_ets_reference`, `compare_reference_applications`, `compile_partial_download`, `export_ets_recipe`, `inspect_activation_dependencies`, `inspect_release_evidence`, `prepare_project_policy_image`, `rehearse_archives`, `summarize_project`, `review_datapoint_pdf` |
| `products/` | Compare external product collections against an ETS source and extract manufacturer data from an ETS project | `find_knxprod`, `extract_product_data` |
| `simulation/` | Simulate device workflows locally | `simulate_download`, `simulate_connected_download`, `simulate_system7_download`, `simulate_partial_download`, `virtual_configuration_journey`, `serve_virtual_configuration` |
| `verification/` | Check source mappings and pinned offline examples | `audit_download_specifications`, `verify_offline_programming`, `serve_demo`, `serve_showcase` |

Run the `.py` scripts from the repository root.

```sh
.venv/bin/python scripts/verification/verify_offline_programming.py --output /tmp/knxplain-offline-check.json
.venv/bin/python scripts/offline/compare_ets_reference.py ARCHIVE.zip REFERENCE_DIR --output /tmp/comparison.json
```

`verification/serve_demo.py` opens the web interface with a synthetic project in
a temporary directory (`--port 8471 --objects 40`). It has no gateway or bus
access and uses no projects from `projects/`. It exits if the port is occupied.
It provides the environment for browser-based UI checks.
`--with-products` adds the device “MDT Bewegungsmelder (Produktdaten)” (1.1.10)
using copies of the product file and saved reading from
`tests/fixtures/evidence/archives/led-parameter-write/corrected-task-candidate.zip`.
The output includes the link `#parameters/<device-id>`.
`--telegrams` adds two switching functions and sends a synthetic group telegram
to `/ws/bus` every second for the monitor view, with occasional unknown
addresses and a burst of identical telegrams every ten seconds. All traffic stays local.

`verification/serve_showcase.py` opens the showcase project (`--port 8472`).
It copies the house from the tracked evidence fixtures into a temporary directory
and presents it as “Demohaus” with a fictional address. The house has 26 real
devices from MDT, Busch-Jaeger, Gira, Enertex, and Schneider, with their product
files, saved readings, rooms, and 108 group addresses. The script adds an office,
a terrace, the “Garten” trade (number 20), two saved and two drafted functions
(the change bar and **Transmit → Diff**), the “Standardraum” room template, a
configuration draft for motion detector 1.1.10, and two test cases (one passing
and one with a deviation). It feeds synthetic telegrams into the bus monitor
unless you pass `--no-telegrams`.

The showcase uses the fixture readings as device readings, retaining their
values and setting their timestamps to the current time. This lets **Transmit →
Send → Review virtually** run against a virtual peer. The showcase has no gateway
or bus access and exits if the port is occupied.

The scripts in `diagnostics/` can access the real KNX network. Check the server
process, connection, and specific target before running them.
`read_partial_baseline` and `diagnose_management_reachability` collect targeted
evidence for documented device cases. Offline and simulation tools run locally.
Their results grant no permission to write to a real device.

`verify_offline_programming` verifies nine historical cases (`cases`) and one
synthetic case per mask family (`family_cases`). The family cases and their
manifest live under `tests/fixtures/evidence/families/`. Each case takes an
initial reading, executes locally, and compares a fresh reading with the image.
Generate new family archives with `tests/family_evidence.py --output <new-directory>`
and `PYTHONPATH=src:tests`. The verifier requires a new output file.
Cases with a synthetic mask file (`mask_file` in the manifest, for example
coupler `0910`) use a temporary master data store.

`dump_tables ADDRESS --ip GATEWAY` uses the shared mask-driven table readers.
An unknown mask does not trigger a broad memory probe.
`read_app_versions --project PROJECT --ip GATEWAY --only ADDRESS [ADDRESS ...]`
compares the program version read from the device with the current project model.
`read_app_versions` no longer takes the extra ETS archive argument `--knxproj`.
Both tools require an explicit gateway and target, with no network defaults.
Use the `.py` extension and Python invocation shown above.
`check_table_format` reports read-only formats without image serialization as unsupported.

## Regular commands

After installing the package, use these module entry points. Set
`PYTHONPATH=src` when running directly from the checkout.

| Task | Command |
| --- | --- |
| Start the application | `python -m knxplain` |
| Show project settings | `python -m knxplain.projects.cli.settings show` |
| Collect product files for a project | `python -m knxplain.products.cli.collect` |
| Associate an existing ETS product conversion | `python -m knxplain.products.cli.register_conversion` |
| Adopt a device into a project, including a coupler with identity data only | `python -m knxplain.devices.cli.adopt` |
| Decode a device snapshot offline | `python -m knxplain.configuration.cli.decode` |
| Build or verify an offline configuration image | `python -m knxplain.configuration.cli.build_image` |
| Prepare or simulate address assignment. Couplers support preview and simulation (`--tunnel-strategy`, `--path`, `--accept`, `--rollback-of`). | `python -m knxplain.commissioning.cli` |
| Manage a programming job | `python -m knxplain.programming.cli` |
| Inspect, import, or approve mask master data | `python -m knxplain.devices.masks.cli` |

Show options with `--help`. Shared domain logic lives in regular modules of the
relevant package. The `cli/` modules handle arguments and output.
For example, `products/collection.py` processes product data and
`products/cli/collect.py` exposes the command.

Manage function groups such as Lighting → Switching, Dimming, and Status
through the project API (`/api/function-groups`) or the CLI. Each group defines
a main group and a set of names with DPTs, independently of rooms and devices.
`projects/function_groups.py` provides the typed catalog, defaults, and
validation. Editing these definitions creates no group addresses and changes
no device links.

Use **Links → Create consumer with address block** or the project API to assign
group addresses to specific consumers automatically. The application modules
are `projects/addressing.py`, `projects/function_templates.py`,
`projects/functions.py`, and `projects/custom_addresses.py`. The Links view
filters functions by main group number. Use `commissioning.cli` to assign
individual device addresses. The project format documents the fixed scheme
and reservations of at least ten addresses.
[Project format](../docs/developer/projects/project-format.md#automatic-group-address-assignment)

Manual addresses must be free. If an address falls inside an existing
reservation, each warning requires explicit confirmation. A local exception
keeps the minimum reservation size and affects no devices on the bus.

Historical input data and sources are retained as test fixtures. Completed
migration tools and redirects from old command paths have been removed.

## Advanced offline images and download options

Show the current arguments before use.

```sh
PYTHONPATH=src .venv/bin/python -m knxplain.configuration.cli.build_image --help
PYTHONPATH=src .venv/bin/python -m knxplain.programming.cli preview --help
```

`build_image` defaults to `--generation-mode capture` with a verified capture.
Use `--parameters` for explicit changes and `--table-configuration` for a JSON
file containing the complete `links` and changed `flags` by object number.
System B tables can grow within their resource contract. With `--project`,
the build rejects linked `data_secure` group addresses for Secure-capable
devices. Use `--text-encoding` to set the encoding explicitly. Give the
candidate and archive separate new output paths.

Use product-project mode to build from a product and explicit project values
without a device reading.

```sh
PYTHONPATH=src .venv/bin/python -m knxplain.configuration.cli.build_image /tmp/project-values.json --generation-mode product-project --product /path/product.knxprod --application APPLICATION_ID --output /tmp/project-image.json --bundle /tmp/project-image.zip
PYTHONPATH=src .venv/bin/python -m knxplain.configuration.cli.build_image /tmp/project-image.zip --generation-mode product-project --verify
```

The JSON contains an object with the explicit parameter values. Missing values
and unresolved memory regions block the build. Product-project archives carry
no restore or execution authorization.

The programming client's `preview` command also accepts
`--download-options /path/selectors.json`. The JSON maps references to explicit
values. In simulation, `--download-mode auto` selects a supported full or
partial mode and binds the scope during preview. Download selectors and
automatic mode selection are mutually exclusive. The device, journal, and
release checks still apply.

`preview --first-hardware-trial` prepares a real no-change job to write back the
state read from the device.
[Procedure](../docs/developer/programming/service.md#first-hardware-trial-null-job)

`offline/inspect_release_evidence.py --project` also evaluates the device's
real jobs in `programming-jobs/` as an evidence source.
[Hardware release evidence](../docs/developer/programming/hardware-release-gate.md)

## Review the DPT PDF source

`offline/review_datapoint_pdf.py` reads the supplied KNX DPT release 02.02.01 AS.
It checks the SHA-256 before applying the fixed page ranges and table coordinates.
The tool requires a new output directory to preserve earlier evidence and the
application catalog.

```sh
.venv/bin/python scripts/offline/review_datapoint_pdf.py --help
.venv/bin/python scripts/offline/review_datapoint_pdf.py --source "/path/03_07_02 Datapoint Types v02.02.01 AS.pdf" --output /tmp/knxplain-dpt-review
```

Install the optional readers `pymupdf` and `pdfplumber` in a separate review
environment. The tool produces a list of IDs and names, raw tables with cell
structure, page text, and selected page images. The two PDF readers must agree
on all 453 index IDs. Check additional definitions, merged cells, footnotes,
and spelling differences against the original. This review produces evidence
for the separate published reference catalog and generates no codecs, conversion
rules, or write rules.

Mask-specific device reading procedures live under `devices/masks/`.
Run the independent offline vectors for discovery and parameter decoding with
`.venv/bin/python -m pytest -q tests/devices/test_additional_mask_readers.py`.
IoT JSON requires an explicitly bound CoAP transport. The classic bus commands
documented here do not establish that transport.
