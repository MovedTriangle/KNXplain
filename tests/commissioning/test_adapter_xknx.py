"""The real bus adapters of the address commissioning on a fake tunnel. Nothing opens a socket or reaches a bus.

The tests pin which telegram goes out, that nothing goes out over a tunnel that is not the approved one, and that
each opened connection is closed again.
"""
import asyncio
import datetime
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import apci

from commissioning.conftest import refused
from devices.bus_fakes import Answering, BusManagement, Occupied, Silent, run
from knxplain.commissioning.adapter import xknx as adapters
from knxplain.commissioning.adapter.xknx import (XknxAddressAdapter, XknxCouplerAdapter, XknxGatewayAdapter,
                                                 XknxNewDeviceAdapter, read_coupler_inputs)

TUNNEL, CURRENT, TARGET = '1.1.250', '1.1.5', '1.1.20'
SERIAL = '00c5f0e1d2c3'
PROGRAM = {'manufacturer': 0x83, 'number': 5, 'version': 2}
SINCE = datetime.datetime(2026, 12, 23, 12, 0, tzinfo=datetime.timezone.utc)
LATER = SINCE + datetime.timedelta(minutes=1)
ENDPOINT = {'host': 'gateway.invalid', 'port': 3671}


class Management(BusManagement):
    """`BusManagement` that also records what is sent as a broadcast."""

    def __init__(self, devices=None):
        super().__init__(devices)
        self.sent = []
        self.broadcast.send = self._send

    async def _send(self, payload):
        self.sent.append(payload)


def tunnel(devices=None, *, address=TUNNEL, since=SINCE):
    return SimpleNamespace(current_address=address, management=Management(devices),
                           connection_manager=SimpleNamespace(connected_since=since))


def device_plan(**changes):
    return SimpleNamespace(**{'local_address': TUNNEL, 'current_address': CURRENT, 'target_address': TARGET,
                              'serial_number': SERIAL, 'mask': 0x0705, 'program': PROGRAM, 'method': 'serial',
                              **changes})


def coupler_plan(**changes):
    return SimpleNamespace(**{'tunnel_address': TUNNEL, 'current_address': '1.1.0', 'target_address': '1.2.0',
                              'serial_number': SERIAL, 'mask': 0x091A,
                              'tunnel_targets': (('1.1.250', '1.2.250'), ('1.1.251', '1.2.251')),
                              'write_steps': lambda: ['tunnel_addresses', 'router_address'], **changes})


@pytest.fixture
def recorded(monkeypatch):
    """Replace a reading function of the module and record its arguments. Its own tests are in `devices/`."""
    calls = []

    def replace(name, result=None):
        async def function(*args, **kwargs):
            calls.append((name, args, kwargs))
            if isinstance(result, Exception):
                raise result
            return result
        monkeypatch.setattr(adapters, name, function)
        return calls
    return replace


class TestBinding:
    def test_the_adapter_is_real_and_opens_nothing(self):
        bus = tunnel()

        adapter = XknxAddressAdapter(bus, device_plan())

        assert adapter.simulated is False and adapter.local_address == TUNNEL
        assert bus.management.opened == [] and bus.management.sent == []

    @pytest.mark.parametrize('change', ['other address', 'reconnected', 'connection lost'])
    def test_nothing_is_sent_over_another_tunnel_than_the_approved_one(self, change):
        bus = tunnel()
        adapter = XknxAddressAdapter(bus, device_plan())
        if change == 'other address':
            bus.current_address = '1.1.249'
        else:
            bus.connection_manager.connected_since = LATER if change == 'reconnected' else None

        for action in (adapter.write, lambda: adapter.occupied(TARGET), lambda: adapter.identity(CURRENT)):
            with refused():
                run(action())

        assert bus.management.sent == [] and bus.management.opened == []

    def test_a_tunnel_that_was_never_connected_is_refused(self):
        bus = tunnel(since=None)

        with refused():
            run(XknxAddressAdapter(bus, device_plan()).write())

        assert bus.management.sent == []

    def test_a_tunnel_without_a_connection_manager_is_bound_by_its_address_only(self):
        bus = SimpleNamespace(current_address=TUNNEL, management=Management())

        run(XknxAddressAdapter(bus, device_plan()).write())

        assert len(bus.management.sent) == 1


