"""Parameters without device memory (ETS-only, e.g. channel description texts) are local: editable, never programmed."""
import pytest

from cross_cutting import test_parameter_memory
from cross_cutting.test_configuration import A, ENABLE, XML
from knxplain.configuration.image import build_image
from knxplain.products.parameters import describe_parameters
from knxplain.projects.parameter_search import search_parameters

NOTE = A + "_P-4_R-4"
LOCAL_XML = (XML
    .replace('</ParameterTypes>', '<ParameterType Id="TEXT"><TypeText SizeInBit="400"/></ParameterType></ParameterTypes>')
    .replace('</Parameters>', '<Parameter Id="P4" Name="DescriptionTextChannel_0" Text="Additional text" ParameterType="TEXT" Value=""/></Parameters>')
    .replace('</ParameterRefs>', f'<ParameterRef Id="{NOTE}" RefId="P4"/></ParameterRefs>')
    .replace(f'<ParameterRefRef RefId="{ENABLE}"/>', f'<ParameterRefRef RefId="{ENABLE}"/><ParameterRefRef RefId="{NOTE}"/>'))


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(test_parameter_memory, 'XML', LOCAL_XML)
    return test_parameter_memory.fixture(tmp_path)


def test_a_parameter_without_device_memory_is_local_and_editable(local):
    _, app, _ = local
    rows = {r['id']: r for r in describe_parameters(app)}
    assert rows[NOTE]['local'] is True and rows[NOTE]['editable'] is True and rows[NOTE]['kind'] == 'text'
    assert rows[ENABLE]['local'] is False
    assert not any(r['local'] for key, r in rows.items() if key != NOTE)


def test_only_texts_that_steer_nothing_are_local(tmp_path, monkeypatch):
    switch, steering_text = A + "_P-5_R-5", A + "_P-6_R-6"
    xml = (LOCAL_XML
        .replace('</Parameters>', '<Parameter Id="P5" Name="Scenes" Text="Szenen" ParameterType="BOOL" Value="0"/>'
                                  '<Parameter Id="P6" Name="Mode text" Text="Modus" ParameterType="TEXT" Value="a"/></Parameters>')
        .replace('</ParameterRefs>', f'<ParameterRef Id="{switch}" RefId="P5"/><ParameterRef Id="{steering_text}" RefId="P6"/></ParameterRefs>')
        .replace('</Channel>', f'<choose ParamRefId="{steering_text}"><when test="a"><ParameterRefRef RefId="{switch}"/></when></choose></Channel>'))
    monkeypatch.setattr(test_parameter_memory, 'XML', xml)
    _, app, _ = test_parameter_memory.fixture(tmp_path)
    rows = {r['id']: r for r in describe_parameters(app)}
    assert rows[NOTE]['local'] is True
    assert rows[switch]['local'] is False and rows[steering_text]['local'] is False


VARIANT, CALC_IN = A + "_P-5_R-5", A + "_P-6_R-6"


def written_rows(tmp_path, monkeypatch, dynamic: str) -> dict:
    """A memoryless choice (like the variant of a power supply) and a memoryless field that feeds a calculation."""
    xml = (LOCAL_XML
        .replace('</Parameters>', '<Parameter Id="P5" Name="eVariant" Text="Variant" ParameterType="BOOL" Value="0"/>'
                                  '<Parameter Id="P6" Name="Input" Text="Eingabe" ParameterType="BOOL" Value="0"/></Parameters>')
        .replace('</ParameterRefs>', f'<ParameterRef Id="{VARIANT}" RefId="P5"/><ParameterRef Id="{CALC_IN}" RefId="P6"/></ParameterRefs>')
        .replace('</Channel>', dynamic + '</Channel>'))
    monkeypatch.setattr(test_parameter_memory, 'XML', xml)
    _, app, _ = test_parameter_memory.fixture(tmp_path)
    return {r['id']: r for r in describe_parameters(app)}


