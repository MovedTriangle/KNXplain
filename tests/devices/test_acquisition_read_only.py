"""Plan C6: the device report reads through ReadOnlyConnection, like every other read path."""
import asyncio
from contextlib import asynccontextmanager

import pytest

import knxplain.devices.acquisition as acquisition
from knxplain.configuration.reader import ReadOnlyConnection


class Stop(Exception):
    pass


def test_the_device_report_reads_through_the_read_only_wrapper(monkeypatch):
    seen = []

    async def mask(conn):
        seen.append(conn)
        raise Stop

    class Management:
        @asynccontextmanager
        async def connection(self, address):
            yield object()

    monkeypatch.setattr(acquisition, 'read_device_mask', mask)
    with pytest.raises(Stop):
        asyncio.run(acquisition.read_device_report(Management(), '1.1.1'))
    assert type(seen[0]) is ReadOnlyConnection