class TestAddressAdapter:
    def test_the_write_names_the_serial_number_and_the_new_address(self):
        bus = tunnel()

        run(XknxAddressAdapter(bus, device_plan()).write())

        payload, = bus.management.sent
        assert type(payload) is apci.IndividualAddressSerialWrite
        assert (payload.serial.hex(), str(payload.address)) == (SERIAL, TARGET)

    def test_the_identity_is_read_against_mask_and_program_of_the_plan(self, recorded):
        bus, calls = tunnel(), recorded('read_serial_identity', 'identity')

        assert run(XknxAddressAdapter(bus, device_plan()).identity(CURRENT)) == 'identity'

        assert calls == [('read_serial_identity', (bus.management, CURRENT),
                          {'expected_mask': 0x0705, 'expected_program': PROGRAM})]

    @pytest.mark.parametrize('connection, expected', [
        (Answering, True), (Occupied, True), (Silent, False),
    ], ids=['answers', 'refuses the connection', 'silent'])
    def test_an_address_is_occupied_unless_it_stays_silent(self, connection, expected):
        bus = tunnel({TARGET: connection()})

        assert run(XknxAddressAdapter(bus, device_plan()).occupied(TARGET)) is expected

        assert bus.management.opened == [TARGET] and bus.management.open_now == 0

    def test_the_question_for_an_occupied_address_only_reads_the_device_descriptor(self):
        device = Answering()

        run(XknxAddressAdapter(tunnel({TARGET: device}), device_plan()).occupied(TARGET))

        request, = device.requests
        assert type(request) is apci.DeviceDescriptorRead and request.descriptor == 0

    def test_another_connection_error_is_no_free_address(self):
        bus = tunnel({TARGET: ManagementConnectionError('broken')})

        with pytest.raises(ManagementConnectionError):
            run(XknxAddressAdapter(bus, device_plan()).occupied(TARGET))


class TestCouplerAdapter:
    def test_a_coupler_is_bound_to_the_tunnel_address_and_has_no_program(self, recorded):
        bus, calls = tunnel(), recorded('read_serial_identity', 'identity')
        adapter = XknxCouplerAdapter(bus, coupler_plan())

        assert adapter.local_address == TUNNEL and run(adapter.identity('1.1.0')) == 'identity'

        assert calls == [('read_serial_identity', (bus.management, '1.1.0'),
                          {'expected_mask': 0x091A, 'expected_program': None})]

    def test_another_tunnel_reads_no_coupler(self, recorded):
        calls = recorded('read_serial_identity')

        with refused():
            run(XknxCouplerAdapter(tunnel(address='1.1.1'), coupler_plan()).identity('1.1.0'))

        assert calls == []


class TestNewDeviceAdapter:
    def test_the_serial_path_writes_by_serial_number(self):
        bus = tunnel()

        run(XknxNewDeviceAdapter(bus, device_plan()).write())

        assert [type(payload) for payload in bus.management.sent] == [apci.IndividualAddressSerialWrite]

    def test_the_button_path_writes_to_the_device_in_programming_mode(self):
        bus = tunnel()

        run(XknxNewDeviceAdapter(bus, device_plan(method='button', serial_number=None)).write())

        payload, = bus.management.sent
        assert type(payload) is apci.IndividualAddressWrite and str(payload.address) == TARGET

    def test_the_readings_go_to_the_management_of_the_tunnel(self, recorded):
        bus = tunnel()
        for name in ('read_serial_responders', 'read_new_device_identity', 'read_programming_mode'):
            calls = recorded(name, name)
        adapter = XknxNewDeviceAdapter(bus, device_plan())

        assert run(adapter.serial_responders()) == 'read_serial_responders'
        assert run(adapter.identity(TARGET)) == 'read_new_device_identity'
        assert run(adapter.programming_mode()) == 'read_programming_mode'

        assert calls == [('read_serial_responders', (bus.management, bytes.fromhex(SERIAL)), {}),
                         ('read_new_device_identity', (bus.management, TARGET), {}),
                         ('read_programming_mode', (bus.management,), {})]

    def test_the_restart_goes_to_the_given_address_and_closes_the_connection(self, recorded):
        device = Answering()
        bus, calls = tunnel({TARGET: device}), recorded('dm_restart_r_co')

        run(XknxNewDeviceAdapter(bus, device_plan(method='button')).restart(TARGET))

        assert calls == [('dm_restart_r_co', (device,), {})]
        assert bus.management.opened == [TARGET] and bus.management.open_now == 0

    @pytest.mark.parametrize('method', ['serial', 'button'])
    def test_another_tunnel_reads_writes_and_restarts_nothing(self, recorded, method):
        for name in ('read_serial_responders', 'read_new_device_identity', 'read_programming_mode',
                     'dm_restart_r_co'):
            calls = recorded(name)
        bus = tunnel(address='1.1.1')
        adapter = XknxNewDeviceAdapter(bus, device_plan(method=method))

        for action in (adapter.write, adapter.serial_responders, adapter.programming_mode,
                       lambda: adapter.identity(TARGET), lambda: adapter.restart(TARGET)):
            with refused():
                run(action())

        assert calls == [] and bus.management.sent == [] and bus.management.opened == []


