"""The age of a stored reading: fresh up to 24 hours, then stale.

A reading from the future or without a usable time stamp is never recent."""
from datetime import datetime, timedelta, timezone

import pytest

from downloads.ids import safe_id
from knxplain.projects import reading_age as module
from knxplain.projects.reading_age import reading_age, with_reading_age

NOW = datetime(2026, 5, 10, 12, 0, 0, tzinfo=timezone.utc)


def captured(**ago):
    return (NOW - timedelta(**ago)).isoformat()


class TestStates:
    def test_a_reading_of_one_hour_is_fresh_and_allows_the_transfer(self):
        stamp = captured(hours=1)

        answer = reading_age(stamp, NOW)

        assert answer == {'state': 'fresh', 'age_hours': 1.0, 'transfer_allowed': True, 'captured_at': stamp}

    def test_a_reading_of_exactly_24_hours_is_still_fresh(self):
        answer = reading_age(captured(hours=24), NOW)

        assert answer['state'] == 'fresh' and answer['transfer_allowed'] is True and answer['age_hours'] == 24.0

    def test_a_reading_one_second_older_than_24_hours_is_stale(self):
        stamp = captured(hours=24, seconds=1)

        answer = reading_age(stamp, NOW)

        assert answer['state'] == 'stale' and answer['transfer_allowed'] is False
        assert answer['age_hours'] == 24.0 and answer['captured_at'] == stamp

    def test_a_reading_of_this_very_moment_is_fresh_with_age_zero(self):
        answer = reading_age(NOW.isoformat(), NOW)

        assert answer['state'] == 'fresh' and answer['age_hours'] == 0.0

    def test_a_reading_one_second_in_the_future_is_invalid(self):
        stamp = (NOW + timedelta(seconds=1)).isoformat()

        answer = reading_age(stamp, NOW)

        assert answer == {'state': 'invalid', 'age_hours': None, 'transfer_allowed': False, 'captured_at': stamp}

    def test_no_time_stamp_means_missing(self):
        answer = reading_age(None, NOW)

        assert answer == {'state': 'missing', 'age_hours': None, 'transfer_allowed': False, 'captured_at': None}

    def test_the_age_is_given_in_hours_with_two_decimals(self):
        answer = reading_age(captured(hours=1, minutes=20), NOW)

        assert answer['age_hours'] == 1.33


class TestUnusableTimeStamps:
    @pytest.mark.parametrize('stamp', ['yesterday', '', '2026-13-45T00:00:00+00:00'], ids=safe_id)
    def test_a_text_that_is_no_date_is_invalid_and_kept(self, stamp):
        answer = reading_age(stamp, NOW)

        assert answer == {'state': 'invalid', 'age_hours': None, 'transfer_allowed': False, 'captured_at': stamp}

    def test_a_time_stamp_without_a_zone_is_invalid(self):
        stamp = '2026-05-10T11:00:00'

        answer = reading_age(stamp, NOW)

        assert answer['state'] == 'invalid' and answer['captured_at'] == stamp

    @pytest.mark.parametrize('make', [lambda: 5, lambda: 1.5, lambda: ['2026-05-10T11:00:00+00:00']],
                             ids=['integer', 'float', 'list'])
    def test_a_value_that_is_no_text_is_invalid_and_not_reported_back(self, make):
        answer = reading_age(make(), NOW)

        assert answer['state'] == 'invalid' and answer['captured_at'] is None
        assert answer['transfer_allowed'] is False


class TestWithReadingAge:
    def test_the_description_keeps_its_keys_and_gets_the_age(self):
        stamp = captured(hours=2)
        description = {'device': 'd', 'reading': {'captured_at': stamp, 'other': 1}}

        result = with_reading_age(description, NOW)

        assert result['device'] == 'd' and result['reading'] == {'captured_at': stamp, 'other': 1}
        assert result['reading_age'] == reading_age(stamp, NOW)
        assert 'reading_age' not in description

    @pytest.mark.parametrize('make', [lambda: {}, lambda: {'reading': None}, lambda: {'reading': 'text'},
                                      lambda: {'reading': {}}, lambda: {'reading': {'captured_at': None}}],
                             ids=['no_reading', 'reading_none', 'reading_text', 'reading_empty', 'stamp_none'])
    def test_a_description_without_a_stamp_is_missing(self, make):
        result = with_reading_age(make(), NOW)

        assert result['reading_age']['state'] == 'missing'

    def test_the_given_time_is_used_instead_of_the_clock(self, monkeypatch):
        monkeypatch.setattr(module, '_now', lambda: NOW + timedelta(days=30))
        description = {'reading': {'captured_at': captured(hours=1)}}

        result = with_reading_age(description, NOW)

        assert result['reading_age']['state'] == 'fresh'

    def test_without_a_time_the_clock_decides(self, monkeypatch):
        monkeypatch.setattr(module, '_now', lambda: NOW + timedelta(hours=30))
        description = {'reading': {'captured_at': NOW.isoformat()}}

        result = with_reading_age(description)

        assert result['reading_age']['state'] == 'stale' and result['reading_age']['age_hours'] == 30.0


class TestClock:
    def test_the_clock_gives_the_current_time_in_utc(self):
        before = datetime.now(timezone.utc)

        now = module._now()

        assert now.utcoffset() == timedelta(0)
        assert before <= now <= datetime.now(timezone.utc)

    def test_a_reading_of_this_moment_is_fresh_by_the_real_clock(self):
        stamp = datetime.now(timezone.utc).isoformat()

        result = with_reading_age({'reading': {'captured_at': stamp}})

        assert result['reading_age']['state'] == 'fresh'
