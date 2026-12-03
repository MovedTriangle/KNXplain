import pytest

from knxplain.devices.table_image import TableError, TableImage, add_links, format_group_address, parse_group_address, serialize
from knxplain.devices.masks.system_b.schema import parse_compact_property_image, parse_property_image
from knxplain.devices.masks.system7.schema import parse_memory_image

# Real bytes of the Schneider button 1.1.6 (mask 0x07B0)
B_ADDRESSES = bytes.fromhex("0902" "0903" "0904" "1102" "1202" "3201")
B_ASSOCIATIONS = bytes.fromhex("00010001" "00030004" "00020007" "0005000a" "0004000b" "00060012")
# Real bytes of the MDT actuator 1.1.2 (mask 0x0705), exactly the used part (count 19 and 18)
M_ADDRESS = bytes.fromhex("13" "1102" "0800" "0801" "0900" "0901" "0902" "0903" "0904" "0905" "0906" "0907" "0d00" "0d01" "0d02" "0d03" "0d04" "0d05" "0d06" "0d07")
M_ASSOCIATION = bytes.fromhex("12" "0300" "0b07" "050c" "0d13" "0618" "0e1f" "0724" "0f2b" "0930" "1137" "043c" "0c43" "0854" "105b" "0a60" "1267" "0190" "0292")


def test_group_address_conversion() -> None:
    assert parse_group_address("1/1/2") == 0x0902
    assert format_group_address(0x3201) == "6/2/1"


@pytest.mark.parametrize("bad", ["32/0/0", "1/8/0", "1/1/256"])
def test_group_address_out_of_range_is_refused(bad: str) -> None:
    with pytest.raises(TableError):
        parse_group_address(bad)


def test_property_image_roundtrip_is_byte_exact() -> None:
    image = parse_property_image(B_ADDRESSES, B_ASSOCIATIONS)
    assert image.layout == "property" and image.own_address is None
    assert serialize(image) == (B_ADDRESSES, B_ASSOCIATIONS)


def test_memory_image_roundtrip_is_byte_exact() -> None:
    image = parse_memory_image(M_ADDRESS, M_ASSOCIATION)
    assert image.layout == "memory" and image.own_address == 0x1102 and len(image.addresses) == 18
    assert serialize(image) == (M_ADDRESS, M_ASSOCIATION)


def test_compact_property_image_roundtrip_is_byte_exact() -> None:
    # First elements of the MDT IP module 1.1.20: associations are 1+1 bytes
    addresses = bytes.fromhex("0100" "0101" "0501" "1003")
    associations = bytes.fromhex("0301" "0102" "0203" "0404")
    image = parse_compact_property_image(addresses, associations)
    assert image.layout == "property_compact" and image.associations == ((3, 1), (1, 2), (2, 3), (4, 4))
    assert serialize(image) == (addresses, associations)
    assert (1, parse_group_address("0/5/1")) in image.links()


def test_compact_layout_rejects_values_that_do_not_fit_one_byte() -> None:
    image = parse_compact_property_image(bytes.fromhex("0100"), bytes.fromhex("0101"))
    with pytest.raises(TableError):
        serialize(add_links(image, [(300, parse_group_address("0/1/0"))]))


def test_adding_a_link_inserts_the_address_sorted_and_renumbers_the_indices() -> None:
    image = parse_property_image(B_ADDRESSES, B_ASSOCIATIONS)
    new = add_links(image, [(13, parse_group_address("1/1/11"))])
    # 1/1/11 sorts between 1/1/4 and 2/1/2, so the later addresses move one index up
    assert [format_group_address(a) for a in new.addresses] == ["1/1/2", "1/1/3", "1/1/4", "1/1/11", "2/1/2", "2/2/2", "6/2/1"]
    assert new.associations == ((1, 1), (3, 4), (2, 7), (6, 10), (5, 11), (4, 13), (7, 18))
    assert new.links() == image.links() | {(13, parse_group_address("1/1/11"))}
    addresses, associations = serialize(new)
    assert addresses == bytes.fromhex("0902" "0903" "0904" "090b" "1102" "1202" "3201")
    assert associations == bytes.fromhex("00010001" "00030004" "00020007" "0006000a" "0005000b" "0004000d" "00070012")


def test_memory_layout_keeps_count_bytes_in_step() -> None:
    image = parse_memory_image(M_ADDRESS, M_ASSOCIATION)
    new = add_links(image, [(8, parse_group_address("1/1/19"))])
    addresses, associations = serialize(new)
    assert addresses[0] == 20 and associations[0] == 19
    assert new.links() == image.links() | {(8, parse_group_address("1/1/19"))}
    assert list(new.addresses) == sorted(new.addresses)
    asaps = [asap for _, asap in new.associations]
    assert asaps == sorted(asaps)


def test_existing_addresses_and_duplicates_are_not_added_twice() -> None:
    image = parse_property_image(B_ADDRESSES, B_ASSOCIATIONS)
    same = add_links(image, [(1, parse_group_address("1/1/2"))])
    assert same == image
    reuse = add_links(image, [(30, parse_group_address("1/1/2")), (30, parse_group_address("1/1/2"))])
    assert reuse.addresses == image.addresses and len(reuse.associations) == len(image.associations) + 1


def test_new_link_for_an_object_that_already_has_one_goes_after_the_existing_entry() -> None:
    image = parse_property_image(B_ADDRESSES, B_ASSOCIATIONS)
    new = add_links(image, [(4, parse_group_address("1/1/2"))])
    same_object = [(tsap, asap) for tsap, asap in new.associations if asap == 4]
    assert same_object == [(3, 4), (1, 4)]


def test_memory_layout_rejects_values_that_do_not_fit_one_byte() -> None:
    image = parse_memory_image(M_ADDRESS, M_ASSOCIATION)
    with pytest.raises(TableError):
        serialize(add_links(image, [(300, parse_group_address("1/1/19"))]))


def test_memory_layout_needs_its_own_address() -> None:
    with pytest.raises(TableError):
        serialize(TableImage("memory", None, (), ()))


def test_association_to_a_missing_address_is_an_error() -> None:
    broken = TableImage("property", None, (0x0902,), ((5, 1),))
    with pytest.raises(TableError):
        broken.links()
