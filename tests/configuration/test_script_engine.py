"""Product formulas (ParameterCalculation) run in a fresh, bounded JavaScript context (spec 2026-11-25)."""
import os
import subprocess
import sys
import time

import pytest

from knxplain.configuration.script_engine import CalculationError, run_batch, run_calculation

# Busch-Jaeger A-3120-32, PC-284: percent to one byte
PERCENT = 'V_Image_9 = parseInt(V_UI_61*2.55+0.01);'


@pytest.mark.parametrize('percent,byte', [(100, 255), (50, 127), (0, 0)])
def test_parse_int_rounds_like_javascript(percent, byte):
    assert run_calculation(PERCENT, {'V_UI_61': percent}, ['V_Image_9']) == {'V_Image_9': byte}


def test_several_statements_with_if_else_var_and_comments():
    text = """// two outputs
    var base = A * 2;
    if (A == 3 && B != 0) { X = base + B; } else { X = 0; }
    Y = (A > 1 || B > 1) ? 1 : 0; /* block comment */"""
    assert run_calculation(text, {'A': 3, 'B': 4}, ['X', 'Y']) == {'X': 10, 'Y': 1}
    assert run_calculation(text, {'A': 1, 'B': 0}, ['X', 'Y']) == {'X': 0, 'Y': 0}


def test_floats_stay_floats():
    assert run_calculation('X = A / 4;', {'A': 1}, ['X']) == {'X': 0.25}


def test_an_endless_loop_stops_within_the_time_limit():
    started = time.monotonic()
    with pytest.raises(CalculationError):
        run_calculation('while (true) {} X = 1;', {}, ['X'])
    assert time.monotonic() - started < 1


def test_a_memory_hungry_formula_is_stopped():
    with pytest.raises(CalculationError):
        run_calculation('var a = []; while (true) { a.push(new Array(1e6).fill(1)); } X = 1;', {}, ['X'])


@pytest.mark.parametrize('name', ['require', 'process', 'fetch', 'XMLHttpRequest'])
def test_a_formula_sees_no_host_objects(name):
    assert run_calculation(f'X = (typeof {name} === "undefined") ? 1 : 0;', {}, ['X']) == {'X': 1}


def test_contexts_do_not_share_state():
    run_calculation('LEAK = 7; X = 1;', {}, ['X'])
    assert run_calculation('X = (typeof LEAK === "undefined") ? 1 : 0;', {}, ['X']) == {'X': 1}


@pytest.mark.parametrize('text', ['Y = 1;', 'X = 0/0;', 'X = 1/0;', 'X = "a";', 'X = ;'])
def test_missing_non_finite_non_numeric_or_broken_results_are_errors(text):
    with pytest.raises(CalculationError):
        run_calculation(text, {}, ['X'])


def test_long_condition_formulas_of_a_product_fit():
    # Busch-Jaeger condition formulas are longer than 8 KB
    text = ''.join(f'// condition {i}\nC_{i} = 0; if (S != 5) {{ C_{i} = 1; }}\n' for i in range(300))
    assert len(text) > 8192
    assert run_calculation(text, {'S': 1}, ['C_299']) == {'C_299': 1}


def test_input_names_must_be_identifiers():
    with pytest.raises(CalculationError):
        run_calculation('X = 1;', {'A; process.exit()': 1}, ['X'])


def test_a_batch_runs_every_input_set_of_one_formula():
    sets = [{'V_UI_61': value} for value in (0, 50, 100)]
    assert run_batch(PERCENT, sets, ['V_Image_9']) == [{'V_Image_9': 0}, {'V_Image_9': 127}, {'V_Image_9': 255}]


def test_a_failing_input_set_does_not_spoil_the_others():
    text = 'if (A == 2) { throw 1; } X = A; Y = A / 0;'
    assert run_batch(text, [{'A': 1}, {'A': 2}], ['X', 'Y']) == [{'X': 1, 'Y': None}, None]


def test_a_batch_with_an_endless_loop_gives_nothing():
    started = time.monotonic()
    assert run_batch('while (A) {} X = 1;', [{'A': 0}, {'A': 1}], ['X']) == [None, None]
    assert time.monotonic() - started < 2


def test_a_batch_sees_no_host_objects_and_checks_names():
    assert run_batch('X = typeof require == "undefined" ? 1 : 0;', [{}], ['X']) == [{'X': 1}]
    with pytest.raises(CalculationError):
        run_batch('X = 1;', [{'A; process.exit()': 1}], ['X'])


@pytest.mark.parametrize('name', ['ArrayBuffer', 'SharedArrayBuffer', 'Uint8Array', 'Float64Array', 'DataView',
                                  'WebAssembly', 'Atomics', 'Date', 'Math.random'])
