"""Element 0 of a property is its element count. Some devices (MDT SCN-IP100.03) send it as little endian."""
import asyncio
import hashlib
from types import SimpleNamespace

import pytest

from family_archives import product_bytes, property_system_b
from family_products import Management, WirePeer
from knxplain.configuration import reader
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.configuration.reader import ConfigurationReadError, read_configuration

TYPE_WITH_TWO_BYTES = 0x92  # PDT 18, write enabled


class Conn:
    def __init__(self, max_count: int) -> None:
        self.max_count = max_count

    async def request(self, payload, **_):
        return SimpleNamespace(payload=SimpleNamespace(property_id=payload.property_id, max_count=self.max_count, type_=TYPE_WITH_TWO_BYTES))


def read_group_table(element_zero: bytes, max_count: int = 255) -> dict:
    """The group object table (object 3, PID 23: 115 elements of 2 bytes) of a System B device, read in full, whose
    element 0 answers `element_zero`."""
    app, peer = property_system_b('MV-07B0')
    peer.props[3, 23] = (2, bytes(230))
    answer, describe = peer.property, peer.description

    async def property(index, pid, count=1, start=1, max_apdu=15):
        if (index, pid, start) == (3, 23, 0):
            return element_zero
        return await answer(index, pid, count, start, max_apdu)

    async def description(index, pid):
        held = await describe(index, pid)
        return SimpleNamespace(property_id=held.property_id, type_=held.type_,
                               max_count=max_count if (index, pid) == (3, 23) else held.max_count)
    peer.property, peer.description = property, description
    sha256 = hashlib.sha256(product_bytes(app)).hexdigest()
    snapshot = asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, sha256))
    return snapshot['group_object_table']


def test_a_big_endian_count_is_read_as_before() -> None:
    record = read_group_table(b"\x00\x73")
    assert record["count"] == 115 and "count_byte_order" not in record


def test_a_count_above_the_maximum_that_is_valid_swapped_is_read_swapped_and_marked() -> None:
    record = read_group_table(b"\x73\x00")
    assert record["count"] == 115 and record["count_byte_order"] == "little"
    assert len(bytes.fromhex(record["data_hex"])) == 230


def test_a_count_that_is_invalid_in_both_byte_orders_is_still_refused() -> None:
    with pytest.raises(ConfigurationReadError, match="Ungültige Elementanzahl"):
        read_group_table(b"\x73\x73")


def test_a_swapped_count_above_the_maximum_is_refused() -> None:
    with pytest.raises(ConfigurationReadError, match="Ungültige Elementanzahl"):
        read_group_table(b"\x73\x00", max_count=100)


# Kept on the private reader: a full read of the other masks and objects needs a product and a peer per case.
@pytest.mark.parametrize('mask,index,pid', [(0x0705, 3, 23), (0x07B0, 0, 11), (0x07B0, 4, 27)])
def test_the_system_b_group_table_exception_does_not_apply_to_other_data(monkeypatch, mask, index, pid):
    async def read(conn, obj, prop, count, start):
        assert start == 0, 'Invalid counts must stop before reading property elements'
        return b'\x73\x00'
    monkeypatch.setattr(reader, 'dmp_interface_object_read_r', read)
    with pytest.raises(ConfigurationReadError, match='Ungültige Elementanzahl'):
        asyncio.run(reader._property(Conn(255), index, pid, profile=MaskCatalog().resolve(mask)))