def test_written_says_whether_a_value_reaches_device_memory(tmp_path, monkeypatch):
    # Decision of the user (29.11.2026): a field without device memory is skipped by a job with a note, never refused as an error.
    rows = written_rows(tmp_path, monkeypatch, f'<choose ParamRefId="{VARIANT}"><when test="0"><ParameterRefRef RefId="{ENABLE}"/></when></choose>'
                        f'<ParameterCalculation><LParameters><ParameterRefRef RefId="{CALC_IN}"/></LParameters></ParameterCalculation>')
    assert rows[ENABLE]['written'] is True  # own memory
    assert rows[VARIANT]['written'] is False and rows[VARIANT]['local'] is False  # steers, but has no bytes: skipped with a note
    assert rows[CALC_IN]['written'] is True  # reaches the device through the derived value
    assert rows[NOTE]['written'] is False


def variant_fixture(tmp_path, monkeypatch):
    xml = (LOCAL_XML
        .replace('</Parameters>', '<Parameter Id="P5" Name="eVariant" Text="Variant" ParameterType="BOOL" Value="0"/></Parameters>')
        .replace('</ParameterRefs>', f'<ParameterRef Id="{VARIANT}" RefId="P5"/></ParameterRefs>')
        .replace('</Channel>', f'<ParameterRefRef RefId="{VARIANT}"/><choose ParamRefId="{VARIANT}"><when test="0"><ParameterRefRef RefId="{ENABLE}"/></when>'
                               f'<when test="1"><ParameterRefRef RefId="{ENABLE}"/></when></choose></Channel>'))
    monkeypatch.setattr(test_parameter_memory, 'XML', xml)
    return test_parameter_memory.fixture(tmp_path)


def test_a_field_without_device_memory_is_skipped_and_named_not_refused(tmp_path, monkeypatch):
    _, app, snapshot = variant_fixture(tmp_path, monkeypatch)
    image = build_image(app, snapshot, {VARIANT: '1', ENABLE: '0'}, address='1.1.1', product_sha256=snapshot['source_sha256'])
    assert {c.get('id') for c in image['changes']} >= {ENABLE} and VARIANT not in {c.get('id') for c in image['changes']}
    assert image['not_written'] == [{'id': VARIANT, 'text': 'Variant'}]
    alone = build_image(app, snapshot, {VARIANT: '1'}, address='1.1.1', product_sha256=snapshot['source_sha256'])
    assert [s['data_hex'] for s in alone['segments']] == [s['data_hex'] for s in snapshot['segments']]  # nothing written


def test_a_draft_of_only_fields_without_memory_says_why_there_is_nothing_to_program(tmp_path, monkeypatch):
    from knxplain.programming.service import nothing_to_write_text
    _, app, _ = variant_fixture(tmp_path, monkeypatch)
    text = nothing_to_write_text(app, {VARIANT: '1'})
    assert 'nur Felder ohne Speicher im Gerät (Variant)' in text and 'bleiben im Projekt' in text


def test_the_search_marks_local_hits(local):
    _, app, _ = local
    hits = {h['id']: h for h in search_parameters(describe_parameters(app), '', False, False, ())['hits']}
    assert hits[NOTE]['local'] is True and hits[ENABLE]['local'] is False


def test_a_draft_of_only_local_fields_says_there_is_nothing_to_program(local):
    from knxplain.programming.service import nothing_to_write_text
    _, app, _ = local
    assert 'nur lokale Felder' in nothing_to_write_text(app, {NOTE: 'EG - Flur Raumlicht'})
    assert 'bereits in der gespeicherten Aufnahme' in nothing_to_write_text(app, {NOTE: 'x', ENABLE: '0'})
    assert 'bereits in der gespeicherten Aufnahme' in nothing_to_write_text(app, {})


def test_a_local_edit_is_not_programmed_and_the_device_edit_still_is(local):
    _, app, snapshot = local
    image = build_image(app, snapshot, {NOTE: 'EG - Flur Raumlicht', ENABLE: '0'}, address='1.1.1',
                        product_sha256=snapshot['source_sha256'])
    changed = {c.get('id') for c in image['changes']}
    assert NOTE not in changed and ENABLE in changed
    only_local = build_image(app, snapshot, {NOTE: 'EG - Flur Raumlicht'}, address='1.1.1', product_sha256=snapshot['source_sha256'])
    assert [s['data_hex'] for s in only_local['segments']] == [s['data_hex'] for s in snapshot['segments']]
