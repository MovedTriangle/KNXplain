"""Text parameters: type limits, explicit decoding and validated edits."""
from fixture_data import current_archive
from xml.etree import ElementTree

import pytest
from application_fixtures import A, app_xml

from knxplain.configuration.decoding import _valid_scalar, decode_snapshot
from knxplain.devices.profile import DeviceProfile
from knxplain.products.application import Application
from knxplain.products.parameters import describe_parameters, validate_parameters


def text_app(bits):
    """The synthetic application with one visible, editable text parameter of the given TypeText size."""
    types = f'<ParameterTypes><ParameterType Id="{A}_PT-1"><TypeText SizeInBit="{bits}"/></ParameterType></ParameterTypes>'
    xml = app_xml(f'<ParameterRefRef RefId="{A}_P-1_R-1"/>', extra_static=types)
    xml = xml.replace(f'<Parameter Id="{A}_P-1" Name="mode" Value="0"/>', f'<Parameter Id="{A}_P-1" Name="mode" Value="0" ParameterType="{A}_PT-1"/>')
    return Application(ElementTree.fromstring(xml))


@pytest.mark.parametrize('bits,kind,max_bytes', [('8', 'text', 1), ('56', 'text', 7), ('8200', 'text', 1025), ('1048568', 'text', 131071),
                                                 ('0', 'unsupported', None), ('7', 'unsupported', None), ('12', 'unsupported', None),
                                                 ('1048575', 'unsupported', None), ('1048576', 'unsupported', None), ('x', 'unsupported', None)])
def test_a_text_parameter_takes_whole_bytes_within_the_schema_limits(bits, kind, max_bytes):
    row = next(r for r in describe_parameters(text_app(bits)) if r['id'] == f'{A}_P-1_R-1')
    assert (row['kind'], row.get('max_bytes')) == (kind, max_bytes)


def test_an_edit_longer_than_the_text_field_is_refused():
    app = text_app('32')
    validate_parameters(app, {f'{A}_P-1_R-1': 'Lich'})
    with pytest.raises(ValueError):
        validate_parameters(app, {f'{A}_P-1_R-1': 'Licht'})


def test_stored_text_values_longer_than_the_field_are_invalid():
    """Kept private: a stored text never exceeds its field in characters (one byte at least per character), so no reading reaches it."""
    info = {'kind': 'text', 'max_bytes': 4, 'encoding': 'ISO-8859-1'}
    assert _valid_scalar('Licht'[:4], info) and not _valid_scalar('Licht', info)


@pytest.fixture(scope='module')
def enertex():
    return DeviceProfile.from_archive(current_archive('1.1.19'))


def decode(profile, **options):
    return decode_snapshot(profile.application, profile.snapshot, address=profile.address,
                           product_sha256=profile.product_sha256, **options)


def test_the_decoding_cache_keeps_the_reasons_of_each_language_apart(enertex):
    from knxplain.i18n import set_language
    set_language('en')
    english = {row['reason'] for row in decode(enertex)['parameters'] if row.get('reason')}
    set_language('de')
    german = {row['reason'] for row in decode(enertex)['parameters'] if row.get('reason')}
    assert 'No supported memory assignment.' in english and 'Keine unterstützte Speicherzuordnung.' in german
    assert not english & german


def test_text_parameters_expose_editing_only_with_product_write_access(enertex):
    rows = [row for row in describe_parameters(enertex.application) if row['kind'] == 'text']
    assert rows and any(row['editable'] for row in rows)
    assert all(not row['editable'] for row in rows if row['access']!='ReadWrite')
    assert all(row['max_bytes'] >= 1 and 'pattern' in row for row in rows)
    with pytest.raises(ValueError):
        validate_parameters(enertex.application, {rows[0]['id']: '\0'})


def test_display_decoding_reads_stored_text_and_leaves_the_rest_unchanged(enertex):
    text_ids = {row['id'] for row in describe_parameters(enertex.application) if row['kind'] == 'text'}
    plain, shown = decode(enertex), decode(enertex, decode_text=True)
    decoded = [row for row in shown['parameters'] if row['id'] in text_ids and row['status'] == 'decoded']
    assert decoded and all(isinstance(row['value'], str) and row['raw_hex'] for row in decoded)
    changed = {row['id'] for row, other in zip(plain['parameters'], shown['parameters']) if row != other}
    assert changed <= text_ids and changed
    assert plain['values'].items() <= shown['values'].items()