class LocalContext:
    """A local management session of the gateway, which counts its opening and closing."""

    def __init__(self, *, close_error=None, hangs=False):
        self.close_error, self.hangs, self.entered, self.exits = close_error, hangs, 0, []

    async def __aenter__(self):
        if self.hangs:
            await asyncio.Event().wait()
        self.entered += 1
        return self

    async def __aexit__(self, *details):
        self.exits.append(details)
        if self.close_error:
            raise self.close_error


class Monitor:
    """The tunnel monitor. `next_epoch` is the epoch after a reconnect; None never reconnects."""
    gateway_endpoint = ENDPOINT
    tunnel_address = TUNNEL

    def __init__(self, *, next_epoch=LATER, connected=True, **context):
        self.connection_epoch, self.next_epoch, self.connected = SINCE, next_epoch, connected
        self.context_options, self.contexts, self.waits, self.log = context, [], [], []
        self.management = Management()

    def local_management(self):
        self.contexts.append(LocalContext(**self.context_options))
        return self.contexts[-1]

    async def wait_for_new_epoch(self, old_epoch, *, delay_s):
        self.waits.append((old_epoch, delay_s))
        if self.next_epoch is None:
            raise TimeoutError
        self.connection_epoch = self.next_epoch
        return self.next_epoch

    def discard_pending_events(self):
        self.log.append('discard')

    def events(self):
        self.log.append('events')
        return 'events'


class Writer:
    """Records the construction of the local writer and each step."""
    made = ()

    def __init__(self, connection, timeout, *, router_address, additional_addresses):
        self.arguments = (connection, timeout, router_address, additional_addresses)
        self.steps = []
        type(self).made = (*type(self).made, self)

    async def write(self, step):
        self.steps.append(step)
        return {'step': step, 'confirmed': True}


@pytest.fixture
def writers(monkeypatch):
    class Fresh(Writer):
        made = ()
    monkeypatch.setattr(adapters, 'LocalAddressWriter', Fresh)
    return Fresh


def gateway(monitor=None, bus=None, plan=None, **options):
    monitor = monitor or Monitor()
    return XknxGatewayAdapter(bus or tunnel(), plan or coupler_plan(), monitor, ['1/1/1'], **options), monitor


class TestGatewayWrites:
    def test_both_steps_use_one_local_session_with_the_planned_addresses(self, writers):
        adapter, monitor = gateway(timeout=2)

        async def scenario():
            return [await adapter.write_step(step) for step in adapter.write_steps()]

        assert [answer['step'] for answer in run(scenario())] == ['tunnel_addresses', 'router_address']
        writer, = writers.made
        context, = monitor.contexts
        assert writer.arguments == (context, 2, '1.2.0', ['1.2.250', '1.2.251'])
        assert writer.steps == ['tunnel_addresses', 'router_address']
        assert context.entered == 1 and context.exits == []

    def test_the_serial_step_is_a_broadcast_without_a_local_session(self, writers):
        bus = tunnel()
        adapter, monitor = gateway(bus=bus)

        answer = run(adapter.write_step('serial_write'))

        payload, = bus.management.sent
        assert type(payload) is apci.IndividualAddressSerialWrite and str(payload.address) == '1.2.0'
        assert answer['step'] == 'serial_write' and answer['confirmed'] is True
        assert answer['detail'].source.startswith('Serial number broadcast sent.')
        assert monitor.contexts == [] and writers.made == ()

    @pytest.mark.parametrize('step', ['serial_write', 'router_address'])
    def test_another_tunnel_writes_nothing(self, writers, step):
        bus = tunnel(address='1.1.1')
        adapter, monitor = gateway(bus=bus)

        with refused():
            run(adapter.write_step(step))

        assert bus.management.sent == [] and monitor.contexts == []

    def test_a_local_session_that_does_not_open_ends_after_the_timeout(self, writers):
        adapter, _ = gateway(Monitor(hangs=True), timeout=.01)

        with pytest.raises(TimeoutError):
            run(adapter.write_step('router_address'))

        assert writers.made == ()


