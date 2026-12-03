"""A5 on 1.1.7: two parameters share one memory byte. A real par job that changes one must not expect the
other to keep its old value in the readback (job afe36936, delivery_unknown)."""
from fixture_data import current_archive
import copy
import hashlib

import pytest

from knxplain.programming.job import check_snapshot, context_for

RAW = current_archive('1.1.7')
WHITE_OFF = 'M-0064_A-1841-10-47E1_UP-1991_R-2052'  # PAR_PWM_WHITE_2_BRIGHTNESS_OFF, byte 14900
GREEN_OFF = 'M-0064_A-1841-10-47E1_UP-1989_R-2050'  # PAR_PWM_GREEN_OFF_HI, the same byte


def readback(image, **segment_changes):
    """The device after a correct job: the reading with the written segment bytes."""
    snapshot = copy.deepcopy(image['source_snapshot'])
    written = {segment['id']: segment['data_hex'] for segment in image['segments']}
    for segment in snapshot['segments']:
        segment['data_hex'] = segment_changes.get(segment['id'], written.get(segment['id'], segment['data_hex']))
        segment['sha256'] = hashlib.sha256(bytes.fromhex(segment['data_hex'])).hexdigest()
    return snapshot


def context(value):
    return context_for(RAW, {WHITE_OFF: value}, '00837b821459', simulated=False, download_mode='par',
                       proven_partial_modes=frozenset({'par'}))


def test_a_changed_parameter_that_shares_its_byte_with_an_alias_is_verified():
    ctx = context('30')
    decoded = check_snapshot(ctx, readback(ctx.candidate()), desired=True)
    assert decoded['values'][WHITE_OFF] == '30' and decoded['values'][GREEN_OFF] == '30'


def test_a_readback_without_the_requested_value_still_fails():
    ctx = context('30')
    image = ctx.candidate()
    with pytest.raises(ValueError):
        check_snapshot(ctx, readback(image, **{s['id']: s['data_hex'] for s in image['source_snapshot']['segments']}),
                       desired=True)
