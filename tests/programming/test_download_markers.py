"""C9: the ETS download marker AS-4BAD of the Gira 2160 00 (capture of 2026-12-09)."""
import pytest

from knxplain.downloads.markers import marker_at, marker_for
from knxplain.programming.scope import validate_parameter_scope

GIRA = 'M-0008_A-20CD-11-777D-O000A'
SEGMENT = GIRA + '_AS-4BAD'
SERIAL = '000a06842a14'


def marker_image(data_hex, *, application=GIRA, supplemental=True):
    read = {'id': 'S', 'address': 100, 'data_hex': '00'}
    marker = {'id': SEGMENT, 'address': 19373, 'size': 2}
    source = {'segments': [read],
              'supplemental_segments': [{**marker, 'data_hex': '0001'}] if supplemental else []}
    return {'application': application, 'parameters': {}, 'changes': [], 'source_snapshot': source,
            'segments': [read, {**marker, 'data_hex': data_hex}]}


def test_the_registered_marker_passes_the_scope_check():
    validate_parameter_scope(marker_image('0101'), {}, SERIAL)


def test_a_marker_with_other_bytes_is_refused():
    with pytest.raises(ValueError, match='AS-4BAD'):
        validate_parameter_scope(marker_image('0100'), {}, SERIAL)


def test_a_marker_of_another_application_is_refused():
    with pytest.raises(ValueError, match='nicht ausgelesen'):
        validate_parameter_scope(marker_image('0101', application='M-0008_A-0000-11-0000'), {}, SERIAL)


def test_a_marker_missing_from_the_reading_is_refused():
    with pytest.raises(ValueError, match='nicht ausgelesen'):
        validate_parameter_scope(marker_image('0101', supplemental=False), {}, SERIAL)


def test_marker_lookup():
    assert marker_for(GIRA, SEGMENT).readback_hex == '0001'
    assert marker_at(GIRA, 19373, 2) is marker_for(GIRA, SEGMENT)
    assert marker_at(GIRA, 19374, 2) is None
