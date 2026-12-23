"""Inactive parameter evidence: memory values that prove a parameter was inactive at the last download."""
import base64

import pytest

from configuration.activation_xml import (
    APP, MD, SEGMENT, choose, instance, memory, module_definition, module_ref, parameter, reference, rid, rr,
    static_of, type_xml, when, with_modules,
)
from configuration.conftest import make_app
from knxplain.configuration.inactive_evidence import confirmed_inactive, inactive_behavior, inactive_references

INVALID, DECODED = 'invalid', 'decoded'


def segment(background=None, size=None, mask=None, text=None):
    """The Code element of one absolute segment; `background` is the manufacturer Data of the segment."""
    size = len(background) if size is None and background is not None else size or 256
    data = '' if background is None and text is None else (
        f'<Data>{text if text is not None else base64.b64encode(background).decode()}</Data>')
    mask = '' if mask is None else f'<Mask>{base64.b64encode(mask).decode()}</Mask>'
    return f'<AbsoluteSegment Id="{SEGMENT}" Address="256" Size="{size}">{data}{mask}</AbsoluteSegment>'


def options(behavior):
    return '' if behavior is None else f'<Options DownloadInvisibleParameters="{behavior}"/>'


def inactive_app(parameters, kinds=('U8',), background=None, behavior=None, extra_references=(), dynamic='',
                 **segment_parts):
    """Application whose manufacturer Data is `background`. Without `behavior` the program is older than ETS 5, so
    ETS writes the background for inactive parameters; else it is an ETS 5 program with that Options attribute."""
    ets5 = 'MinEtsVersion="5.0.0"' if behavior is not None else ''
    numbers = [n for n in range(1, 10) if f'{APP}_P-{n}"' in ''.join(parameters)]
    static = static_of(kinds, parameters, [reference(n) for n in numbers] + list(extra_references))
    return make_app(program=ets5, static=static + options(behavior), dynamic=dynamic,
                    code=segment(background, **segment_parts))


def read(data, segment_id=SEGMENT):
    return {'segments': [{'id': segment_id, 'data_hex': bytes(data).hex()}]}


def rows(**states):
    """Rows by parameter number: rows(p1=INVALID)."""
    return [{'id': rid(int(name[1:])), 'status': state} for name, state in states.items()]


def byte_parameter(n=1, offset=0):
    return parameter(n, 'U8', inner=memory(offset))


class TestInactiveBehavior:
    """What ETS writes for an inactive parameter depends on its version and the Options."""

    @pytest.mark.parametrize('program', ['MinEtsVersion="4.0.1"', 'MinEtsVersion="0"', '', 'MinEtsVersion="5.0.0"'])
    def test_old_programs_and_programs_without_options_write_the_background(self, program):
        app = make_app(program=program)

        assert inactive_behavior(app) == 'Background'

    @pytest.mark.parametrize('version', ['5.0.0', '5.7.4', '6', '5'])
    @pytest.mark.parametrize('policy', ['None', 'Background', 'DefaultValue'])
    def test_ets5_programs_follow_their_options(self, version, policy):
        app = make_app(program=f'MinEtsVersion="{version}"', static=options(policy))

        assert inactive_behavior(app) == policy

    def test_options_of_a_program_before_ets5_are_ignored(self):
        app = make_app(program='MinEtsVersion="4.9"', static=options('None'))

        assert inactive_behavior(app) == 'Background'

    @pytest.mark.parametrize('policy', ['Invalid', 'Value', ''])
    def test_unsupported_policy_is_not_decidable(self, policy):
        app = make_app(program='MinEtsVersion="5.0.0"', static=options(policy))

        assert inactive_behavior(app) is None

    def test_ets5_options_without_the_attribute_are_not_decidable(self):
        app = make_app(program='MinEtsVersion="5.0.0"', static='<Options/>')

        assert inactive_behavior(app) is None

    def test_malformed_version_is_not_decidable(self):
        app = make_app(program='MinEtsVersion="not-a-version"')

        assert inactive_behavior(app) is None


