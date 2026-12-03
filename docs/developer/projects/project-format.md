# The project format

KNXplain stores each project in its own folder. The `project.json` file
contains devices, rooms, group addresses, and links. The loader and
validator are in `projects/format.py`, with persistence in `projects/storage.py`.

The current format is **version 6**:

```json
{"format": "knxplain-project", "schema_version": 6}
```

The [JSON schema](project-format.schema.json) describes the complete structure.
A small [example project](project-example/project.json) with its device profile can be opened directly.

## Functional groups

`projects/function_groups.py` manages the functional groups shown under
**Project → Trades** (`#trades`), such as **Lighting → Switching, Dimming, Status**. A group describes
only the functional part of group addressing. This part is the main group.
Its entries each consist of a name and a datapoint type. Rooms, floors,
devices, communication objects, and concrete consumers are not part of these
definitions. Creating, editing, and deleting such groups does not create or
change any group addresses. It also does not change any device or room links.

The optional field `function_groups` contains groups under their UUID of
32 lowercase hex characters. Each entry has:

| Field | Meaning |
| --- | --- |
| `id`, `name` | Permanent group identifier and display name, for example Lighting |
| `main_group` | Unique main group number within `0–31` |
| `entries` | List of several entries, each with a permanent UUID `id`, a `name`, and a known DPT `dpt` |

Several name/DPT rows are saved together in one local project change with
backup and history. The application checks names and DPTs. It rejects duplicate
main group numbers and duplicate entry identifiers. If the editing basis is
outdated, a conflict occurs. The application does not overwrite changes made in the meantime.

If `function_groups` is missing or `null`, the application uses the
predefined groups when it reads. It does not write them into an existing
project. An explicitly saved `{}` means an intentionally empty catalog.
New projects explicitly receive the predefined groups.
This additive extension stays in project format 6.

Under **Links**, the **Function** dropdown filters by the main group
of the selected functional group. A selection of Lighting with main group `1`
therefore shows all addresses `1/.../...`. This includes manually created and
pending addresses. The filtering does not depend on room, DPT, or ownership by
a concrete consumer unit.

| API | Purpose |
| --- | --- |
| `GET /api/function-groups` | Effective catalog with predefined or explicitly saved groups |
| `POST /api/function-groups` | Create a functional group with several name/DPT entries |
| `PATCH /api/function-groups/{id}` | Change the group and its entries together, based on the checked group state |
| `DELETE /api/function-groups/{id}` | Remove only the functional definition. Existing addresses and links remain |

`GET` returns a `fingerprint` for each group. `PATCH` and `DELETE` send it
back as `expected`. Create and edit use `name`, `main_group`, and
`entries`. For new rows, the UUID can be missing. The application then generates it.
When you edit, send the UUIDs of existing rows along.

## Room templates

A room template is defined once and applied to many rooms. An example is
"Standard room" with ceiling light, dimmable light, blind, and heating.
The optional field `room_templates` contains the templates under their UUID of
32 lowercase hex characters:

| Field | Meaning |
| --- | --- |
| `id`, `name`, `version` | Identifier, name with 1 to 60 characters, version from 1 (every change raises it) |
| `functions` | At most 30 template functions |
| `retired` | Removed template functions, while a function unit still refers to them |
| `applications` | Index: function unit identifier → `room_id`, `template_function_id`, `overrides` |

A template function has `id` (UUID), `template_id` (function template such as
`switch`), `name`, optionally `trade`, and `dpts` (role →
datapoint type). A template contains **no communication objects**. The
address rule is the fixed scheme in the section below. It uses the trade, the floor or
area of the room, and the next free function block. A template knows no custom addresses.

Applying creates one function draft per room and template function. It uses the
normal planning (`plan_function`) with the objects of this room. A
preview with a token comes first (number of functions, addresses, conflicts).
The request gives the objects per room (`bindings`: room → template function → role →
objects).

