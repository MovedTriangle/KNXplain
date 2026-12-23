"""Read primitives of a device: property and memory reads, bounded extended and router memory reads, load state."""
import asyncio
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import apci

from configuration.conftest import refused
from downloads.ids import safe_id
from devices.mask_master import isolated_masks  # noqa: F401
from knxplain.devices.masks.access import DeviceAccess
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout


def run(coroutine):
    return asyncio.run(coroutine)


def image(address, count):
    """The device memory: the low byte of each address."""
    return bytes((address + offset) & 0xFF for offset in range(count))


def extended_reply(payload, **changes):
    fields = {'return_code': 0, 'address': payload.address, 'data': image(payload.address, payload.count)}
    return apci.MemoryExtendedReadResponse(**{**fields, **changes})


def router_reply(payload, **changes):
    fields = {'memory_address': payload.memory_address, 'data': image(payload.memory_address, payload.number)}
    return apci.RouterMemoryResponse(**{**fields, **changes})


class Connection:
    """A management connection that records the requests and answers them with `answer(payload)`."""

    def __init__(self, answer):
        self.answer, self.requests = answer, []

    async def request(self, payload):
        self.requests.append(payload)
        return SimpleNamespace(payload=self.answer(payload))


class Reads:
    """The injected read functions of an access; they record their arguments and return `data`."""

    def __init__(self, data=b'\x01'):
        self.data, self.calls = data, []

    async def property(self, connection, index, pid, count, start, max_apdu):
        self.calls.append(('property', connection, index, pid, count, start, max_apdu))
        if isinstance(self.data, Exception):
            raise self.data
        return self.data

    async def memory(self, connection, address, count, max_apdu):
        self.calls.append(('memory', connection, address, count, max_apdu))
        return self.data


def access(answer=None, reads=None):
    reads = reads or Reads()
    connection = Connection(answer or (lambda payload: extended_reply(payload)))
    return DeviceAccess(connection, reads.property, reads.memory), reads, connection


class TestProperty:
    def test_the_arguments_reach_the_reader_in_order(self):
        device, reads, connection = access()

        assert run(device.property(2, 13, 3, 4, 9)) == b'\x01'

        assert reads.calls == [('property', connection, 2, 13, 3, 4, 9)]

    def test_the_defaults_read_one_element_from_the_first_with_the_short_apdu(self):
        device, reads, connection = access()

        run(device.property(2, 13))

        assert reads.calls == [('property', connection, 2, 13, 1, 1, 15)]


class TestMemory:
    def test_a_read_inside_the_16_bit_space_uses_the_plain_reader(self):
        device, reads, connection = access()

        run(device.memory(0x100, 4, 12))

        assert reads.calls == [('memory', connection, 0x100, 4, 12)]
        assert connection.requests == []

    def test_the_default_apdu_size_is_15(self):
        device, reads, _ = access()

        run(device.memory(0x100, 4))

        assert reads.calls[0][-1] == 15

    def test_a_read_up_to_the_last_byte_of_the_16_bit_space_uses_the_plain_reader(self):
        device, reads, connection = access()

        run(device.memory(0xFFF8, 8))

        assert len(reads.calls) == 1 and connection.requests == []

    def test_a_read_over_the_end_of_the_16_bit_space_uses_the_extended_request(self):
        device, reads, connection = access()

        data = run(device.memory(0xFFF9, 8))

        assert reads.calls == []
        assert data == image(0xFFF9, 8)
        assert [(r.address, r.count) for r in connection.requests] == [(0xFFF9, 8)]

    def test_a_long_extended_read_is_split_in_requests_of_8_bytes(self):
        device, _, connection = access()

        data = run(device.memory(0x10000, 19))

        assert data == image(0x10000, 19)
        assert [(r.address, r.count) for r in connection.requests] == [(0x10000, 8), (0x10008, 8), (0x10010, 3)]

    def test_the_end_of_the_extended_space_can_be_read(self):
        device, _, _ = access()

        assert run(device.memory(0xFFFFF8, 8)) == image(0xFFFFF8, 8)