class TestBackgroundProof:
    """An invalid value that equals the manufacturer background proves an inactive parameter."""

    def test_value_equal_to_the_background_proves_the_parameter_inactive(self):
        app = inactive_app([byte_parameter()], background=b'\xa5')

        result = inactive_references(app, rows(p1=INVALID), read(b'\xa5'))

        assert result == frozenset({rid(1)})

    def test_ets5_background_policy_proves_it_as_well(self):
        app = inactive_app([byte_parameter()], background=b'\xa5', behavior='Background')

        assert inactive_references(app, rows(p1=INVALID), read(b'\xa5')) == frozenset({rid(1)})

    @pytest.mark.parametrize('bit', range(8))
    def test_one_bit_that_differs_from_the_background_proves_nothing(self, bit):
        app = inactive_app([byte_parameter()], background=b'\x00')

        result = inactive_references(app, rows(p1=INVALID), read([0x80 >> bit]))

        assert result == frozenset()

    def test_only_the_bits_of_the_parameter_count(self):
        app = inactive_app([parameter(1, 'U4', inner=memory(1, 2))], kinds=('U4',), background=b'\x00\x00')

        outside = inactive_references(app, rows(p1=INVALID), read(b'\xff\xc3'))
        inside = inactive_references(app, rows(p1=INVALID), read(b'\xff\xe3'))

        assert outside == frozenset({rid(1)})
        assert inside == frozenset()

    def test_a_two_byte_parameter_is_compared_in_full(self):
        app = inactive_app([parameter(1, 'U16', inner=memory(1))], kinds=('U16',), background=b'\x00\x12\x34')

        same = inactive_references(app, rows(p1=INVALID), read(b'\xff\x12\x34'))
        other = inactive_references(app, rows(p1=INVALID), read(b'\x00\x12\x35'))

        assert same == frozenset({rid(1)})
        assert other == frozenset()

    def test_every_proven_parameter_is_listed(self):
        app = inactive_app([byte_parameter(1, 0), byte_parameter(2, 1), byte_parameter(3, 2)],
                           background=b'\x01\x02\x03')

        result = inactive_references(app, rows(p1=INVALID, p2=INVALID, p3=INVALID), read(b'\x01\x00\x03'))

        assert result == frozenset({rid(1), rid(3)})

    def test_value_beyond_the_data_that_was_read_proves_nothing(self):
        app = inactive_app([byte_parameter(1, 1)], background=b'\x00\x00')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_segment_that_was_not_read_proves_nothing(self):
        app = inactive_app([byte_parameter()], background=b'\x00')

        for snapshot in (read(b'\x00', 'other'), {'segments': []}, {}):
            assert inactive_references(app, rows(p1=INVALID), snapshot) == frozenset()

    def test_segment_without_data_proves_nothing(self):
        app = inactive_app([byte_parameter()], background=b'\x00')

        assert inactive_references(app, rows(p1=INVALID), {'segments': [{'id': SEGMENT}]}) == frozenset()

    def test_segment_without_manufacturer_data_has_no_background(self):
        app = inactive_app([byte_parameter()])

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_unreadable_manufacturer_data_is_no_background_and_no_error(self):
        app = inactive_app([byte_parameter()], size=1, text='not base64!')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_background_of_another_segment_is_no_background(self):
        app = inactive_app([parameter(1, 'U8', inner=memory(0, segment=f'{SEGMENT}-2'))], background=b'\x00')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00', f'{SEGMENT}-2')) == frozenset()


