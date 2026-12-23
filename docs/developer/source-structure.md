# Source code overview

[Developer documentation](README.md) · [Local development and checks](development.md)

The installable package is [`src/knxplain/`](../../src/knxplain).
`__main__.py` starts the launcher. Each open project gets a FastAPI app
from `web/app.py`, with shared services and locks in `WebContext`.
Routes translate HTTP requests and delegate to the owning package.

## Find the code for a change

Paths in the middle column are relative to `src/knxplain/`. Tests are
relative to `tests/`.

| Change | Start in | Tests |
| --- | --- | --- |
| App startup, project picker or HTTP routing | `__main__.py`, `web/launcher.py`, `web/app.py`, `web/routes/` | `web/` |
| Browser interaction | `web/static/nav.js`, `app.js`, feature module and matching `*-view.js` in `web/static/` | `js/`, `web/test_api_contracts.py` |
| Interface v2 at `/v2/` (layered rooms, links and expert views, management screens) | `frontend/` in the repository root, see [its README](../../frontend/README.md). `web/app.py` mounts it. | `js/v2-*.test.mjs`, `web/test_app.py` |
| Project edits, groups, links and rooms | `projects/model.py`, `storage.py`, `functions.py`, `addressing.py`, `room_templates.py` in `projects/` | `projects/` |
| Dummy devices (stand-ins for outside systems, hardware "Dummy") | `projects/dummies.py` (pure edits: value types, directions, next free address, add, change, remove), `web/routes/dummies.py` (`/api/dummies`, every change through `web.edit`), `ProjectModel.is_dummy` and `real_devices` in `projects/model.py` | `projects/test_dummies.py`, `web/test_routes_dummies.py` |
| Manufacturer data and parameter metadata | `products/application.py`, `database.py`, `parameters.py` in `products/` | `products/` |
| Device identity, mask selection and capture provenance | `devices/reader.py`, `identity.py`, `profile_store.py`, `masks/registry.py` in `devices/` | `devices/` |
| Draft validation, parameter decoding or table generation | `configuration/service.py`, `decoding.py`, `image.py`, `table_formats/` in `configuration/` | `configuration/` |
| Load instructions, transfer planning and preflight | `downloads/plan.py`, `engine.py`, `preflight.py` in `downloads/` | `downloads/` |
| Programming job or recovery | `programming/service.py`, `job.py`, `release_gate.py`, `execution_registry.py` in `programming/` | `programming/` |
| Individual address and coupler jobs | `commissioning/service.py` (facade `AddressCommissioning`) with `reviews.py`, `device_jobs.py`, `coupler_jobs.py`, `publishing.py`, `recovery.py`, plus `serial.py`, `coupler.py`, `new_devices.py`, `new_device_button.py` in `commissioning/` | `commissioning/` |
| Transport or a local device model | `transport/monitor.py`, `download_channel.py`, `simulation/` | `transport/`, `simulation/` |
| File publication, locks and diagnostics | `storage/atomic.py`, `storage/locks.py`, `diagnostics/` | `storage/`, `diagnostics/` |
| UI translations | `i18n/__init__.py`, `i18n/de.json` | `i18n/`, `web/test_i18n_route.py`, `js/v2-i18n.test.mjs` |

## Follow a programming change

1. A route in `web/routes/devices.py` uses `ConfigurationDraft` to validate
   a proposed change against the project, product data and saved reading.
2. `configuration/image.py` builds the image. `downloads/plan.py` compiles
   its load procedure into a plan.
3. `web/routes/programming.py` calls `Programming` for preview,
   confirmation, execution and recovery. The execution registry selects
   the local or real adapter.
4. `DownloadWorkflow` runs the plan via the selected adapter. A real job
   publishes verified state through the programming service. A virtual
   job records a simulation result.

See the [configuration contract](configuration/planning.md), [compiler
contract](downloads/compiler.md) and [programming service](programming/service.md)
for the data passed between those steps.

## Adapters

Every subject package that connects a bus or a device model keeps its adapters in a subfolder `adapter/`.
An adapter is the class that the executor and the workflow actually talk to. Devices, connections and plans
stay in the package itself.

