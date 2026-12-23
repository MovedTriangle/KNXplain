import asyncio
from types import SimpleNamespace

import pytest

from knxplain import i18n
from knxplain.i18n import english, using_language
from knxplain.transport.group_observation import INCONCLUSIVE, compare_observations, observe_groups

PROJECT = ['1/1/1', '1/1/2', '1/1/3']


def telegram(source, destination):
    return SimpleNamespace(source=source, destination=destination)


async def stream(items, then_wait=False):
    for item in items:
        yield item
    if then_wait:
        await asyncio.sleep(3600)


def observation(seen, *, duration=60, project=PROJECT):
    """`seen` maps group address -> number of telegrams in the window."""
    return {'group_addresses': dict(seen), 'project_groups': sorted(project), 'duration_s': duration,
            'project_groups_seen': sorted(set(project) & set(seen))}


class TestObserveGroups:
    def test_counts_groups_and_senders_until_the_stream_ends(self):
        events = [telegram('1.1.4', '1/1/1'), telegram('1.1.7', '1/1/1'), telegram('1.1.4', '5/0/0')]
        result = asyncio.run(observe_groups(stream(events), duration_s=1, project_groups=['1/1/2', '1/1/1']))
        assert result['group_addresses'] == {'1/1/1': 2, '5/0/0': 1}
        assert result['project_groups'] == ['1/1/1', '1/1/2']
        assert result['project_groups_seen'] == ['1/1/1']
        assert result['sources_on_line'] == ['1.1.4', '1.1.7']
        assert (result['transport'], result['duration_s']) == ('tunnel', 1)
        assert result['started'] <= result['finished']

    def test_stops_at_the_deadline_and_cancels_the_pending_read(self):
        async def run():
            loop = asyncio.get_running_loop()
            begin = loop.time()
            result = await observe_groups(stream([telegram('1.1.4', '1/1/1')], then_wait=True), duration_s=0.05,
                                          project_groups=PROJECT)
            return result, loop.time() - begin, [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        result, elapsed, left_over = asyncio.run(run())
        assert result['group_addresses'] == {'1/1/1': 1}
        assert 0.04 <= elapsed < 1
        assert all(task.cancelled() or task.done() for task in left_over)

    @pytest.mark.parametrize('duration', [0, -1])
    def test_refuses_a_window_without_time(self, duration):
        with pytest.raises(ValueError):
            asyncio.run(observe_groups(stream([]), duration_s=duration, project_groups=PROJECT))


class TestCompareObservations:
    def test_project_groups_seen_repeatedly_and_now_missing_are_a_regression(self):
        before = observation({'1/1/1': 5, '1/1/2': 3, '1/1/3': 1})
        after = observation({'1/1/3': 1})
        result = compare_observations(before, after)
        assert result['forwarding_regression'] is True
        assert result['missing_project_groups'] == ['1/1/1', '1/1/2']
        assert result['verdict'] == 'Weiterleitung verschlechtert'

    def test_all_groups_seen_again_is_unchanged(self):
        before = observation({'1/1/1': 5, '1/1/2': 2})
        result = compare_observations(before, observation({'1/1/1': 1, '1/1/2': 9, '9/9/9': 1}))
        assert result == {'forwarding_regression': False, 'missing_project_groups': [], 'verdict': 'unverändert',
                          'reason': result['reason']}

    def test_mixed_missing_groups_count_only_the_repeated_ones(self):
        before = observation({'1/1/1': 2, '1/1/2': 1, '1/1/3': 4})
        result = compare_observations(before, observation({'1/1/3': 4}))
        assert result['forwarding_regression'] is True
        assert result['missing_project_groups'] == ['1/1/1']

    def test_only_single_sightings_missing_and_less_traffic_gives_no_verdict(self):
        before = observation({'1/1/1': 1, '1/1/2': 6})
        result = compare_observations(before, observation({'1/1/2': 6}))
        assert result['verdict'] == INCONCLUSIVE
        assert result['forwarding_regression'] is False
        assert result['missing_project_groups'] == ['1/1/1']

    def test_only_single_sightings_missing_but_as_broad_traffic_is_unchanged(self):
        before = observation({'1/1/1': 1, '1/1/2': 6})
        result = compare_observations(before, observation({'1/1/2': 6, '1/1/3': 2}))
        assert (result['verdict'], result['forwarding_regression']) == ('unverändert', False)
        assert result['missing_project_groups'] == ['1/1/1']

    @pytest.mark.parametrize('before, after', [
        (observation({'1/1/1': 3}, duration=60), observation({}, duration=30)),
        (observation({'1/1/1': 3}), observation({}, project=['1/1/1'])),
        (observation({'5/0/0': 9}), observation({})),
    ])
    def test_windows_that_cannot_be_compared_give_no_verdict(self, before, after):
        result = compare_observations(before, after)
        assert result['verdict'] == INCONCLUSIVE
        assert result['forwarding_regression'] is False
        assert result['missing_project_groups'] == []

    def test_regression_reason_names_the_number_of_missing_groups(self):
        result = compare_observations(observation({'1/1/1': 2, '1/1/2': 3, '1/1/3': 4}), observation({'1/1/3': 4}))
        unchanged = compare_observations(observation({'1/1/1': 2}), observation({'1/1/1': 2}))
        assert '2' in result['reason'] and '2' not in unchanged['reason']
        assert result['reason'].source != unchanged['reason'].source

    @pytest.mark.parametrize('before, after', [
        (observation({'1/1/1': 3}, duration=60), observation({}, duration=30)),
        (observation({'1/1/1': 3}), observation({}, project=['1/1/1'])),
        (observation({'5/0/0': 9}), observation({})),
        (observation({'1/1/1': 1, '1/1/2': 6}), observation({'1/1/2': 6})),
        (observation({'1/1/1': 1, '1/1/2': 6}), observation({'1/1/2': 6, '1/1/3': 2})),
        (observation({'1/1/1': 5}), observation({})),
        (observation({'1/1/1': 5}), observation({'1/1/1': 5})),
    ])
    def test_every_reason_reaches_the_user_translated(self, before, after):
        with using_language('de'):
            reason = compare_observations(before, after)['reason']
        assert reason.source in i18n.catalog('de') and reason != english(reason)


def test_the_refusal_of_an_empty_window_is_translated():
    with using_language('de'), pytest.raises(ValueError) as caught:
        asyncio.run(observe_groups(stream([]), duration_s=0, project_groups=PROJECT))
    assert str(caught.value) in i18n.catalog('de').values()