If the objects are missing, **the preview suggests objects**. It selects free objects
(without group address, communication on) of the devices in the room or below it. It uses
the order of the matrix (location, device name, object number). The rules are:

- A command role gets the next matching receiving actuator channel.
- If a push button of the room is free, the command role also gets the next matching one as sender.
- A feedback role gets a sending actuator channel.
- If necessary, a mandatory feedback role gets a sensor (contact, detector).

Matching means: same or compatible datapoint type.
No object is used twice in one adoption. Objects that the request specifies
take precedence.

If no free object exists for a mandatory role, the preview
reports the conflict "<room>: no free objects for the role
'<role>' of the function '<name>'". It leaves this combination out. The remaining
rooms stay applicable. The same applies to planning errors (block full,
room without floor) and to objects specified twice.

The adoption suggests nothing. It links only the objects that are sent (the `bindings` of the preview).
It requires the token of exactly this set. The assignment of the senders to the
room push buttons is therefore only a suggestion. The view can change it before
"Adopt". Each preview or adoption allows at most 60 planned entries
(functions to add and to remove together). The reason is that every
plan checks the whole project (measured at about 32 ms per plan with 1000 objects).

Only rooms are selected (type Room, Corridor, or Stairway). The application rejects
an unknown identifier, a different area, or objects for rooms that are not selected.
It gives a text. If there is nothing to apply, the
adoption rejects and writes nothing.

The adoption first writes the entries in
`applications` into the project. Then it writes the plans into the draft. The function units
always decide what exists. Some entries have no function
unit. Examples: its draft was removed, or the adoption stopped in between.
At read time, the application ignores such entries. It removes them at the
next save of a template (self-healing).

When a template function is removed, the application writes the index entry before the draft.
If the draft fails or is discarded, the unit remains as a manual unit.
A new preview plans only the template functions that are still missing in the room.

The application derives deviations at read time. It compares exactly four fields
with the values that their template function creates for the room:

- the name
- the room (`room_id` compared with the room of the application)
- the effective datapoint types per role
- whether a role has its own address (`custom_address`)

The application does not compare the trade (`trade`). A changed
trade is not a deviation. Objects are not part of the template. Objects linked or
swapped later in the matrix or in the focus are not a deviation. `overrides` contains only explicitly
recorded deviations. The application reports the union of both (`name`,
`room`, `dpts`, `addresses`).

A template update transfers only added and removed template functions.
It uses the preview of the rooms of existing applications. New functions
are planned there as a draft. Two conditions must both be true before the application removes the function unit of a
removed function. The unit belongs to this template through `applications`.
The unit has no deviation. If not, the unit remains and the preview reports
"remains because of deviation". The application never removes manually created functions (without an entry in
`applications`).

**Limit:** The application does not transfer changed fields of an
existing template function (name, trade, datatypes) to
functions that already exist. After a name or datatype change,
they show a deviation. After a trade change, they do not. The
preview states this in `notes`. Deleting a template does not delete any
function units. They remain as their own functions.

Duplicating a function for other rooms uses the same preview. It uses a
single-element template made from the function. It takes over only its structure
(function template, name, trade, datapoint types, new address block in the
target room). It takes over **no linked objects**. The preview suggests the objects in the target room
as with applying (`bindings`: room → role → objects). It writes
no entry into `room_templates`.

| API | Purpose |
| --- | --- |
| `GET /api/room-templates` | Templates with number of applications, rooms, and deviations per function unit |
| `POST /api/room-templates` | Create a template |
| `PATCH /api/room-templates/{id}` | Change a template with the loaded `version`. The response names the rooms of existing applications |
| `DELETE /api/room-templates/{id}` | Remove a template with `version`. Function units remain |
| `POST /api/room-templates/{id}/preview` | Preview with object suggestions for 1 to 200 rooms, at most 60 planned entries |
| `POST /api/draft/room-templates` | Adopt the checked preview with its `bindings` (`409` for a different state, `422` for nothing applicable) |
| `POST /api/functions/{id}/duplicate/preview` | Preview of a function for other rooms |
| `POST /api/draft/function-duplicates` | Adopt checked duplicates into the draft |