| Folder | Content |
| --- | --- |
| `programming/adapter/` | Real executors and bus adapters: `system7.py` (mask `0705`, `RealSystem7Execution` and `RealSystem7Adapter`) and `system_b.py` (mask `07B0`, `RealSystemBExecution` and `RealSystemBAdapter`). `job.py` (`context_for`) admits the real System B job only as the first hardware attempt or after mask evidence. A real partial mode additionally needs the evidence `PARTIAL_SELECTION:<mode>`. Completed real jobs of the same device supply this evidence (`release_gate.proven_partial_modes`). The service passes it on. |
| `transport/adapter/` | `management.py`: the prepared real management adapter over KNXnet/IP |
| `commissioning/adapter/` | Adapters for address assignment. `xknx.py` holds the real tunnel adapters: `XknxAddressAdapter`, `XknxCouplerAdapter`, `XknxGatewayAdapter` for the gateway itself and `XknxNewDeviceAdapter` for factory-new devices. `virtual.py` holds the models: `VirtualAddressAdapter`, `VirtualGatewayAdapter` and `VirtualNewDeviceAdapter`. |
| `downloads/adapter/` | `protocol.py` (the protocol `DownloadAdapter`) and `read_only.py` (read-only adapter of the preliminary check) |
| `simulation/adapter/` | The local adapters of the device models: `management.py`, `simulator.py`, `system7.py`, `system2.py`, `system1.py`, `system300.py`, `system_b.py`, `virtual_cemi.py`, `virtual_download.py` |

The names `system7` (mask `0705`, in ETS the profile `BimM112`) and `system_b` (mask `07B0`) denote the architecture,
not a device. The local classes are named `System7…` and `SystemB…`. Real executors carry the prefix `Real`.

## Mask-driven device reading

`devices/masks/catalog.py` resolves the actual mask of the Device Descriptor
against the local ETS mask definitions. `model.py` separates declared
features and sources from implemented capabilities. Unknown masks and
contradictory master data stay visible as a base observation and trigger
no further property or memory reads.

| Family folder | Mask numbers | Executable readers |
| --- | --- | --- |
| `system1/` | `0010`, `0011`, `0012`, `0013`, `0900`, `0910`, `0911`, `0912`, `091A`, `1011`, `1012`, `1013` | Four-byte program identity, page 1 pointer, TP/PL tables and absolute parameters. `09xx` separately via router memory filter |
| `system2/` | `0020`, `0021`, `0025` | Property program identity, concrete Simple/LSM pointers, byte tables and limited parameter ranges |
| `system300/` | `0300` and two additional MgmtDescriptor01 variants | PID 72 first. Then indexed byte properties or type-related tables and parameter properties |
| `system7/` | `0700`, `0701`, `0705`, `1900`, `2705`, `5705` | Mask-specific memory/property identity, states and tables. `1900` separately with filter bitmap |
| `system_b/` | `07B0`, `17B0`, `27B0`, `57B0`, `2920` | Typed property tables and parameters. `2920` separately via the second coupler object and relative filter address |
| `dummy/` | `0001` | No further device reading |
| `cemi_server/` | `0310`, `1310` | Type 8: medium, communication mode and availability. No application tables |
| `iot_point_api/` | `6800` | Point API JSON over explicitly bound CoAP transport: device, program and group configuration |
| `iot_router/` | `6900` | Own CoAP JSON paths for device and router network configuration |

Each of the 34 definitions of the present ETS 6 master data has its own
`mask_*.py` module in the matching family folder. It contains the concrete
mask definition including features, resources, schema and procedure rules.
Source path and SHA-256 are preserved. `definitions.py` lists the definitions
of the family. `schema.py` names `DECLARED_MASKS` and `READ_MASKS`.
`capabilities.py` binds every concrete procedure to the checked definition
identifiers. The catalog adds `communication_tables` and `offline_download`
when the mask file declares the resources `GroupAddressTable`,
`GroupAssociationTable` and `GroupObjectTable` and a table formatter exists
for them. Only 0705 keeps `table_allocations` (MCB evidence).
`inventory.py` registers all nine families explicitly. These modules are
the shipped base with master data 23/198.

