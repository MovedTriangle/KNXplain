"""Read the management steps of a KNX capture and of a simulator run in one common form.

Development evidence only. No capture byte reaches an image, a plan or a device.
A step is one management service sent to or received from one device. A capture
and a simulator run become comparable lists of steps; the comparison lives in
the same module (see `compare`).
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from xml.etree import ElementTree

from xknx.exceptions import XKNXException
from xknx.knxip import KNXIPFrame
from xknx.knxip.tunnelling_request import TunnellingRequest
from xknx.telegram import IndividualAddress, apci

from knxplain.i18n import t
from knxplain.transport import apdu as wire

KNXIP_HEADER_LENGTH = 6
KNXIP_HEADER_SIZE_BYTE, KNXIP_VERSION_BYTE = 0x06, 0x10
CEMI_L_DATA_REQ, CEMI_L_DATA_IND, CEMI_L_DATA_CON = 0x11, 0x29, 0x2E
CONFIRM_ERROR = 0x01  # control field 1 of an L_Data.con: the frame was not sent
LOAD_STATE_MACHINE_PID = 5  # A write of this property is a load event
FREE_AUTHORIZE_KEY = 0xFFFFFFFF  # A_Authorize with the free key tells the access level of the device

_MEMORY = ("address", "count")
_PROPERTY = ("object_index", "property_id", "count", "start_index")
# xknx APCI class -> the addressing fields shown for it, in a fixed order
_FIELDS = {
    apci.MemoryRead: _MEMORY, apci.MemoryWrite: _MEMORY, apci.MemoryResponse: _MEMORY,
    apci.UserMemoryRead: _MEMORY, apci.UserMemoryWrite: _MEMORY, apci.UserMemoryResponse: _MEMORY,
    apci.PropertyValueRead: _PROPERTY, apci.PropertyValueWrite: _PROPERTY, apci.PropertyValueResponse: _PROPERTY,
    apci.PropertyDescriptionRead: ("object_index", "property_id", "property_index"),
    apci.PropertyDescriptionResponse: ("object_index", "property_id", "property_index"),
    apci.DeviceDescriptorRead: ("descriptor",),
    apci.DeviceDescriptorResponse: ("descriptor",),
    apci.AuthorizeRequest: ("key",),
    apci.AuthorizeResponse: (),
    apci.FunctionPropertyExtStateRead: ("interface_object_type", "object_instance", "property_id"),
    apci.Restart: (),
}
# KNXplain reads more or less than the ETS without changing the device, so reads do not count by default
READS = frozenset({"MemoryRead", "PropertyValueRead", "DeviceDescriptorRead"})
_HEX_WIDTH = {"address": 4, "key": 8}  # shown as upper-case hex, all other fields as decimal


@dataclass(frozen=True)
class Step:
    """One management service: direction "to" or "from" the device, fields as text, payload as hex."""
    direction: str
    service: str
    fields: tuple[tuple[str, str], ...]
    payload: str


@dataclass(frozen=True)
class Difference:
    """One difference: a step "missing" from the candidate, an "extra" one, or a "changed" payload."""
    kind: str
    reference: Step | None
    candidate: Step | None


def split_frames(stream: bytes) -> tuple[list[bytes], bytes]:
    """Cut a byte stream into whole KNXnet/IP frames by their total length.

    The rest is the start of a frame that waits for the next TCP segment. A TCP segment can hold
    several frames, and one frame can span two segments. Bytes that do not start a frame are refused.
    """
    frames, position = [], 0
    while len(stream) - position >= KNXIP_HEADER_LENGTH:
        header = stream[position:position + KNXIP_HEADER_LENGTH]
        total = int.from_bytes(header[4:6], "big")
        if header[0] != KNXIP_HEADER_SIZE_BYTE or header[1] != KNXIP_VERSION_BYTE or total < KNXIP_HEADER_LENGTH:
            raise ValueError(t("The stream does not hold KNXnet/IP frames"))
        if position + total > len(stream):
            break
        frames.append(stream[position:position + total])
        position += total
    return frames, stream[position:]


def steps_from_frames(frames: list[bytes], *, device: str) -> list[Step]:
    """The management steps of one device, from KNXnet/IP tunnelling frames in capture order.

    Only L_Data.req to the device and L_Data.ind from the device count. A tunnelling acknowledge and an
    L_Data.con repeat a request. Group telegrams, transport acknowledges and other devices are noise.
    Transport connect and disconnect are kept as `Connect` and `Disconnect`. An application service
    that xknx cannot parse is kept as `Unsupported` with its APDU as payload, never dropped silently.
    """
    address = IndividualAddress(device).to_knx()
    steps = []
    for raw in frames:
        cemi = _cemi_of(raw)
        step = _step_of_cemi(cemi, address) if cemi else None
        if step:
            steps.append(step)
    return steps


def steps_from_simulation(calls: list[dict], *, device: str) -> list[Step]:
    """The steps a `SimulatedSystemBDevice` received, all directed "to" the device.

    `calls` is `SimulatedSystemBDevice.calls` or the `trace` of a download report with `data` as bytes.
    `device` is not needed because the simulator holds no addresses; it keeps the signature of the frame side.
    A request is serialised by `transport.apdu.encode_request` and parsed again by xknx, so the step is the
    one the same bytes give on the wire. A load event is a write of property 5 there. These services have
    no APDU in the simulator and are mapped by hand:
    Connect and Disconnect (transport control), Restart and RestartModel (A_Restart), Descriptor
    (A_DeviceDescriptor_Read of descriptor 0), Authorize (A_Authorize_Request with the free key).
    Identity is a check of the model without any telegram and is dropped. Any other service raises ValueError.
    """
    steps = []
    for call in calls:
        step = _step_of_call(call)
        if step:
            steps.append(step)
    return steps


def _cemi_of(raw: bytes) -> bytes | None:
    """The cEMI part of a tunnelling request frame; anything else is not a management step."""
    try:
        parsed, _ = KNXIPFrame.from_knx(raw)
    except XKNXException:  # includes frames of a service type xknx does not implement
        return None
    return parsed.body.raw_cemi if isinstance(parsed.body, TunnellingRequest) else None


def steps_from_communication_log(text: str, *, device: str) -> list[Step]:
    """The management steps of one device from an ETS bus monitor export (`CommunicationLog`, XML).

    The ETS logs its own requests as L_Data.con. A positive confirmation counts as sent to the device, a
    negative one (error bit in control field 1) was not sent. L_Data.ind from the device are its answers.
    """
    address = IndividualAddress(device).to_knx()
    steps = []
    for element in ElementTree.fromstring(text).iter():
        raw = element.get("RawData") if element.tag.rsplit("}", 1)[-1] == "Telegram" else None
        step = _step_of_cemi(bytes.fromhex(raw), address, sent=CEMI_L_DATA_CON) if raw else None
        if step:
            steps.append(step)
    return steps


def _step_of_cemi(cemi: bytes, device: bytes, *, sent: int = CEMI_L_DATA_REQ) -> Step | None:
    """One L_Data frame as a step, or None when it is not for or from the device. `sent` is the message code
    of the requests: L_Data.req in a tunnel capture, L_Data.con in an ETS log."""
    if len(cemi) < 2:
        return None
    code = cemi[0]
    ldata = cemi[2 + cemi[1]:]
    if code not in (sent, CEMI_L_DATA_IND) or len(ldata) < 8:
        return None
    to_group = bool(ldata[1] & 0x80)
    source, destination, tpdu = ldata[2:4], ldata[4:6], ldata[7:]
    if to_group or (code == CEMI_L_DATA_CON and ldata[0] & CONFIRM_ERROR):
        return None
    if code == sent and destination == device:
        return _step_of_tpdu("to", tpdu)
    if code == CEMI_L_DATA_IND and source == device:
        return _step_of_tpdu("from", tpdu)
    return None


def _step_of_tpdu(direction: str, tpdu: bytes) -> Step | None:
    if tpdu[0] & 0x80:
        return _transport_control(direction, tpdu[0])
    application = bytes([tpdu[0] & 0x03]) + tpdu[1:]  # clear the TPCI bits
    try:
        return _step_of_apci(direction, apci.APCI.from_knx(application))
    except XKNXException:
        return Step(direction, "Unsupported", (), application.hex())


def _transport_control(direction: str, tpci: int) -> Step | None:
    """T_Connect and T_Disconnect; numbered control (T_Ack, T_Nak) is transport noise."""
    names = {0: "Connect", 1: "Disconnect"}
    if tpci & 0x40:
        return None
    return Step(direction, names[tpci & 0x03], (), "") if tpci & 0x03 in names else None


def _step_of_apci(direction: str, payload: apci.APCI) -> Step:
    service = type(payload).__name__
    if isinstance(payload, apci.PropertyValueWrite) and payload.property_id == LOAD_STATE_MACHINE_PID:
        return Step(direction, "LoadEvent", (("object_index", str(payload.object_index)),), payload.data.hex())
    names = _FIELDS.get(type(payload))
    if names is None:
        return Step(direction, service, (), bytes(payload.to_knx()).hex())
    fields = tuple((name, _shown(name, getattr(payload, name))) for name in names)
    return Step(direction, service, fields, _payload_hex(payload))


def _shown(name: str, value: int) -> str:
    width = _HEX_WIDTH.get(name)
    return f"{value:0{width}X}" if width else str(value)


def _payload_hex(payload: apci.APCI) -> str:
    if isinstance(payload, apci.DeviceDescriptorResponse):
        return payload.value.to_bytes(2, "big").hex()
    if isinstance(payload, apci.AuthorizeResponse):
        return bytes([payload.level]).hex()
    return getattr(payload, "data", b"").hex()


def _step_of_call(call: dict) -> Step | None:
    service = call["service"]
    if service in {"Connect", "Disconnect"}:
        return Step("to", service, (), "")
    if service == "Identity":
        return None
    if service in {"Restart", "RestartModel"}:
        return _step_of_apci("to", apci.Restart())
    if service == "Descriptor":
        return _step_of_apci("to", apci.DeviceDescriptorRead(descriptor=0))
    if service == "Authorize":
        return _step_of_apci("to", apci.AuthorizeRequest(key=FREE_AUTHORIZE_KEY))
    if service not in wire.SUPPORTED:
        raise ValueError(t("Unknown simulator service {service}", service=service))
    return _step_of_apci("to", apci.APCI.from_knx(wire.encode_request(call)))


def to_device_only(steps: list[Step]) -> list[Step]:
    """The requests sent to the device. A simulator run records no answers, so a capture is cut to match."""
    return [step for step in steps if step.direction == "to"]


def frames_from_tshark(text: str) -> list[bytes]:
    """KNXnet/IP frames from `tshark -T fields -e tcp.stream -e tcp.srcport -e tcp.payload -e udp.payload`.

    Tab separated, hex with colons. TCP payloads are joined per stream and sender, so a frame can span
    segments and a segment can hold several frames. A UDP payload is one datagram. Frames come out in
    capture order.
    """
    pending: dict[tuple[str, str], bytes] = {}
    frames: list[bytes] = []
    for line in text.splitlines():
        stream, port, tcp, udp = (line.split("\t") + ["", "", "", ""])[:4]
        if tcp:
            done, pending[stream, port] = split_frames(pending.get((stream, port), b"") + _from_hex(tcp))
            frames.extend(done)
        if udp:
            frames.extend(split_frames(_from_hex(udp))[0])
    return frames


def _from_hex(shown: str) -> bytes:
    return bytes.fromhex(shown.replace(":", ""))


def compare(reference: list[Step], candidate: list[Step], *, ignore: frozenset[str] = READS) -> list[Difference]:
    """Align two step lists on (direction, service, fields) and name what differs.

    Steps of the same key with another payload are `changed`. A step only in the reference is `missing`,
    a step only in the candidate is `extra`; a replaced step is one of each. Services in `ignore` are
    left out on both sides. Both lists must be in time order.
    """
    kept = [[step for step in steps if step.service not in ignore] for steps in (reference, candidate)]
    keys = [[(s.direction, s.service, s.fields) for s in steps] for steps in kept]
    expected, actual = kept
    differences = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, *keys, autojunk=False).get_opcodes():
        if tag == "equal":
            differences += [Difference("changed", r, c) for r, c in zip(expected[i1:i2], actual[j1:j2])
                            if r.payload != c.payload]
            continue
        differences += [Difference("missing", r, None) for r in expected[i1:i2]]
        differences += [Difference("extra", None, c) for c in actual[j1:j2]]
    return differences


def format_step(step: Step) -> str:
    """One line for a person: `to   MemoryWrite address=4BAD count=2 payload=0101`."""
    fields = " ".join(f"{name}={value}" for name, value in step.fields)
    payload = f"payload={step.payload}" if step.payload else ""
    return " ".join(part for part in (f"{step.direction:<4}", step.service, fields, payload) if part)
