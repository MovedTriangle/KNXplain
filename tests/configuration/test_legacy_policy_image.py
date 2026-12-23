"""ETS parameter policy contribution to a capture-preserving image, built from small product XML."""
import hashlib
import re
from collections import namedtuple
from xml.etree import ElementTree

import pytest
from xknx.dpt import DPT2ByteFloat

from configuration.conftest import APP, application_xml, refused
from knxplain.configuration.legacy_image import (
    _PolicyImage, apply_parameter_contributions, build_legacy_parameter_image, prepare_missing_parameter_segments)
from knxplain.products.application import Application

SEG = f'{APP}_AS-T'
MD = f'{APP}_MD-1'
MODULE = f'{APP}_M-1'
OTHER = f'{APP}_AS-U'
TYPES = f'''<ParameterTypes>
 <ParameterType Id="{APP}_PT-Byte"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="200"/>
 </ParameterType>
 <ParameterType Id="{APP}_PT-Signed"><TypeNumber Type="signedInt" SizeInBit="8" minInclusive="-100" maxInclusive="100"/>
 </ParameterType>
 <ParameterType Id="{APP}_PT-Bit"><TypeNumber Type="unsignedInt" SizeInBit="1" minInclusive="0" maxInclusive="1"/>
 </ParameterType>
 <ParameterType Id="{APP}_PT-Nibble"><TypeNumber Type="unsignedInt" SizeInBit="4" minInclusive="0" maxInclusive="15"/>
 </ParameterType>
 <ParameterType Id="{APP}_PT-Word"><TypeNumber Type="unsignedInt" SizeInBit="16" minInclusive="0" maxInclusive="60000"/>
 </ParameterType>
 <ParameterType Id="{APP}_PT-Enum"><TypeRestriction Base="Value" SizeInBit="2">
  <Enumeration Text="A" Value="0"/><Enumeration Text="B" Value="1"/><Enumeration Text="C" Value="2"/>
 </TypeRestriction></ParameterType>
 <ParameterType Id="{APP}_PT-Time"><TypeTime Unit="Seconds" SizeInBit="8" maxInclusive="100"/></ParameterType>
 <ParameterType Id="{APP}_PT-Temp"><TypeFloat Encoding="DPT 9" minInclusive="-20" maxInclusive="40"/></ParameterType>
 <ParameterType Id="{APP}_PT-Single"><TypeFloat Encoding="IEEE-754 Single" minInclusive="-100" maxInclusive="100"/>
 </ParameterType>
 <ParameterType Id="{APP}_PT-Text"><TypeText SizeInBit="32"/></ParameterType>
 <ParameterType Id="{APP}_PT-Color"><TypeColor SizeInBit="24"/></ParameterType>
 <ParameterType Id="{APP}_PT-Select"><TypeNone/></ParameterType>
 <ParameterType Id="{APP}_PT-Opaque"><TypeRestriction Base="Value" SizeInBit="8"/></ParameterType>
</ParameterTypes>'''
Run = namedtuple('Run', 'result image app')


def rid(name):
    return f'{APP}_P-{name}_R-1'


def param(name, kind='Byte', *, value=None, offset=0, bit=0, segment=SEG, hidden=False, always=None, ref_value=None,
          location=None, parameter_extra='', ref_extra=''):
    """(Parameter XML, ParameterRef XML) of a memory backed parameter."""
    memory = f'<Memory CodeSegment="{segment}" Offset="{offset}" BitOffset="{bit}"/>'
    where = location if location is not None else memory
    attributes = ''.join([f' Value="{value}"' if value is not None else '',
                          f' LegacyPatchAlways="{always}"' if always is not None else '', parameter_extra])
    reference = ''.join([f' Value="{ref_value}"' if ref_value is not None else '',
                         ' Access="None"' if hidden else '', ref_extra])
    return (f'<Parameter Id="{APP}_P-{name}" ParameterType="{APP}_PT-{kind}"{attributes}>{where}</Parameter>',
            f'<ParameterRef Id="{rid(name)}" RefId="{APP}_P-{name}"{reference}/>')


def module_defs(static, dynamic):
    return (f'<ModuleDefs><ModuleDef Id="{MD}"><Static>{static}</Static><Dynamic>{dynamic}</Dynamic></ModuleDef>'
            '</ModuleDefs>')


def module_id(key):
    """Id of a module definition item inside the instance MODULE."""
    return Application.instance_id(MD, MODULE, f'{MD}_{key}')


