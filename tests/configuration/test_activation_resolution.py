"""Device-first object activation: decoded memory, link evidence, manufacturer defaults, conflicts."""
from xml.etree import ElementTree

import pytest

from knxplain.configuration.activation_resolution import (CONFLICT, DEFAULT, DEVICE, LINK, requested_activation,
                                                          resolve_activation)
from knxplain.products.application import Application

A = 'M-0001_A-1'
NS = 'http://knx.org/xml/project/23'


def _parameter(name, default, memory, kind='E'):
    storage = f'<Memory CodeSegment="{A}_AS-0100" Offset="{memory}" BitOffset="0"/>' if memory is not None else ''
    return (f'<Parameter Id="{A}_P-{name}" Name="{name}" ParameterType="{A}_PT-{kind}" Text="{name}" '
            f'Value="{default}">{storage}</Parameter>')


def _object(number, ref):
    return f'<ComObject Id="{A}_O-{number}" Number="{number}" Text="O{number}" ObjectSize="1 Bit"/>', \
        f'<ComObjectRef Id="{A}_O-{number}_R-{ref}" RefId="{A}_O-{number}"/>'


def _when(value, body):
    """`body` is a list of object refs ('1_R-1') or nested XML."""
    test = 'default="true"' if value == 'default' else f'test="{value}"'
    inner = body if isinstance(body, str) else ''.join(f'<ComObjectRefRef RefId="{A}_O-{r}"/>' for r in body)
    return f'<when {test}>{inner}</when>'


def _choose(name, branches):
    return f'<choose ParamRefId="{A}_P-{name}_R-{name}">{"".join(_when(v, b) for v, b in branches.items())}</choose>'


