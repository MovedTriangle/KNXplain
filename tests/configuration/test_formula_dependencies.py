"""Which inputs an output of a product formula reads: a conservative parse of a small JavaScript subset."""
import pytest

from knxplain.configuration import formula_dependencies
from knxplain.configuration.formula_dependencies import dependencies


@pytest.fixture(autouse=True)
def fresh_analysis():
    """`_analyse` keeps results in an lru_cache. Mutation runs reuse a filled cache from the parent process, so each
    test starts empty and really runs the parser."""
    formula_dependencies._analyse.cache_clear()


def shown(text):
    """The dependencies as ((output, 'sorted inputs'), ...), or None; immutable so it can be a test parameter."""
    found = dependencies(text)
    if found is None:
        return None
    return tuple(sorted((name, ' '.join(sorted(reads))) for name, reads in found.items()))


class TestAssignments:
    @pytest.mark.parametrize(('text', 'expected'), [
        ('a = x + y;', (('a', 'x y'),)),
        ('a = x;', (('a', 'x'),)),
        ('a = x', (('a', 'x'),)),
        ('var a = x;', (('a', 'x'),)),
        ('let a = x;', (('a', 'x'),)),
        ('const a = x;', (('a', 'x'),)),
        ('const t = x; a = t + y;', (('a', 'x y'), ('t', 'x'))),
        ('a = 5;', (('a', ''),)),
        ('a = 1.5 + x;', (('a', 'x'),)),
        ('a = .5 * x;', (('a', 'x'),)),
        ('a = x / y;', (('a', 'x y'),)),
        ('a = x << 1;', (('a', 'x'),)),
        ('a = (x + y) * (z);', (('a', 'x y z'),)),
        ('a = x ? y : z;', (('a', 'x y z'),)),
        ('a = x >= y ? 1 : 0;', (('a', 'x y'),)),
        ('a = x == y;', (('a', 'x y'),)),
        ('a = x === y;', (('a', 'x y'),)),
        ('a = x != y;', (('a', 'x y'),)),
        ('a = x <= y;', (('a', 'x y'),)),
        ('a = x && y || !z;', (('a', 'x y z'),)),
        ('$a = _b;', (('$a', '_b'),)),
        ('a = x$1 + _y;', (('a', '_y x$1'),)),
        ('a = x; b = y;', (('a', 'x'), ('b', 'y'))),
        ('a = x\n;b = y', (('a', 'x'), ('b', 'y'))),
        ('a = x; ; ; b = y', (('a', 'x'), ('b', 'y'))),
    ])
    def test_an_output_reads_the_names_of_its_expression(self, text, expected):
        assert shown(text) == expected

    @pytest.mark.parametrize('text', ['true', 'false', 'null', 'undefined', 'NaN', 'Infinity'])
    def test_constants_are_no_inputs(self, text):
        assert shown(f'a = {text} + x;') == (('a', 'x'),)

    def test_an_empty_formula_has_no_outputs(self):
        assert dependencies('') == {}
        assert dependencies('   \n ') == {}

    def test_comments_are_ignored(self):
        text = '// first y\na = x; /* z */ b = /* w */ y; // end'

        assert shown(text) == (('a', 'x'), ('b', 'y'))

    def test_the_text_of_a_comment_cannot_hide_the_next_line(self):
        assert shown('a = x // note\n; b = y') == (('a', 'x'), ('b', 'y'))

    def test_a_later_assignment_replaces_the_earlier_one(self):
        assert shown('a = x; a = y;') == (('a', 'y'),)

    def test_an_output_may_read_its_own_earlier_value(self):
        assert shown('a = a + 1;') == (('a', 'a'),)


class TestTemporaries:
    def test_an_output_reads_through_a_temporary(self):
        assert shown('t = x + y; a = t * 2;') == (('a', 'x y'), ('t', 'x y'))

    def test_a_chain_of_temporaries_is_followed(self):
        assert shown('s = x; t = s; a = t;') == (('a', 'x'), ('s', 'x'), ('t', 'x'))

    def test_a_reassigned_temporary_forgets_its_old_value(self):
        assert shown('t = x; t = y; a = t;') == (('a', 'y'), ('t', 'y'))

    def test_a_temporary_used_before_it_is_set_counts_as_an_input(self):
        assert shown('a = t + 1; t = x;') == (('a', 't'), ('t', 'x'))

    def test_a_temporary_set_to_a_constant_has_no_inputs(self):
        assert shown('t = 3; a = t + x;') == (('a', 'x'), ('t', ''))


