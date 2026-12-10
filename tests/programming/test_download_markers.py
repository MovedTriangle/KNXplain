"""C9: the ETS download marker AS-4BAD of the Gira 2160 00 (capture of 2026-12-09)."""
import pytest

from knxplain.configuration.captured_regions import memory_regions
from knxplain.downloads.markers import accepted_after_restart, marker_at, marker_for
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


def regions(marker_hex, *, application=GIRA, read_hex='00'):
    source = {'application': application, 'segments': [{'id': 'S', 'address': 100, 'size': 1, 'data_hex': read_hex}],
              'supplemental_segments': [{'id': SEGMENT, 'address': 19373, 'size': 2, 'data_hex': marker_hex}]}
    return memory_regions(source, ('segments',))


def test_written_and_reset_marker_compare_equal():
    assert regions('0101') == regions('0001')


def test_a_wrong_marker_value_stays_different():
    assert regions('0100') != regions('0001')


def test_other_regions_stay_exact():
    assert regions('0101', read_hex='01') != regions('0001')


def test_another_application_is_not_normalized():
    other = 'M-0008_A-0000-11-0000'
    assert regions('0101', application=other) != regions('0001', application=other)


def test_the_gira_fixture_passes_scope_and_post_job_check():
    """Real reading of 1.1.4: the unchanged image writes the marker as ETS does, and a reading with the firmware reset
    after the job equals the image."""
    import copy
    import hashlib
    import json

    from fixture_data import fixture_path
    from knxplain.configuration.image import build_image
    from knxplain.products.application import Application
    from knxplain.programming.scope import validate_job_scope

    product = fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    snapshot = json.loads(fixture_path('projects/haus/device-readings/1.1.4.json').read_text())['snapshot']
    app = Application.load(product, snapshot['application'])
    image = build_image(app, snapshot, {}, address='1.1.4',
                        product_sha256=hashlib.sha256(product.read_bytes()).hexdigest())
    validate_job_scope(app, image, {}, SERIAL)
    fresh = copy.deepcopy(snapshot)
    next(s for s in fresh['supplemental_segments'] if s['id'] == SEGMENT)['data_hex'] = '0001'
    kinds = ('segments', 'table_segments')
    assert memory_regions(fresh, kinds) == memory_regions(image, kinds)


def gira_table_image(*, marker_in_reading=True):
    """Real reading of 1.1.4 with a table configuration that keeps every link and flag."""
    import copy
    import hashlib
    import json

    from fixture_data import fixture_path
    from knxplain.configuration.image import build_image
    from knxplain.products.application import Application

    product = fixture_path('projects/haus/products/Gira_ETS6_product_data.knxprod')
    snapshot = json.loads(fixture_path('projects/haus/device-readings/1.1.4.json').read_text())['snapshot']
    if not marker_in_reading:
        snapshot['supplemental_segments'] = [s for s in snapshot['supplemental_segments'] if s['id'] != SEGMENT]
    app = Application.load(product, snapshot['application'])
    tables = {'links': copy.deepcopy(snapshot['tables']['links']), 'flags': {}}
    return app, build_image(app, snapshot, {}, address='1.1.4', table_configuration=tables,
                            product_sha256=hashlib.sha256(product.read_bytes()).hexdigest())


def test_an_unchanged_table_configuration_passes_the_rebuild_check_with_the_marker():
    from knxplain.programming.scope import validate_job_scope

    app, image = gira_table_image()
    validate_job_scope(app, image, {}, SERIAL)


def test_the_rebuild_check_refuses_a_marker_that_the_reading_does_not_hold():
    from knxplain.programming.scope import _require_unchanged_rebuild

    app, image = gira_table_image(marker_in_reading=False)
    with pytest.raises(ValueError):
        _require_unchanged_rebuild(app, image)


def test_only_the_written_marker_may_read_back_reset_after_the_restart():
    assert accepted_after_restart(GIRA, 19373, 2, '0101') == {'0101', '0001'}
    assert accepted_after_restart(GIRA, 19373, 2, '0100') == {'0100'}
    assert accepted_after_restart(GIRA, 19374, 2, '0101') == {'0101'}
    assert accepted_after_restart('M-0008_A-0000-11-0000', 19373, 2, '0101') == {'0101'}


def test_marker_lookup():
    assert marker_for(GIRA, SEGMENT).readback_hex == '0001'
    assert marker_at(GIRA, 19373, 2) is marker_for(GIRA, SEGMENT)
    assert marker_at(GIRA, 19374, 2) is None
