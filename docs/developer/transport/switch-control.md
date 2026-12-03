# Generic actuator control

[`devices/controls.py`](../../../src/knxplain/devices/controls.py)
derives switch controls from the saved project model. The bus route in
`web/routes/bus.py` exposes the controls and handles switch commands and
status queries under the shared bus lock.

## Which objects get a control?

An object must:

- belong to a device recognized as an actuator (the shared device classification
  considers, among others, Actuator, Aktor, Dimmer and Jalousieaktor)
- be able to receive and have the communication flag set
- offer DPT **1.001**
- have an explicit switching function: `Switch`, `Switch On/Off`, `Switching`,
  `Schalten`, `Ein/Aus` or `On/Off` (case-insensitive).

A one-bit payload alone is not enough. Functions such as lock, reset operating
hours, night mode or acknowledge are not offered as On/Off. The tool does not guess
an unknown function name. The detection can be extended explicitly for further
product data.

Exactly one group address must be linked for switching. The group type must match
switching (DPT 1.001 or a 1-bit type not yet determined more precisely).
Support for KNX Data Secure is not yet implemented for this function. Missing,
ambiguous or unsuitable target addresses lead to visible but disabled buttons.
The tool creates no links and parameterizes no free channels automatically.

Before every API call, the tool resolves the control again against the current
project model. It does not use drafts for this. Removed objects can no longer be
controlled. Control IDs are generated uniquely and stably from the complete
object reference, including the permanent device ID. The same object number on
different devices therefore leads to different controls.

## How is a status feedback assigned?

The channel assignment of the project takes precedence. The channel can contain
exactly one matching switch object and one sending status object. If channel data
is missing, the same explicit name `Channel …` or `Kanal …` on the same device is
permitted as a limited fallback. This assignment must also be unambiguous. Object
number gaps or similar group address numbers are not used as an assignment rule.

The status object must have DPT 1.011 or 1.001. It must also have an explicit
status function: `State`, `Status`, `Switch status`, `Schaltstatus`,
`Status On/Off` or `Status Ein/Aus`. It needs exactly one linked, matching status address.
The switching address and the status address must not be identical.
If several channels of the same device use the same status address, the sender
address cannot distinguish the channels. The tool does not use these feedbacks as
channel-exact confirmation.

A missing or ambiguous status assignment does not prevent sending an otherwise
unambiguous switch command. The interface then states explicitly that no state
confirmation is available. **Read status** stays disabled.

## Central functions and shared group addresses

Central switch objects carry the label **"Central function: can switch several
outputs"**. A general operating feedback (`Operating`) does not confirm the state
of all outputs. Therefore a central function gets no blanket display "all on" or
"all off".

The interface can expand the list of other known receivers of the same switching
group address. A group address command also acts on these receivers.
The tool still keeps the states of different actuators separate: Each feedback
must come from the individual address of the corresponding actuator.

## States and commands

- On/Off sends `GroupValueWrite` with one bit. **Read status** sends only
  `GroupValueRead` to the unambiguously assigned status address.
- Only write/response telegrams from the correct actuator to its status address
  with value 0 or 1 change the state display. The own switch command or a
  transport ACK does not count as feedback.
- The display distinguishes **sent**, **confirmed by the actuator**, **no
  matching feedback after three seconds** and **no status assignment available**.
- The tool keeps states, pending commands and errors separate per object.
  After five minutes without feedback, after a bus interruption, a reconnect or
  an app restart, the state is unknown.
- During a request, the controls are briefly disabled. Control, reconciliation,
  bus search, import and dry run use the same bus lock.
- After a send error, the tool explicitly leaves open whether the actuator received
  the command. There is no automatic retry and no optimistic state change.

The feedback describes the switching state reported by the actuator. It is not an
independent proof that a connected load actually operates.
The commands change no parameters, applications or link tables and do not write
to the project file. Command and status data are volatile.

## API

- `GET /api/controls` returns the derived controls and their IDs without sending
  telegrams.
- `POST /api/controls/<id>/switch` with `{"value": true}` or `false`.
- `POST /api/controls/<id>/read` queries the status, provided the assignment is
  unambiguous.

IDs come from the GET response. The API does not accept a freely selectable target
address parameter. Values are strict JSON booleans, and the API rejects additional
fields. Browser requests from foreign origins are blocked.
The app is designed for local operation on `127.0.0.1`.

## Project inventory and verification

In the examined inventory of November 6, 2026, **27 controls** exist on the
actuators 1.1.1, 1.1.2 and 1.1.3: **18 with a switching address**, including three
central functions. **15** have an unambiguous channel feedback. **Nine**
unlinked channels stay disabled. Newly imported devices without known objects
get no controls until their active objects and links are known. These numbers are
a snapshot, not program constants.

Tests cover, among other things, several devices with the same object number.
They also cover channel assignment, missing and ambiguous addresses, central
functions, separate states and errors, the status source, parallel access and
unchanged files.
The browser test uses simulated switching telegrams. The final live test only
reads status addresses and switches no loads.

Knowledge: The generic detection with explicit switching semantics and the
restriction of confirmed states to unambiguous channel feedback are documented here
and in `tests/cross_cutting/test_controls.py`. The workspace has no confirmed
KaGe project context. The work wrote to no foreign or global graph.
