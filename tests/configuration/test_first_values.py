"""Values of a device that was never programmed: the draft wins, product defaults fill what the image needs."""
from configuration.conftest import APP, make_app
from knxplain.configuration.first_values import first_values

TYPES = (f'<ParameterTypes>'
         f'<ParameterType Id="{APP}_PT-Mode"><TypeRestriction Base="Value" SizeInBit="8">'
         f'<Enumeration Text="Off" Value="0" Id="{APP}_PT-Mode_EN-0"/>'
         f'<Enumeration Text="On" Value="1" Id="{APP}_PT-Mode_EN-1"/></TypeRestriction></ParameterType>'
         f'<ParameterType Id="{APP}_PT-Number"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" '
         f'maxInclusive="100"/></ParameterType>'
         f'<ParameterType Id="{APP}_PT-None"><TypeNone/></ParameterType></ParameterTypes>')


def ref(number):
    return f'{APP}_P-{number}_R-{number}'


def parameter(number, kind='Number', value='5'):
    default = '' if value is None else f' Value="{value}"'
    return f'<Parameter Id="{APP}_P-{number}" Name="P{number}" ParameterType="{APP}_PT-{kind}" Text="P"{default}/>'


# 1 visible mode selector (default 1): 2 under On, 3 under Off. 4 is placed nowhere. 5 is a hidden selector
# (default 1) for 6. 7 is a selector without default for 8. 9 is a fixed selector (TypeNone, default 1) for 10.
PARAMETERS = ''.join([parameter(1, 'Mode', '1'), parameter(2, value='20'), parameter(3, value='30'),
                      parameter(4, value='40'), parameter(5, 'Mode', '1'), parameter(6, value='60'),
                      parameter(7, 'Mode', None), parameter(8, value='80'), parameter(9, 'None', '1'),
                      parameter(10, value='100')])
REFS = ''.join(f'<ParameterRef Id="{ref(n)}" RefId="{APP}_P-{n}"/>' for n in range(1, 11))
DYNAMIC = (f'<Channel Id="{APP}_CH-1"><ParameterBlock Id="{APP}_PB-1">'
           f'<ParameterRefRef RefId="{ref(1)}"/>'
           f'<choose ParamRefId="{ref(1)}"><when test="1"><ParameterRefRef RefId="{ref(2)}"/></when>'
           f'<when test="0"><ParameterRefRef RefId="{ref(3)}"/></when></choose>'
           f'<choose ParamRefId="{ref(5)}"><when test="1"><ParameterRefRef RefId="{ref(6)}"/></when></choose>'
           f'<choose ParamRefId="{ref(7)}"><when test="1"><ParameterRefRef RefId="{ref(8)}"/></when></choose>'
           f'<choose ParamRefId="{ref(9)}"><when test="1"><ParameterRefRef RefId="{ref(10)}"/></when></choose>'
           f'</ParameterBlock></Channel>')


def application():
    return make_app(static=f'{TYPES}<Parameters>{PARAMETERS}</Parameters><ParameterRefs>{REFS}</ParameterRefs>',
                    dynamic=DYNAMIC)


class TestFirstValues:
    def test_defaults_fill_active_parameters_and_awaited_selectors_until_nothing_changes(self):
        values = first_values(application(), {})

        assert values == {ref(1): '1', ref(2): '20', ref(5): '1', ref(6): '60', ref(10): '100'}

    def test_the_draft_wins_and_decides_the_activation(self):
        values = first_values(application(), {ref(1): '0'})

        assert values[ref(1)] == '0'
        assert values[ref(3)] == '30' and ref(2) not in values

    def test_a_draft_value_is_never_replaced_by_a_default(self):
        assert first_values(application(), {ref(2): '7'})[ref(2)] == '7'

    def test_a_parameter_placed_nowhere_gets_no_value(self):
        assert ref(4) not in first_values(application(), {})

    def test_a_selector_without_default_stays_unknown_with_its_branch(self):
        values = first_values(application(), {})

        assert ref(7) not in values and ref(8) not in values

    def test_a_fixed_selector_is_not_copied_into_the_values(self):
        assert ref(9) not in first_values(application(), {})

    def test_draft_values_outside_the_product_stay(self):
        assert first_values(application(), {'other': 'x'})['other'] == 'x'


def calculated_application():
    """P1 (a number without default) drives P2 (a mode without default) through `b = a`; P3 sits under P2 = 1."""
    parameters = ''.join([parameter(1, value=None), parameter(2, 'Mode', None), parameter(3, value='30')])
    refs = ''.join(f'<ParameterRef Id="{ref(n)}" RefId="{APP}_P-{n}"/>' for n in range(1, 4))
    rule = (f'<ParameterCalculations><ParameterCalculation Id="{APP}_PC-1">'
            f'<LParameters><ParameterRefRef RefId="{ref(1)}" AliasName="a"/></LParameters>'
            f'<RParameters><ParameterRefRef RefId="{ref(2)}" AliasName="b"/></RParameters>'
            f'<LRTransformation>b = a;</LRTransformation></ParameterCalculation></ParameterCalculations>')
    dynamic = (f'<Channel Id="{APP}_CH-1"><ParameterBlock Id="{APP}_PB-1"><ParameterRefRef RefId="{ref(1)}"/>'
               f'<choose ParamRefId="{ref(2)}"><when test="1"><ParameterRefRef RefId="{ref(3)}"/></when></choose>'
               f'</ParameterBlock></Channel>')
    return make_app(static=f'{TYPES}<Parameters>{parameters}</Parameters><ParameterRefs>{refs}</ParameterRefs>{rule}',
                    dynamic=dynamic)


class TestCalculatedSelectors:
    def test_a_selector_the_draft_calculates_decides_which_defaults_are_added(self):
        values = first_values(calculated_application(), {ref(1): '1'})

        assert values == {ref(1): '1', ref(3): '30'}

    def test_another_calculated_selector_value_adds_no_default(self):
        values = first_values(calculated_application(), {ref(1): '0'})

        assert values == {ref(1): '0'}

    def test_without_a_draft_nothing_is_calculated(self):
        assert first_values(calculated_application(), {}) == {}