class TestRouterMemory:
    def router(self, answer=router_reply):
        return access(answer)

    def test_the_bytes_come_from_router_memory_read_requests(self):
        device, _, connection = self.router()

        data = run(device.router_memory(0x100, 10))

        assert data == image(0x100, 10)
        assert [(type(r), r.memory_address, r.number) for r in connection.requests] == [
            (apci.RouterMemoryRead, 0x100, 8), (apci.RouterMemoryRead, 0x108, 2)]

    def test_a_region_up_to_the_end_of_the_16_bit_space_is_read(self):
        device, _, _ = self.router()

        assert run(device.router_memory(0xFFF8, 8)) == image(0xFFF8, 8)

    def test_a_single_byte_is_read(self):
        device, _, connection = self.router()

        assert run(device.router_memory(0x100, 1)) == image(0x100, 1)
        assert [r.number for r in connection.requests] == [1]

    def test_the_whole_16_bit_space_is_read(self):
        device, _, connection = self.router()

        assert run(device.router_memory(0, 65536)) == image(0, 65536)
        assert len(connection.requests) == 8192

    @pytest.mark.parametrize('address, count', [(0xFFF9, 8), (0x10000, 1), (-1, 1), (0, 0), (0, -1), (0, 65537),
                                                (1, 65536)])
    def test_a_region_outside_the_16_bit_space_is_refused_before_any_request(self, address, count):
        device, _, connection = self.router()

        with refused(UnsupportedLayout) as caught:
            run(device.router_memory(address, count))

        assert caught.value.args[0].source == 'Invalid memory region.'
        assert connection.requests == []

    @pytest.mark.parametrize('change', [
        lambda p: router_reply(p, memory_address=p.memory_address + 1),
        lambda p: router_reply(p, data=b'\x00' * (p.number - 1)),
        lambda p: router_reply(p, data=b'\x00' * (p.number + 1)),
        lambda p: apci.MemoryExtendedReadResponse(return_code=0, address=p.memory_address, data=bytes(p.number)),
        lambda p: apci.PropertyValueResponse(),
    ], ids=['other-address', 'short', 'long', 'wrong-type', 'other-service'])
    def test_an_answer_that_does_not_fit_the_request_is_refused(self, change):
        device, _, _ = self.router(change)

        with refused(UnsupportedLayout) as caught:
            run(device.router_memory(0x100, 4))

        assert caught.value.args[0].source == 'Invalid memory answer.'

    def test_a_later_answer_is_checked_against_its_own_chunk(self):
        # The second answer repeats the address of the first one.
        device, _, _ = self.router(lambda p: router_reply(p, memory_address=0x100, data=bytes(p.number)))

        with refused(UnsupportedLayout):
            run(device.router_memory(0x100, 16))


class TestExtendedMemory:
    @pytest.mark.parametrize('address, count', [(0xFFFFF9, 8), (0x1000000, 1), (0x10001, 0), (0x10000, 65537),
                                                (0xFFFFFF, 2)])
    def test_a_region_outside_the_24_bit_space_is_refused_before_any_request(self, address, count):
        device, _, connection = access()

        with refused(UnsupportedLayout) as caught:
            run(device.memory(address, count))

        assert caught.value.args[0].source == 'Invalid memory region.'
        assert connection.requests == []

    def test_a_single_byte_is_read(self):
        device, _, connection = access()

        assert run(device.memory(0x10000, 1)) == image(0x10000, 1)
        assert [(r.address, r.count) for r in connection.requests] == [(0x10000, 1)]

    def test_a_region_of_the_largest_size_is_read(self):
        device, _, connection = access()

        assert len(run(device.memory(0x10000, 65536))) == 65536
        assert len(connection.requests) == 8192

    @pytest.mark.parametrize('change', [
        lambda p: extended_reply(p, address=p.address + 1),
        lambda p: extended_reply(p, data=bytes(p.count - 1)),
        lambda p: extended_reply(p, data=bytes(p.count + 1)),
        lambda p: extended_reply(p, return_code=1),
        lambda p: extended_reply(p, return_code=255),
        lambda p: apci.RouterMemoryResponse(memory_address=p.address, data=bytes(p.count)),
    ], ids=['other-address', 'short', 'long', 'return-code-1', 'return-code-255', 'wrong-type'])
    def test_an_answer_that_does_not_fit_the_request_is_refused(self, change):
        device, _, _ = access(change)

        with refused(UnsupportedLayout) as caught:
            run(device.memory(0x10000, 4))

        assert caught.value.args[0].source == 'Invalid memory answer.'

    def test_the_answer_of_a_later_chunk_is_checked_too(self):
        def answer(payload):
            return extended_reply(payload, return_code=0 if payload.address == 0x10000 else 1)

        device, _, _ = access(answer)

        with refused(UnsupportedLayout):
            run(device.memory(0x10000, 16))


class TestDescription:
    def test_the_property_description_of_the_index_and_property_is_requested(self):
        sentinel = object()
        device, _, connection = access(lambda payload: sentinel)

        assert run(device.description(4, 56)) is sentinel

        request, = connection.requests
        assert isinstance(request, apci.PropertyDescriptionRead)
        assert (request.object_index, request.property_id, request.property_index) == (4, 56, 0)


