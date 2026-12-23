"""Shared pieces for the tests of the classic mask folders (`system1`, `system2`, `cemi_server`, `dummy`,
`iot_point_api`, `iot_router`): real mask profiles of the shipped definitions, a device access on a `FakeDevice`, a
scripted CoAP transport and builders for CoRE link payloads. Nothing here touches a bus, a network or the real store."""
import asyncio

from xknx.management.procedures import dmp_interface_object_read_r, dmp_mem_read_r_co

from knxplain.devices.masks.access import DeviceAccess
from knxplain.devices.masks.catalog import MaskCatalog

JSON = 50
LINK_FORMAT = 40
LIMIT = 65536


def run(coroutine):
    return asyncio.run(coroutine)


def profile_of(mask):
    """The profile of a shipped mask definition (the tests run on an empty store, see `isolated_masks`)."""
    return MaskCatalog().resolve(mask)


def access_of(device):
    """The read primitives of knxplain on a `FakeDevice`: the xknx read procedures run unchanged."""
    return DeviceAccess(device, dmp_interface_object_read_r, dmp_mem_read_r_co)


def io_list(types):
    """PID_IO_LIST (object 0, PID 71) for a scripted `Device`: the count at element 0, the types from element 1."""
    def answer(count, start):
        if start == 0:
            return len(types).to_bytes(2, 'big')
        return b''.join(kind.to_bytes(2, 'big') for kind in types[start - 1:start - 1 + count])
    return answer


class Coap:
    """A bound CoAP session: `get_resource(path, accept=...)` returns the prepared `(content_format, payload)`.

    `answers` maps a path to the answer or to an exception that is raised. Every request is recorded as
    `(path, accept)`. A path without an answer is a test error.
    """

    def __init__(self, answers):
        self.answers = dict(answers)
        self.requests = []

    async def get_resource(self, path, accept):
        self.requests.append((path, accept))
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        return answer


def json_answer(text):
    """The answer of a JSON resource: content format 50 and the text as bytes."""
    return JSON, text.encode()


def padded_json(size, text='{}'):
    """A valid JSON document of exactly `size` bytes: the text followed by spaces."""
    data = text.encode()
    assert len(data) <= size
    return data + b' ' * (size - len(data))


def links(*targets):
    """A CoRE link payload with one `<target>` per entry, separated by commas."""
    return ','.join(f'<{target}>' for target in targets).encode()