def build_app(params, objects, dynamic, names):
    refs = ''.join(f'<ParameterRef Id="{A}_P-{n}_R-{n}" RefId="{A}_P-{n}"/>' for n in names)
    xml = f"""<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0001"><ApplicationPrograms>
<ApplicationProgram Id="{A}" Name="Test" ApplicationNumber="1" ApplicationVersion="1" MaskVersion="MV-0705"><Static>
  <Code><AbsoluteSegment Id="{A}_AS-0100" Address="256" Size="4"/></Code>
  <ParameterTypes><ParameterType Id="{A}_PT-E" Name="E"><TypeRestriction Base="Value" SizeInBit="8">
    <Enumeration Text="0" Value="0" Id="{A}_PT-E_EN-0"/><Enumeration Text="1" Value="1" Id="{A}_PT-E_EN-1"/>
  </TypeRestriction></ParameterType>
  <ParameterType Id="{A}_PT-N" Name="N"><TypeNumber Type="unsignedInt" SizeInBit="8"/></ParameterType>
  </ParameterTypes>
  <Parameters>{''.join(params)}</Parameters><ParameterRefs>{refs}</ParameterRefs>
  <ComObjectTable>{''.join(o for o, _ in dict(objects).items())}</ComObjectTable>
  <ComObjectRefs>{''.join(r for _, r in objects)}</ComObjectRefs>
</Static><Dynamic><Channel Text="K">{dynamic}</Channel></Dynamic></ApplicationProgram>
</ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return Application(ElementTree.fromstring(xml))


def synthetic_app():
    """A (no memory, default 0) enables object 1 only with 1. B (no memory, default 1) enables object 2 with 1.
    M (memory) enables object 3 with 1. C (no memory, default 0) enables object 4 with either reference."""
    params = [_parameter('A', 0, None), _parameter('B', 1, None), _parameter('M', 0, 0), _parameter('C', 0, None)]
    objects = [_object(1, 1), _object(2, 2), _object(3, 3), _object(4, 4), _object(4, 5)]
    dynamic = (_choose('A', {'0': [], '1': ['1_R-1']}) + _choose('B', {'0': [], '1': ['2_R-2']})
               + _choose('M', {'0': [], '1': ['3_R-3']}) + _choose('C', {'0': ['4_R-4'], 'default': ['4_R-5']}))
    return build_app(params, objects, dynamic, 'ABMC')


def key(name):
    return f'{A}_P-{name}_R-{name}'


def test_a_default_fills_a_selector_without_memory_when_no_evidence_contradicts():
    result = resolve_activation(synthetic_app(), {}, links=())
    assert result.numbers[2] is True and result.sources[2] == DEFAULT
    assert result.assigned[key('B')] == '1'


def test_link_evidence_overrides_a_contradicting_default():
    result = resolve_activation(synthetic_app(), {}, links={1})
    assert result.numbers[1] is True and result.sources[1] == LINK
    assert result.assigned[key('A')] == '1'


def test_without_links_the_contradicting_default_decides():
    result = resolve_activation(synthetic_app(), {}, links=None)
    assert result.numbers[1] is False and result.sources[1] == DEFAULT


def test_a_memory_backed_parameter_without_decoded_value_gets_no_default():
    result = resolve_activation(synthetic_app(), {}, links=())
    assert result.numbers[3] is None and key('M') not in result.assigned


def test_a_link_fixes_an_unreadable_memory_backed_selector():
    result = resolve_activation(synthetic_app(), {}, links={3})
    assert result.numbers[3] is True and result.sources[3] == LINK


def test_a_decoded_value_that_disables_a_linked_object_is_a_conflict():
    result = resolve_activation(synthetic_app(), {key('M'): '0'}, links={3})
    assert result.numbers[3] is None and result.sources[3] == CONFLICT
    assert 'Objekt 3' in result.conflicts[3] and 'verknüpft' in result.conflicts[3]


def test_a_decoded_value_decides_from_the_device():
    result = resolve_activation(synthetic_app(), {key('M'): '1'}, links={3})
    assert result.numbers[3] is True and result.sources[3] == DEVICE


def test_number_level_activation_when_the_selector_stays_open(monkeypatch):
    import knxplain.configuration.activation_resolution as resolution
    monkeypatch.setattr(resolution, '_default_candidates', lambda *args: {})
    result = resolve_activation(synthetic_app(), {}, links=())
    assert result.numbers[4] is True and 4 in result.open_numbers


def test_above_the_combination_limit_link_evidence_narrows_nothing(monkeypatch):
    import knxplain.configuration.activation_resolution as resolution
    monkeypatch.setattr(resolution, 'COMBINATION_LIMIT', 1)
    result = resolve_activation(synthetic_app(), {}, links={1, 3})
    assert result.numbers[3] is None and key('M') not in result.assigned


def test_the_request_overrides_carried_values_and_may_disable_a_linked_object():
    app = synthetic_app()
    before = resolve_activation(app, {}, links={1})
    after = requested_activation(app, before, {key('A'): '0'})
    assert after.numbers[1] is False and after.numbers[2] is True


def test_a_conflict_stays_unresolved_in_the_request():
    app = synthetic_app()
    before = resolve_activation(app, {key('M'): '0'}, links={3})
    after = requested_activation(app, before, {key('M'): '0'})
    assert after.numbers[3] is None and 3 in after.conflicts
    assert all(state is None for ref, state in after.refs.items() if app.object_ref(ref).number == 3)


@pytest.mark.parametrize('links', [None, (), {1}])
def test_resolution_never_overrides_decoded_values(links):
    result = resolve_activation(synthetic_app(), {key('A'): '0'}, links=links)
    assert key('A') not in result.assigned


def test_the_captured_object_table_leaves_contradicted_inferences_open():
    """Device data wins: a link- or default-decided reference whose size differs from the captured entry, or an
    inferred inactive object the capture shows active, stays open. A device decision is kept. Kept on the private
    helper: the size half needs a captured object table with a changed size byte, which the reading checksums refuse."""
    from dataclasses import replace
    from types import SimpleNamespace
    from knxplain.configuration.object_size import priority_code, size_code
    from knxplain.configuration.tables import _contradicted_inferences
    app = synthetic_app()
    resolved = resolve_activation(app, {key('M'): '1'}, links={1})
    ref = app.object_ref(f'{A}_O-1_R-1')
    same = SimpleNamespace(active=True, priority=priority_code(ref.priority), size_code=size_code(ref.object_size))
    other = replace(resolved, sources={1: LINK, 2: DEFAULT, 3: DEVICE},
                    numbers={1: True, 2: False, 3: True})
    captured = SimpleNamespace(objects=[same, SimpleNamespace(**{**vars(same), 'size_code': 7}), same,
                                        SimpleNamespace(**{**vars(same), 'size_code': 7})])
    assert _contradicted_inferences(app, captured, other) == {1, 2}
    captured.objects[1] = same
    assert _contradicted_inferences(app, captured, other) == {2}


def shared_selector_app():
    """S=1 enables objects 1 and 2. S=0 enables object 1 only with T=1. Object 2 needs S=1."""
    nested = _choose('T', {'1': ['1_R-1'], '0': []})
    dynamic = _choose('S', {'1': ['1_R-1', '2_R-2'], '0': nested})
    return build_app([_parameter('S', 0, None), _parameter('T', 0, None)], [_object(1, 1), _object(2, 2)],
                     dynamic, 'ST')


def test_a_shared_selector_joins_one_group_and_excludes_a_value_only_one_object_allows():
    result = resolve_activation(shared_selector_app(), {}, links={1, 2})
    assert result.assigned[key('S')] == '1'
    assert result.numbers[1] is True and result.numbers[2] is True and result.sources[2] == LINK


def test_links_that_no_assignment_keeps_active_together_are_a_conflict():
    """X=0 enables only object 1, X=1 only object 2; the device links both."""
    app = build_app([_parameter('X', 0, None)], [_object(1, 1), _object(2, 2)],
                    _choose('X', {'0': ['1_R-1'], '1': ['2_R-2']}), 'X')
    result = resolve_activation(app, {}, links={1, 2})
    assert result.numbers[1] is None and result.numbers[2] is None
    assert set(result.conflicts) == {1, 2} and 'keine Parameterbelegung' in result.conflicts[1]
    assert key('X') not in result.assigned


def test_a_contradicting_default_is_dropped_only_with_its_own_selectors():
    """Q is an integer selector (not enumerable): its default 0 disables the linked object 1. B is independent and
    keeps its default for object 2. Object 1 stays undecided, not inactive."""
    app = build_app([_parameter('Q', 0, None, kind='N'), _parameter('B', 1, None)],
                    [_object(1, 1), _object(2, 2)],
                    _choose('Q', {'1': ['1_R-1'], '0': []}) + _choose('B', {'1': ['2_R-2'], '0': []}), 'QB')
    result = resolve_activation(app, {}, links={1})
    assert result.assigned == {key('B'): '1'}
    assert result.numbers[1] is None and not result.conflicts
    assert result.numbers[2] is True and result.sources[2] == DEFAULT


def test_a_number_decided_by_link_evidence_alone_is_labelled_link():
    """L=1 (fixed by the link) leads to object 5 under both branches of K, with different references."""
    nested = _choose('K', {'0': ['5_R-6'], 'default': ['5_R-7']})
    app = build_app([_parameter('L', 0, None), _parameter('K', 0, None)], [_object(5, 6), _object(5, 7)],
                    _choose('L', {'0': [], '1': nested}), 'LK')
    result = resolve_activation(app, {}, links={5})
    assert result.numbers[5] is True and result.sources[5] == LINK


def test_fixed_values_that_break_a_linked_object_together_are_a_conflict():
    """Object 2 forces S=1, object 3 forces T=1. `Assign X := S` hides S from the path of object 1, so no group
    joins S with it. S=1 and T=1 together disable object 1 (X=1, then T=1)."""
    assign = f'<Assign TargetParamRefRef="{key("X")}" SourceParamRefRef="{key("S")}"/>'
    dynamic = (_choose('S', {'1': ['2_R-2'], '0': []}) + _choose('T', {'1': ['3_R-3'], '0': []}) + assign
               + _choose('X', {'0': ['1_R-1'], '1': _choose('T', {'0': ['1_R-1'], '1': []})}))
    app = build_app([_parameter('S', 0, None), _parameter('T', 0, None), _parameter('X', 0, 0)],
                    [_object(1, 1), _object(2, 2), _object(3, 3)], dynamic, 'STX')
    result = resolve_activation(app, {}, links={1, 2, 3})
    assert set(result.conflicts) == {1} and 'keine Parameterbelegung' in result.conflicts[1]
    assert result.numbers[1] is None and result.numbers[2] is True and result.numbers[3] is True


def test_a_requested_activation_that_rests_on_a_manufacturer_default_is_named():
    """The request sets the memory parameter M to 1; object 3 then depends on B, whose value is only the default."""
    from knxplain.configuration.activation_resolution import default_notes
    app = build_app([_parameter('M', 0, 0), _parameter('B', 1, None)], [_object(3, 3)],
                    _choose('M', {'0': [], '1': _choose('B', {'1': ['3_R-3'], '0': []})}), 'MB')
    before = resolve_activation(app, {key('M'): '0'}, links=())
    after = requested_activation(app, before, {key('M'): '1'})
    assert after.numbers[3] is True
    notes = default_notes(app, before, after, {key('M'): '1'})
    assert len(notes) == 1 and 'Objekt 3' in notes[0] and 'Herstellervorgabe' in notes[0]
    assert default_notes(app, before, requested_activation(app, before, {key('M'): '0'}), {key('M'): '0'}) == []


def test_image_notes_list_conflicts_before_default_notes():
    from knxplain.configuration.tables import activation_notes
    app = synthetic_app()
    before = resolve_activation(app, {key('M'): '0'}, links={3})
    after = requested_activation(app, before, {key('M'): '0', key('A'): '1'})
    notes = activation_notes(app, before, after, {key('M'): '0', key('A'): '1'})
    assert notes[0].startswith('Objekt 3 ist im Gerät verknüpft')
    assert len(notes) == 1  # object 1 is activated by the requested value A, not by a default


def test_a_default_that_breaks_a_linked_object_off_its_path_drops_every_default():
    """Plan C4: the default of S reaches object 1 only through `Assign T := S`, so S is not on the path of object 1
    and no group names it. The fallback of _defaults drops all defaults; object 1 stays undecided."""
    assign = f'<Assign TargetParamRefRef="{key("T")}" SourceParamRefRef="{key("S")}"/>'
    app = build_app([_parameter('S', 1, None), _parameter('T', 0, 0)], [_object(1, 1)],
                    assign + _choose('T', {'0': ['1_R-1'], '1': []}), 'ST')
    result = resolve_activation(app, {}, links={1})
    assert key('S') not in result.assigned and not result.defaulted
    assert result.numbers[1] is None and not result.conflicts


def test_selectors_on_the_path_of_a_broken_object_get_no_default(monkeypatch):
    """Plan C4: after _broken the open selectors on the path of the broken object are closed for defaults; an
    independent default stays. Kept on the patched `_broken`: after the fixed values disable an object, no undetermined
    selector is left on its path, so only a patch reaches this closing step."""
    import knxplain.configuration.activation_resolution as resolution
    app = build_app([_parameter('U', 0, None, kind='N'), _parameter('B', 1, None)], [_object(1, 1), _object(2, 2)],
                    _choose('U', {'1': ['1_R-1'], '0': []}) + _choose('B', {'1': ['2_R-2'], '0': []}), 'UB')
    monkeypatch.setattr(resolution, '_broken', lambda app, values, linked: {1: 'gebrochen'} if 1 in linked else {})
    result = resolve_activation(app, {}, links={1})
    assert key('U') not in result.assigned and result.assigned == {key('B'): '1'}
    assert result.conflicts == {1: 'gebrochen'}


def test_a_linked_object_disabled_through_an_assigned_selector_in_another_group_is_a_conflict():
    assign = f'<Assign TargetParamRefRef="{key("T")}" SourceParamRefRef="{key("S")}"/>'
    dynamic = _choose('S', {'0': [], '1': ['1_R-1']}) + assign + _choose('T', {'0': ['2_R-2'], '1': []})
    app = build_app([_parameter('S', 0, None), _parameter('T', 0, None)], [_object(1, 1), _object(2, 2)], dynamic, 'ST')
    result = resolve_activation(app, {}, links={1, 2})
    assert key('S') not in result.assigned and 1 in result.conflicts


def test_a_linked_object_with_a_reported_size_does_not_assign_the_selector():
    app = build_app([_parameter('S', 0, None)], [_object(1, 1), _object(2, 2)],
                    f'<ComObjectRefRef RefId="{A}_O-2_R-2"/>' + _choose('S', {'0': [], '1': ['1_R-1']}), 'S')
    assert key('S') not in resolve_activation(app, {}, links={1, 2}, sizes={2: 7}).assigned
