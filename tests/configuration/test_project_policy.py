"""Explicit project policy input for offline image preparation: which application XML a policy may come from."""
import hashlib

import pytest

from configuration.conftest import APP, NS, make_app, refused
from knxplain.configuration.project_policy import MAX_SOURCE, decode_source, project_policy
from knxplain.products.application import _child, _children

INVISIBLE, INACTIVE = 'DownloadInvisibleParameters', 'DownloadInactiveParameters'
ENCODED_LIMIT = 4 * ((MAX_SOURCE + 2) // 3)


def project(options=f'<Options {INVISIBLE}="None"/>', program_id=APP, statics=None, programs=1, **identity):
    """A project application XML (bytes) with one Static that holds `options`; `identity` overrides the attributes
    ApplicationNumber, ApplicationVersion and MaskVersion (None leaves one out)."""
    attributes = {'MaskVersion': 'MV-0020', **identity}
    text = ' '.join(f'{name}="{value}"' for name, value in attributes.items() if value is not None)
    static = f'<Static>{options}</Static>' if statics is None else statics
    program = f'<ApplicationProgram Id="{program_id}" {text}>{static}</ApplicationProgram>'
    return (f'<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0083"><ApplicationPrograms>'
            f'{program * programs}</ApplicationPrograms></Manufacturer></ManufacturerData></KNX>').encode()


def options_of(app):
    return _child(_child(app.program, 'Static'), 'Options')


class TestDecodeSource:
    """The project application XML arrives as base64 text."""

    @pytest.mark.parametrize('raw', [b'', b'Hello', bytes(range(256))])
    def test_base64_text_gives_the_bytes(self, raw):
        import base64

        assert decode_source(base64.b64encode(raw).decode()) == raw

    @pytest.mark.parametrize('value', [123, None, b'QUJD', bytearray(b'QUJD'), ['QUJD']])
    def test_only_text_is_accepted(self, value):
        with refused(ValueError):
            decode_source(value)

    def test_subclass_of_str_is_not_text(self):
        class Text(str):
            pass

        with refused(ValueError):
            decode_source(Text('QUJD'))

    @pytest.mark.parametrize('text', ['not valid base64!!!', 'QUJ', 'QUJD\n', 'QU JD', 'QUJD=', 'Q'])
    def test_text_that_is_not_strict_base64_is_refused(self, text):
        with refused(ValueError):
            decode_source(text)

    def test_text_for_the_largest_source_is_accepted(self):
        decoded = decode_source('A' * ENCODED_LIMIT)

        assert len(decoded) == ENCODED_LIMIT // 4 * 3

    def test_text_longer_than_the_largest_source_is_refused(self):
        with refused(ValueError):
            decode_source('A' * (ENCODED_LIMIT + 4))


class TestSourceSize:
    """The XML must be bytes of at most MAX_SOURCE."""

    @pytest.mark.parametrize('convert', [bytes.decode, bytearray, memoryview, lambda raw: None])
    def test_only_bytes_are_accepted(self, convert):
        with refused(ValueError):
            project_policy(make_app(), convert(project()))

    def test_largest_source_is_accepted(self):
        raw = project()

        effective, context = project_policy(make_app(), raw + b' ' * (MAX_SOURCE - len(raw)))

        assert context['options'] == {INVISIBLE: 'None'}

    def test_source_one_byte_larger_is_refused(self):
        raw = project()

        with refused(ValueError):
            project_policy(make_app(), raw + b' ' * (MAX_SOURCE + 1 - len(raw)))

    @pytest.mark.parametrize('raw', [b'<not valid xml', b'', b'text'])
    def test_xml_that_does_not_parse_is_refused(self, raw):
        with refused(ValueError):
            project_policy(make_app(), raw)


class TestSourceApplication:
    """The policy comes from exactly one application of the same family and identity."""

    def test_application_with_the_same_id_is_the_source(self):
        raw = project()

        _, context = project_policy(make_app(), raw)

        assert context['source_application'] == APP and context['target_application'] == APP
        assert context['source_xml_sha256'] == hashlib.sha256(raw).hexdigest()

    def test_other_version_of_the_same_family_is_accepted(self):
        _, context = project_policy(make_app(), project(program_id='M-0083_A-00B0-32-9999'))

        assert context['source_application'] == 'M-0083_A-00B0-32-9999'
        assert context['target_application'] == APP

    @pytest.mark.parametrize('programs', [0, 2])
    def test_exactly_one_application_is_required(self, programs):
        with refused(ValueError):
            project_policy(make_app(), project(programs=programs))

    @pytest.mark.parametrize('program_id', ['M-0084_A-00B0-32-0B5E', 'M-0083_A-00B1-32-0B5E', '', 'M-0083'])
    def test_application_of_another_family_is_refused(self, program_id):
        with refused(ValueError):
            project_policy(make_app(), project(program_id=program_id))

    def test_application_without_id_is_refused(self):
        raw = project().replace(f' Id="{APP}"'.encode(), b'')

        with refused(ValueError):
            project_policy(make_app(), raw)

    @pytest.mark.parametrize('key', ['ApplicationNumber', 'ApplicationVersion', 'MaskVersion'])
    def test_application_with_another_identity_is_refused(self, key):
        app = make_app(program='ApplicationNumber="176" ApplicationVersion="50"')
        identity = {'ApplicationNumber': '176', 'ApplicationVersion': '50', 'MaskVersion': 'MV-0020'}

        with refused(ValueError) as caught:
            project_policy(app, project(**{**identity, key: '999'}))

        assert caught.value.args[0].values == {'key': key}

    @pytest.mark.parametrize('key', ['ApplicationNumber', 'ApplicationVersion', 'MaskVersion'])
    def test_application_that_lacks_an_identity_value_is_refused(self, key):
        app = make_app(program='ApplicationNumber="176" ApplicationVersion="50"')
        identity = {'ApplicationNumber': '176', 'ApplicationVersion': '50', 'MaskVersion': 'MV-0020'}

        with refused(ValueError):
            project_policy(app, project(**{**identity, key: None}))

    def test_application_with_the_same_identity_is_accepted(self):
        app = make_app(program='ApplicationNumber="176" ApplicationVersion="50"')

        effective, _ = project_policy(app, project(ApplicationNumber='176', ApplicationVersion='50'))

        assert effective.id == APP


class TestSourceOptions:
    """The source holds one Static with one Options element that names supported policies."""

    @pytest.mark.parametrize('name', [INVISIBLE, INACTIVE])
    @pytest.mark.parametrize('value', ['Background', 'Value', 'None', 'DefaultValue'])
    def test_every_supported_policy_is_taken_over(self, name, value):
        _, context = project_policy(make_app(), project(f'<Options {name}="{value}"/>'))

        assert context['options'] == {name: value}

    def test_both_policies_are_taken_over_and_other_attributes_are_not(self):
        raw = project(f'<Options {INVISIBLE}="None" {INACTIVE}="Value" Other="x"/>')

        _, context = project_policy(make_app(), raw)

        assert context['options'] == {INVISIBLE: 'None', INACTIVE: 'Value'}

    @pytest.mark.parametrize('options', [
        f'<Options {INVISIBLE}="Invalid"/>',
        f'<Options {INACTIVE}="Invalid"/>',
        f'<Options {INVISIBLE}="None" {INACTIVE}="Invalid"/>',
        f'<Options {INVISIBLE}="none"/>',
        f'<Options {INVISIBLE}=""/>',
        '<Options/>',
        '<Options Other="x"/>',
    ])
    def test_unsupported_or_missing_policies_are_refused(self, options):
        with refused(ValueError):
            project_policy(make_app(), project(options))

    @pytest.mark.parametrize('statics', [
        '',
        '<Static/>',
        '<Static><Options DownloadInvisibleParameters="None"/></Static><Static/>',
        '<Static><Options DownloadInvisibleParameters="None"/><Options DownloadInvisibleParameters="None"/></Static>',
        '<Static><Options DownloadInvisibleParameters="None"/></Static>'
        '<Static><Options DownloadInvisibleParameters="None"/></Static>',
    ])
    def test_one_static_with_one_options_element_is_required(self, statics):
        with refused(ValueError):
            project_policy(make_app(), project(statics=statics))


class TestEffectiveApplication:
    """The product keeps its parameters; only the Options of a copy change."""

    def test_product_without_options_gets_the_source_policy_in_a_copy(self):
        app = make_app()

        effective, context = project_policy(app, project(f'<Options {INVISIBLE}="None" {INACTIVE}="Value"/>'))

        assert options_of(effective).attrib == {INVISIBLE: 'None', INACTIVE: 'Value'}
        assert context['product_options'] == {}
        assert options_of(app) is None

    def test_product_options_are_replaced_by_the_policy_and_remembered(self):
        app = make_app(static=f'<Options {INVISIBLE}="Background" Other="x"/>')

        effective, context = project_policy(app, project(f'<Options {INVISIBLE}="None" {INACTIVE}="Value"/>'))

        assert options_of(effective).attrib == {INVISIBLE: 'None', INACTIVE: 'Value', 'Other': 'x'}
        assert context['product_options'] == {INVISIBLE: 'Background', INACTIVE: None}
        assert options_of(app).attrib == {INVISIBLE: 'Background', 'Other': 'x'}

    def test_only_the_policies_of_the_source_are_remembered(self):
        app = make_app(static=f'<Options {INVISIBLE}="Background" {INACTIVE}="Value"/>')

        effective, context = project_policy(app, project(f'<Options {INACTIVE}="None"/>'))

        assert context['product_options'] == {INACTIVE: 'Value'}
        assert options_of(effective).attrib == {INVISIBLE: 'Background', INACTIVE: 'None'}

    def test_application_is_copied_not_changed(self):
        app = make_app(static=f'<Options {INVISIBLE}="Background"/>')
        program = app.program

        effective, _ = project_policy(app, project())

        assert effective is not app and effective.program is not program and app.program is program
        assert effective.id == app.id
        assert len(list(effective.program.iter())) == len(list(program.iter()))

    def test_context_states_that_the_equivalence_is_not_proven(self):
        _, context = project_policy(make_app(), project())

        assert context['application_equivalence_proven'] is False

    def test_product_with_two_options_elements_is_ambiguous(self):
        app = make_app(static=f'<Options {INVISIBLE}="None"/><Options {INVISIBLE}="None"/>')

        with refused(ValueError):
            project_policy(app, project())

    def test_product_with_one_options_element_is_not_ambiguous(self):
        app = make_app(static=f'<Options {INVISIBLE}="None"/>')

        effective, _ = project_policy(app, project())

        assert len(_children(_child(effective.program, 'Static'), 'Options')) == 1

    def test_product_without_static_is_refused(self):
        app = make_app()
        app.program.remove(_child(app.program, 'Static'))

        with refused(ValueError):
            project_policy(app, project())