class TestStatusOfTheParameter:
    """Only a parameter whose references all read as invalid can have been inactive."""

    @pytest.mark.parametrize('state', ['decoded', 'unknown', 'default'])
    def test_value_that_reads_valid_or_not_at_all_proves_nothing(self, state):
        app = inactive_app([byte_parameter()], background=b'\x00')

        assert inactive_references(app, rows(p1=state), read(b'\x00')) == frozenset()

    def test_parameter_without_row_proves_nothing(self):
        app = inactive_app([byte_parameter()], background=b'\x00')

        assert inactive_references(app, [], read(b'\x00')) == frozenset()

    def test_all_references_of_a_parameter_prove_it_together(self):
        second = f'<ParameterRef Id="{APP}_R-9" RefId="{APP}_P-1"/>'
        app = inactive_app([byte_parameter()], background=b'\x00', extra_references=[second])
        both = rows(p1=INVALID) + [{'id': f'{APP}_R-9', 'status': INVALID}]
        mixed = rows(p1=INVALID) + [{'id': f'{APP}_R-9', 'status': DECODED}]

        assert inactive_references(app, both, read(b'\x00')) == frozenset({rid(1), f'{APP}_R-9'})
        assert inactive_references(app, mixed, read(b'\x00')) == frozenset()

    def test_parameter_that_the_firmware_always_patches_proves_nothing(self):
        app = inactive_app([parameter(1, 'U8', inner=memory(0), LegacyPatchAlways='true')], background=b'\x00')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_parameter_without_memory_has_no_storage_to_prove_anything(self):
        app = inactive_app([parameter(1, 'U8')], background=b'\x00')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_property_parameter_has_no_segment_to_prove_anything(self):
        prop = '<Property ObjectIndex="0" PropertyId="1" Offset="0" BitOffset="0"/>'
        app = inactive_app([parameter(1, 'U8', inner=prop)], background=b'\x00')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_parameter_with_a_broken_bit_layout_proves_nothing(self):
        app = inactive_app([parameter(1, 'U8', inner=memory(-1))], background=b'\x00')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_program_without_parameters_proves_nothing(self):
        app = make_app()

        assert inactive_references(app, [], {'segments': []}) == frozenset()


class TestOverlappingFields:
    """A bit that the background does not explain is explained by an overlapping field that reads valid."""

    def app(self, behavior=None, background=b'\x00'):
        overlapping = [byte_parameter(1, 0), parameter(2, 'U4', inner=memory(0, 0))]
        return inactive_app(overlapping, kinds=('U8', 'U4'), background=background, behavior=behavior)

    def test_valid_overlapping_field_explains_the_bits_it_holds(self):
        app = self.app()

        result = inactive_references(app, rows(p1=INVALID, p2=DECODED), read(b'\xf0'))

        assert result == frozenset({rid(1)})

    def test_bit_that_no_field_and_no_background_explains_stays_unproven(self):
        app = self.app()

        result = inactive_references(app, rows(p1=INVALID, p2=DECODED), read(b'\xf8'))

        assert result == frozenset()

    @pytest.mark.parametrize('state', [INVALID, 'unknown'])
    def test_overlapping_field_without_valid_value_explains_nothing(self, state):
        app = self.app()

        assert inactive_references(app, rows(p1=INVALID, p2=state), read(b'\xf0')) == frozenset()

    def test_without_background_the_overlap_alone_explains_the_bits(self):
        app = inactive_app([byte_parameter(1, 0), parameter(2, 'U8', inner=memory(0))], background=None)

        assert inactive_references(app, rows(p1=INVALID, p2=DECODED), read(b'\x5a')) == frozenset({rid(1)})

    def test_unreadable_background_leaves_the_overlap_as_the_explanation(self):
        app = inactive_app([byte_parameter(1, 0), parameter(2, 'U8', inner=memory(0))], size=1, text='not base64!')

        assert inactive_references(app, rows(p1=INVALID, p2=DECODED), read(b'\x5a')) == frozenset({rid(1)})

    @pytest.mark.parametrize('behavior', ['None', 'Background'])
    def test_ets5_policies_that_allow_overlap_use_it(self, behavior):
        app = inactive_app([byte_parameter(1, 0), parameter(2, 'U8', inner=memory(0))], background=b'\x00',
                           behavior=behavior)

        result = inactive_references(app, rows(p1=INVALID, p2=DECODED), read(b'\x5a'))

        assert result == frozenset({rid(1)})

    def test_policy_none_never_uses_the_background(self):
        app = inactive_app([byte_parameter()], background=b'\x00', behavior='None')

        assert inactive_references(app, rows(p1=INVALID), read(b'\x00')) == frozenset()

    def test_default_value_policy_concludes_nothing(self):
        app = self.app(behavior='DefaultValue')

        assert inactive_references(app, rows(p1=INVALID, p2=DECODED), read(b'\x00')) == frozenset()

    def test_undecidable_policy_concludes_nothing(self):
        app = self.app(behavior='Invalid')

        assert inactive_references(app, rows(p1=INVALID, p2=DECODED), read(b'\x00')) == frozenset()