def test_memory_and_clock_objects_are_removed(name):
    assert run_calculation(f'X = (typeof {name} === "undefined") ? 1 : 0;', {}, ['X']) == {'X': 1}


def test_implicit_globals_of_one_input_set_do_not_reach_the_next():
    text = 'if (a == 1) r = 5; else if (a == 2) r = 7; o = r;'
    assert run_batch(text, [{'a': 1}, {'a': 3}], ['o']) == [{'o': 5}, None]


def test_a_formula_cannot_break_out_of_its_function():
    text = 'return [1]}; JSON.stringify = function () { return "[[7],[7]]"; }; function f() {'
    assert run_batch(text, [{'a': 1}, {'a': 2}], ['o']) == [None, None]
    with pytest.raises(CalculationError):
        run_calculation(text, {'a': 1}, ['o'])


def test_a_formula_that_replaces_json_does_not_forge_the_results():
    text = 'JSON.stringify = function () { return "[[7]]"; }; o = a;'
    assert run_batch(text, [{'a': 1}, {'a': 2}], ['o']) == [{'o': 1}, {'o': 2}]


def test_inputs_beyond_the_exact_integer_range_are_refused():
    with pytest.raises(CalculationError):
        run_calculation('X = A;', {'A': 10 ** 400}, ['X'])
    with pytest.raises(CalculationError):
        run_calculation('X = A;', {'A': 2 ** 60 + 1}, ['X'])


def test_formulas_run_inside_a_running_event_loop_like_the_server():
    import asyncio

    async def inside():
        return (run_calculation(PERCENT, {'V_UI_61': 100}, ['V_Image_9']),
                run_batch(PERCENT, [{'V_UI_61': 0}, {'V_UI_61': 50}], ['V_Image_9']))

    assert asyncio.run(inside()) == ({'V_Image_9': 255}, [{'V_Image_9': 0}, {'V_Image_9': 127}])


def test_a_formula_beyond_the_hard_memory_limit_stops_only_the_formula_worker():
    with pytest.raises(CalculationError):
        run_calculation('var a = new Array(1e8).fill(1); X = a.length;', {}, ['X'])
    assert run_calculation(PERCENT, {'V_UI_61': 100}, ['V_Image_9']) == {'V_Image_9': 255}


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS crash reports only')
def test_the_formula_worker_turns_off_crash_reports_for_its_planned_abort():
    code = 'from knxplain.configuration.formula_worker import stop_crash_reports; print(stop_crash_reports())'
    env = {**os.environ, 'PYTHONPATH': os.pathsep.join(path for path in sys.path if path)}
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env, check=True)
    assert result.stdout.strip() == 'True'


def test_the_formula_worker_is_a_separate_process():
    import os
    assert run_calculation('X = 1;', {}, ['X']) == {'X': 1}
    from knxplain.configuration import script_engine
    assert script_engine.worker_pid() not in (None, os.getpid())


def test_a_large_batch_runs_in_chunks_without_running_out_of_memory():
    from knxplain.configuration.script_engine import MAX_SETS_PER_RUN, run_variations
    outputs = [f'O_{i}' for i in range(74)]
    text = ''.join(f'O_{i} = A + {i} + 0.123456789;' for i in range(74))
    results = run_variations(text, {'A': 0}, [{'A': n} for n in range(3 * MAX_SETS_PER_RUN)], outputs)
    assert len(results) == 3 * MAX_SETS_PER_RUN and all(result is not None for result in results)
    assert results[-1]['O_0'] == 3 * MAX_SETS_PER_RUN - 1 + 0.123456789


def test_a_replaced_builtin_does_not_reach_the_next_input_set():
    text = 'if (a == 1) Math = {max: function () { return 7; }}; z = Math.max(b, 0);'
    assert run_batch(text, [{'a': 0, 'b': 1}, {'a': 1, 'b': 1}, {'a': 0, 'b': 1}], ['z']) == [{'z': 1}, {'z': 7}, {'z': 1}]
    text = 'if (a == 1) { parseInt = function () { return 9; }; } z = parseInt(b);'
    assert run_batch(text, [{'a': 1, 'b': 2}, {'a': 0, 'b': 2}], ['z']) == [{'z': 9}, {'z': 2}]


def test_prototypes_and_math_cannot_be_changed():
    text = 'Array.prototype.slice = function () { return [9]; }; Math.max = function () { return 7; }; z = Math.max(a, 0);'
    assert run_batch(text, [{'a': 1}, {'a': 2}], ['z']) == [{'z': 1}, {'z': 2}]
