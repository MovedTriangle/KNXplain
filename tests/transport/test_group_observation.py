"""Passive group observation: receive only, comparable before/after, no success on an empty baseline."""
import asyncio
from datetime import datetime

from knxplain.transport.group_observation import compare_observations, observe_groups
from knxplain.transport.monitor import BusEvent

PROJECT = {'1/0/1', '1/0/2', '1/0/3'}


def event(source, destination, service='GroupValueWrite'):
    return BusEvent(timestamp=datetime.now().astimezone(), source=source, destination=destination,
                    service=service, raw='', value=None, unit=None)


class Stream:
    """Fake event stream: yields the given events, then ends. With silent=True it stays quiet like an idle bus. Has no send method."""

    def __init__(self, *events, silent=False):
        self._events = list(events)
        self._silent = silent

    async def __aiter__(self):
        for item in self._events:
            yield item
        if self._silent:
            await asyncio.Event().wait()


def observe(*events, groups=PROJECT, duration=30, silent=False):
    coro = observe_groups(Stream(*events, silent=silent), duration_s=duration, project_groups=groups)
    return asyncio.run(asyncio.wait_for(coro, 30))


def test_counts_group_addresses_sources_and_project_groups():
    result = observe(event('1.1.5', '1/0/1'), event('1.1.5', '1/0/1'), event('1.2.7', '1/0/2'), event('1.2.7', '9/9/9'))
    assert result['transport'] == 'tunnel'
    assert result['group_addresses'] == {'1/0/1': 2, '1/0/2': 1, '9/9/9': 1}
    assert result['project_groups_seen'] == ['1/0/1', '1/0/2']
    assert result['sources_on_line'] == ['1.1.5', '1.2.7']
    assert result['duration_s'] == 30 and result['started'] <= result['finished']


def test_observation_stops_after_duration_on_a_silent_bus():
    result = observe(silent=True, duration=0.05)
    assert result['group_addresses'] == {} and result['project_groups_seen'] == []


def test_observation_ends_when_the_stream_ends():
    async def finite():
        yield event('1.1.5', '1/0/1')

    result = asyncio.run(observe_groups(finite(), duration_s=5, project_groups=PROJECT))
    assert result['group_addresses'] == {'1/0/1': 1}


class TouchedStream(Stream):
    """Records every attribute the observer asks of the stream beyond iterating it (send, write, read ...)."""

    def __init__(self, *events):
        super().__init__(*events)
        self.touched = []

    def __getattr__(self, name):
        self.touched.append(name)
        raise AttributeError(name)


def test_observer_only_iterates_the_stream_and_never_calls_into_it():
    stream = TouchedStream(event('1.1.5', '1/0/1'))
    result = asyncio.run(observe_groups(stream, duration_s=0.05, project_groups=PROJECT))
    assert result['group_addresses'] == {'1/0/1': 1}
    assert stream.touched == []


def test_invalid_duration_is_refused():
    import pytest
    with pytest.raises(ValueError):
        asyncio.run(observe_groups(Stream(), duration_s=0, project_groups=PROJECT))


def test_regression_is_detected_with_missing_project_groups():
    before = observe(event('1.1.5', '1/0/1'), event('1.1.6', '1/0/2'), event('1.1.6', '1/0/2'))
    after = observe(event('1.1.5', '1/0/1'))
    result = compare_observations(before, after)
    assert result['forwarding_regression'] is True and result['missing_project_groups'] == ['1/0/2']
    assert result['verdict'] == 'Weiterleitung verschlechtert'


def test_group_seen_once_and_missing_later_proves_nothing():
    # A2: one status telegram on 1/5/4 in the baseline, none in the next 60 s, forwarding worked
    before = observe(event('1.1.5', '1/0/1'), event('1.1.5', '1/0/1'), event('1.1.2', '1/0/2'))
    after = observe(event('1.1.5', '1/0/1'))
    result = compare_observations(before, after)
    assert result['forwarding_regression'] is False and result['missing_project_groups'] == ['1/0/2']
    assert result['verdict'] == 'nicht aussagekräftig' and 'einmal' in result['reason']


def test_single_sighting_missing_but_broader_traffic_afterwards_counts_as_unchanged():
    # A2 recover: baseline only 1/5/4 once; afterwards many other project groups from the line
    before = observe(event('1.1.2', '1/0/2'))
    after = observe(event('1.1.2', '1/0/1'), event('1.1.2', '1/0/3'))
    result = compare_observations(before, after)
    assert result['forwarding_regression'] is False and result['missing_project_groups'] == ['1/0/2']
    assert result['verdict'] == 'unverändert'


def test_single_sighting_missing_with_narrower_traffic_stays_inconclusive():
    before = observe(event('1.1.2', '1/0/1'), event('1.1.2', '1/0/2'))
    after = observe(event('1.1.2', '9/9/9'))
    assert compare_observations(before, after)['verdict'] == 'nicht aussagekräftig'


def test_unchanged_observation_is_no_regression():
    before = observe(event('1.1.5', '1/0/1'))
    after = observe(event('1.1.5', '1/0/1'), event('1.1.5', '1/0/3'))
    result = compare_observations(before, after)
    assert result['forwarding_regression'] is False and result['missing_project_groups'] == []
    assert result['verdict'] == 'unverändert'


def test_empty_baseline_is_not_conclusive_instead_of_success():
    before = observe(event('1.1.5', '9/9/9'))
    after = observe(event('1.1.5', '1/0/1'))
    result = compare_observations(before, after)
    assert result['verdict'] == 'nicht aussagekräftig' and result['forwarding_regression'] is False
    assert 'Basislinie' in result['reason']


def test_different_duration_is_not_conclusive():
    before = observe(event('1.1.5', '1/0/1'), duration=0.05)
    after = observe(event('1.1.5', '1/0/1'), duration=0.1)
    result = compare_observations(before, after)
    assert result['verdict'] == 'nicht aussagekräftig' and 'Dauer' in result['reason']


def test_different_project_groups_are_not_conclusive():
    before = observe(event('1.1.5', '1/0/1'))
    after = observe(event('1.1.5', '1/0/1'), groups={'1/0/1'})
    assert compare_observations(before, after)['verdict'] == 'nicht aussagekräftig'