class TestModuleInstances:
    """Module instances share one declaration but have their own offset and bytes."""

    def app(self):
        parameters = f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-U8">' \
                     f'<Memory CodeSegment="{SEGMENT}" BaseOffset="{MD}_A-1" Offset="0" BitOffset="0"/>' \
                     f'</Parameter></Parameters><ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/>' \
                     f'</ParameterRefs>'
        definition = module_definition(static=parameters)
        first, second = f'{MD}_M-1', f'{MD}_M-2'
        return with_modules(definition, static=type_xml('U8'), code=segment(b'\x00\x00'),
                            dynamic=module_ref(first, **{'A-1': '0'}) + module_ref(second, **{'A-1': '1'}))

    def test_each_instance_is_proven_on_its_own(self):
        app = self.app()
        first, second = instance(f'{MD}_M-1', 'R-1'), instance(f'{MD}_M-2', 'R-1')
        states = [{'id': first, 'status': INVALID}, {'id': second, 'status': DECODED}]

        assert inactive_references(app, states, read(b'\x00\x00')) == frozenset({first})
        assert inactive_references(app, states, read(b'\x00\x01')) == frozenset({first})
        assert inactive_references(app, states[:1] + [{'id': second, 'status': INVALID}],
                                   read(b'\x00\x01')) == frozenset({first})


def selector_app(**parts):
    """Parameters 1 to 3 with memory at offsets 0 to 2; selector 4 shows parameter 1 for the value 1 only, and
    parameter 3 is always shown."""
    parameters = [byte_parameter(n, n - 1) for n in (1, 2, 3)] + [parameter(4, 'E')]
    dynamic = choose(4, when('1', rr(1))) + rr(3)
    return inactive_app(parameters, kinds=('U8', 'E'), background=b'\x00\x00\x00', dynamic=dynamic, **parts)


class TestConfirmedInactive:
    """A parameter that the known values place for certain is active, so its proof falls away."""

    STATES = rows(p1=INVALID, p2=INVALID, p3=INVALID)

    def test_without_proof_nothing_is_kept_or_contradicted(self):
        app = selector_app()

        assert confirmed_inactive(app, [], read(b'\x00\x00\x00'), {}) == (frozenset(), frozenset())

    def test_proof_that_no_value_contradicts_is_kept(self):
        app = selector_app()

        kept, contradicted = confirmed_inactive(app, rows(p1=INVALID, p2=INVALID), read(b'\x00\x00\x00'), {})

        assert kept == frozenset({rid(1), rid(2)})
        assert contradicted == frozenset()

    def test_parameter_that_is_always_shown_is_contradicted(self):
        app = selector_app()

        kept, contradicted = confirmed_inactive(app, self.STATES, read(b'\x00\x00\x00'), {})

        assert kept == frozenset({rid(1), rid(2)})
        assert contradicted == frozenset({rid(3)})

    def test_value_that_shows_the_parameter_contradicts_its_proof(self):
        app = selector_app()

        kept, contradicted = confirmed_inactive(app, self.STATES, read(b'\x00\x00\x00'), {rid(4): '1'})

        assert kept == frozenset({rid(2)})
        assert contradicted == frozenset({rid(1), rid(3)})

    def test_value_that_hides_the_parameter_keeps_its_proof(self):
        app = selector_app()

        kept, contradicted = confirmed_inactive(app, self.STATES, read(b'\x00\x00\x00'), {rid(4): '0'})

        assert kept == frozenset({rid(1), rid(2)})
        assert contradicted == frozenset({rid(3)})

    def test_kept_and_contradicted_proofs_are_the_ones_of_inactive_references(self):
        app = selector_app()
        everything = inactive_references(app, self.STATES, read(b'\x00\x00\x00'))

        kept, contradicted = confirmed_inactive(app, self.STATES, read(b'\x00\x00\x00'), {rid(4): '1'})

        assert kept | contradicted == everything and not kept & contradicted