If `room_templates` is missing, the file stays unchanged when you open and save it.
This additive extension stays in project format 6.

## Test cases of the logic simulation

The optional field `test_cases` (version 6, like `function_groups` and `room_templates`) holds the test cases of the
logic simulation. It stores them under their identifier (32 lowercase hex characters, chosen by the caller).
A case has these parts:

- `name` (1 to 80 characters)
- `stimulus` (`sender_object_id` and `value`, at most 40 characters)
- 1 to 50 `expect` entries (`object_id`, `value`: this object is expected to react with this value)

The maximum is 200 cases. Objects are stored under their
permanent object identifier. At save time, the application does not check them against the project.
A case whose object is gone stays saved. At run time, it reports a deviation with the reason.
If the field is missing or empty, the application does not write it (the file stays as it was).
The routes are described in
[Web contracts](../web/contracts.md). The field changes only the project file, never a device.

## Automatic group address assignment

`addressing` stores the fixed scheme `trade-area-function`, version `1`:
**trade / floor or area / address block per function unit**. There is no
choice between competing schemes. The schema version is independent of
the project format version.

| Main group | Trade |
| --- | --- |
| 0 | System-wide functions |
| 1 | Lighting |
| 2 | Shading |
| 3 | Heating and climate |
| 4 | Sockets and switched loads |
| 5 | Contacts and signals |
| 6 | Weather |
| 7 | Energy |
| 8 | Scenes |
| 9 | Ventilation |
| 10 | Indoor air quality |
| 11 | Fault and alarm message |

These are the defaults of the functional groups (trades, `function_groups`). The
trades of the project are the main groups from 0 to 31 that are defined
there. Each of them is available for every function type. A renamed trade
appears everywhere with its new name. The application uses the number as the main group
of the group address. During planning, the application rejects a function with a trade that does not exist in the project.
If you later remove the definition of a trade,
the functions with this number stay valid and editable.

`addressing.areas` assigns the identifier of a floor or building part to a
middle group `0–6`. Each entry has `space_id` and `middle`. The assignment
is the same for all trades. It depends neither on the display name nor on
the sort order. Middle group `7` contains cross-area functions of the
respective trade. Subgroups `0–9` stay reserved for central functions of the area.
Automatically assigned consumer blocks lie completely within
`10–249`. The application does not assign `250–255` automatically, because no complete
block of ten fits there. The manual assignment described below can use these
addresses.

`function_units` internally contains the consumer units and their
block reservations under their permanent UUID of 32 lowercase hex characters.
A unit is, for example, "Living room ceiling light". It does not depend on the
installation location of its actuator. It is separate from the functional definitions under
`function_groups`. The consumer room determines the floor or
the area. An actuator in the switch cabinet can serve several floors.

| Field of a consumer unit | Meaning |
| --- | --- |
| `id`, `name` | Permanent identifier and display name |
| `template_id`, `template_version` | Function template used and its version |
| `trade` | Main group number of the trade |
| `room_id`, `area_id`, `scope` | Consumer room, assigned area, and scope (`area` or `central`) |
| `origin` | `planned` (default, also used for a missing field) or `adopted` |
| `base`, `size` | Start of the subgroups and fully reserved block size, both `null` for `origin: "adopted"` |
| `roles` | Role identifier → group address `address`, full object identifiers `objects`, optional datapoint type `dpt`, and flag `custom_address` |

An adopted function (`origin: "adopted"`) owns addresses that KNXplain found in the
devices. It has no block and no address area (`area_id` is `null`). It optionally has no room.
Every role has `custom_address: true`. Its addresses count as occupied,
but they reserve nothing. Editing changes only name and room. Removing releases only
the assignment. The group addresses and links remain.