class TestMathFunctions:
    @pytest.mark.parametrize('name', ['abs', 'ceil', 'floor', 'round', 'trunc', 'min', 'max', 'pow', 'sqrt', 'sign',
                                      'log', 'exp'])
    def test_a_supported_math_function_reads_its_arguments(self, name):
        assert shown(f'a = Math.{name}(x, y);') == (('a', 'x y'),)

    @pytest.mark.parametrize('name', ['sin', 'cos', 'random', 'atan2', 'Floor', 'PI'])
    def test_any_other_math_member_is_unsupported(self, name):
        assert dependencies(f'a = Math.{name}(x) + 1;') is None

    def test_a_math_function_may_have_a_space_before_the_bracket(self):
        assert shown('a = Math.pow (x, 2);') == (('a', 'x'),)

    def test_math_functions_nest(self):
        assert shown('a = Math.abs(Math.floor(x)) + Math.max(y, 1);') == (('a', 'x y'),)

    def test_a_math_member_without_a_call_is_unsupported(self):
        assert dependencies('a = Math.abs;') is None

    @pytest.mark.parametrize('name', ['parseInt', 'parseFloat', 'Number', 'isNaN', 'isFinite'])
    def test_a_supported_global_function_reads_its_arguments(self, name):
        assert shown(f'a = {name}(x);') == (('a', 'x'),)

    @pytest.mark.parametrize('name', ['parseInt', 'Number'])
    def test_a_supported_global_function_may_have_a_space_before_the_bracket(self, name):
        assert shown(f'a = {name} (x);') == (('a', 'x'),)

    @pytest.mark.parametrize('text', ['a = foo (x);', 'a = x .y;', 'a = x\n.y;', 'a = x\t.toString();'])
    def test_a_call_or_member_after_white_space_is_unsupported(self, text):
        assert dependencies(text) is None


class TestUnsupportedConstructs:
    @pytest.mark.parametrize('text', [
        'a = foo(x);',
        'a = x.toString();',
        'a = obj.prop;',
        'a = x.y;',
        'a = [x];',
        'a = x[0];',
        'a = {};',
        'a = "text";',
        "a = 'text';",
        'a = `text`;',
        'a = "//" + x;',
        'a += x;',
        'a -= 1;',
        'a++;',
        '--a;',
        'a = x++;',
        'a = () => x;',
        'a <<= 1;',
        'a >>= 1;',
        'a = typeof x;',
        'a = x instanceof y;',
        'a = new x;',
        'a = this;',
        'a = x in y;',
        'a = void x;',
        'for (;;) {}',
        'while (x) a = 1;',
        'do a = 1; while (x);',
        'switch (x) {}',
        'return a;',
        'function f() {}',
        'throw x;',
        'try { a = 1; } catch (e) {}',
        'a = x\n b = y',
        'a = 1; b',
        '= 1',
        'a b = 1',
        'var var a = 1',
        'a == 1;',
        'if (x == 1) a == 1;',
    ])
    def test_returns_none(self, text):
        assert dependencies(text) is None

    @pytest.mark.parametrize('text', ['typeof = 1', 'var = 1', 'Math = 3', 'true = 1', 'NaN = 1', 'parseInt = 2',
                                      'undefined = 1', 'if = 1', 'else = 1'])
    def test_assigning_a_reserved_name_is_unsupported(self, text):
        assert dependencies(text) is None

    @pytest.mark.parametrize('text', ['a = x\\u0041;', 'a = ä;', 'a = x; // ü\nb = y\\;'])
    def test_backslashes_and_non_ascii_text_are_unsupported(self, text):
        assert dependencies(text) is None

    def test_a_comment_with_non_ascii_text_is_removed_first(self):
        assert shown('a = x; // ü\nb = y;') == (('a', 'x'), ('b', 'y'))

    @pytest.mark.parametrize('text', [None, 5, b'a = x;', ('a = x;',)])
    def test_a_value_that_is_no_text_is_unsupported(self, text):
        assert dependencies(text) is None

    def test_a_comparison_inside_a_condition_is_allowed_but_an_assignment_is_not(self):
        assert shown('if (x == 1) a = 1; else a = 2;') == (('a', 'x'),)
        assert dependencies('if (x = 1) a = 1;') is None

    def test_a_call_inside_a_condition_is_unsupported(self):
        assert dependencies('if (f(x)) a = 1;') is None


