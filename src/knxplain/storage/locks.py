"""Process lock shared by bounded production configuration diagnostics."""
from contextlib import contextmanager
import fcntl

# One path for every process that may touch the bus. Tests replace it per test,
# so parallel test workers do not block each other.
BUS_LOCK_PATH = '/tmp/knxplain-production-configuration-read.lock'


@contextmanager
def exclusive_reader():
    with open(BUS_LOCK_PATH, 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
