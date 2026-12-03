"""System 7 schemas."""
from knxplain.devices.masks.system7.definitions import DEFINITIONS
from knxplain.devices.tables import DeviceTables, format_group_address, format_individual_address, _words, _links
from knxplain.devices.table_image import TableImage, TableError
from knxplain.i18n import t

DECLARED_MASKS = frozenset(definition.MASK for definition in DEFINITIONS)
MANAGEMENT_MODEL = 'BimM112'
MEDIUM = 'MT-0'
READ_MASKS = DECLARED_MASKS
APPLICATION_OBJECTS = (3,)
TABLE_LAYOUTS = frozenset({'memory'})


def address_table_size(count_byte: int) -> int:
    """Memory bytes of an address table whose first byte is the entry count (includes own address)."""
    return 1 + 2 * count_byte


def association_table_size(count_byte: int) -> int:
    return 1 + 2 * count_byte


def parse_memory_tables(address_table: bytes, association_table: bytes) -> DeviceTables:
    """Memory based style (mask 0x0705): 1 byte count, then entries. The first address is the device itself."""
    count = address_table[0]
    entries = _words(address_table[1 : address_table_size(count)])
    own = format_individual_address(entries[0]) if entries else None
    addresses = [format_group_address(w) for w in entries[1:]]
    body = association_table[1 : association_table_size(association_table[0])]
    pairs = [(body[i], body[i + 1]) for i in range(0, len(body) - 1, 2)]
    return DeviceTables(own, tuple(addresses), _links(addresses, pairs))


def parse_memory_image(address_table: bytes, association_table: bytes) -> TableImage:
    count = address_table[0]
    entries = _words(address_table[1 : 1 + 2 * count])
    body = association_table[1 : 1 + 2 * association_table[0]]
    pairs = tuple((body[i], body[i + 1]) for i in range(0, len(body) - 1, 2))
    return TableImage("memory", entries[0] if entries else None, tuple(entries[1:]), pairs)


MAX_MEMORY_OBJECT_NUMBER = 255


def serialize_tables(image):
    if image.own_address is None:
        raise TableError(t("A memory based address table needs the device's own address."))
    entries = [image.own_address, *image.addresses]
    if (
        len(entries) > 255
        or len(image.associations) > 255
        or any(t > 255 or o > MAX_MEMORY_OBJECT_NUMBER for t, o in image.associations)
    ):
        raise TableError(t("The table does not fit the 1 byte fields of this layout."))
    addresses = bytes([len(entries)]) + b"".join(a.to_bytes(2, "big") for a in entries)
    associations = bytes([len(image.associations)]) + b"".join(bytes([t, o]) for t, o in image.associations)
    return addresses, associations
