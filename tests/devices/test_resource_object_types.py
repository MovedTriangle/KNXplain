"""C12: a mask resource at a fixed position is read only where the device reports the object type the mask declares."""
import asyncio
from types import MappingProxyType, SimpleNamespace
from xml.etree.ElementTree import Element

import pytest

from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.resources import ResourceAccess


class Access:
    def __init__(self, types):
        self.types, self.reads = types, []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.reads.append((index, pid))
        assert pid == 1
        return self.types[index].to_bytes(2, 'big')


def resolve(access, object_types, reference, space='SystemProperty'):
    profile = SimpleNamespace(object_types=MappingProxyType(object_types), family='system7')
    location = Element('Location', AddressSpace=space, InterfaceObjectRef=str(reference), PropertyID='5')
    resources = ResourceAccess(access, profile)

    async def twice():
        return await resources.object_index(location), await resources.object_index(location)
    return asyncio.run(twice())


@pytest.mark.parametrize('space', ['SystemProperty', 'RelativeMemory'])
def test_a_declared_object_is_checked_once_per_access(space):
    access = Access({1: 1})
    assert resolve(access, {0: 0, 1: 1}, 1, space) == (1, 1)
    assert access.reads == [(1, 1)]


def test_a_device_that_contradicts_its_mask_is_refused():
    with pytest.raises(UnsupportedLayout, match='Objekt 2 meldet Typ 1, die Maske verlangt Typ 2'):
        resolve(Access({2: 1}), {2: 2}, 2)


def test_the_device_object_and_undeclared_positions_are_not_checked():
    access = Access({})
    assert resolve(access, {0: 0}, 0) == (0, 0)
    assert resolve(access, {}, 7) == (7, 7)
    assert access.reads == []


def test_the_profile_carries_the_declared_object_types():
    assert dict(MaskCatalog().resolve(0x0701).object_types) == {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}
    assert dict(MaskCatalog().resolve(0x0010).object_types) == {}


def test_system_b_refuses_an_object_table_of_another_type():
    from knxplain.devices.masks.system_b.configuration import capture_group_objects
    profile = MaskCatalog().resolve(0x07B0)
    record = {'tables': {}}

    async def capture_property(index, pid):
        raise AssertionError('no table read')
    with pytest.raises(UnsupportedLayout, match='Objekt 3 meldet Typ 2'):
        asyncio.run(capture_group_objects(Access({3: 2}), record, profile, capture_property=capture_property))
