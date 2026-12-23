import pytest

from knxplain.storage import locks


@pytest.fixture(autouse=True)
def lock_path(tmp_path, monkeypatch):
    monkeypatch.setattr(locks, 'BUS_LOCK_PATH', str(tmp_path / 'bus.lock'))


def test_second_reader_fails_at_once_while_the_first_holds_the_lock():
    with locks.exclusive_reader():
        with pytest.raises(BlockingIOError):
            with locks.exclusive_reader():
                pass


def test_lock_is_free_again_after_the_reader_ends_even_on_error():
    with pytest.raises(RuntimeError):
        with locks.exclusive_reader():
            raise RuntimeError('bus failed')
    with locks.exclusive_reader():
        pass
