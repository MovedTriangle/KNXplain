"""Group Object Descriptor of System B (KNX Resources 4.18.6, Table 87) and communication flag changes.

Each descriptor has two octets. The high octet holds the six communication flags and the transmission
priority, the low octet the Value Field Type. Group object number n is table element n - 1, checked
against a real reading of a Schneider 1.1.7: all 12 objects agree on the five flags read, write, update,
read on init and transmit with the project, and the communication flag is set exactly on the linked objects.
"""
from knxplain.i18n import t

FLAG_BITS = {"update": 15, "transmit": 14, "read_on_init": 13, "write": 12, "read": 11, "communication": 10}
FLAGS = tuple(FLAG_BITS)
PRIORITIES = {0: "system", 1: "normal", 2: "urgent", 3: "low"}
ELEMENT_SIZE = 2
FLAG_MASK = sum(1 << bit for bit in FLAG_BITS.values())


def split_table(raw: bytes) -> list[bytes]:
    """Descriptors of a Group Object Table property read without its length element."""
    if type(raw) is not bytes or len(raw) % ELEMENT_SIZE:
        raise ValueError(t("The group object table consists of descriptors of two bytes each."))
    return [raw[i:i + ELEMENT_SIZE] for i in range(0, len(raw), ELEMENT_SIZE)]


def decode_descriptor(element: bytes) -> dict:
    if type(element) is not bytes or len(element) != ELEMENT_SIZE:
        raise ValueError(t("A group object descriptor has exactly two bytes."))
    word = int.from_bytes(element, "big")
    return {"flags": {name: bool(word >> bit & 1) for name, bit in FLAG_BITS.items()},
            "priority": word >> 8 & 3, "value_field_type": word & 0xFF}


def encode_descriptor(flags: dict, priority: int, value_field_type: int) -> bytes:
    unknown = set(flags) - set(FLAGS)
    if unknown or set(flags) != set(FLAGS) or any(type(v) is not bool for v in flags.values()):
        raise ValueError(t("The flags must hold exactly the six known flags as truth values."))
    if not (type(priority) is int and 0 <= priority <= 3 and type(value_field_type) is int
            and 0 <= value_field_type <= 0xFF):
        raise ValueError(t("Priority or value field type are out of range."))
    word = value_field_type | priority << 8 | sum(1 << FLAG_BITS[name] for name, on in flags.items() if on)
    return word.to_bytes(ELEMENT_SIZE, "big")


def apply_flag_changes(raw: bytes, changes: dict[int, dict[str, bool]]) -> bytes:
    """New table bytes with changed flags. Priority, Value Field Type and all other objects stay untouched."""
    elements = split_table(raw)
    for number, wanted in changes.items():
        if type(number) is not int or not 1 <= number <= len(elements):
            raise ValueError(
                t(
                    "The group object {number} is not in the table of {count} entries.",
                    number=number,
                    count=len(elements),
                )
            )
        if not wanted or set(wanted) - set(FLAGS) or any(type(v) is not bool for v in wanted.values()):
            raise ValueError(t("Only known flags with truth values may be changed."))
        current = decode_descriptor(elements[number - 1])
        elements[number - 1] = encode_descriptor({**current["flags"], **wanted}, current["priority"],
                                                 current["value_field_type"])
    return b"".join(elements)
