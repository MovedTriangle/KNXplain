"""The bus lock still refuses a second holder; only its path is replaceable."""
import pytest

from knxplain.commissioning.service import exclusive_bus
from knxplain.storage import locks
from knxplain.storage.locks import exclusive_reader


def test_second_holder_is_refused_across_both_entry_points():
    with exclusive_bus():
        with pytest.raises(BlockingIOError):
            with exclusive_reader():
                pass
    with exclusive_reader():
        with pytest.raises(BlockingIOError):
            with exclusive_bus():
                pass


def test_lock_is_free_again_after_release():
    with exclusive_bus():
        pass
    with exclusive_bus():
        pass

    assert locks.BUS_LOCK_PATH.endswith('bus.lock')
