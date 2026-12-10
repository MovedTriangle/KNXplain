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
own job (see [Couplers and IP routers](#couplers-and-ip-routers)).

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