Each block contains **at least ten addresses**. Larger blocks contain a multiple
of ten. Switching and dimming reserve ten each. Shading and heating reserve
twenty addresses each. Only used roles create group addresses.
Unused positions stay reserved within the block. A trade/area
therefore has at most 24 blocks of ten. A block of twenty needs two of them.
A full area leads to a capacity message. It never leads to a silent
assignment on another floor or main group.

The templates define roles, positions, and preset datapoint types. Equal
datapoint types do not determine roles. Switching, status, and lock can have
the same main type. The user explicitly assigns communication objects to the
roles. Unclear assignments stay visible. `roles.<role>.dpt` is
a known main type and subtype from the datapoint catalog. For `null` or a
missing field, the template applies. A deviating type must match the assigned
communication objects. `custom_address` is `false` by default. It
marks a role address that deviates from the intended block position.

The application handles consumer unit, reservation, group addresses, and links together
as a local draft. The preview changes neither the project nor devices.
You must renew an outdated preview before you add it. Changes,
undo, and reload also check reservations and function references.

### Manual addresses and confirmed reservation exceptions

You can set a new group address explicitly by hand. This is also possible for
communication objects that already have other links.
Canonical three-level addresses within `0–31/0–7/0–255` are allowed, without
leading zeros. `0/0/0` is excluded. A new address must be free in the effective
project state including all drafts. A group address that already exists
is occupied even without participants. The application does not overwrite it.
When you edit, you can keep the unchanged previous role address.

A selected free address can lie in a reserved function block
or in the central area `0–9`. Then the preview shows the owner and the limits
of the reservation. For a manual change, even a free slot in the own existing function block
is an exception. Before the adoption, you must acknowledge each
warning explicitly with its checkbox.
The server rejects the adoption without the matching warning identifiers in
`confirmed_reservations`. The server repeats the test under the editing lock
against the current project state. A changed owner or a
changed occupancy requires a new preview.

The group address holds an acknowledged exception in the typed optional
field `reservation_override`. Its value is the UUID of the reserving
consumer unit. For central reservations, its value is `central:<main group>/<middle group>`.
Without an exception, the field is missing or `null`. The exception does not shrink
a block. It does not cancel the other reservations of the block. If the reserving
consumer unit is removed, the acknowledged foreign group addresses are kept. The
automatic assignment still takes these occupied addresses into account. An
affected block of ten is therefore not completely free.

### Create consumer with address block

The action **Create consumer with address block** under **Links** plans
a concrete consumer with template, consumer room, and object assignments.
It creates the address set of the consumer only after a preview. The address set includes a reservation of at least ten addresses.
It is created as a local draft. This is not the creation of a
functional group on the Functions page.

The internal consumer jobs and their editing API still receive
UUID, block start, and block size. Editing a draft replaces its
previous job with the same draft identifier. For saved units,
the application creates a local project change with backup and history. It reports drafts that no longer match
during the following reconciliation.

| API | Purpose |
| --- | --- |
| `GET /api/functions/catalog`, `GET /api/functions` | Internal consumer templates and effective consumer units including drafts |
| `POST /api/functions/preview`, `POST /api/draft/functions` | Suggest a consumer with address block and adopt it as a shared draft |
| `POST /api/functions/{id}/preview`, `PATCH /api/functions/{id}` | Check and adopt a change to an existing consumer unit |
| `GET /api/group-addresses?effective=true` | Group addresses including drafts for the link view |
| `POST /api/links/preview`, `POST /api/draft/links` | Suggest and queue an object link. With `custom_address`, explicitly create a free manual address |

Consumer suggestions support `addresses` and `dpts`. They assign
role identifiers to addresses and datapoint types. When you edit,
`name`, `addresses`, and `dpts` are the payload. For the adoption,
`preview_token` is added. If the user acknowledged reservations, `confirmed_reservations` is also added. Manual
single links use `custom_address`, optionally `dpt`, and the same
preview and acknowledgment fields. Without `custom_address`, the existing
flow for reusing an existing link is kept.

