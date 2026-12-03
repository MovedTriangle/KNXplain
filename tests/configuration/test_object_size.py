import pytest

from knxplain.configuration.group_objects import FLAGS
from knxplain.configuration.object_size import pack_flags, priority_code, size_code


@pytest.mark.parametrize(
    ("size", "code"),
    [("1 Bit", 0), ("2 Bit", 1), ("4 Bit", 3), ("7 Bit", 6), ("1 Byte", 7), ("2 Bytes", 8), ("3 Bytes", 9),
     ("4 Bytes", 10), ("6 Bytes", 11), ("8 Bytes", 12), ("10 Bytes", 13), ("14 Bytes", 14), ("5 Bytes", 15),
     ("7 Bytes", 16), ("9 Bytes", 17), ("11 Bytes", 18), ("12 Bytes", 19), ("13 Bytes", 20), ("15 Bytes", 21),
     ("16 Bytes", 22), ("49 Bytes", 55), ("50 Bytes", 56), (None, 0), ("", 0), ("LegacyVarData", 15), ("51 Bytes", 57), ("8 Bit", 0), ("0 Bytes", 0),
     ("garbage", 0)],
)
def test_size_code_follows_the_table(size: str | None, code: int) -> None:
    assert size_code(size) == code


@pytest.mark.parametrize(
    ("priority", "code"), [("High", 1), ("Alert", 2), ("Low", 3), (None, 0), ("Other", 0)]
)
def test_priority_code(priority: str | None, code: int) -> None:
    assert priority_code(priority) == code


def test_pack_flags_sets_every_bit_for_all_flags_and_low_priority() -> None:
    assert pack_flags({name: True for name in FLAGS}, "Low") == 0xFF


def test_pack_flags_with_only_communication_and_high_priority() -> None:
    assert pack_flags({"communication": True}, "High") == 0x05


@pytest.mark.parametrize(
    ("flag", "value"),
    [("update", 0x80), ("transmit", 0x40), ("read_on_init", 0x20), ("write", 0x10), ("read", 0x08),
     ("communication", 0x04)],
)
def test_pack_flags_bit_per_flag(flag: str, value: int) -> None:
    assert pack_flags({flag: True}, None) == value
    assert pack_flags({name: name != flag for name in FLAGS}, None) == 0xFC - value


def test_pack_flags_without_flags_and_priority_is_zero() -> None:
    assert pack_flags({}, None) == 0