`master_update.py` adopts newer master data from a `.knxprod` under the
ETS rule: same schema, higher `MasterData` version and at least one
changed or new mask. `master_store.py` stores them versioned in the store
`catalog/` (default next to `projects/`, otherwise `KNXPLAIN_CATALOG`).
`registry.py` supplies the active definition set to the catalog and the application.
Without an active stored version, the base modules apply. Changed and new masks
stay without capabilities until `cli.py review MV-XXXX --accept` releases them.
The catalog reports removed masks with the version since which they are missing.
Only `cli.py update` adopts master data, never automatically. An update that
removes masks requires `--allow-removed`.

Each family has its own `reader.py`. The application families define
state interpretation and allowed parameter range types in `configuration.py`.
Absolute MCB/table rules are additionally in `system7/layout.py` and `table_capture.py`.

Besides the mask, System 300 needs `MgmtDescriptor01` for the two extended
definitions. The catalog treats these as variants, not as contradictory
definitions of the same mask. Without a read descriptor, only the base
definition is used. `resolve_live_profile` then reads PID 72 with ten bytes.
An unknown descriptor ends the selection before the application requests.
Type-related properties are resolved via IO_LIST.

`devices/reader.py` reads the descriptor and delegates after the selection.
Direct reader callers with an integer mask also resolve a necessary live
descriptor variant. Already resolved profiles keep their concrete catalog origin.
`masks/access.py` offers the shared KNX read primitives, including
router memory and limited extended memory access. `resources.py`
implements only the KNX address spaces selected by a family.
There is no general reading loop over all mask resources.
`masks/router_state.py` reads the forwarding state of a router read-only. For each declared
resource (`MainLcConfig`, `SubLcConfig`, `MainLcGrpConfig`, `SubLcGrpConfig`, `CouplServControl`)
it returns raw bytes and status (`gelesen`, `nicht lesbar`, `nicht deklariert`), and the filter table via `read_filter`.
The bit meaning of `Lc_12` is not evidenced, `decoded` stays empty. `forwarding_effect`
therefore reports "effect unclear" as long as no decoded value exists.
`devices/table_data.py` holds raw bytes together with the chosen table layout. The
program identity is read at the object of the ApplicationId mask resource.
Without this resource, only the explicitly evidenced indexes of the implemented
schema apply. There is no blanket search through eight objects anymore.

The registry supplies the active master data for live reads and programming.
The product archive supplies its application and load procedure. Product master
data is compared with the registry and reported as `product_deviations`.
New family procedures require a resource description that is compared against
the checked definition. Foreign or incomplete descriptions receive no additional
capabilities. New masks receive no capabilities merely through the same ManagementModel.
`configuration/reader.py` reads every family completely in the same way
and checks identity, tables and state before and after reading. Every
property read of the reader runs through `configuration/object_resolution.py`
(`ObjectResolver`). The family names the procedure in its `configuration.py`
as `OBJECT_RESOLUTION` or derives it with `object_resolution(app)`.
`io_list` (System B, System 300 property format) looks up the type of the
profile reference in the IO list. `object_type` (System 7, System 2) checks PID 1
at the reference. `fixed` (System 300 memory format) reads at the reference.
Every record of the reading names `object_reference` and the read
runtime index `object_index`. The reading stores `object_resolution` and
`io_list` or `object_types`. `downloads/evidence.py`
(`require_object_resolution`) checks these fields. Image and consuming code
work with the reference. The adapters write only with the same object list.
Family rules
(`verify_live`, `capture_group_objects`, state resource) are in
`devices/masks/<family>/configuration.py`. `configuration/state_evidence.py`
selects the state evidence by the mask feature `PropertyMappedLsms`: PID 5 of the
application object or the family resource (BCU1 Run Control, 0700/0701
`ApplicationLoadStatus`). `configuration/communication_capture.py` reads for
memory formats the table code segments of the product file as `table_segments`
and for System 1/2 the segment with the pointer byte 0x111. The object table is
in the code segment of `ComObjectTable` or, for System B and System 300 (property
variant), in `group_object_table`. BCU2 with simple management is rejected with a
stated reason. General parameter decoding and KNX transport stay in their
subject packages.

