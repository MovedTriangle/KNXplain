"""Dummy reader: a dummy mask has no remotely readable management schema, so nothing is read."""
from devices.classic_data import profile_of, run
from devices.mask_master import isolated_masks  # noqa: F401
from knxplain.devices.masks.dummy import reader


class Untouchable:
    """A connection that fails every use: the dummy reader must not ask the device."""

    def __getattr__(self, name):
        raise AssertionError(f'the dummy reader used {name}')


class TestReadInfo:
    def test_the_report_says_that_the_mask_does_not_apply(self):
        info = run(reader.read_info(Untouchable(), profile_of(0x0001)))

        assert info['status'] == 'not_applicable'

    def test_the_report_gives_a_reason(self):
        info = run(reader.read_info(Untouchable(), profile_of(0x0001)))

        assert sorted(info) == ['reason', 'status']
        assert isinstance(info['reason'], str) and info['reason']

    def test_the_answer_does_not_depend_on_the_device(self):
        assert run(reader.read_info(Untouchable(), None)) == run(reader.read_info(None, profile_of(0x0001)))