class TestReconnect:
    def reconnect(self, monitor, *, old_epoch=SINCE.isoformat(), written=False):
        adapter, _ = gateway(monitor)

        async def scenario():
            if written:
                await adapter.write_step('router_address')
            return await adapter.reconnect(1500, old_epoch)
        return adapter, scenario

    def test_the_new_epoch_ends_the_binding_to_the_old_connection(self, writers):
        monitor = Monitor()
        adapter, scenario = self.reconnect(monitor, written=True)
        assert adapter.epoch == SINCE.isoformat() and adapter.reconnected is False

        assert run(scenario()) == LATER.isoformat() == adapter.epoch

        adapter.xknx.connection_manager.connected_since = LATER
        adapter.check_binding()
        assert monitor.waits == [(SINCE, 1.5)]
        assert monitor.contexts[0].exits == [(None, None, None)]

    def test_the_local_session_opens_again_after_the_reconnect(self, writers):
        monitor = Monitor()
        adapter, scenario = self.reconnect(monitor, written=True)

        async def twice():
            await scenario()
            await adapter.write_step('router_address')

        run(twice())

        assert len(monitor.contexts) == len(writers.made) == 2

    def test_an_error_while_closing_the_local_session_does_not_stop_the_reconnect(self, writers):
        _, scenario = self.reconnect(Monitor(close_error=OSError('gone')), written=True)

        assert run(scenario()) == LATER.isoformat()

    def test_an_epoch_that_changed_before_the_wait_counts_as_new(self):
        monitor = Monitor()
        _, scenario = self.reconnect(monitor, old_epoch='an earlier epoch')

        run(scenario())

        assert monitor.waits == [(None, 1.5)]

    def test_a_gateway_that_never_dropped_the_tunnel_keeps_the_old_epoch(self):
        adapter, scenario = self.reconnect(Monitor(next_epoch=None))

        assert run(scenario()) == SINCE.isoformat()
        assert adapter.reconnected is False

    @pytest.mark.parametrize('case', ['not connected', 'other epoch before', 'other epoch now'])
    def test_a_tunnel_that_stays_away_is_an_error(self, case):
        monitor = Monitor(next_epoch=None, connected=case != 'not connected')
        if case == 'other epoch now':
            async def moved(old_epoch, *, delay_s):
                monitor.connection_epoch = LATER
                raise TimeoutError
            monitor.wait_for_new_epoch = moved
        old = 'an earlier epoch' if case == 'other epoch before' else SINCE.isoformat()
        adapter, scenario = self.reconnect(monitor, old_epoch=old)

        with pytest.raises(TimeoutError):
            run(scenario())

        assert adapter.reconnected is False

    def test_without_a_connection_there_is_no_epoch(self):
        monitor = Monitor()
        monitor.connection_epoch = None

        assert gateway(monitor)[0].epoch is None


class TestGatewayReadings:
    @pytest.fixture
    def readers(self, monkeypatch, recorded):
        monkeypatch.setattr(adapters, 'LocalIdentityReader', lambda *arguments: ('reader', *arguments))
        recorded('read_local_identity', 'local')
        return recorded('read_gateway_description', {'serial_number': SERIAL})

    def test_the_readings_of_the_gateway_are_collected_in_one_session(self, readers):
        adapter, monitor = gateway(timeout=3)

        result = run(adapter.collect())

        context, = monitor.contexts
        assert result == {'epoch': SINCE.isoformat(), 'tunnel_address': TUNNEL,
                          'description': {'serial_number': SERIAL}, 'local_identity': 'local'}
        assert readers == [('read_gateway_description', ('gateway.invalid', 3671), {'timeout': 3}),
                           ('read_local_identity', (('reader', context, 3),), {})]
        assert context.exits == [(None, None, None)]

    def test_the_session_is_closed_after_a_failed_reading(self, readers, recorded):
        recorded('read_local_identity', ValueError('broken'))
        adapter, monitor = gateway()

        with pytest.raises(ValueError, match='broken'):
            run(adapter.collect())

        assert monitor.contexts[0].exits == [(None, None, None)]

    def test_a_session_that_does_not_open_ends_after_the_timeout(self, readers):
        adapter, _ = gateway(Monitor(hangs=True), timeout=.01)

        with pytest.raises(TimeoutError):
            run(adapter.collect())

    def test_only_telegrams_of_the_own_window_are_observed(self, recorded):
        calls = recorded('observe_groups', 'observation')
        adapter, monitor = gateway()

        assert run(adapter.observe(60)) == 'observation'

        assert monitor.log == ['discard', 'events']
        assert calls == [('observe_groups', ('events',), {'duration_s': 60, 'project_groups': ('1/1/1',)})]