IoT readers need `get_resource(path, accept=50)` of an explicitly bound
CoAP connection, with `(content_format, payload)` as the response. For tables,
CoRE link collections with `accept=40` are read first, then only their
local child resources as JSON. Foreign, duplicate and invalid links
are rejected. Count and data volume are limited. The classic
KNXnet/IP connection does not offer this. There is no fallback to DMP, no
automatically opened endpoint and no key query. JSON is the currently
implemented IoT representation type. CBOR and an automatic IoT connection
are therefore not claimed.
`configuration/layout.py` now contains only the shared CRC check
for an explicitly given binding.

## Library code and tools

`downloads/load_rules.py` contains rules for processing the ETS load instructions
that are used in production. These rules are part of the compiler.
`products.application.management_model` reads the ETS mask family.
`downloads/mask_features.py` reads the features of the load plan from the mask file:
load state machines (`*LoadControl`), table storage and management style.
The style selects the mask procedure (`local1` simple, `local2` LSM). For BCU2 it
comes from the reading.
`downloads/execution_profile.py` checks the evidenced executor masks.
`programming/execution_policy.py` holds the separate hardware list.
`programming/execution_registry.py` assigns each management model its simulation,
its local job execution and its real execution (`execution_for`).
Models without an entry are rejected. `Bcu2` (System 2) has only a local
execution. It uses the System 7 execution with property load control. `Bcu1`
(System 1) also has only a local execution. It uses the System 7 execution
without load state machines and without interface objects. `PropertyBased` (System 300) has
only a local execution with product procedure and PID 5 load control. `downloads/targets.lsm_locations`
maps its image state machines to device objects through `ImgLocation` and `Location` of the mask.
Objects in the address space `Property` have their type as reference. These
references from resources (`targets.resource_objects`) concern only masks without indexed
interface objects: `0300` with both descriptors and the routers `0912` and `091A`. The
simulation profiles are the masks with `offline_download` and a registered model.
Each execution compares the fresh reading itself (`snapshot_regions`,
`check_group_objects`). `configuration/captured_regions.py` combines the memory regions.
The [load compiler](downloads/compiler.md#mask-selection) documents selection and limits.
The commands in the `cli/` packages use these library functions.
`downloads/resources.py` binds memory regions and write masks and plans
limited memory transfers. `downloads/engine.py` runs them, including
masked comparisons, progress context and interruptible recipe pauses.
The System 7 absolute path, relative transfers and suitable fixed data properties use
the same mask preservation. `property_transfers.py` plans whole property elements.
`targets.py` resolves object type and occurrence. `runtime_image.py` binds later
payload data to earlier read operations. `modules.py`, `sessions.py` and
`error_policy.py` handle instance shifts, session sections and clearly
classified errors. `contracts.py` prepares operational cases.
`differential.py` binds immutable offline difference states to device,
product, capture and session.

`configuration/project_image.py` creates its own product/project image without a
synthetic reading. `archive.py` checks its separate archive contract.
`calculations.py` carries a parameter change through the product formulas into dependent
memory values. `fixups.py` binds evidenced mask entries.

Implementation entry points for `ParameterCalculation`, activation and reconciliation:

- `calculation_rules.py` reads the rules of a product and checks results against the parameter type.
- `script_engine.py` runs a formula. V8 runs for this in `formula_worker.py`, a separate
  process with a time limit and a hard memory limit.
- `formula_dependencies.py` reads from the formula text which inputs each output reads.
- `derivation.py` derives storage-less values from read values during decoding.
- `selector_evidence.py` ([Derive memoryless selectors from communication object evidence](../specs/design/ADR-006-memoryless-selectors-object-evidence.md)) finds selection parameters
  without storage that a link via object size and descriptor proves. It also finds switches without
  effect on the device. `decoding.py` inserts evidenced values and derives again. Each
  row names the origin of its value in `value_source`: `device`, `derived`, `manufacturer_default`,
  `no_device_effect` or `inactive`.
- `inactive_evidence.py` ([Use explained invalid memory values as evidence of inactive parameters](../specs/design/ADR-005-inactive-parameters-memory-evidence.md)) proves inactive
  memory parameters from invalid read values whose bits the background or a validly read neighbor explains.
  `activation_resolution.resolve_activation(..., inactive=...)` uses this to narrow down selection parameters together with the
  object evidence. `object_activation.relevant_nodes` limits the search per group to
  its own program parts.
- The application reads only image format 11 (`IMAGE_VERSION`). `object_activation.py` distinguishes
certain, possible and inactive objects. `activation_resolution.py` resolves the
activation from the device side: memory values, link evidence,
manufacturer defaults and conflicts (decision K4 in
[Communication tables](configuration/communication-tables.md)). `reading_reconcile.py` is the
shared step after every stored reading: objects, links
and flags of the project device follow the device (`captured_object_flags` in
`tables.py` reads the flags from the object table of the reading. An object with a first
link gets its project flags in `configuration/service.py` into the
table configuration. `communication` is a project value for unlinked objects
as long as the mask resets them). The drafts
follow the same reading: `ConfigurationDraft.rebase` removes fulfilled
parameter values, keeps open ones against the new reading and rebinds the
fingerprint (`reading_sha256` in the draft). `DraftStore.rebase` removes
fulfilled group addresses and links from plans. A device reading can create a
group address with the placeholder name "Unnamed x/y/z" ("Unbenannt x/y/z" in German).
If the project holds a group address only with this placeholder, the
plan overwrites name and type (`changes.py`). Both report notes in the language of KNXplain via `take_notes`. `communication_tables.py` builds the
mask-neutral table model after ETS: group objects, group addresses and
associations from project and product. `object_size.py` supplies size code,
priority and packed flags of an object. `table_formats/` contains one class per
ETS formatter (`system1.py`, `system2.py` with System300Legacy,
`system7.py`, `system_b.py`, `system300.py`). `table_formats/router.py` is not a
formatter of this family. It models the router filter table (bit field of the
group addresses below a coupler, `GroupFilterTableUse` rule) offline only.
It shares the bit logic with `devices/masks/filter_table.py`.
`formatter_for` selects them by
management model and table flavors of the mask file. `tables.py` reads the
read tables with the formatter and writes flags, links and activation of the
project into the image
([Communication tables](configuration/communication-tables.md#implementation-in-knxplain)).
[`scripts/`](../../scripts/README.md) contains developer and
diagnostic tools grouped by purpose. The application imports no code from there.
The directories `tests/`, `docs/` and local project data are separate from the application package.

Cross references between subject areas use full package imports, for example
`from knxplain.projects.model import ProjectModel`. Package initializations run
no services and contain no old import forwards.

## Start and verification

Follow [local development and checks](development.md) for setup
and the test commands.

## Docs and tests follow the packages

Place an implementation test under `tests/<package>/`. Use
`tests/web/` for HTTP contracts and route behavior, and `tests/js/` for JavaScript view models.
Build the data of a test in memory or in `tmp_path`.

Use [web interface development](web/README.md) for browser architecture
and translations. Keep current contracts under `docs/developer/` and
decision records and research under [`docs/specs/`](../specs/README.md).

## DPT reference data

`devices/datapoint_catalog.py` loads the versioned reference catalog and separates
standard entries from support by library codecs. Original PDF and
JSON are shared package resources in `devices/data/`. The web API and
the DPT references of the interface use the same data. Project files
contain no redundant catalog copies.

[Source scope, table check and known limits](projects/datapoint-catalog.md)
describe the fixed PDF output and the distinction from actual
value encoding. `scripts/offline/review_datapoint_pdf.py` creates only
local review sets. The application imports nothing from it.

The object and device API responses return copies of the stored communication flags.
See the [flag editing endpoint](web/contracts.md#device-communication-flags)
for the request and validation rules.
`projects/object_flags.py` checks local changes including baseline
and object membership. `reconcile_flag_changes` sets after a reading the
baseline of open flag changes to the device values and removes fulfilled
changes. Flag changes that cannot be transferred block the
load image creation in `configuration/service.py`. They do not grant a device release.
