# Serial address commissioning reference

[Developer documentation](../README.md) · [Address assignment in the browser](../../user/commissioning/serial-address.md)

`commissioning/serial.py` implements serial-number addressing.
`commissioning/service.py` coordinates review, execution and recovery.
`commissioning/project_update.py` publishes a verified address to the
project. Address assignment and parameter programming use separate jobs.

## Sources and evidenced scope

The [KNX Association](https://support.knx.org/hc/en-us/articles/360007474340-Download-functions)
describes address assignment without a programming button for devices that support the
serial number function. The local XKNX implementation used
assigns `NM_IndividualAddress_SerialNumber_Write` to the Management Procedures
03.05.02, v02.01.02, §2.5. This section assignment comes from XKNX, not
from a complete edition of the standard checked again here.
[XKNX source code](https://github.com/XKNX/xknx/blob/main/xknx/management/procedures/network/nm_individual_address_serial_number_write.py)
sends `IndividualAddressSerialWrite` and then reads the address by serial number.
The local codec encodes six serial number bytes, two address bytes and four
zero bytes in the reserved part. Tests check this actual byte sequence.

KNXplain uses the existing XKNX tunnel for this broadcast service.
The separate, archive-bound downloader tunnel stays unchanged. Its
write locks are not bypassed for address assignment. The new job requires
its own specific release. The serial number read service of the real MDT device
is evidenced. On 11 December 2026 the address write service also ran on hardware through the web view: MDT
SCN-BWM55.02, serial number `00837B821459`, `1.1.10` → `1.1.250` (job `780ad04f`) and back (job `257d32fd`). Both
jobs ended `verified`, and the device answered under the new address with the same serial number, mask and
application.

## Flow and limits of the first profile

1. Create an offline preview with permanent device identifier, serial number, previous address, target address, mask,
   application, gateway and expected tunnel address. SHA-256 binds
   the specific release to exactly these fields. The hash is not an authentication token.
2. Before a real start, check server process and bus access. During
   commissioning, no other tool is allowed to assign addresses. The CLI shares
   the exclusive lock with the production reader. Other KNX programs do
   not take part in this lock automatically.
3. Compare the actual tunnel address with the job. The known
   device address is checked several times via PID11, mask, application and all matching
   SerialRead response sources. Historical project values alone are not sufficient.
4. For a different target, check its occupancy with a management query.
   A connection refusal counts as occupied. Any other network error
   is not treated as a free address. A timeout is only an observed
   non-response finding and not a provable global reservation of the address.
5. Check the identity under the previous address again after the occupancy check.
   Log the possible delivery state synchronously with fsync before the
   single application-side write job is sent.
6. Then check the same serial number, mask and application under the target address
   again, directly and by SerialRead. Only then is the status `verified`.

If previous and desired address are identical, `already_at_target` applies:
identity check only, no write telegram and no evidence of write capability.
The first profile supports ordinary devices on the same KNX line whose
current address and application are known. It is not a general flow for
unaddressed devices without an application, couplers, line changes or Secure
Commissioning. It writes neither programming mode nor application or parameters
and triggers no additional restart. Couplers and IP routers have their
own job (see [Couplers and IP routers](#couplers-and-ip-routers)). Factory-new
devices have their own plan (see [Factory-new devices](#factory-new-devices)).

After sending starts, timeout, abort, contradictory readback or journal error
lead to `delivery_unknown`. No automatic retry and no rollback. A started job object
cannot run again. The CLI refuses to reuse an existing journal folder.
After such an error, the real assignment must be investigated before a new job.

## Operation and current state

By default, only a preview runs, without a socket:

```sh
PYTHONPATH=src .venv/bin/python -m knxplain.commissioning.cli \
  --project "$PROJECT_FILE" \
  --device-id "$DEVICE_ID" --target 1.1.10 \
  --gateway "$GATEWAY" --local-address "$TUNNEL_ADDRESS"
```

`--local-address` must contain the actually assigned tunnel address for a later real execution.
With `--simulate --output <neuer-Ordner>`, a fully socket-free model runs.
The virtual target address 1.1.250 in the evidence is not a selected or released
real target address. Use `--execute --approve-plan <Vorschau-Hash>` only
after specific user approval of the real job. Default values
do not enable execution. The excluded house devices stay marked in the project. The reserved
house addresses are additionally rejected as target.

The web interface and CLI use the shared address assignment flow
(`POST /api/devices/{id}/individual-address/preview` and `/execute`). The default is
a virtual check. Real mode is available only with a connected UDP bus.
Previews are valid for five minutes, carry a single-use server token
and need the explicit confirmation of the displayed job. Serial number,
addresses, gateway and tunnel address are bound. A reconnect discards an
old preview. This is also true for an unchanged tunnel address. Changes to project,
drafts or the active capture require a new check. A simulated
job cannot later become a real job or a project update.

Web and real CLI entry use the same coordinator. Only after a
confirmed address change is `individual_address` updated. Permanent
device and object identifiers as well as room, group and topology references are
preserved. Link drafts keep their object references. Historical
identity queries are preserved. New identity and address evidence are stored in the
project device. A target address already occupied in the project blocks
the job before writing. For the real CLI execution, stop the web server beforehand.
Two independently loaded project models must not edit in parallel.

Original captures keep the actually measured address and stay under
their stable profile name. If the address changes, they are neither renamed nor reissued as a new
capture with changed content. An existing parameter draft
stays under the same device identifier and receives `readdress_pending`. Its values
and download options are preserved, but are initially not an active proposal.
The interface displays these intents. Saving and image export are blocked meanwhile.
Rereading in the web interface checks the serial number before and after the
memory capture. Only a complete decodable new capture and successful
validation of the preserved values produce a new fingerprint. Intents that are no longer
valid are kept for review instead of silently disappearing.

Project and draft files are applied through a prepared, hashed transaction
in `address-jobs/<id>`. Before-files, an additional project backup
and the normal history entry are preserved. Every file exchange is secured with
fsync. A process abort between two files is detectable through the durable
manifest. At the next start, a confirmed prepared update is completed
before the draft loaders. Foreign file contents are not overwritten.
An address evidence that was already fully applied must still be verifiable in the
project on resume. This is a resumable multi-file update, not a
claim of a single atomic file system operation across all files.

Unclear delivery blocks new jobs and project changes. "Clarify state and
complete project update" only reads: If the same serial number is
clearly confirmed under the target, the local update is completed. If it is
clearly at the original address, the project stays there. A
write job is never repeated in the process. Fully prepared local
updates need no bus access on resume.

## Couplers and IP routers

A coupler without application is an
[identity device](../projects/project-format.md#identity-devices) in the project. A separate
job in `commissioning/coupler.py` changes its address. The job has its own plan with its own digest.
Old jobs for devices with an application keep their digests. The report carries
`plan_kind: "coupler"`.

These limits apply to the plan:

- The target is only a line coupler `a.l.0` with `a` and `l` from 1. A project device
  with serial number that was read via the same gateway must be on the line `a.l`.
  The exception is the rollback to the previous address of the same serial number.
- The tunnel addresses stay (`keep`) or move to the target line (`move`). Every
  target address must be free in the project and on the bus.
- If the KNXnet/IP description reports Secure services, the preview rejects the plan.
- The preview shows the forwarding and filter state of the router, the tunnel slots
  and the network effect. This includes the note that a Home Assistant tunnel drops.
  If the state is not readable or the slots are unknown, execution needs the
  assumption `router_state_unreadable` or `tunnel_slots_unknown` respectively.
- Filter table and router properties are never written. knxplain sends no
  restart and no programming mode.

For a third-party coupler, the serial number path on the TP always applies. For the gateway's own
tunnel, the local KNXnet/IP device management (`device_management`) or the
serial number path (`serial`) applies. After writing, the job waits for a new
tunnel connection. If all five evidence items
match in this new connection, `verified` applies:

1. The description reports the target router address and the serial number of the plan.
2. The local device management reads the target router address.
3. The tunnel address of the new connection is the planned one.
4. The bus identity or a serial number response comes from the target address.
5. The passive observation of the group telegrams shows no loss compared to the baseline.

Otherwise the status is `written_pending_restart`, `forwarding_regression` or
`delivery_unknown`. For `written_pending_restart`, the user restarts the device by hand,
after which `recover` clarifies the state read-only. For `forwarding_regression`, the
service offers a rollback. The rollback is a new plan with its own release. The service
never runs it itself.

The web API uses the same routes as above. `preview` additionally takes `tunnel_strategy`
(`keep`, `move`) and `path` (`auto`, `serial`, `device_management`). A real preview reads
description, local device management and router state under the bus lock. `execute` takes
the assumptions in `accept`. Without a required assumption, the route answers with 409.
`POST /api/address-commissioning/{job_id}/rollback-preview` shows the rollback.

The CLI plans a coupler only from the project data. It reads no bus and
therefore shows only preview and simulation. A real job and the rollback run only through
the web service:

```sh
PYTHONPATH=src .venv/bin/python -m knxplain.commissioning.cli \
  --project "$PROJECT_FILE" \
  --device-id "$DEVICE_ID" --target 1.1.0 --tunnel-strategy move
```

`--simulate --output <neuer-Ordner>` needs every required assumption as `--accept NAME`.
`--rollback-of <Auftrag>` shows the rollback of a job from `address-jobs/`.

## Factory-new devices

A factory-new device has the individual address `15.15.255` and no application.
`commissioning/new_devices.py` and `commissioning/new_device_button.py` give it an
address in the line of the tunnel. Two paths exist side by side: by serial number
(`new_by_serial`) and by programming button (`new_by_button`). The design is in
[the spec](../../ai/specs/2026-12-11-neue-geraete-adressieren-design.md).

Both paths use the plan `NewDevicePlan` with `plan_kind: "new_device"` and the
review, journal and lock flow of the facade `AddressCommissioning`. They change no
project data. After the address change, the user finds the device with the bus
search and adopts it. For this reason a new-device job has no local basis, no
`source.json` and no publication. A `verified` new-device job is closed and does
not count as an open job.

These rules apply to both paths:

- The target address must be in the line of the tunnel address. A line coupler
  filters unicast frames to `15.15.255`, so a new device is reachable only in the
  line of the gateway.
- The target must differ from the tunnel address and from the current address. No
  project device can use it. On the bus, a refused connection counts as occupied.
- `target_address` of `POST /api/new-devices/preview` is optional. Without it,
  `prepare_new_device` takes the lowest device number (1 to 254) of the tunnel line
  that no project device and not the tunnel uses. A simulation takes the line with
  the most project devices, or `1.1`. The approval digest contains the chosen target.
  An address that is used only on the bus is found by the occupancy check of the job.
  Then the job writes nothing.
- A project device is never the source of a new-device job. The preview refuses a
  current address or a serial number of a project device. Such a device keeps its own
  address job with mask and program check.
- The serial path starts only at `15.15.255`.
- After the send starts, a timeout, an abort, a contradictory readback or a journal
  error gives `delivery_unknown`. There is no automatic retry and no rollback.
- `recover` only reads. It never writes, never restarts and never publishes.
- knxplain never switches programming mode on remotely.

These limits are open:

- Secure devices: before the write, no unicast read identifies a single new device
  (corrections C1 and C2). knxplain therefore cannot refuse a KNX Data Secure device
  before the write. The job does not check for Secure after the write either.
- Line: both address writes are broadcasts, and couplers forward broadcasts. If the
  serial number or the pressed button belongs to a device in another line, that device
  gets an address in the tunnel line. The readback at the target then fails, and the
  job ends `delivery_unknown`.

### Query at 15.15.255

`query_factory_address` sends only read requests. It reads the mask, the program
(when the mask has a program identity) and the serial number twice. Then it collects
every reply to `IndividualAddressSerialRead` for 3 seconds. The result has the state
`none`, `single` or `ambiguous`:

| State | Condition |
| --- | --- |
| `none` | No device answers at `15.15.255`. |
| `single` | The serial number is stable, and only `15.15.255` answers the serial read with this serial number. Repeated identical replies count as one device. |
| `ambiguous` | Two different serial numbers, a reply from another address, no reply to the serial read, or an invalid serial number. `reason` names the cause. |

A unicast request to `15.15.255` reaches every factory-new device in the line. With
several new devices, the replies of the unicast reads are not unique. For this reason
the query is a suggestion only. The serial path checks the serial read again.

### Serial path

1. `IndividualAddressSerialRead` with the planned serial number: every reply must
   come from the current address and carry this serial number. This is the only
   identity check before the write.
2. The target address is free.
3. The journal saves `delivery_unknown` with fsync.
4. `IndividualAddressSerialWrite` is sent once.
5. At the target, `read_new_device_identity` reads the mask, the program and the
   serial number twice, and runs the serial read. The same serial number must answer
   only from the target. Then the status is `verified`.

The serial path never sends a restart.

### Button path

The detection runs before the preview. `detect_programming_mode` sends
`IndividualAddressRead` rounds of 3 seconds for at most `BUTTON_WINDOW_SECONDS` (60).
It counts every reply, not every address, because two factory-new devices answer
from the same address. The state is `single`, `multiple` or `none`. The preview binds
the approval to the detected address.

1. One read round: exactly one reply, from the detected address. Otherwise the job
   writes nothing and ends `rejected`.
2. The target address is free.
3. The journal saves `delivery_unknown` with fsync.
4. `IndividualAddressWrite` is sent once.
5. At the target, the identity read gives the serial number and the mask. The report
   stores both.
6. One read round: exactly one reply, from the target address. Otherwise two devices
   can have the target address, and the status is `delivery_unknown` without a restart.
7. Basic restart (`dm_restart_r_co`) at the target.
8. The device answers at the target, and one read round finds no device in programming
   mode. Then the status is `verified`.

If step 7 or 8 fails, the status is `verified_programming_mode_open` with
`verified: true`. This also applies to a timeout after step 6. The address is correct.
The user presses the button to end programming mode. This status is not an open job.

`recover` of a button job reads at the target. If the identity is correct, the status
is `verified`, or `verified_programming_mode_open` when a device is still in programming
mode. If the target does not answer and exactly one device is in programming mode at
the old address, the status is `confirmed_at_original_address`. Otherwise the job stays
`delivery_unknown`.

### Web API

| Route | Effect |
| --- | --- |
| `POST /api/new-devices/factory-query` | Result of `query_factory_address`. Read-only. |
| `POST /api/new-devices/programming-mode` | Result of `detect_programming_mode`. Read-only, up to 60 seconds. |
| `POST /api/new-devices/preview` | Preview with `method` (`serial`, `button`), `target_address`, `mode`, `serial_number` or `detected_address`. |
| `POST /api/new-devices/execute` | Runs the reviewed job. Same body and same 409 texts as the device route. |

Recovery uses `POST /api/address-commissioning/{job_id}/recover`. All four routes refuse
requests from another website with 403. If a device job is open, they answer 409. Without
a bus connection, the two queries and a real preview answer 409. The two queries use the
shared bus lock and the exclusive bus. If the bus is busy, they answer 409 before they
send a telegram.

### Browser interface

The v2 interface has the card "Address a factory-new device" in step 1 of the bus scan
screen (S9, route `#/scan`). The view is `frontend/screens/scan/new-device.js`. The pure
logic is `frontend/screens/scan/new-device-logic.js`. The card has no Node test.

- The screen builds the card once, outside the redrawn step content. Inputs, the
  preview and a running job survive the polling of the scan.
- Three ways: the query at `15.15.255` and the typed serial number both send
  `method: "serial"`. The button detection sends `method: "button"` with
  `detected_address`. The serial number goes out in the canonical form of
  `serial_hex`: 12 lowercase hex characters. All zero and all `FF` are refused.
- The run mode comes from `GET /api/address-commissioning` (`real_available`,
  `simulation_available`). No mode is preselected. A mode that the server does not offer
  is disabled with a visible reason.
- The interface does not check the line or the tunnel address. The server checks them,
  and its message is shown word for word in the card.
- Execute sends `review_token`, `approval_digest`, `confirmed: true` and `accept: []`.
  The approval checkbox must be ticked. The interface drops the preview before the call.
  After every execute, success or failure, a new preview is needed. Any change of an
  input also drops the preview.
- A failed execute answers 409 with a text. The interface then reads the capabilities
  once. If `pending_jobs` holds a `delivery_unknown` job with the same target, the card
  shows the unknown state and the button "Clarify the state by reading". The button
  calls the recovery route for this job. A report with `delivery_unknown` and a
  `job_id` shows the same button. The v2 job list does not list address jobs.
- After `verified` or `verified_programming_mode_open` of a real job, the button "Use
  line … in the scan settings" writes the line of the target into the scan settings. It
  does not start a search.
- The leave guard of the screen asks while a preview is open or a job runs. The question
  of the scan run comes first.
- Progress goes to one live region (`aria-live="polite"`) that stays the same node.
  Server errors also stay visible in the card.

No hardware run exists yet. The open checks are in [Supported operations and
limits](../status.md#address-assignment-for-factory-new-devices).