class TestCouplerInputs:
    @pytest.fixture
    def readers(self, monkeypatch, recorded):
        monkeypatch.setattr(adapters, 'LocalIdentityReader', lambda *arguments: ('reader', *arguments))
        monkeypatch.setattr(adapters, 'access_for', lambda connection: ('access', connection.connection))
        monkeypatch.setattr(adapters, 'ReadOnlyConnection', lambda connection: SimpleNamespace(connection=connection))
        recorded('read_local_identity', 'local')
        recorded('read_router_state', 'state')
        return recorded('read_gateway_description', {'serial_number': SERIAL})

    def inputs(self, monitor, serial=SERIAL, **options):
        return run(read_coupler_inputs(monitor, '1.1.0', 0x091A, serial, **options))

    @pytest.mark.parametrize('serial', [SERIAL, SERIAL.upper()], ids=['lower case', 'upper case'])
    def test_the_own_gateway_is_also_read_locally(self, readers, serial):
        monitor, router = Monitor(), Answering()
        monitor.management.devices['1.1.0'] = router

        result = self.inputs(monitor, serial, timeout=2)

        context, = monitor.contexts
        assert result == {'description': {'serial_number': SERIAL}, 'local_identity': 'local',
                          'tunnel_address': TUNNEL, 'router_state': 'state'}
        assert [call[0] for call in readers] == ['read_gateway_description', 'read_local_identity',
                                                 'read_router_state']
        assert readers[0][1:] == (('gateway.invalid', 3671), {'timeout': 2})
        assert readers[1][1] == (('reader', context, 2),)
        access, profile = readers[2][1]
        assert access == ('access', router) and profile.mask == 0x091A
        assert context.exits == [(None, None, None)] and monitor.management.open_now == 0

    def test_another_coupler_opens_no_local_session(self, readers):
        monitor = Monitor()

        result = self.inputs(monitor, '00ffffffffff')

        assert result['local_identity'] is None and result['router_state'] == 'state'
        assert monitor.contexts == []

    def test_an_unreadable_description_stops_before_any_other_reading(self, readers, recorded):
        recorded('read_gateway_description', OSError('no route'))
        monitor = Monitor()

        with refused() as caught:
            self.inputs(monitor)

        assert 'no route' in str(caught.value)
        assert monitor.contexts == [] and monitor.management.opened == []

    def test_the_local_session_is_closed_after_a_failed_reading(self, readers, recorded):
        recorded('read_local_identity', ValueError('broken'))
        monitor = Monitor()

        with pytest.raises(ValueError, match='broken'):
            self.inputs(monitor)

        assert monitor.contexts[0].exits == [(None, None, None)]

    def test_a_local_session_that_does_not_open_ends_after_the_timeout(self, readers):
        with pytest.raises(TimeoutError):
            self.inputs(Monitor(hangs=True), timeout=.01)

    @pytest.mark.parametrize('error', [ManagementConnectionTimeout, ManagementConnectionRefused, TimeoutError, OSError,
                                       ValueError])
    def test_a_router_that_cannot_be_read_has_no_state(self, readers, recorded, error):
        recorded('read_router_state', error('no answer'))

        assert self.inputs(Monitor())['router_state'] is None

    def test_a_router_that_hangs_has_no_state(self, readers, monkeypatch):
        async def hang(*args):
            await asyncio.Event().wait()
        monkeypatch.setattr(adapters, 'read_router_state', hang)

        assert self.inputs(Monitor(), timeout=.005)['router_state'] is None

    def test_the_router_gets_ten_times_the_timeout(self, readers, monkeypatch):
        async def slow(*args):
            await asyncio.sleep(.05)
            return 'late state'
        monkeypatch.setattr(adapters, 'read_router_state', slow)

        assert self.inputs(Monitor(), timeout=.05)['router_state'] == 'late state'
