"""System B schemas; medium and coupler procedures have independent evidence."""
from knxplain.devices.masks.system_b.definitions import DEFINITIONS
from knxplain.devices.tables import DeviceTables, format_group_address, _words, _links
from knxplain.devices.table_image import TableImage, TableError
from knxplain.i18n import t

DECLARED_MASKS = frozenset(definition.MASK for definition in DEFINITIONS)
MANAGEMENT_MODEL = 'SystemB'
MEDIUM = 'MT-0'
READ_MASKS = DECLARED_MASKS
APPLICATION_OBJECTS = (4,)
TABLE_LAYOUTS = frozenset({'property', 'property_compact'})


def parse_property_tables(address_elements: bytes, association_elements: bytes) -> DeviceTables:
    """System B style (mask 0x07B0): property elements. Addresses are 2 bytes, associations 2+2 bytes."""
    addresses = [format_group_address(w) for w in _words(address_elements)]
    words = _words(association_elements)
    pairs = list(zip(words[0::2], words[1::2], strict=False))
    return DeviceTables(None, tuple(addresses), _links(addresses, pairs))


def parse_compact_property_tables(address_elements: bytes, association_elements: bytes) -> DeviceTables:
    """Property elements with 1+1 byte associations (MDT IP module). Index 1 is the first group address."""
    addresses = [format_group_address(w) for w in _words(address_elements)]
    pairs = [(association_elements[i], association_elements[i + 1]) for i in range(0, len(association_elements) - 1, 2)]
    return DeviceTables(None, tuple(addresses), _links(addresses, pairs))


def parse_property_image(address_elements: bytes, association_elements: bytes) -> TableImage:
    words = _words(association_elements)
    return TableImage(
        "property", None, tuple(_words(address_elements)), tuple(zip(words[0::2], words[1::2], strict=False))
    )


def parse_compact_property_image(address_elements: bytes, association_elements: bytes) -> TableImage:
    """Property layout with 1+1 byte associations (seen on the MDT IP module, mask 0x07B0)."""
    pairs = tuple(
        (association_elements[i], association_elements[i + 1]) for i in range(0, len(association_elements) - 1, 2)
    )
    return TableImage("property_compact", None, tuple(_words(address_elements)), pairs)


def serialize_tables(image):
    if image.layout == "property":
        addresses = b"".join(a.to_bytes(2, "big") for a in image.addresses)
        associations = b"".join(t.to_bytes(2, "big") + o.to_bytes(2, "big") for t, o in image.associations)
        return addresses, associations
    if image.layout == "property_compact":
        if any(t > 255 or o > 255 for t, o in image.associations):
            raise TableError(t("The table does not fit the 1 byte fields of this layout."))
        addresses = b"".join(a.to_bytes(2, "big") for a in image.addresses)
        return addresses, b"".join(bytes([t, o]) for t, o in image.associations)