def build(params, *, values=None, image_parameters=None, options='DownloadInvisibleParameters="DefaultValue"',
          program='MinEtsVersion="5.0"', dynamic=None, inactive=(), size=8, data='00' * 8, segments=None,
          properties=(), background=None, text_encoding=None, selectors=None, extra_static='', extra_code='',
          report_names=None, modules='', no_code=False, minimal_image=False, drop_keys=()):
    """Build the product, the captured image and the report, then run build_legacy_parameter_image."""
    refs = ''.join(r for _, r in params)
    if dynamic is None:
        dynamic = ''.join(f'<ParameterRefRef RefId="{r}"/>' for r in _refs(params) if r not in inactive)
    static = (f'<Options {options}/>' if options is not None else '') + TYPES + extra_static
    code = f'<AbsoluteSegment Id="{SEG}" Address="256" Size="{size}"/>{extra_code}'
    xml = application_xml(program=program, code=code,
                          static=static + f'<Parameters>{"".join(p for p, _ in params)}</Parameters>'
                          f'<ParameterRefs>{refs}</ParameterRefs>', dynamic=dynamic)
    if no_code:
        xml = xml.replace('<Code>', '<Skipped>').replace('</Code>', '</Skipped>')
    app = Application(ElementTree.fromstring(xml.replace('<Dynamic>', modules + '<Dynamic>', 1)))
    captured = [{'id': SEG, 'data_hex': data, 'size': len(data) // 2}] if segments is None else segments
    context = {'load_selector_values': dict(selectors or {})}
    if text_encoding:
        context['text_encoding'] = text_encoding
    image = {'segments': captured, 'properties': list(properties), 'parameters': dict(image_parameters or {}),
             'load_context': context}
    if minimal_image:
        image = {'segments': captured}
    if background is not None:
        image['manufacturer_background'] = {'segments': background}
    for key in drop_keys:
        del image[key]
    names = report_names if report_names is not None else _refs(params)
    report = {'values': dict(values or {}), 'parameters': [{'id': n, 'memory_backed': True} for n in names]}
    return Run(build_legacy_parameter_image(app, image, report), image, app)


def _refs(params):
    return re.findall(r'<ParameterRef Id="([^"]+)"', ''.join(r for _, r in params))


def union(*members, offset=0, bits=8):
    """(Parameters XML, ParameterRef XML) of a union whose member parameters share one Memory."""
    memory = f'<Memory CodeSegment="{SEG}" Offset="{offset}" BitOffset="0"/>'
    return (f'<Union SizeInBit="{bits}">{memory}{"".join(p for p, _ in members)}</Union>',
            ''.join(r for _, r in members))


def segment_of(result, segment_id=SEG):
    return next(s for s in result['segments'] if s['id'] == segment_id)


def rules_of(result, key):
    return [r for r in result['rules'] if r['id'] == key]


def codes(result):
    return [b['code'] for b in result['blockers']]


class TestActiveParameters:
    """An active parameter writes its project value into exactly its own bits of the captured segment."""

    def test_value_lands_in_the_bytes_of_its_field(self):
        run = build([param('A', offset=2)], values={rid('A'): '7'}, data='11' * 8)

        segment = segment_of(run.result)
        assert segment['data_hex'] == '1111071111111111'
        assert segment['size'] == 8
        assert run.result['segments'] == [segment]
        assert run.result['properties'] == []
        assert run.result['blockers'] == []

    def test_segment_carries_a_full_write_mask_and_the_hash_of_its_data(self):
        run = build([param('A')], values={rid('A'): '7'}, data='11' * 4, size=4)

        segment = segment_of(run.result)
        assert segment['write_mask_hex'] == 'ffffffff'
        assert segment['sha256'] == hashlib.sha256(bytes.fromhex(segment['data_hex'])).hexdigest()

    def test_rule_names_policy_reason_offset_and_target(self):
        run = build([param('A', offset=3)], values={rid('A'): '7'})

        assert rules_of(run.result, rid('A')) == [
            {'id': rid('A'), 'policy': 'Value', 'rule': 'active_parameter', 'offset': 3, 'target': ['segment', SEG]}]

    def test_result_flags_of_a_complete_build(self):
        run = build([param('A')], values={rid('A'): '7'})

        result = run.result
        assert result['version'] == 2
        assert result['applicable'] is True
        assert result['complete'] is True
        assert result['parameter_semantics_complete'] is True
        assert result['preserved_unknowns'] == []
        assert result['applied_to_download'] is False
        assert result['device_values'] is False
        assert result['written'] is False
        assert result['effective_policies']['inactive'] == 'DefaultValue'

    def test_other_bits_of_the_captured_bytes_stay(self):
        low = param('Low', 'Nibble', bit=4)
        high = param('High', 'Nibble', bit=0)

        run = build([low], values={rid('Low'): '3'}, data='a5' + '00' * 7)
        both = build([low, high], values={rid('Low'): '3', rid('High'): '9'}, data='a5' + '00' * 7)

        assert segment_of(run.result)['data_hex'] == 'a300000000000000'
        assert segment_of(both.result)['data_hex'] == '9300000000000000'

    def test_a_clear_bit_is_cleared_and_a_set_bit_is_set(self):
        clear = param('Clear', 'Bit', bit=7)
        keep = param('Set', 'Bit', bit=6)

        run = build([clear, keep], values={rid('Clear'): '0', rid('Set'): '1'}, data='ff' + '00' * 7)

        assert segment_of(run.result)['data_hex'] == 'fe00000000000000'

    @pytest.mark.parametrize(('bit', 'expected'), [(0, '80'), (3, '10'), (7, '01')])
    def test_one_bit_field_position_counts_from_the_most_significant_bit(self, bit, expected):
        run = build([param('A', 'Bit', bit=bit)], values={rid('A'): '1'})

        assert segment_of(run.result)['data_hex'][:2] == expected

    def test_sixteen_bit_value_is_stored_big_endian(self):
        run = build([param('A', 'Word', offset=1)], values={rid('A'): str(0x1234)})

        assert segment_of(run.result)['data_hex'] == '0012340000000000'

    def test_enumeration_value_is_stored_in_its_two_bits(self):
        run = build([param('A', 'Enum', bit=2)], values={rid('A'): '2'})

        assert segment_of(run.result)['data_hex'][:2] == '20'

    def test_time_in_seconds_is_stored_as_a_number(self):
        run = build([param('A', 'Time')], values={rid('A'): '60'})

        assert segment_of(run.result)['data_hex'][:2] == '3c'

    def test_two_byte_float_is_stored_in_dpt9(self):
        run = build([param('A', 'Temp', offset=2)], values={rid('A'): '21.5'})

        raw = bytes(DPT2ByteFloat.to_knx(21.5).value)
        assert segment_of(run.result)['data_hex'] == '0000' + raw.hex() + '00' * 4

    def test_single_precision_float_is_stored_in_four_bytes(self):
        run = build([param('A', 'Single', offset=4)], values={rid('A'): '1.5'})

        assert segment_of(run.result)['data_hex'] == '00' * 4 + '3fc00000'

    def test_text_is_stored_in_the_project_encoding_and_padded_with_zero_bytes(self):
        run = build([param('A', 'Text')], values={rid('A'): 'Hi'}, text_encoding='latin-1')

        assert segment_of(run.result)['data_hex'][:8] == '48690000'

    def test_text_may_fill_the_field_when_it_is_not_zero_terminated(self):
        run = build([param('A', 'Text')], values={rid('A'): 'abcd'}, text_encoding='ascii')

        assert segment_of(run.result)['data_hex'][:8] == '61626364'

    def test_text_that_would_lose_its_terminator_is_refused_with_a_zero_terminated_option(self):
        options = 'DownloadInvisibleParameters="DefaultValue" TextParameterZeroTerminate="true"'

        full = build([param('A', 'Text')], values={rid('A'): 'abcd'}, text_encoding='ascii', options=options,
                     image_parameters={rid('A'): 'abcd'})
        fits = build([param('A', 'Text')], values={rid('A'): 'abc'}, text_encoding='ascii', options=options)

        assert codes(full.result) == ['legacy_parameter_value_unresolved']
        assert segment_of(fits.result)['data_hex'][:8] == '61626300'

    def test_color_is_stored_as_three_bytes(self):
        run = build([param('A', 'Color', offset=1)], values={rid('A'): '#12ABef'})

        assert segment_of(run.result)['data_hex'] == '0012abef00000000'

    def test_parameters_outside_the_report_are_left_alone(self):
        run = build([param('A'), param('B', offset=1)], values={rid('A'): '1', rid('B'): '2'}, report_names=[rid('A')])

        assert segment_of(run.result)['data_hex'] == '0100000000000000'

    def test_parameters_without_memory_are_not_written(self):
        run = build([param('A', location='')], values={rid('A'): '1'})

        assert run.result['segments'] == []
        assert run.result['blockers'] == []

    def test_untouched_segments_are_not_reported(self):
        other = {'id': OTHER, 'data_hex': '00' * 4, 'size': 4}
        run = build([param('A')], values={rid('A'): '1'}, segments=[
            {'id': SEG, 'data_hex': '00' * 8, 'size': 8}, other], extra_code=f'<AbsoluteSegment Id="{OTHER}" '
                    'Address="512" Size="4"/>')

        assert [s['id'] for s in run.result['segments']] == [SEG]


class TestParameterValueSources:
    """The project value comes from the report, the image parameters or the load selector values."""

    def test_image_parameters_override_the_report_values(self):
        run = build([param('A')], values={rid('A'): '1'}, image_parameters={rid('A'): '2'})

        assert segment_of(run.result)['data_hex'][:2] == '02'

    def test_load_selector_values_override_image_parameters_and_report(self):
        run = build([param('A')], values={rid('A'): '1'}, image_parameters={rid('A'): '2'},
                    selectors={rid('A'): '3'})

        assert segment_of(run.result)['data_hex'][:2] == '03'

    def test_a_fixed_selector_supplies_its_reference_default_to_the_activation(self):
        selector = (f'<Parameter Id="{APP}_P-S" ParameterType="{APP}_PT-Select" Value="1"/>',
                    f'<ParameterRef Id="{rid("S")}" RefId="{APP}_P-S"/>')
        dynamic = (f'<choose ParamRefId="{rid("S")}"><when test="1"><ParameterRefRef RefId="{rid("A")}"/></when>'
                   '</choose>')

        run = build([selector, param('A', value=9)], dynamic=dynamic, values={rid('A'): '4'},
                    report_names=[rid('A')])

        assert segment_of(run.result)['data_hex'][:2] == '04'
        assert rules_of(run.result, rid('A'))[0]['rule'] == 'active_parameter'


class TestInactiveParameters:
    """A parameter that is not active follows the ETS download policy for inactive parameters."""

    def test_default_value_policy_writes_the_parameter_default_not_the_project_value(self):
        run = build([param('A', value=9, ref_value=4)], inactive=[rid('A')], values={rid('A'): '7'})

        assert segment_of(run.result)['data_hex'][:2] == '09'
        assert rules_of(run.result, rid('A')) == [
            {'id': rid('A'), 'policy': 'DefaultValue', 'rule': 'DownloadInvisibleParameters', 'offset': 0,
             'target': ['segment', SEG]}]

    def test_none_policy_contributes_nothing(self):
        run = build([param('A', value=9)], inactive=[rid('A')], data='11' * 8,
                    options='DownloadInvisibleParameters="None"')

        assert run.result['segments'] == []
        assert run.result['blockers'] == []
        rule, = rules_of(run.result, rid('A'))
        assert (rule['policy'], rule['rule']) == ('None', 'DownloadInvisibleParameters')
        assert rule['effect'] == 'no_parameter_contribution'

    def test_background_policy_without_a_background_keeps_the_captured_bits(self):
        run = build([param('A', value=9)], inactive=[rid('A')], options='DownloadInvisibleParameters="Background"')

        assert run.result['segments'] == []
        assert run.result['blockers'] == []
        rule, = rules_of(run.result, rid('A'))
        assert (rule['policy'], rule['rule']) == ('Background', 'DownloadInvisibleParameters')
        assert rule['effect'].startswith('no_background_contribution')

    def test_a_program_without_the_policy_option_uses_the_formatter_rule_name(self):
        run = build([param('A', value=9)], inactive=[rid('A')], options=None, program='PreEts4Style="true"')

        rule, = rules_of(run.result, rid('A'))
        assert (rule['policy'], rule['rule']) == ('Background', 'ETS_formatter_inactive_policy')

    def test_a_default_that_the_product_does_not_declare_preserves_the_captured_bits(self):
        run = build([param('A')], inactive=[rid('A')], data='11' * 8)

        assert run.result['segments'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]
        assert run.result['parameter_semantics_complete'] is False

    def test_an_inactive_parameter_with_a_default_outside_its_range_blocks_the_image(self):
        run = build([param('A', value=250)], inactive=[rid('A')])

        assert codes(run.result) == ['legacy_parameter_value_unresolved']
        assert run.result['blockers'][0]['id'] == rid('A')
        assert run.result['complete'] is False

    def test_active_parameter_beats_the_background_of_the_same_bits(self):
        active = param('A', offset=1)
        hidden = param('B', value=9, offset=1)
        background = [{'id': SEG, 'data_hex': '00' * 8, 'mask_hex': 'ff' * 8, 'size': 8}]

        run = build([hidden, active], inactive=[rid('B')], values={rid('A'): '5'}, background=background,
                    options='DownloadInvisibleParameters="Background"')

        assert segment_of(run.result)['data_hex'] == '0005000000000000'
        assert run.result['blockers'] == []


class TestBackgroundPolicy:
    """The manufacturer background supplies the bits of inactive parameters when it defines every bit."""

    OPTIONS = 'DownloadInvisibleParameters="Background"'

    def background(self, data='0055000000000000', mask='00ff000000000000', size=8):
        return [{'id': SEG, 'data_hex': data, 'mask_hex': mask, 'size': size}]

    def test_the_background_bits_are_written(self):
        run = build([param('A', offset=1)], inactive=[rid('A')], options=self.OPTIONS, background=self.background())

        assert segment_of(run.result)['data_hex'] == '0055000000000000'
        assert rules_of(run.result, rid('A'))[0]['policy'] == 'Background'

    def test_only_the_bits_of_the_field_are_taken(self):
        run = build([param('A', 'Nibble', bit=4)], inactive=[rid('A')], options=self.OPTIONS, data='a0' + '00' * 7,
                    background=self.background('ff' + '00' * 7, 'ff' + '00' * 7))

        assert segment_of(run.result)['data_hex'][:2] == 'af'

    def test_a_background_that_does_not_define_every_bit_keeps_the_captured_bits(self):
        run = build([param('A', offset=1)], inactive=[rid('A')], options=self.OPTIONS, data='11' * 8,
                    background=self.background(mask='007f000000000000'))

        assert run.result['segments'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]

    def test_a_background_without_a_mask_defines_no_bit(self):
        background = [{'id': SEG, 'data_hex': '0055000000000000', 'size': 8}]

        run = build([param('A', offset=1)], inactive=[rid('A')], options=self.OPTIONS, background=background)

        assert run.result['segments'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]

    def test_a_background_that_ends_before_the_field_keeps_the_captured_bits(self):
        background = self.background(data='0055', mask='00ff', size=2)

        short = build([param('A', 'Word', offset=1)], inactive=[rid('A')], options=self.OPTIONS,
                      background=background)
        exact = build([param('A', offset=1)], inactive=[rid('A')], options=self.OPTIONS, background=background)

        assert [u['id'] for u in short.result['preserved_unknowns']] == [rid('A')]
        assert segment_of(exact.result)['data_hex'][:4] == '0055'

    def test_a_target_without_capture_is_built_from_the_background(self):
        active = param('B', offset=2)

        run = build([param('A', offset=1), active], inactive=[rid('A')], options=self.OPTIONS, segments=[],
                    values={rid('B'): '9'}, background=self.background(data='aa55' + '00' * 6))

        segment = segment_of(run.result)
        assert segment['data_hex'] == 'aa55090000000000'
        assert segment['write_mask_hex'] == '00ffff0000000000'
        assert segment['size'] == 8

    def test_a_target_with_capture_ignores_the_background_mask_for_the_write_mask(self):
        run = build([param('A', offset=1)], inactive=[rid('A')], options=self.OPTIONS, background=self.background())

        assert segment_of(run.result)['write_mask_hex'] == 'ff' * 8


def selector_branch(name, *rest):
    """Dynamic XML in which the parameters `name` and `rest` are active only if the selector S has the value 1."""
    inner = ''.join(f'<ParameterRefRef RefId="{rid(n)}"/>' for n in (name, *rest))
    return f'<choose ParamRefId="{rid("S")}"><when test="1">{inner}</when></choose>'


SELECTOR = param('S', offset=7)


class TestUnknownActivation:
    """Without the original selector value the captured bits stay and the field is reported as unknown."""

    def test_the_captured_bits_are_preserved_and_the_field_is_reported(self):
        run = build([SELECTOR, param('A', value=3)], dynamic=selector_branch('A'), report_names=[rid('A')],
                    data='11' * 8)

        result = run.result
        assert result['segments'] == []
        assert result['blockers'] == []
        assert result['complete'] is True
        assert result['parameter_semantics_complete'] is False
        unknown, = result['preserved_unknowns']
        assert unknown['id'] == rid('A')
        assert unknown['dependencies'] == [rid('S')]
        assert unknown['source'] == 'unchanged_captured_bits'
        assert unknown['device_value_reconstructed'] is False
        assert isinstance(unknown['reason'], str) and unknown['reason']

    def test_without_a_capture_the_field_blocks_the_image(self):
        run = build([SELECTOR, param('A', value=3)], dynamic=selector_branch('A'), report_names=[rid('A')],
                    segments=[])

        blocker, = run.result['blockers']
        assert blocker['code'] == 'parameter_context_missing_without_capture'
        assert blocker['id'] == rid('A')
        assert isinstance(blocker['reason'], str) and blocker['reason']
        assert run.result['complete'] is False
        assert run.result['preserved_unknowns'] == []

    def test_a_field_at_the_end_of_the_capture_is_still_preserved(self):
        last = build([SELECTOR, param('A', offset=7)], dynamic=selector_branch('A'), report_names=[rid('A')])
        beyond = build([SELECTOR, param('A', offset=8)], dynamic=selector_branch('A'), report_names=[rid('A')],
                       size=16)

        assert [u['id'] for u in last.result['preserved_unknowns']] == [rid('A')]
        assert codes(beyond.result) == ['parameter_context_missing_without_capture']
        assert last.result['blockers'] == []

    def test_a_known_selector_value_activates_the_field(self):
        run = build([SELECTOR, param('A', value=3)], dynamic=selector_branch('A'), report_names=[rid('A')],
                    values={rid('S'): '1', rid('A'): '6'})

        assert segment_of(run.result)['data_hex'][:2] == '06'
        assert run.result['preserved_unknowns'] == []
        assert rules_of(run.result, rid('A'))[0]['rule'] == 'active_parameter'

    def test_a_known_selector_value_that_deactivates_the_field_applies_the_inactive_policy(self):
        run = build([SELECTOR, param('A', value=3)], dynamic=selector_branch('A'), report_names=[rid('A')],
                    values={rid('S'): '0'})

        assert segment_of(run.result)['data_hex'][:2] == '03'
        assert rules_of(run.result, rid('A'))[0]['policy'] == 'DefaultValue'

    def test_legacy_patch_always_does_not_wait_for_the_selector(self):
        run = build([SELECTOR, param('A', value=3, always='true')], dynamic=selector_branch('A'),
                    report_names=[rid('A')], values={rid('A'): '8'})

        assert segment_of(run.result)['data_hex'][:2] == '08'
        assert run.result['preserved_unknowns'] == []

    @pytest.mark.parametrize(('captured', 'value'), [('01', '0'), ('00', '1')])
    def test_a_bit_of_an_unknown_field_keeps_its_captured_value_against_a_different_one(self, captured, value):
        unknown = param('A', value=3)
        bit = param('B', 'Bit', bit=7)

        run = build([SELECTOR, unknown, bit], dynamic=selector_branch('A') + f'<ParameterRefRef RefId="{rid("B")}"/>',
                    report_names=[rid('A'), rid('B')], values={rid('B'): value}, data=captured + '00' * 7)

        assert segment_of(run.result)['data_hex'] == captured + '00' * 7
        assert run.result['blockers'] == []

    def test_a_bit_of_an_unknown_field_that_agrees_with_the_capture_is_claimed(self):
        unknown = param('A', value=3)
        first = param('B', 'Bit', bit=7)
        second = param('C', 'Bit', bit=7)

        run = build([SELECTOR, unknown, first, second], values={rid('B'): '1', rid('C'): '0'}, data='01' + '00' * 7,
                    dynamic=selector_branch('A') + f'<ParameterRefRef RefId="{rid("B")}"/>'
                    f'<ParameterRefRef RefId="{rid("C")}"/>', report_names=[rid('A'), rid('B'), rid('C')])

        assert segment_of(run.result)['data_hex'] == '0100000000000000'
        blocker, = run.result['blockers']
        assert (blocker['code'], blocker['id'], blocker['other']) == (
            'legacy_overlapping_parameter_conflict', rid('C'), rid('B'))

    @pytest.mark.parametrize(('bit', 'expected'), [(4, '85'), (0, '53')])
    def test_only_the_bits_of_the_unknown_field_are_protected(self, bit, expected):
        unknown = param('A', 'Nibble', bit=bit)
        byte = param('B', 'Byte')

        run = build([SELECTOR, unknown, byte], values={rid('B'): '131'}, data='55' + '00' * 7,
                    dynamic=selector_branch('A') + f'<ParameterRefRef RefId="{rid("B")}"/>',
                    report_names=[rid('A'), rid('B')])

        assert segment_of(run.result)['data_hex'][:2] == expected
        assert run.result['blockers'] == []

    def test_every_byte_of_a_wide_unknown_field_is_protected(self):
        unknown = param('A', 'Word')
        first = param('B', 'Byte')
        second = param('C', 'Byte', offset=1)

        run = build([SELECTOR, unknown, first, second], values={rid('B'): '85', rid('C'): '85'}, data='aaaa' + '00' * 6,
                    dynamic=selector_branch('A') + f'<ParameterRefRef RefId="{rid("B")}"/>'
                    f'<ParameterRefRef RefId="{rid("C")}"/>', report_names=[rid('A'), rid('B'), rid('C')])

        assert segment_of(run.result)['data_hex'] == 'aaaa000000000000'

    def test_a_wide_known_field_over_a_wide_unknown_one_is_protected_in_both_bytes(self):
        unknown = param('A', 'Word')
        known = param('B', 'Word')

        run = build([SELECTOR, unknown, known], values={rid('B'): str(0x5555)}, data='aaaa' + '00' * 6,
                    dynamic=selector_branch('A') + f'<ParameterRefRef RefId="{rid("B")}"/>',
                    report_names=[rid('A'), rid('B')])

        assert segment_of(run.result)['data_hex'] == 'aaaa000000000000'

    def test_a_field_next_to_an_unknown_one_is_written(self):
        unknown = param('A')
        neighbour = param('B', offset=1)

        run = build([SELECTOR, unknown, neighbour], values={rid('B'): '85'}, data='aaaa' + '00' * 6,
                    dynamic=selector_branch('A') + f'<ParameterRefRef RefId="{rid("B")}"/>',
                    report_names=[rid('A'), rid('B')])

        assert segment_of(run.result)['data_hex'] == 'aa55000000000000'


class TestModuleActivation:
    """The parameters of a module follow the activation of the module itself."""

    MODULE_DEFS = module_defs(
        f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-Byte" Value="5" LEGACY>'
        f'<Memory CodeSegment="{SEG}" Offset="3" BitOffset="0"/></Parameter></Parameters>'
        f'<ParameterRefs><ParameterRef Id="{MD}_P-1_R-1" RefId="{MD}_P-1"/></ParameterRefs>',
        f'<ParameterRefRef RefId="{MD}_P-1_R-1"/>')
    BRANCH = f'<choose ParamRefId="{rid("S")}"><when test="1"><Module Id="{MODULE}" RefId="{MD}"/></when></choose>'

    def run(self, selector=None, *, always='', options='DownloadInvisibleParameters="DefaultValue"'):
        key = module_id('P-1_R-1')
        return build([SELECTOR], dynamic=self.BRANCH, modules=self.MODULE_DEFS.replace('LEGACY', always),
                     report_names=[key], values={key: '8'}, selectors={rid('S'): selector} if selector else None,
                     data='11' * 8, options=options)

    def test_an_active_module_writes_its_parameter(self):
        run = self.run('1')

        assert segment_of(run.result)['data_hex'] == '1111110811111111'
        assert rules_of(run.result, module_id('P-1_R-1'))[0]['rule'] == 'active_parameter'

    def test_an_inactive_module_contributes_nothing(self):
        run = self.run('0')

        assert run.result['segments'] == []
        rule, = rules_of(run.result, module_id('P-1_R-1'))
        assert (rule['policy'], rule['rule']) == ('None', 'inactive_module')
        assert rule['effect'] == 'no_parameter_contribution'

    def test_legacy_patch_always_writes_the_parameter_of_an_inactive_module(self):
        run = self.run('0', always='LegacyPatchAlways="true"')

        assert segment_of(run.result)['data_hex'][6:8] == '08'
        assert rules_of(run.result, module_id('P-1_R-1'))[0]['rule'] == 'LegacyPatchAlways'

    def test_a_module_with_unknown_activation_preserves_the_captured_bits(self):
        run = self.run()

        assert run.result['segments'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [module_id('P-1_R-1')]
        assert run.result['parameter_semantics_complete'] is False


class TestLegacyPatchAlways:
    """LegacyPatchAlways forces the value of a parameter, active or not."""

    def test_an_inactive_parameter_is_written_with_its_project_value(self):
        run = build([param('A', value=9, always='true')], inactive=[rid('A')], values={rid('A'): '7'})

        assert segment_of(run.result)['data_hex'][:2] == '07'
        assert rules_of(run.result, rid('A'))[0]['policy'] == 'Value'
        assert rules_of(run.result, rid('A'))[0]['rule'] == 'LegacyPatchAlways'

    def test_it_overrides_the_none_policy(self):
        run = build([param('A', value=9, always='true')], inactive=[rid('A')], values={rid('A'): '7'},
                    options='DownloadInvisibleParameters="None"')

        assert segment_of(run.result)['data_hex'][:2] == '07'

    def test_the_value_false_behaves_like_no_attribute(self):
        run = build([param('A', value=9, always='false')], inactive=[rid('A')], values={rid('A'): '7'})

        assert segment_of(run.result)['data_hex'][:2] == '09'

    def test_any_other_value_blocks_the_image(self):
        run = build([param('A', always='yes')], values={rid('A'): '7'})

        blocker, = run.result['blockers']
        assert (blocker['code'], blocker['id']) == ('legacy_patch_always_invalid', rid('A'))
        assert run.result['segments'] == []
        assert run.result['complete'] is False

    def test_an_invalid_value_in_an_active_module_blocks_the_image(self):
        defs = TestModuleActivation.MODULE_DEFS.replace('LEGACY', 'LegacyPatchAlways="maybe"')
        key = module_id('P-1_R-1')

        run = build([SELECTOR], dynamic=TestModuleActivation.BRANCH, modules=defs, report_names=[key],
                    selectors={rid('S'): '1'})

        assert codes(run.result) == ['legacy_patch_always_invalid']
        assert run.result['blockers'][0]['id'] == key


class TestDownloadPolicyNotAllowed:
    """rule_for refuses a policy that effective_parameter_policies would never return."""

    def image_with_policy(self, policy):
        run = build([param('A', value=1)], inactive=[rid('A')])
        report = {'values': {}, 'parameters': [{'id': rid('A')}]}
        return _PolicyImage(run.app, run.image, report, {'blockers': [], 'rules': []}, {}, {'inactive': policy})

    @pytest.mark.parametrize('policy', ['None', 'Background', 'DefaultValue'])
    def test_every_known_policy_is_accepted(self, policy):
        image = self.image_with_policy(policy)

        image.rule_for(image.fields[0])

        assert image.result['blockers'] == []

    def test_an_unknown_policy_blocks_the_field(self):
        image = self.image_with_policy('Mystery')

        assert image.rule_for(image.fields[0]) is None
        assert image.result['blockers'] == [{'code': 'legacy_download_policy_unresolved', 'id': rid('A')}]


PROPERTY = '<Property ObjectIndex="1" PropertyId="52" Offset="1" BitOffset="0"/>'
WRITABLE = '<LdCtrlWriteProp ObjIdx="1" PropId="52" InlineData="00"/>'


def captured_property(data='00112233', index=1, property_id=52):
    return {'object_index': index, 'property_id': property_id, 'data_hex': data}


class TestPropertyTargets:
    """Property backed parameters are written only for properties that the product itself writes."""

    def test_a_writable_property_receives_the_value(self):
        run = build([param('A', location=PROPERTY)], values={rid('A'): '9'}, properties=[captured_property()],
                    extra_static=WRITABLE)

        data = bytes.fromhex('00092233')
        assert run.result['segments'] == []
        assert run.result['properties'] == [{
            'object_index': 1, 'property_id': 52, 'data_hex': data.hex(), 'write_mask_hex': 'ffffffff', 'size': 4,
            'sha256': hashlib.sha256(data).hexdigest()}]
        assert rules_of(run.result, rid('A'))[0]['target'] == ['property', 1, 52]

    def test_a_property_that_the_product_does_not_write_is_left_as_captured(self):
        run = build([param('A', location=PROPERTY)], values={rid('A'): '9'}, properties=[captured_property()])

        assert run.result['properties'] == []
        assert run.result['blockers'] == []
        rule, = rules_of(run.result, rid('A'))
        assert (rule['policy'], rule['rule']) == ('None', 'property_not_in_write_targets')
        assert rule['effect']

    @pytest.mark.parametrize('write', [
        '<LdCtrlWriteProp ObjIdx="1"/>', '<LdCtrlWriteProp PropId="52"/>',
        '<LdCtrlWriteProp ObjIdx="2" PropId="52"/>', '<LdCtrlWriteProp ObjIdx="1" PropId="53"/>'])
    def test_a_write_step_for_another_property_does_not_authorize(self, write):
        run = build([param('A', location=PROPERTY)], values={rid('A'): '9'}, properties=[captured_property()],
                    extra_static=write)

        assert run.result['properties'] == []
        assert rules_of(run.result, rid('A'))[0]['rule'] == 'property_not_in_write_targets'

    def test_a_property_without_capture_blocks_the_image(self):
        run = build([param('A', location=PROPERTY)], values={rid('A'): '9'}, extra_static=WRITABLE)

        assert codes(run.result) == ['legacy_segment_source_unavailable']

    def test_a_property_field_beyond_the_captured_data_blocks_the_image(self):
        run = build([param('A', 'Word', location=PROPERTY)], values={rid('A'): '9'}, extra_static=WRITABLE,
                    properties=[captured_property('0011')])

        assert codes(run.result) == ['legacy_field_outside_source']
        assert run.result['properties'] == []

    def test_a_property_field_that_ends_with_the_captured_data_fits(self):
        exact = build([param('A', 'Word', location=PROPERTY)], values={rid('A'): '9'}, extra_static=WRITABLE,
                      properties=[captured_property('001122')])
        longer = build([param('A', 'Word', location=PROPERTY)], values={rid('A'): '9'}, extra_static=WRITABLE,
                       properties=[captured_property('00112233')])

        assert exact.result['properties'][0]['data_hex'] == '000009'
        assert longer.result['properties'][0]['data_hex'] == '00000933'

    def test_a_property_with_unknown_activation_preserves_the_captured_data(self):
        run = build([SELECTOR, param('A', location=PROPERTY)], dynamic=selector_branch('A'), report_names=[rid('A')],
                    properties=[captured_property()], extra_static=WRITABLE)

        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]
        assert run.result['blockers'] == []

    def test_the_same_property_id_on_another_object_is_another_target(self):
        run = build([param('A', location=PROPERTY)], values={rid('A'): '9'}, extra_static=WRITABLE,
                    properties=[captured_property(index=2), captured_property('aaaaaaaa')])

        assert [p['data_hex'] for p in run.result['properties']] == ['aa09aaaa']


class TestFieldPlacement:
    """A field must fit into the declared segment and into the captured or background bytes."""

    def test_a_field_ending_at_the_declared_size_fits(self):
        run = build([param('A', 'Word', offset=2)], values={rid('A'): '1'}, size=4, data='00' * 4)

        assert segment_of(run.result)['data_hex'] == '00000001'

    def test_a_field_beyond_the_declared_size_blocks_the_image(self):
        run = build([param('A', 'Word', offset=3)], values={rid('A'): '1'}, size=4, data='00' * 4)

        assert codes(run.result) == ['parameter_field_outside_segment']
        assert run.result['blockers'][0]['id'] == rid('A')
        assert run.result['segments'] == []

    def test_a_segment_without_declaration_blocks_the_image(self):
        run = build([param('A', segment=OTHER)], values={rid('A'): '1'})

        assert codes(run.result) == ['parameter_field_outside_segment']

    def test_a_segment_declaration_without_size_has_no_room(self):
        run = build([param('A', segment=OTHER)], values={rid('A'): '1'},
                    extra_code=f'<AbsoluteSegment Id="{OTHER}" Address="512"/>')

        assert codes(run.result) == ['parameter_field_outside_segment']

    def test_a_relative_segment_is_a_valid_target(self):
        run = build([param('A', segment=OTHER)], values={rid('A'): '9'},
                    extra_code=f'<RelativeSegment Id="{OTHER}" LoadStateMachine="4" Size="4" Offset="0"/>',
                    segments=[{'id': OTHER, 'data_hex': '00' * 4, 'size': 4}])

        assert segment_of(run.result, OTHER)['data_hex'] == '09000000'

    def test_a_declaration_of_another_kind_is_no_segment(self):
        run = build([param('A', segment=OTHER)], values={rid('A'): '9'},
                    extra_code=f'<Other Id="{OTHER}" Size="4"/>', segments=[{'id': OTHER, 'data_hex': '00' * 4}])

        assert codes(run.result) == ['parameter_field_outside_segment']

    def test_an_invalid_bit_layout_blocks_the_image(self):
        wrong = f'<Memory CodeSegment="{SEG}" Offset="0" BitOffset="1"/>'

        run = build([param('A', location=wrong)], values={rid('A'): '1'})

        blocker, = run.result['blockers']
        assert (blocker['code'], blocker['id']) == ('parameter_storage_context_missing', rid('A'))
        assert_text(blocker['detail'])

    def test_a_segment_without_capture_and_background_blocks_the_image(self):
        run = build([param('A')], values={rid('A'): '1'}, segments=[])

        assert codes(run.result) == ['legacy_segment_source_unavailable']
        assert run.result['segments'] == []

    def test_a_field_beyond_the_captured_bytes_blocks_the_image(self):
        run = build([param('A', offset=4)], values={rid('A'): '1'}, size=8, data='00' * 4)

        assert codes(run.result) == ['legacy_field_outside_source']

    def test_a_field_at_the_end_of_the_captured_bytes_fits(self):
        run = build([param('A', offset=3)], values={rid('A'): '1'}, size=8, data='00' * 4)

        assert segment_of(run.result)['data_hex'] == '00000001'

    def test_the_captured_segment_wins_over_the_background(self):
        background = [{'id': SEG, 'data_hex': 'ff' * 8, 'mask_hex': 'ff' * 8, 'size': 8}]

        run = build([param('A')], values={rid('A'): '1'}, data='00' * 8, background=background)

        assert segment_of(run.result)['data_hex'] == '0100000000000000'


class TestOverlappingParameters:
    """Parameters that share bits are ranked; equal rank with different bits is a conflict."""

    def test_two_values_for_the_same_bit_conflict_and_the_first_one_stays(self):
        byte = param('A')
        bit = param('B', 'Bit', bit=7)

        run = build([byte, bit], values={rid('A'): '2', rid('B'): '1'})

        blocker, = run.result['blockers']
        assert blocker == {'code': 'legacy_overlapping_parameter_conflict', 'id': rid('B'), 'other': rid('A')}
        assert segment_of(run.result)['data_hex'][:2] == '02'
        assert run.result['complete'] is False

    def test_two_values_that_agree_on_every_shared_bit_do_not_conflict(self):
        byte = param('A')
        bit = param('B', 'Bit', bit=7)

        run = build([byte, bit], values={rid('A'): '3', rid('B'): '1'})

        assert run.result['blockers'] == []
        assert segment_of(run.result)['data_hex'][:2] == '03'

    def test_a_conflict_blocks_once_per_conflicting_bit(self):
        run = build([param('A'), param('B')], values={rid('A'): '3', rid('B'): '4'})

        assert len(run.result['blockers']) == 3
        assert {b['id'] for b in run.result['blockers']} == {rid('B')}

    def test_only_the_shared_bytes_of_a_wider_field_conflict(self):
        word = param('A', 'Word')
        byte = param('B', offset=1)

        agree = build([word, byte], values={rid('A'): '5', rid('B'): '5'})
        differ = build([word, byte], values={rid('A'): '256', rid('B'): '1'})

        assert agree.result['blockers'] == []
        assert {b['code'] for b in differ.result['blockers']} == {'legacy_overlapping_parameter_conflict'}

    @pytest.mark.parametrize('order', [(0, 1), (1, 0)])
    def test_an_active_value_beats_an_inactive_default_in_any_order(self, order):
        active = param('A')
        inactive = param('B', value=9)
        params = [(active, inactive)[i] for i in order]

        run = build(params, inactive=[rid('B')], values={rid('A'): '5'})

        assert run.result['blockers'] == []
        assert segment_of(run.result)['data_hex'][:2] == '05'

    def test_two_inactive_defaults_for_the_same_bits_conflict(self):
        run = build([param('A', value=1), param('B', value=2)], inactive=[rid('A'), rid('B')])

        assert {b['id'] for b in run.result['blockers']} == {rid('B')}
        assert run.result['complete'] is False


class TestUnionMembers:
    """Members of a union share their bits; only the default member contributes its default."""

    MEMBERS = (param('U1', value=7, parameter_extra=' DefaultUnionParameter="true"', location=''),
               param('U2', value=1, location=''))

    def test_only_the_default_member_writes_its_default(self):
        run = build([union(*self.MEMBERS)], inactive=[rid('U1'), rid('U2')])

        assert segment_of(run.result)['data_hex'][:2] == '07'
        assert run.result['blockers'] == []
        member, = rules_of(run.result, rid('U2'))
        assert (member['policy'], member['rule'], member['effect']) == (
            'DefaultValue', 'DownloadInvisibleParameters', 'not_default_union_member')
        assert 'target' not in member
        assert rules_of(run.result, rid('U1'))[0]['target'] == ['segment', SEG]

    def test_the_none_policy_applies_to_every_member(self):
        run = build([union(*self.MEMBERS)], inactive=[rid('U1'), rid('U2')],
                    options='DownloadInvisibleParameters="None"')

        assert run.result['segments'] == []
        assert {r['effect'] for r in run.result['rules']} == {'no_parameter_contribution'}

    @pytest.mark.parametrize('order', [(0, 1), (1, 0)])
    def test_a_default_union_member_beats_a_plain_default_in_any_order(self, order):
        union_member = union(*self.MEMBERS)
        plain = param('P', value=2)
        params = [(union_member, plain)[i] for i in order]

        run = build(params, inactive=[rid('U1'), rid('U2'), rid('P')])

        assert run.result['blockers'] == []
        assert segment_of(run.result)['data_hex'][:2] == '07'

    def test_an_active_member_writes_its_value_even_if_it_is_not_the_default(self):
        run = build([union(*self.MEMBERS)], inactive=[rid('U1')], values={rid('U2'): '4'})

        assert segment_of(run.result)['data_hex'][:2] == '04'
        assert run.result['blockers'] == []

    def test_a_member_beyond_the_union_size_blocks_the_image(self):
        wide = param('W', 'Word', location='')

        run = build([union(wide, bits=8)], values={rid('W'): '1'})

        assert codes(run.result) == ['parameter_storage_context_missing']


class TestHiddenConstants:
    """A hidden parameter that nothing can change takes its reference default when no capture contradicts it."""

    BACKGROUND = [{'id': SEG, 'data_hex': '00' * 8, 'mask_hex': '00' * 8, 'size': 8}]

    def run(self, params=None, **kwargs):
        kwargs.setdefault('segments', [])
        kwargs.setdefault('background', self.BACKGROUND)
        return build(params if params is not None else [param('A', hidden=True, value=6)], **kwargs)

    def test_the_reference_default_is_written_without_a_project_value(self):
        run = self.run([param('A', hidden=True, value=6, ref_value=8)])

        assert segment_of(run.result)['data_hex'][:2] == '08'
        rule, = rules_of(run.result, rid('A'))
        assert (rule['policy'], rule['rule']) == ('Value', 'hidden_constant')

    def test_the_parameter_default_is_the_reference_default_without_a_reference_value(self):
        run = self.run()

        assert segment_of(run.result)['data_hex'][:2] == '06'

    def test_a_project_value_is_used_when_it_is_known(self):
        run = self.run(values={rid('A'): '3'})

        assert segment_of(run.result)['data_hex'][:2] == '03'
        assert rules_of(run.result, rid('A'))[0]['rule'] == 'active_parameter'

    def test_captured_bits_are_never_overwritten_with_the_constant(self):
        run = self.run(segments=None, data='11' * 8)

        assert run.result['segments'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]

    def test_a_hidden_parameter_declared_hidden_at_the_parameter_is_a_constant(self):
        run = self.run([param('A', value=6, parameter_extra=' Access="None"')])

        assert segment_of(run.result)['data_hex'][:2] == '06'

    def test_a_reference_that_makes_the_parameter_visible_again_is_no_constant(self):
        run = self.run([param('A', value=6, parameter_extra=' Access="None"', ref_extra=' Access="ReadWrite"')])

        assert codes(run.result) == ['parameter_context_missing_without_capture']

    def test_a_visible_parameter_is_no_constant(self):
        run = self.run([param('A', value=6)])

        assert codes(run.result) == ['parameter_context_missing_without_capture']

    def test_a_hidden_parameter_without_any_default_is_no_constant(self):
        run = self.run([param('A', hidden=True)])

        assert codes(run.result) == ['parameter_context_missing_without_capture']

    def test_an_assignment_to_the_parameter_makes_it_variable(self):
        reference = f'<ParameterRefRef RefId="{rid("A")}"/>'
        assign = f'<Assign TargetParamRefRef="{rid("A")}" Value="1"/>'

        run = self.run(dynamic=reference + assign)

        assert codes(run.result) == ['parameter_context_missing_without_capture']

    def test_an_assignment_to_another_parameter_does_not(self):
        reference = f'<ParameterRefRef RefId="{rid("A")}"/>'
        assign = f'<Assign TargetParamRefRef="{rid("B")}" Value="1"/>'

        run = self.run(dynamic=reference + assign)

        assert segment_of(run.result)['data_hex'][:2] == '06'

    @pytest.mark.parametrize('side', ['LParameters', 'RParameters'])
    def test_a_parameter_calculation_makes_it_variable(self, side):
        calculation = (f'<ParameterCalculations><ParameterCalculation><{side}><ParameterRefRef RefId="{rid("A")}"/>'
                       f'</{side}></ParameterCalculation></ParameterCalculations>')

        run = self.run(extra_static=calculation)

        assert codes(run.result) == ['parameter_context_missing_without_capture']

    def test_a_calculation_of_another_parameter_does_not(self):
        other = (f'<ParameterCalculations><ParameterCalculation><LParameters><ParameterRefRef RefId="{rid("B")}"/>'
                 '</LParameters></ParameterCalculation></ParameterCalculations>')

        run = self.run(extra_static=other)

        assert segment_of(run.result)['data_hex'][:2] == '06'

    @pytest.mark.parametrize(('static', 'dynamic'), [('<Script/>', ''), ('', '<Button/>')])
    def test_a_product_with_scripts_or_buttons_has_no_constants(self, static, dynamic):
        reference = f'<ParameterRefRef RefId="{rid("A")}"/>'

        run = self.run(extra_static=static, dynamic=reference + dynamic)

        assert codes(run.result) == ['parameter_context_missing_without_capture']

    def test_without_a_background_the_constant_has_no_source(self):
        run = self.run(background=None)

        assert codes(run.result) == ['legacy_segment_source_unavailable']

    def test_an_inactive_hidden_parameter_follows_the_inactive_policy(self):
        run = self.run([param('A', hidden=True, value=6, ref_value=8)], inactive=[rid('A')])

        assert segment_of(run.result)['data_hex'][:2] == '06'
        assert rules_of(run.result, rid('A'))[0]['rule'] == 'DownloadInvisibleParameters'

    def test_a_module_parameter_is_changed_by_an_assignment_inside_its_module(self):
        key = module_id('P-1_R-1')
        parameter = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-Byte" Value="5">'
                     f'<Memory CodeSegment="{SEG}" Offset="3" BitOffset="0"/></Parameter></Parameters>'
                     f'<ParameterRefs><ParameterRef Id="{MD}_P-1_R-1" RefId="{MD}_P-1" Access="None"/>'
                     '</ParameterRefs>')
        reference = f'<ParameterRefRef RefId="{MD}_P-1_R-1"/>'
        assign = f'<Assign TargetParamRefRef="{MD}_P-1_R-1" Value="1"/>'
        module = f'<Module Id="{MODULE}" RefId="{MD}"/>'

        constant = self.run([], dynamic=module, modules=module_defs(parameter, reference), report_names=[key])
        changed = self.run([], dynamic=module, modules=module_defs(parameter, reference + assign), report_names=[key])

        assert segment_of(constant.result)['data_hex'][6:8] == '05'
        assert codes(changed.result) == ['parameter_context_missing_without_capture']


class TestUnusableValues:
    """A value that does not fit the parameter type is a gap of the project data or a blocker."""

    @pytest.mark.parametrize('value', ['300', '-1', 'abc', '1.5'])
    def test_an_unusable_report_value_preserves_the_captured_bits(self, value):
        run = build([param('A')], values={rid('A'): value}, data='11' * 8)

        assert run.result['segments'] == []
        assert run.result['blockers'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]
        assert run.result['parameter_semantics_complete'] is False

    @pytest.mark.parametrize('value', ['300', 'abc', float('inf'), ()])
    def test_an_unusable_image_parameter_blocks_the_image(self, value):
        run = build([param('A')], image_parameters={rid('A'): value}, data='11' * 8)

        blocker, = run.result['blockers']
        assert (blocker['code'], blocker['id']) == ('legacy_parameter_value_unresolved', rid('A'))
        assert isinstance(blocker['detail'], str)
        assert run.result['segments'] == []

    def test_a_float_report_value_that_is_no_number_preserves_the_captured_bits(self):
        run = build([param('A', 'Temp')], values={rid('A'): 'abc'}, data='11' * 8)

        assert run.result['blockers'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]

    def test_a_float_image_parameter_that_is_no_number_blocks_the_image(self):
        run = build([param('A', 'Temp')], image_parameters={rid('A'): 'abc'}, data='11' * 8)

        assert [b['code'] for b in run.result['blockers']] == ['legacy_parameter_value_unresolved']

    def test_the_range_limits_themselves_are_usable(self):
        low = build([param('A')], values={rid('A'): '0'})
        high = build([param('A')], values={rid('A'): '200'})

        assert segment_of(low.result)['data_hex'][:2] == '00'
        assert segment_of(high.result)['data_hex'][:2] == 'c8'

    def test_a_value_that_is_no_listed_enumeration_member_is_unusable(self):
        run = build([param('A', 'Enum')], image_parameters={rid('A'): '3'})

        assert codes(run.result) == ['legacy_parameter_value_unresolved']

    def test_a_float_outside_its_range_is_unusable(self):
        run = build([param('A', 'Temp')], image_parameters={rid('A'): '41'})
        inside = build([param('A', 'Temp')], image_parameters={rid('A'): '40'})

        assert codes(run.result) == ['legacy_parameter_value_unresolved']
        assert inside.result['blockers'] == []

    def test_a_malformed_color_is_unusable(self):
        run = build([param('A', 'Color')], image_parameters={rid('A'): 'red'})

        assert codes(run.result) == ['legacy_parameter_value_unresolved']

    def test_a_parameter_type_without_a_scalar_encoding_is_unusable(self):
        run = build([param('A', 'Opaque')], image_parameters={rid('A'): '1'})

        assert codes(run.result) == ['legacy_parameter_value_unresolved']

    def test_a_text_without_the_project_encoding_blocks_an_image_parameter(self):
        run = build([param('A', 'Text')], image_parameters={rid('A'): 'Hi'})

        blocker, = run.result['blockers']
        assert (blocker['code'], blocker['id']) == ('parameter_context_missing', rid('A'))
        assert isinstance(blocker['detail'], str)

    def test_a_report_text_without_the_project_encoding_preserves_the_captured_bits(self):
        run = build([param('A', 'Text')], values={rid('A'): 'Hi'}, data='11' * 8)

        assert run.result['blockers'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]

    def test_a_text_too_long_for_the_field_is_unusable(self):
        run = build([param('A', 'Text')], image_parameters={rid('A'): 'abcde'}, text_encoding='ascii')

        assert codes(run.result) == ['legacy_parameter_value_unresolved']


class TestApplicability:
    """The contribution applies to programs with a download policy or a pre ETS 4 origin."""

    def test_a_program_without_policy_or_legacy_flag_is_not_touched(self):
        run = build([param('A')], values={rid('A'): '9'}, options=None)

        assert run.result['applicable'] is False
        assert run.result['segments'] == []
        assert run.result['rules'] == []
        assert run.result['complete'] is True
        assert 'effective_policies' not in run.result

    @pytest.mark.parametrize('options', ['DownloadInactiveParameters="None"', 'DownloadInvisibleParameters="None"'])
    def test_either_download_option_makes_it_applicable(self, options):
        run = build([param('A')], values={rid('A'): '9'}, options=options)

        assert run.result['applicable'] is True
        assert segment_of(run.result)['data_hex'][:2] == '09'

    @pytest.mark.parametrize('flag', ['PreEts4Style', 'ConvertedFromPreEts4Data'])
    def test_a_pre_ets4_flag_makes_it_applicable(self, flag):
        run = build([param('A')], values={rid('A'): '9'}, options=None, program=f'{flag}="true"')

        assert run.result['applicable'] is True
        assert run.result['effective_policies']['invisible'] == 'Background'

    @pytest.mark.parametrize('flag', ['PreEts4Style', 'ConvertedFromPreEts4Data'])
    def test_a_pre_ets4_flag_that_is_not_true_does_not(self, flag):
        run = build([param('A')], options=None, program=f'{flag}="false"')

        assert run.result['applicable'] is False

    def test_an_unresolved_policy_blocks_every_memory_backed_parameter_of_the_report(self):
        report_names = [rid('A'), rid('B')]
        run = build([param('A'), param('B', offset=1)], values={rid('A'): '9'}, report_names=report_names,
                    options='DownloadInvisibleParameters="Sometimes"')

        assert [b['code'] for b in run.result['blockers']] == ['legacy_download_policy_unresolved'] * 2
        assert [b['id'] for b in run.result['blockers']] == report_names
        assert all(isinstance(b['detail'], str) for b in run.result['blockers'])
        assert run.result['complete'] is False
        assert run.result['segments'] == []
        assert 'effective_policies' not in run.result


def prepare(params, *, declared=(('SEG', 4),), background=None, captured=(),
            options='DownloadInvisibleParameters="None"', checks=None, code=None, **kwargs):
    """Run prepare_missing_parameter_segments on a product whose declared segments are not captured."""
    ids = {'SEG': SEG, 'OTHER': OTHER}
    code = code or ''.join(f'<AbsoluteSegment Id="{ids[n]}" Address="{256 if n == "SEG" else 512}" Size="{size}"/>'
                           for n, size in declared)
    refs = ''.join(r for _, r in params)
    names = _refs(params)
    dynamic = ''.join(f'<ParameterRefRef RefId="{n}"/>' for n in names)
    xml = application_xml(program='MinEtsVersion="5.0"', code=code, dynamic=dynamic,
                          static=f'<Options {options}/>' + TYPES + f'<Parameters>{"".join(p for p, _ in params)}'
                          f'</Parameters><ParameterRefs>{refs}</ParameterRefs>')
    app = Application(ElementTree.fromstring(xml))
    image = {'segments': list(captured), 'properties': [], 'parameters': dict(kwargs.get('image_parameters', {})),
             'load_context': {}, 'manufacturer_background': {'segments': background or []}}
    if checks is not None:
        image['checks'] = checks
    report = {'values': dict(kwargs.get('values', {})), 'parameters': [{'id': n, 'memory_backed': True} for n in names]}
    prepare_missing_parameter_segments(app, image, report)
    return image


def background_of(segment=SEG, data='00' * 4, mask='ff' * 4):
    return {'id': segment, 'data_hex': data, 'mask_hex': mask, 'size': len(data) // 2}


class TestPrepareMissingParameterSegments:
    """A declared segment that the capture lacks is derived from the background and the parameter policy."""

    def test_a_segment_that_the_parameters_complete_is_added_to_the_image(self):
        run = prepare([param('A', offset=2), param('B', offset=3)], values={rid('A'): '1', rid('B'): '2'},
                      background=[background_of(mask='ffff0000')], options='DownloadInvisibleParameters="None"',
                      checks={'unrequested_bits_preserved': True})

        segment, = run['segments']
        data = bytes.fromhex('00000102')
        assert segment == {
            'id': SEG, 'data_hex': data.hex(), 'write_mask_hex': 'ffffffff', 'size': 4, 'sha256':
            hashlib.sha256(data).hexdigest(), 'kind': 'absolute', 'address': 256, 'source': 'ets_parameter_policy',
            'device_values': False}
        assert run['parameter_segment_preparation']['unresolved'] == []

    def test_the_preparation_record_names_the_rules_and_the_policy(self):
        run = prepare([param('A', offset=2), param('B', offset=3)], values={rid('A'): '1', rid('B'): '2'},
                      background=[background_of(mask='ffff0000')], checks={'unrequested_bits_preserved': True})

        record, = run['parameter_segment_preparation']['segments']
        assert record['id'] == SEG
        assert record['address'] == 256
        assert record['data_hex'] == '00000102'
        assert record['write_mask_hex'] == 'ffffffff'
        assert record['effective_invisible_policy'] == 'None'
        assert record['device_values'] is False
        assert [(r['id'], r['offset']) for r in record['rules']] == [(rid('A'), 2), (rid('B'), 3)]

    def test_each_record_lists_only_the_rules_of_its_segment(self):
        params = [param('A'), param('B', segment=OTHER)]
        background = [background_of(mask='00ffffff'), background_of(OTHER, mask='00ffffff')]

        run = prepare(params, declared=(('SEG', 4), ('OTHER', 4)), background=background,
                      values={rid('A'): '1', rid('B'): '2'}, checks={'unrequested_bits_preserved': True})

        by_id = {r['id']: r for r in run['parameter_segment_preparation']['segments']}
        assert [r['id'] for r in by_id[SEG]['rules']] == [rid('A')]
        assert [r['id'] for r in by_id[OTHER]['rules']] == [rid('B')]
        assert [s['id'] for s in run['segments']] == [SEG, OTHER]

    @pytest.mark.parametrize(('before', 'after'), [(True, True), (False, False)])
    def test_the_checks_move_the_preserved_state_to_the_captured_bits(self, before, after):
        checks = {'unrequested_bits_preserved': before}

        prepare([param('A')], background=[background_of(mask='00ffffff')], values={rid('A'): '1'}, checks=checks)

        assert checks == {'unrequested_bits_preserved': False, 'captured_bits_preserved': after,
                          'parameter_policy_derived_segments': True}

    def test_a_segment_that_the_parameters_leave_incomplete_is_unresolved(self):
        run = prepare([param('A')], values={rid('A'): '1'}, background=[background_of(mask='00ff0000')])

        assert run['segments'] == []
        assert run['parameter_segment_preparation'] == {
            'segments': [], 'unresolved': [{'id': SEG, 'address': 256, 'size': 4, 'blockers': []}]}

    def test_a_blocker_of_a_parameter_in_the_segment_leaves_it_unresolved(self):
        run = prepare([param('A'), param('B', offset=1)], values={rid('A'): '1'},
                      image_parameters={rid('B'): '999'}, background=[background_of()])

        unresolved, = run['parameter_segment_preparation']['unresolved']
        assert unresolved['id'] == SEG
        assert [b['code'] for b in unresolved['blockers']] == ['legacy_parameter_value_unresolved']
        assert unresolved['blockers'][0]['id'] == rid('B')
        assert run['segments'] == []

    def test_a_blocker_in_another_segment_does_not_hold_this_one_back(self):
        params = [param('A'), param('B', segment=OTHER)]

        run = prepare(params, declared=(('SEG', 4), ('OTHER', 4)), values={rid('A'): '1'},
                      image_parameters={rid('B'): '999'}, background=[background_of(), background_of(OTHER)],
                      checks={'unrequested_bits_preserved': True})

        assert [s['id'] for s in run['segments']] == [SEG]
        assert run['parameter_segment_preparation']['unresolved'] == []

    def test_a_declared_size_longer_than_the_background_leaves_it_unresolved(self):
        run = prepare([param('A')], declared=(('SEG', 8),), values={rid('A'): '1'}, background=[background_of()])

        unresolved, = run['parameter_segment_preparation']['unresolved']
        assert (unresolved['id'], unresolved['size']) == (SEG, 8)
        assert run['segments'] == []

    def test_a_captured_segment_is_not_prepared_again(self):
        captured = [{'id': SEG, 'data_hex': '11' * 4, 'size': 4}]

        run = prepare([param('A')], values={rid('A'): '1'}, background=[background_of()], captured=captured)

        assert run['segments'] == captured
        assert run['parameter_segment_preparation'] == {'segments': [], 'unresolved': []}

    def test_a_relative_segment_is_not_prepared(self):
        # Only absolute segments have an address, so a relative one cannot become a derived memory segment.
        code = f'<RelativeSegment Id="{OTHER}" LoadStateMachine="4" Size="4" Offset="0"/>'
        image = prepare([param('A', segment=OTHER)], code=code, values={rid('A'): '1'},
                        background=[background_of(OTHER)])

        assert image['segments'] == []
        assert image['parameter_segment_preparation'] == {'segments': [], 'unresolved': []}

    def test_a_program_without_policy_prepares_nothing(self):
        run = prepare([param('A')], values={rid('A'): '1'}, background=[background_of()], options='Other="1"')

        assert run['segments'] == []
        assert run['parameter_segment_preparation'] == {'segments': [], 'unresolved': []}

    def test_checks_stay_untouched_when_nothing_is_prepared(self):
        checks = {'unrequested_bits_preserved': True}

        prepare([param('A')], values={rid('A'): '1'}, background=[background_of(mask='00ff0000')], checks=checks)

        assert checks == {'unrequested_bits_preserved': True}


def contribution(segment_id='s1', data='aabbcc', mask=None):
    return {'id': segment_id, 'data_hex': data, 'write_mask_hex': mask or 'ff' * (len(data) // 2)}


def property_contribution(data, mask=None, index=1, property_id=52):
    return {'object_index': index, 'property_id': property_id, 'data_hex': data,
            'write_mask_hex': mask or 'ff' * (len(data) // 2)}


def captured_image(**parts):
    image = {'segments': [{'id': 's1', 'data_hex': '000000', 'sha256': 'old'}], 'properties': [],
             'checks': {'unrequested_bits_preserved': True, 'captured_bits_preserved': True}, 'changes': [],
             'blockers': [], 'source_snapshot': {'segments': [{'id': 's1'}]}}
    image.update(parts)
    return image


def prepared_of(segments=(), properties=(), complete=True):
    return {'complete': complete, 'segments': list(segments), 'properties': list(properties),
            'applied_to_download': False}


@pytest.fixture
def mcb_calls(monkeypatch):
    """Replace the candidate MCB builder: it records its arguments and returns them as the new MCB."""
    from knxplain.configuration import image as image_module
    calls = []

    def fake(app, snapshot, segments):
        calls.append((app, snapshot, [s['id'] for s in segments]))
        return ('mcb', snapshot, [s['id'] for s in segments])

    monkeypatch.setattr(image_module, '_candidate_mcb', fake)
    return calls


class TestApplyParameterContributions:
    """The policy bits replace the captured bytes of the image before the candidate is compiled."""

    def test_an_incomplete_contribution_changes_nothing_and_stays_unapplied(self, mcb_calls):
        image = captured_image()
        prepared = prepared_of([contribution()], complete=False)

        apply_parameter_contributions(None, image, prepared)

        assert image == captured_image()
        assert prepared['applied_to_download'] is False
        assert mcb_calls == []

    def test_the_masked_bits_replace_the_captured_bytes(self, mcb_calls):
        image = captured_image(segments=[{'id': 's1', 'data_hex': 'ab12', 'sha256': 'old'}])
        prepared = prepared_of([contribution(data='cd34', mask='f00f')])

        apply_parameter_contributions(None, image, prepared)

        after = bytes.fromhex('cb14')
        segment, = image['segments']
        assert segment['data_hex'] == 'cb14'
        assert segment['sha256'] == hashlib.sha256(after).hexdigest()
        assert prepared['applied_to_download'] is True

    def test_the_change_is_recorded_with_the_hashes_before_and_after(self, mcb_calls):
        image = captured_image()

        apply_parameter_contributions(None, image, prepared_of([contribution()]))

        assert image['changes'] == [{
            'kind': 'ets_parameter_policy', 'target': ['segment', 's1'],
            'before_sha256': hashlib.sha256(bytes(3)).hexdigest(),
            'after_sha256': hashlib.sha256(bytes.fromhex('aabbcc')).hexdigest()}]

    def test_a_changed_segment_gets_the_checksum_of_its_new_bytes(self, mcb_calls):
        data = '31323334353637383940'[:18]
        image = captured_image(segments=[{'id': 's1', 'data_hex': '00' * 9, 'sha256': 'old'}])

        apply_parameter_contributions(None, image, prepared_of([contribution(data=data)]))

        assert image['segments'][0]['candidate_crc16_ccitt_false'] == '29b1'

    def test_the_checks_and_blockers_report_the_rewrite(self, mcb_calls):
        image = captured_image()

        apply_parameter_contributions(None, image, prepared_of([contribution()]))

        assert image['checks'] == {'unrequested_bits_preserved': False, 'captured_bits_preserved': False,
                                   'parameter_policy_applied': True}
        assert image['blockers'] == [{'code': 'parameter_policy_rewrites_unrequested_bytes', 'items': 1}]

    def test_the_candidate_mcb_is_built_from_the_captured_segments_only(self, mcb_calls):
        sentinel = object()
        image = captured_image(segments=[{'id': 's1', 'data_hex': '000000', 'sha256': 'x'},
                                         {'id': 'derived', 'data_hex': '00', 'sha256': 'y'}])

        apply_parameter_contributions(sentinel, image, prepared_of([contribution()]))

        assert image['candidate_mcb'] == ('mcb', image['source_snapshot'], ['s1'])
        assert mcb_calls[0][0] is sentinel

    def test_unchanged_bytes_leave_the_image_alone_but_count_as_applied(self, mcb_calls):
        image = captured_image(segments=[{'id': 's1', 'data_hex': 'aabbcc', 'sha256': 'old'}])
        prepared = prepared_of([contribution()])

        apply_parameter_contributions(None, image, prepared)

        assert image['changes'] == []
        assert image['blockers'] == []
        assert image['checks'] == {'unrequested_bits_preserved': True, 'captured_bits_preserved': True}
        assert 'candidate_mcb' not in image
        assert image['segments'][0]['sha256'] == 'old'
        assert 'candidate_crc16_ccitt_false' not in image['segments'][0]
        assert prepared['applied_to_download'] is True

    def test_a_zero_mask_changes_nothing(self, mcb_calls):
        image = captured_image()

        apply_parameter_contributions(None, image, prepared_of([contribution(mask='000000')]))

        assert image['changes'] == []
        assert image['segments'][0]['data_hex'] == '000000'

    def test_a_contribution_for_an_unknown_segment_is_skipped(self, mcb_calls):
        image = captured_image()
        prepared = prepared_of([contribution('other')])

        apply_parameter_contributions(None, image, prepared)

        assert image['segments'][0]['data_hex'] == '000000'
        assert image['changes'] == []
        assert prepared['applied_to_download'] is True

    def test_a_contribution_for_a_duplicated_segment_is_skipped(self, mcb_calls):
        twice = [{'id': 's1', 'data_hex': '000000', 'sha256': 'a'}, {'id': 's1', 'data_hex': '000000', 'sha256': 'b'}]
        image = captured_image(segments=twice)

        apply_parameter_contributions(None, image, prepared_of([contribution()]))

        assert [s['data_hex'] for s in image['segments']] == ['000000', '000000']
        assert image['changes'] == []

    @pytest.mark.parametrize(('data', 'mask'), [('aabbccdd', 'ffffffff'), ('aabb', 'ffff'), ('aabbcc', 'ffff'),
                                               ('aabbcc', 'ffffffff')])
    def test_a_contribution_of_another_extent_is_refused(self, mcb_calls, data, mask):
        image = captured_image()

        with refused(ValueError):
            apply_parameter_contributions(None, image, prepared_of([contribution(data=data, mask=mask)]))

        assert image['segments'][0]['data_hex'] == '000000'

    def test_a_property_is_matched_by_object_and_property_number(self, mcb_calls):
        properties = [{'object_index': 1, 'property_id': 53, 'data_hex': '0000', 'sha256': 'a'},
                      {'object_index': 2, 'property_id': 52, 'data_hex': '0000', 'sha256': 'b'},
                      {'object_index': 1, 'property_id': 52, 'data_hex': '0000', 'sha256': 'c'}]
        image = captured_image(properties=properties)

        apply_parameter_contributions(None, image, prepared_of(properties=[property_contribution('1234')]))

        assert [p['data_hex'] for p in image['properties']] == ['0000', '0000', '1234']
        assert image['properties'][2]['sha256'] == hashlib.sha256(bytes.fromhex('1234')).hexdigest()
        assert 'candidate_crc16_ccitt_false' not in image['properties'][2]
        assert image['changes'][0]['target'] == ['property', 1, 52]
        assert image['changes'][0]['before_sha256'] == hashlib.sha256(bytes(2)).hexdigest()
        assert image['changes'][0]['after_sha256'] == hashlib.sha256(bytes.fromhex('1234')).hexdigest()

    def test_a_property_that_is_not_in_the_image_is_skipped(self, mcb_calls):
        image = captured_image()

        apply_parameter_contributions(None, image, prepared_of(properties=[property_contribution('1234')]))

        assert image['changes'] == []

    def test_a_property_of_another_extent_is_refused(self, mcb_calls):
        image = captured_image(properties=[{'object_index': 1, 'property_id': 52, 'data_hex': '0000', 'sha256': 'c'}])

        with refused(ValueError):
            apply_parameter_contributions(None, image, prepared_of(properties=[property_contribution('123456')]))

    def test_segments_and_properties_are_counted_together(self, mcb_calls):
        image = captured_image(properties=[{'object_index': 1, 'property_id': 52, 'data_hex': '0000', 'sha256': 'c'}])

        apply_parameter_contributions(None, image, prepared_of([contribution()], [property_contribution('1234')]))

        assert [c['target'] for c in image['changes']] == [['segment', 's1'], ['property', 1, 52]]
        assert image['blockers'] == [{'code': 'parameter_policy_rewrites_unrequested_bytes', 'items': 2}]

    def test_the_result_of_a_build_applies_to_the_image_that_it_was_built_from(self, mcb_calls):
        run = build([param('A', offset=1)], values={rid('A'): '9'}, data='11' * 4)
        image = captured_image(segments=[{'id': SEG, 'data_hex': '11' * 4, 'sha256': 'old'}],
                               source_snapshot={'segments': [{'id': SEG}]})

        apply_parameter_contributions(None, image, run.result)

        assert image['segments'][0]['data_hex'] == '11091111'
        assert run.result['applied_to_download'] is True

    def test_an_unmatched_contribution_does_not_stop_the_following_ones(self, mcb_calls):
        image = captured_image()
        prepared = prepared_of([contribution('other'), contribution()],
                               [property_contribution('1234'), property_contribution('12', index=2)])

        apply_parameter_contributions(None, image, prepared)

        assert image['segments'][0]['data_hex'] == 'aabbcc'
        assert prepared['applied_to_download'] is True

    def test_an_unmatched_property_does_not_stop_the_following_ones(self, mcb_calls):
        properties = [{'object_index': 1, 'property_id': 52, 'data_hex': '0000', 'sha256': 'c'}]
        image = captured_image(properties=properties)

        apply_parameter_contributions(None, image, prepared_of(
            properties=[property_contribution('12', index=2), property_contribution('1234')]))

        assert image['properties'][0]['data_hex'] == '1234'


def assert_text(value):
    """A technical text of a report record: a real message, not a missing value."""
    assert isinstance(value, str)
    assert value not in ('', 'None')


class TestReportedReasons:
    """Records of preserved and blocked fields carry a reason or detail for the person who reads the report."""

    def test_a_module_with_unknown_activation_names_a_reason(self):
        run = TestModuleActivation().run()

        assert_text(run.result['preserved_unknowns'][0]['reason'])

    def test_an_unavailable_value_names_a_reason(self):
        run = build([param('A')], data='11' * 8)

        unknown, = run.result['preserved_unknowns']
        assert unknown['id'] == rid('A')
        assert_text(unknown['reason'])

    def test_a_background_that_does_not_define_the_bits_names_a_reason(self):
        run = build([param('A', value=1)], inactive=[rid('A')], options='DownloadInvisibleParameters="Background"',
                    background=[background_of(mask='00' * 4)], data='11' * 4)

        assert_text(run.result['preserved_unknowns'][0]['reason'])

    def test_an_unusable_report_value_names_the_reason(self):
        run = build([param('A')], values={rid('A'): '300'}, data='11' * 8)

        assert_text(run.result['preserved_unknowns'][0]['reason'])

    def test_a_missing_text_encoding_names_the_reason(self):
        run = build([param('A', 'Text')], values={rid('A'): 'Hi'}, data='11' * 8)

        assert_text(run.result['preserved_unknowns'][0]['reason'])

    @pytest.mark.parametrize(('kind', 'value'), [('Byte', '300'), ('Text', 'Hi')])
    def test_blockers_of_unusable_values_name_the_detail(self, kind, value):
        run = build([param('A', kind)], image_parameters={rid('A'): value})

        assert_text(run.result['blockers'][0]['detail'])

    def test_an_unresolved_policy_names_the_detail(self):
        run = build([param('A')], options='DownloadInvisibleParameters="Sometimes"')

        assert_text(run.result['blockers'][0]['detail'])

    def test_blockers_of_missing_sources_name_the_parameter(self):
        missing = build([param('A')], values={rid('A'): '1'}, segments=[])
        short = build([param('A', offset=4)], values={rid('A'): '1'}, data='00' * 4)

        assert [b['id'] for b in missing.result['blockers']] == [rid('A')]
        assert [b['id'] for b in short.result['blockers']] == [rid('A')]

    def test_a_layout_error_is_reported_with_the_detail(self):
        wrong = f'<Memory CodeSegment="{SEG}" Offset="0" BitOffset="1"/>'

        run = build([param('A', location=wrong)], values={rid('A'): '1'})

        assert_text(run.result['blockers'][0]['detail'])


class TestFieldsWithoutStorage:
    """A field without a usable storage layout is judged only after the cheaper policy decisions."""

    WRONG = f'<Memory CodeSegment="{SEG}" Offset="0" BitOffset="1"/>'

    def test_a_layout_error_is_not_reported_when_the_background_policy_has_nothing_to_contribute(self):
        run = build([param('A', value=1, location=self.WRONG)], inactive=[rid('A')],
                    options='DownloadInvisibleParameters="Background"')

        assert run.result['blockers'] == []
        assert rules_of(run.result, rid('A'))[0]['policy'] == 'Background'

    def test_a_layout_error_is_not_reported_when_the_none_policy_applies(self):
        run = build([param('A', value=1, location=self.WRONG)], inactive=[rid('A')],
                    options='DownloadInvisibleParameters="None"')

        assert run.result['blockers'] == []

    def test_a_layout_error_of_an_inactive_default_blocks_the_image(self):
        run = build([param('A', value=1, location=self.WRONG)], inactive=[rid('A')])

        assert codes(run.result) == ['parameter_storage_context_missing']


class TestBuildEdgeCases:
    """Inputs that are valid but sparse."""

    def test_an_image_without_parameters_and_load_context_is_enough(self):
        text = build([param('A', 'Text')], values={rid('A'): 'Hi'}, minimal_image=True)
        number = build([param('B')], values={rid('B'): '300'}, minimal_image=True)
        valid = build([param('C')], values={rid('C'): '7'}, minimal_image=True)

        assert [u['id'] for u in text.result['preserved_unknowns']] == [rid('A')]
        assert [u['id'] for u in number.result['preserved_unknowns']] == [rid('B')]
        assert segment_of(valid.result)['data_hex'][:2] == '07'

    def test_a_background_without_a_mask_that_has_no_capture_starts_with_no_defined_bits(self):
        background = [{'id': SEG, 'data_hex': '00' * 4, 'size': 4}]

        run = build([param('A', offset=1)], values={rid('A'): '9'}, segments=[], background=background)

        segment = segment_of(run.result)
        assert segment['data_hex'] == '00090000'
        assert segment['write_mask_hex'] == '00ff0000'

    def test_an_image_without_captured_segments_is_built_from_the_background(self):
        background = [{'id': SEG, 'data_hex': '00' * 4, 'mask_hex': 'ff' * 4, 'size': 4}]

        run = build([param('A')], values={rid('A'): '9'}, background=background, drop_keys=('segments',))

        assert segment_of(run.result)['data_hex'] == '09000000'

    def test_a_product_without_code_declares_no_segment(self):
        run = build([param('A')], values={rid('A'): '1'}, no_code=True)

        assert codes(run.result) == ['parameter_field_outside_segment']

    def test_a_background_shorter_than_its_mask_does_not_define_the_fields_beyond_its_data(self):
        background = [{'id': SEG, 'data_hex': '0055', 'mask_hex': 'ffffffff', 'size': 4}]

        run = build([param('A', 'Word', offset=1)], inactive=[rid('A')],
                    options='DownloadInvisibleParameters="Background"', background=background)

        assert run.result['segments'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]

    def test_a_module_without_dynamic_part_or_without_static_part_is_accepted(self):
        module = f'<Module Id="{MODULE}" RefId="{MD}"/>'
        reference = f'<ParameterRefRef RefId="{rid("A")}"/>'
        static_only = f'<ModuleDefs><ModuleDef Id="{MD}"><Static><Parameters/></Static></ModuleDef></ModuleDefs>'
        dynamic_only = f'<ModuleDefs><ModuleDef Id="{MD}"><Dynamic/></ModuleDef></ModuleDefs>'

        for modules in (static_only, dynamic_only):
            run = build([param('A', hidden=True, value=2)], dynamic=module + reference, modules=modules,
                        values={rid('A'): '1'})
            assert segment_of(run.result)['data_hex'][:2] == '01'

    def test_text_that_cannot_be_encoded_even_after_normalization_is_unusable(self):
        run = build([param('A', 'Text')], image_parameters={rid('A'): 'Ä'}, text_encoding='ascii')

        assert codes(run.result) == ['legacy_parameter_value_unresolved']

    def test_a_report_text_that_cannot_be_encoded_preserves_the_captured_bits(self):
        run = build([param('A', 'Text')], values={rid('A'): 'ä'}, text_encoding='ascii', data='11' * 8)

        assert run.result['blockers'] == []
        assert [u['id'] for u in run.result['preserved_unknowns']] == [rid('A')]

    def test_a_compatibility_character_is_stored_in_its_normalized_form(self):
        run = build([param('A', 'Text')], values={rid('A'): '℃'}, text_encoding='latin-1')

        assert segment_of(run.result)['data_hex'][:8] == 'b0430000'

    def test_a_signed_number_is_stored_in_two_complement(self):
        run = build([param('A', 'Signed')], values={rid('A'): '-2'})

        assert segment_of(run.result)['data_hex'][:2] == 'fe'

    def test_the_lower_float_limit_is_usable(self):
        run = build([param('A', 'Temp')], image_parameters={rid('A'): '-20'})

        assert run.result['blockers'] == []
        assert segment_of(run.result)['data_hex'][:4] == bytes(DPT2ByteFloat.to_knx(-20.0).value).hex()


class TestHiddenConstantScopes:
    """What changes a hidden parameter is looked up in the calculations and assignments of the whole product."""

    BACKGROUND = [{'id': SEG, 'data_hex': '00' * 8, 'mask_hex': '00' * 8, 'size': 8}]

    def run(self, **kwargs):
        return build([param('A', hidden=True, value=6)], segments=[], background=self.BACKGROUND, **kwargs)

    def calculation(self, ref):
        return (f'<ParameterCalculation><LParameters><ParameterRefRef RefId="{ref}"/></LParameters>'
                '</ParameterCalculation>')

    def test_every_calculation_counts_not_only_the_last_one(self):
        calculations = f'<ParameterCalculations>{self.calculation(rid("A"))}{self.calculation(rid("B"))}' \
                       '</ParameterCalculations>'

        run = self.run(extra_static=calculations)

        assert codes(run.result) == ['parameter_context_missing_without_capture']

    def test_a_reference_outside_a_calculation_changes_nothing(self):
        run = self.run(extra_static=f'<Elsewhere><ParameterRefRef RefId="{rid("A")}"/></Elsewhere>')

        assert segment_of(run.result)['data_hex'][:2] == '06'

    def test_a_calculation_inside_a_module_changes_the_instance_of_its_parameter(self):
        key = module_id('P-1_R-1')
        parameter = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-Byte" Value="5">'
                     f'<Memory CodeSegment="{SEG}" Offset="3" BitOffset="0"/></Parameter></Parameters>'
                     f'<ParameterRefs><ParameterRef Id="{MD}_P-1_R-1" RefId="{MD}_P-1" Access="None"/>'
                     f'</ParameterRefs><ParameterCalculations>{self.calculation(f"{MD}_P-1_R-1")}'
                     '</ParameterCalculations>')

        run = build([], dynamic=f'<Module Id="{MODULE}" RefId="{MD}"/>', segments=[], background=self.BACKGROUND,
                    modules=module_defs(parameter, f'<ParameterRefRef RefId="{MD}_P-1_R-1"/>'), report_names=[key])

        assert codes(run.result) == ['parameter_context_missing_without_capture']


class TestPrepareOrdering:
    """A skipped or unresolved segment does not stop the preparation of the following ones."""

    def test_a_captured_segment_before_a_missing_one_does_not_stop_the_loop(self):
        params = [param('A'), param('B', segment=OTHER)]
        captured = [{'id': SEG, 'data_hex': '11' * 4, 'size': 4}]

        run = prepare(params, declared=(('SEG', 4), ('OTHER', 4)), values={rid('A'): '1', rid('B'): '2'},
                      background=[background_of(), background_of(OTHER)], captured=captured,
                      checks={'unrequested_bits_preserved': True})

        assert [s['id'] for s in run['segments']] == [SEG, OTHER]

    def test_an_unresolved_segment_before_a_complete_one_does_not_stop_the_loop(self):
        params = [param('A'), param('B', segment=OTHER)]

        run = prepare(params, declared=(('SEG', 4), ('OTHER', 4)), values={rid('A'): '1', rid('B'): '2'},
                      background=[background_of(mask='00' * 4), background_of(OTHER)],
                      checks={'unrequested_bits_preserved': True})

        assert [s['id'] for s in run['segments']] == [OTHER]
        assert [u['id'] for u in run['parameter_segment_preparation']['unresolved']] == [SEG]

    def test_a_product_without_code_prepares_nothing(self):
        xml = application_xml(program='MinEtsVersion="5.0"', static='<Options DownloadInvisibleParameters="None"/>')
        app = Application(ElementTree.fromstring(xml.replace('<Code>', '<Skipped>').replace('</Code>', '</Skipped>')))
        image = {'segments': [], 'properties': [], 'parameters': {}, 'load_context': {}}

        prepare_missing_parameter_segments(app, image, {'values': {}, 'parameters': []})

        assert image['parameter_segment_preparation'] == {'segments': [], 'unresolved': []}