class TestConditions:
    def test_both_branches_depend_on_the_condition(self):
        assert shown('if (x) a = 1; else a = 2;') == (('a', 'x'),)

    def test_the_branches_add_their_own_inputs(self):
        assert shown('if (x) { a = y; } else { a = z; }') == (('a', 'x y z'),)

    def test_an_output_set_in_one_branch_only_keeps_its_own_value_as_input(self):
        assert shown('if (x) a = 1;') == (('a', 'a x'),)

    def test_an_output_set_before_and_changed_in_a_branch_keeps_both_values(self):
        assert shown('a = y; if (x) a = z;') == (('a', 'x y z'),)

    def test_a_constant_before_a_condition_depends_on_the_condition_afterwards(self):
        assert shown('x = 1; if (c) x = 2;') == (('x', 'c'),)

    def test_a_branch_without_the_assignment_keeps_the_outputs_of_the_other(self):
        text = 'if (x) { a = 1; b = 2; } else { a = 3; }'

        assert shown(text) == (('a', 'x'), ('b', 'b x'))

    def test_an_output_that_no_branch_sets_stays_as_it_was(self):
        assert shown('c = z; if (x) a = 1;') == (('a', 'a x'), ('c', 'z'))

    def test_an_output_set_before_a_condition_stays_free_of_its_guard(self):
        assert shown('c = z; if (x) { a = 1; } else { b = 2; }') == (('a', 'a x'), ('b', 'b x'), ('c', 'z'))

    def test_an_empty_else_block_is_allowed(self):
        assert shown('if (x) { a = 1; } else { }') == (('a', 'a x'),)

    def test_an_empty_then_block_is_allowed(self):
        assert shown('if (x) {} else a = 1;') == (('a', 'a x'),)

    def test_else_if_chains_collect_every_condition(self):
        assert shown('if (x) a = 1; else if (y) a = 2; else a = 3;') == (('a', 'x y'),)

    def test_nested_conditions_accumulate_their_guards(self):
        assert shown('if (x) { if (y) a = 1; }') == (('a', 'a x y'),)

    def test_a_guard_is_added_to_every_assignment_of_the_branch(self):
        text = 'if (x) { t = 1; a = t; b = 2; }'

        assert shown(text) == (('a', 'a x'), ('b', 'b x'), ('t', 't x'))

    def test_a_temporary_set_in_both_branches_depends_on_the_condition(self):
        text = 'if (x) { t = 1; } else { t = 2; } a = t;'

        assert shown(text) == (('a', 'x'), ('t', 'x'))

    def test_a_temporary_set_in_one_branch_may_be_unset(self):
        assert shown('if (x) { t = y; } a = t;') == (('a', 't x y'), ('t', 't x y'))

    def test_the_condition_reads_through_a_temporary(self):
        assert shown('t = x; if (t) a = 1; else a = 2;') == (('a', 'x'), ('t', 'x'))

    def test_the_condition_may_contain_brackets_and_functions(self):
        assert shown('if ((x)) a = 1; else a = 2;') == (('a', 'x'),)
        assert shown('if (Math.max(x, y) > 1) a = 1; else a = 2;') == (('a', 'x y'),)

    def test_a_value_set_in_a_branch_is_seen_by_the_code_after_it(self):
        text = 'a = 0; if (x) { b = a; a = 5; } else { b = 2; } c = a;'

        assert shown(text) == (('a', 'x'), ('b', 'x'), ('c', 'x'))

    def test_a_statement_after_a_condition_replaces_the_guarded_value(self):
        assert shown('if (c) { a = 1; } a = 2;') == (('a', ''),)

    def test_if_needs_a_word_boundary(self):
        assert shown('ifx = 1; iffy = 2;') == (('iffy', ''), ('ifx', ''))

    def test_else_needs_a_word_boundary(self):
        assert shown('if (x) a = 1; elsey = 2;') == (('a', 'a x'), ('elsey', ''))

    def test_if_needs_no_space_before_its_bracket(self):
        assert shown('if(x)a=1;else a=2;') == (('a', 'x'),)

    def test_if_may_be_followed_by_a_line_break(self):
        assert shown('if\n(x)\na = 1;\nelse\na = 2;') == (('a', 'x'),)

    def test_else_may_follow_directly_after_the_statement(self):
        assert shown('if (x) a = 1;else a = 2;') == (('a', 'x'),)

    @pytest.mark.parametrize('text', ['if x a = 1;', 'if (x', 'if (x) ;', 'if (x) a = 1; else', 'if (x) a = {',
                                      'if (x) { a = 1; ', 'else a = 1;', 'if (x) { a = foo(); }'])
    def test_a_broken_or_unsupported_condition_is_unsupported(self, text):
        assert dependencies(text) is None


class TestBlocks:
    def test_a_plain_block_is_flattened(self):
        assert shown('{ a = x; b = y; }') == (('a', 'x'), ('b', 'y'))

    def test_blocks_nest(self):
        assert shown('{ { a = x; } { b = y; } }') == (('a', 'x'), ('b', 'y'))

    @pytest.mark.parametrize('text', ['{ a = x;', 'a = x; }', 'a = x; } b = 1;', '{ a = x; } }', '{ { a = x; }'])
    def test_unbalanced_blocks_are_unsupported(self, text):
        assert dependencies(text) is None

    def test_an_unsupported_statement_in_a_block_makes_the_formula_unsupported(self):
        assert dependencies('{ a = x; b = foo(y); }') is None


class TestResult:
    def test_the_result_can_be_changed_without_harming_the_next_call(self):
        first = dependencies('a = x;')
        first['a'].add('hacked')
        first['b'] = {'z'}

        assert dependencies('a = x;') == {'a': {'x'}}

    def test_the_inputs_of_an_output_are_a_set(self):
        assert dependencies('a = x + y + x;') == {'a': {'x', 'y'}}

    def test_an_unsupported_formula_is_remembered_as_unsupported(self):
        assert dependencies('a = foo(x);') is None
        assert dependencies('a = foo(x);') is None
