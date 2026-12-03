"""The real gateway adapter hands out the tunnel epoch as text, because the job report is journalled as JSON (A2)."""
import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from knxplain.commissioning.adapter.xknx import XknxGatewayAdapter

FIRST = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)
SECOND = datetime(2026, 11, 24, 10, 1, tzinfo=timezone.utc)


class Monitor:
    def __init__(self):
        self.connection_epoch, self.waited_for = FIRST, []

    async def wait_for_new_epoch(self, old_epoch, *, delay_s=0.0):
        self.waited_for.append(old_epoch)
        self.connection_epoch = SECOND
        return SECOND


def adapter():
    return XknxGatewayAdapter(SimpleNamespace(), SimpleNamespace(), Monitor(), ())


def test_epoch_is_journal_safe_text():
    gateway = adapter()
    assert gateway.epoch == FIRST.isoformat()
    json.dumps({'epoch_before': gateway.epoch})


def test_reconnect_waits_against_the_raw_epoch_and_returns_text():
    gateway = adapter()
    after = asyncio.run(gateway.reconnect(0, gateway.epoch))
    assert gateway.monitor.waited_for == [FIRST]
    assert after == SECOND.isoformat() == gateway.epoch


def test_reconnect_after_an_unseen_change_waits_only_for_a_connection():
    gateway = adapter()
    gateway.monitor.connection_epoch = SECOND
    asyncio.run(gateway.reconnect(0, FIRST.isoformat()))
    assert gateway.monitor.waited_for == [None]


class KeptTunnel(Monitor):
    connected = True

    async def wait_for_new_epoch(self, old_epoch, *, delay_s=0.0):
        self.waited_for.append(old_epoch)
        raise TimeoutError


def test_tunnel_kept_by_the_gateway_returns_the_old_epoch():
    gateway = XknxGatewayAdapter(SimpleNamespace(), SimpleNamespace(), KeptTunnel(), ())
    assert asyncio.run(gateway.reconnect(0, FIRST.isoformat())) == FIRST.isoformat()


def test_lost_tunnel_still_times_out():
    monitor = KeptTunnel()
    monitor.connected = False
    gateway = XknxGatewayAdapter(SimpleNamespace(), SimpleNamespace(), monitor, ())
    with pytest.raises(TimeoutError):
        asyncio.run(gateway.reconnect(0, FIRST.isoformat()))


def test_missing_epoch_stays_none():
    gateway = adapter()
    gateway.monitor.connection_epoch = None
    assert gateway.epoch is None