## Identifying and addressing devices

Each device gets a permanent UUID of 32 lowercase hex characters during import or creation.
The application uses this identifier as project key and for API calls.
Renaming, moving, and changing the individual address do not change it.

| Field | Meaning |
| --- | --- |
| Device key and `id` | The same permanent device identifier |
| `address` | Current KNX individual address, for example `1.1.10` |
| `profile_name` | Stable file name made from manufacturer, product, and device identifier |
| `name` | Freely editable display name |
| `links` | Group address links of the objects of this device, by local object key |
| `work_excluded` | `true` for a device that programming and address jobs exclude. A missing entry means `false` |
| `address_changes` | History of address changes by serial number. The entry is missing while there is none |

Manufacturer, product, order number, application, serial number, and the communication objects
of a device are not in the `project.json`. They are in the device profile.

An entry in `address_changes` holds `previous_address`, `address`, `serial_number`,
`approval_digest`, `simulated`, `serial_write_verified`, `verified_at`, and
`historical_reading_address`. A coupler additionally has `plan_kind: "coupler"`.
Entries without `plan_kind` come from devices with an application.

### Identity devices

An identity device is a device without an application. Examples are a line coupler or
an IP router with mask `0x091A`. Only mask, serial number, and address identify the device.
The profile has `product_source: "identity"` for it. The profile has no `application`
and no objects. `manufacturer_name` comes from the product data. If it is not there, it is
`M-<first four characters of the serial number>`. `hardware_name` is the name from the
KNXnet/IP description. If it is not there, it is `Koppler (Maske 0x....)`. `order_number` is empty.

| Fact in the profile | Meaning |
| --- | --- |
| `knx_serial_number`, `knx_identity` | Serial number and reading with `identity_kind: "serial_only"`, without program identifier |
| `knxnetip_description` | Only for the own gateway: the KNXnet/IP description that was read (address, serial number, services, secure details, tunnel slots). The description and the bus must report the same serial number under the same address. Only then does the application save it |
| `tunnel_addresses` | Only for the own gateway: the tunnel addresses in the order they were read. An approved address change with moved tunnel addresses writes the new values |

