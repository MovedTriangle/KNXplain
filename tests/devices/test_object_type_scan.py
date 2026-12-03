"""A5 Step 3: a System B device without PID_IO_LIST (Busch-Jaeger 1.1.11) gives its object list through PID 1."""
import asyncio

import pytest
from xknx.exceptions import ManagementConnectionError

from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.resources import ResourceAccess, scan_object_types

# PID 1 of 1.1.11, read on 25 Nov 2026; index 7 answers nr_of_elem=0
TYPES_1_1_11 = [0, 1, 2, 9, 3, 4, 50002]


def negative(index, pid):
    return ManagementConnectionError(f'Property read failed: object {index} PID {pid} index 1 returned nr_of_elem=0')


class Device:
    def __init__(self, types, io_list=None):
        self.types, self.io_list, self.reads = types, io_list, []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.reads.append((index, pid, start))
        if (index, pid) == (0, 71):
            if self.io_list is None:
                raise negative(0, 71)
            return len(self.io_list).to_bytes(2, 'big') if start == 0 else b''.join(
                t.to_bytes(2, 'big') for t in self.io_list[start - 1:start - 1 + count])
        if pid == 1 and index < len(self.types):
            return self.types[index].to_bytes(2, 'big')
        raise negative(index, pid)


def test_the_scan_reads_pid_1_until_the_first_refusal():
    device = Device(TYPES_1_1_11)
    assert asyncio.run(scan_object_types(device)) == TYPES_1_1_11
    assert device.reads[-1] == (7, 1, 1)


def test_a_device_without_io_list_resolves_through_the_scan():
    device = Device(TYPES_1_1_11)
    access = ResourceAccess(device, None)
    assert asyncio.run(access.object_types()) == TYPES_1_1_11
    assert access.object_list_source == 'object_type_scan'


def test_a_device_with_io_list_is_never_scanned():
    device = Device(TYPES_1_1_11, io_list=[0, 1, 2, 9, 3, 4, 50001])
    access = ResourceAccess(device, None)
    assert asyncio.run(access.object_types()) == [0, 1, 2, 9, 3, 4, 50001]
    assert access.object_list_source == 'pid_io_list' and all(pid == 71 for _, pid, _ in device.reads)


def test_a_scan_whose_object_0_is_not_the_device_object_is_refused():
    with pytest.raises(UnsupportedLayout, match='Objekt 0'):
        asyncio.run(scan_object_types(Device([5, 1])))


def test_other_errors_than_a_refusal_are_not_taken_as_the_end_of_the_list():
    class Flaky(Device):
        async def property(self, index, pid, count=1, start=1, max_apdu=15):
            if (index, pid) == (3, 1):
                raise TimeoutError('no answer')
            return await super().property(index, pid, count, start, max_apdu)
    with pytest.raises(TimeoutError):
        asyncio.run(scan_object_types(Flaky(TYPES_1_1_11)))
