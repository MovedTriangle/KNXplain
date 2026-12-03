"""Dependencies of product formulas read from their text, when the formula is a plain list of assignments."""
import pytest

from knxplain.configuration.formula_dependencies import dependencies


def test_assignments_name_the_inputs_each_output_reads():
    text = '// percent to byte\nV_Image_9 = parseInt(V_UI_61*2.55+0.01); V_Image_10 = parseInt(V_UI_62*2.55+0.01);'
    assert dependencies(text) == {'V_Image_9': {'V_UI_61'}, 'V_Image_10': {'V_UI_62'}}


def test_temporaries_and_reassignments_carry_their_inputs():
    text = 'var t = A * 2;\nX = t + B;\nX = X > 5 ? 1 : 0;\nY = Math.round(C / 3) + 1e3;'
    assert dependencies(text) == {'t': {'A'}, 'X': {'A', 'B'}, 'Y': {'C'}}


def test_constants_depend_on_nothing():
    assert dependencies('X = 5; Y = true ? 1 : 0;') == {'X': set(), 'Y': set()}


def test_a_condition_adds_its_inputs_to_every_assignment_in_its_branches():
    text = ('//Par visible\nV_Cnd_1 = 0; if (S_1 != 5){  V_Cnd_1 = 1; }\n'
            'Y = 0; if ((A == 1 && B == 0)) { Y = C; } else if (D > 2) Y = 2; else { Y = E; }\n'
            'Z = 3; if (F) { if (G) { Z = 4; } }')
    assert dependencies(text) == {'V_Cnd_1': {'S_1'}, 'Y': {'A', 'B', 'C', 'D', 'E'}, 'Z': {'F', 'G'}}


def test_an_output_assigned_in_one_branch_only_keeps_its_earlier_inputs():
    assert dependencies('X = A; if (B) { X = 1; }') == {'X': {'A', 'B'}}


@pytest.mark.parametrize('text', [
    'if (A == 1) { X = 1; } else { X = 2 }; Y = 1; if (B) { while (true) {} }',
    'for (var i = 0; i < 3; i++) X = i;',
    'if (A) { X = 1;',
    'if A { X = 1; }',
    'X = f(A);',
    'X = A.length;',
    'X = "a" + A;',
    'X += A;',
    'X = (A = 3);',
    'function g() { return 1; } X = g();',
    'X = A[0];',
    'X == A;',
    'y = (a >>= b); z = a;',
    'y = (a <<= b); z = a;',
    'y = (a >>>= b); z = a;',
    'var NaN = a; z = NaN;',
    'undefined = a; z = undefined;',
    'var Infinity = a; z = Infinity;',
    'var parseInt = a; z = parseInt;',
    'Math = a; z = 1;',
    '{ let a = b; } z = a;',
    'const c = 1; z = c;',
    'z = \\u0061;',
    'z = ä;',
])
def test_anything_beyond_plain_assignments_is_left_to_variation(text):
    assert dependencies(text) is None