Configuration, programming, and downloads reject identity devices. Only the coupler address job
changes their address
([Address assignment by serial number](../commissioning/serial-address.md#couplers-and-ip-routers)).

A profile name looks, for example, like this:
`mdt_scn_bwm55_2917dbd20f7b5633ba519ca8077600e1`.
Manufacturer and product make it readable. The UUID makes it unique.
Once saved, the profile name is kept. Later text corrections do not change it.

The individual address is a changeable property for KNX access.
The application does not use it as device identifier, project reference, or file name.
Within a project, current individual addresses must be unique.

## Objects and links

The communication objects of a device are in the `objects` part of its profile. They
contain `number`, `text`, `function_text`, `dpts`, and `flags`. The application derives them from
the product data. Without a reading, the defaults of the product apply. With a reading,
the objects that its parameter values reliably activate apply. After every new reading,
the application reconciles the objects. Newly active objects are added without a link.
Objects that are no longer active are dropped. If such an object has a link or changed
flags, the application keeps it and reports it.

The `project.json` holds `links` per device: the group addresses of each linked object
under its local object key. A key such as `O-2_R-1` becomes the
full reference `<device identifier>/O-2_R-1` in the API. The object number is independent of it.
Different devices can use the same object number. If the profile has
no object for a key, the application shows the link as a placeholder object
"not in the device profile".
The order of the group address links is kept.
At load time, the application derives participant lists of the group addresses from them.
It does not additionally store them on disk.

Rooms (`spaces`), topology lines, and channel indices also refer to the
permanent device and object identifiers. When you remove a device,
the application removes these assignments with it. An address change does not alter them.

## Files in the project folder

```text
projects/<project>/
├── project.json
├── product-data/          # Original product databases (.knxprod)
├── device-profiles/       # Device profiles with the latest readings
├── device-readings/       # Capture log only, with each capture in history/
├── configuration-draft.json
├── draft.json
├── scan.json
├── discovery.json
└── backups/               # Earlier states of the current project version
```

The device profile `device-profiles/<profile_name>.json` is the only source for
the device data and the device state. It has the format `knxplain-device-profile`,
version 2, and contains three parts. The part `device` holds the details that identify the
device on the bus. These are manufacturer, product, order number, application,
table capacity, serial number, and the last observed identity. For an
identity device, `product_source`, `knxnetip_description`, and `tunnel_addresses`
are added (see [Identity devices](#identity-devices)). The part `reading` is the last raw reading with identity,
origin, timestamps, and read log. The part `derived` contains the values decoded
from it as a cache. Group addresses and links are not in the
profile. They stay in the `project.json`.

When a project is opened, the application connects each device of the `project.json` with
the details and objects from its profile. It checks each device on its own. A
faulty profile affects only its own device. A missing, damaged, or incomplete profile
never prevents opening. The device then appears with a notice
(`profile_problem`: `missing`, `corrupt`, or `incomplete`) and empty device details.
The application never saves the notices. Configuration, reading, and programming are locked for
this device. The rest of the project stays editable. The application never replaces a damaged
profile automatically. Only an explicit action replaces it, for example adopting
the device again. This action puts the damaged file into the log. A
profile that contains only the part `device` is valid. It belongs to a device that
has not been read yet.

If the basis is unchanged, the application reuses the part `derived`. Changes to the
product file, reading, or decoder lead to a rebuild from `reading`. Product texts
and selection options come from the product data. They are not in the profile.
The application reports a damaged profile and never silently replaces it. A profile
describes the possible use. It grants no write release.

Each reading is additionally in the log `device-readings/history/`. The file name
is the profile name plus timestamp. When a device state is replaced, the old
state stays in the log with the suffix `-previous-` and its checksum. Only
failed and superseded readings lie there next to the successful ones. The
application does not read the log. Only diagnostic tools read it. Historical measurement data
keep the KNX address that was actually read. After an address change, no
migration replaces a new reading. The application rejects an old state for the new KNX target.

The application searches product data exclusively in the folder `product-data/` of the opened
project. It no longer uses the former setting `product_directories` and the former
product path through `KNXPLAIN_PRODUCTS`.

## Metadata and extensions

`metadata` contains `name`, `created`, `modified`, `sources`, `history`, and `settings`.
The application saves timestamps in UTC. History entries have `at`, `action`, and
`detail`. The project name is also carried in `info.name`.

`settings.communication` describes the bus connection, for example
`{"type": "ip", "host": "10.10.1.61"}`. Without this entry, the application does not
establish a connection. The address is under `metadata.extensions.address`.

The import saves no ETS leftovers. These include project identifiers, tool versions, channels,
topology, ETS function assignments, room numbers, descriptions, and raw addresses. `info` contains only `name` and
`group_address_style`. The field `extensions` still exists on every entry as a mechanism for
unknown additional fields. The application writes it only with content.
Extensions cannot overwrite defined fields or identity references. The application rejects invalid
object references, duplicate addresses, and contradictory indices.

## Supported format

The application opens only version 6. Version 6 adds the typed
address areas, consumer units, and block reservations. The optional field
`function_groups` adds the functional definitions that are separate from them. The optional field `room_templates` adds the
room templates with their application index. Since version 5, the device details and the
communication objects of a device are only in the device profile. The application no longer saves the ETS leftovers from the import
(channel names, module details, object sizes, and similar). There are no old device routes
and no redirect from an individual address to a device identifier.
The application rejects older project and auxiliary formats without changing the source file.