class TestMaxApdu:
    def test_the_length_of_the_device_is_used(self):
        device, reads, _ = access(reads=Reads(b'\x00\x0e'))

        assert run(device.max_apdu()) == 14
        assert reads.calls[0][2:4] == (0, 56)

    def test_a_zero_length_gives_the_short_apdu(self):
        assert run(access(reads=Reads(b'\x00\x00'))[0].max_apdu()) == 15

    def test_a_device_without_the_property_gives_the_short_apdu(self):
        device, _, _ = access(reads=Reads(ManagementConnectionError('refused')))

        assert run(device.max_apdu()) == 15

    def test_any_other_error_is_not_swallowed(self):
        device, _, _ = access(reads=Reads(TimeoutError()))

        with pytest.raises(TimeoutError):
            run(device.max_apdu())


class TestLoaded:
    def test_a_loaded_object_is_accepted(self):
        device, reads, _ = access(reads=Reads(b'\x01'))

        run(device.loaded(3))

        assert reads.calls[0][2:4] == (3, 5)

    @pytest.mark.parametrize('state', [0, 2, 3, 4, 5, 6, 255])
    def test_an_object_in_another_state_is_refused(self, state):
        device, _, _ = access(reads=Reads(bytes([state])))

        with refused(DeviceNotLoaded) as caught:
            run(device.loaded(3))

        assert caught.value.args[0].source == 'Load state of object {index} is {state} ({name}).'

    @pytest.mark.parametrize('state, name', [(0, 'unloaded'), (2, 'loading'), (3, 'load error'), (4, 'unloading'),
                                             (5, 'load completing'), (6, 'unknown state')])
    def test_the_refusal_names_the_state(self, state, name):
        device, _, _ = access(reads=Reads(bytes([state])))

        with refused(DeviceNotLoaded) as caught:
            run(device.loaded(3))

        values = caught.value.args[0].values
        assert (values['index'], values['state']) == (3, state)
        assert values['name'].source == name

    def test_a_two_byte_state_is_read_as_a_number(self):
        device, _, _ = access(reads=Reads(b'\x00\x01'))

        run(device.loaded(3))


class ProgramReads:
    """Property reads of the program search: type (PID 1) and application id (PID 13) of each object index."""

    def __init__(self, types, ids):
        self.types, self.ids, self.calls = types, ids, []

    async def property(self, connection, index, pid, count, start, max_apdu):
        self.calls.append((index, pid))
        assert pid in (1, 13), f'unexpected property {pid}'
        value = (self.types if pid == 1 else self.ids)[index]
        if isinstance(value, Exception):
            raise value
        return value


class TestProgramAt:
    APPLICATION = b'\x00\x83\x00\xb0\x05'

    def program(self, types, ids, indices):
        reads = ProgramReads(types, ids)
        device = DeviceAccess(None, reads.property, None)
        return run(device.program_at(indices)), reads

    def test_the_first_application_object_with_an_application_id_is_returned(self):
        found, _ = self.program({1: b'\x00\x03'}, {1: self.APPLICATION}, [1])

        assert found == (1, self.APPLICATION)

    def test_objects_of_another_type_are_skipped(self):
        found, reads = self.program({1: b'\x00\x01', 2: b'\x00\x03'}, {2: self.APPLICATION}, [1, 2])

        assert found == (2, self.APPLICATION)
        assert (1, 13) not in reads.calls

    def test_the_search_stops_at_the_first_match(self):
        found, reads = self.program({1: b'\x00\x03', 2: b'\x00\x03'}, {1: self.APPLICATION, 2: self.APPLICATION},
                                    [1, 2])

        assert found[0] == 1 and (2, 1) not in reads.calls

    def test_an_object_that_refuses_a_read_is_skipped(self):
        refusal = ManagementConnectionError('refused')

        found, _ = self.program({1: refusal, 2: b'\x00\x03', 3: b'\x00\x03'}, {2: refusal, 3: self.APPLICATION},
                                [1, 2, 3])

        assert found == (3, self.APPLICATION)

    @pytest.mark.parametrize('data', [b'', b'\x00\x83\x00\xb0', b'\x00\x83\x00\xb0\x05\x06'], ids=safe_id)
    def test_an_application_id_of_another_length_is_skipped(self, data):
        found, _ = self.program({1: b'\x00\x03', 2: b'\x00\x03'}, {1: data, 2: self.APPLICATION}, [1, 2])

        assert found == (2, self.APPLICATION)

    def test_without_a_match_nothing_is_returned(self):
        found, _ = self.program({1: b'\x00\x03'}, {1: b'\x00'}, [1])

        assert found is None

    def test_no_object_gives_nothing(self):
        assert self.program({}, {}, [])[0] is None
