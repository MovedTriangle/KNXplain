"""The failures shared by the mask families: three separate refusals that all count as a `ValueError`."""
import pytest

from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout, UnsupportedMask

ERRORS = (UnsupportedMask, UnsupportedLayout, DeviceNotLoaded)


class TestErrorFamily:
    @pytest.mark.parametrize('error', ERRORS)
    def test_every_failure_is_a_value_error(self, error):
        assert issubclass(error, ValueError)

    @pytest.mark.parametrize('error', ERRORS)
    def test_a_caller_can_catch_the_failure_as_a_value_error(self, error):
        with pytest.raises(ValueError):
            raise error('text')

    @pytest.mark.parametrize('error', ERRORS)
    def test_the_failure_keeps_its_text(self, error):
        assert error('text').args == ('text',)

    @pytest.mark.parametrize('error, other', [(a, b) for a in ERRORS for b in ERRORS if a is not b],
                             ids=lambda e: e.__name__)
    def test_the_failures_are_not_subclasses_of_each_other(self, error, other):
        # A caller that catches one failure must not swallow another one by accident.
        assert not issubclass(error, other)
