"""Product formulas in the bounded V8 worker. The worker is a real local subprocess; only its failures are faked."""
import ctypes
import io
import json
import os
import sys
import threading
import types

import pytest

from configuration.conftest import refused
from knxplain.configuration import formula_worker, script_engine
from knxplain.configuration.script_engine import (CalculationError, EngineUnavailable, run_batch, run_calculation,
                                                  run_variations, worker_pid)

REMOVED_GLOBALS = ('ArrayBuffer', 'SharedArrayBuffer', 'DataView', 'WebAssembly', 'Atomics', 'Date', 'Int8Array',
                   'Uint8Array', 'Uint8ClampedArray', 'Int16Array', 'Uint16Array', 'Int32Array', 'Uint32Array',
                   'Float16Array', 'Float32Array', 'Float64Array', 'BigInt64Array', 'BigUint64Array')


def value_of(text, **inputs):
    """The output `a` of a formula that runs for real."""
    return run_calculation(text, inputs, ['a'])['a']


class TestRunCalculation:
    def test_gives_every_output_for_the_inputs(self):
        result = run_calculation('a = x + y; b = x * y;', {'x': 3, 'y': 4}, ['a', 'b'])

        assert result == {'a': 7, 'b': 12}

    def test_keeps_the_precision_of_floats(self):
        assert value_of('a = x + 0.2', x=0.1) == 0.1 + 0.2

    def test_accepts_dollar_and_underscore_names(self):
        assert run_calculation('$b = _x + 1;', {'_x': 1}, ['$b']) == {'$b': 2}

    def test_an_output_may_also_be_an_input(self):
        assert run_calculation('x = x * 2;', {'x': 4}, ['x']) == {'x': 8}

    def test_output_variables_are_declared_for_the_formula(self):
        text = 'if (x > 0) { a = 1; } b = (a === undefined) ? 7 : a;'

        assert run_batch(text, [{'x': 0}, {'x': 1}], ['a', 'b']) == [{'a': None, 'b': 7}, {'a': 1, 'b': 1}]

    def test_a_formula_may_run_without_inputs(self):
        assert run_calculation('a = 6 * 7;', {}, ['a']) == {'a': 42}

    @pytest.mark.parametrize('text', ['a = 1 / 0;', 'a = 0 / 0;', 'a = "text";', 'a = true;', 'a = null;',
                                      'b = 1;', 'a = -1 / 0;'])
    def test_an_output_that_is_no_finite_number_is_an_error(self, text):
        with pytest.raises(CalculationError):
            run_calculation(text, {}, ['a'])

    def test_one_missing_output_makes_the_whole_calculation_an_error(self):
        with pytest.raises(CalculationError):
            run_calculation('a = 1;', {}, ['a', 'b'])

    @pytest.mark.parametrize('text', ['throw new Error("no");', 'a = = 1;', 'a = nothing_declared + 1;',
                                      'return [5];}; {', 'while (true) {}'])
    def test_a_formula_that_cannot_run_is_an_error(self, text):
        with pytest.raises(CalculationError):
            run_calculation(text, {}, ['a'])

    def test_calculation_errors_are_value_errors_with_a_translation(self):
        with refused(CalculationError):
            run_calculation('a = 1 / 0;', {}, ['a'])

    def test_a_syntax_error_does_not_break_the_next_calculation(self):
        with pytest.raises(CalculationError):
            run_calculation('a = = 1;', {}, ['a'])

        assert value_of('a = 1;') == 1

    def test_the_memory_limit_is_an_error_and_the_engine_keeps_working(self):
        with pytest.raises(CalculationError):
            run_calculation('var s = []; while (true) { s.push(new Array(1000000).fill(1)); }', {}, ['a'])

        assert value_of('a = x;', x=5) == 5


class TestInputValidation:
    @pytest.mark.parametrize('name', ['', '1x', 'a b', 'a-b', 'a.b', 'a\n', 'é', 'a"', 'a;b'])
    def test_an_invalid_input_name_is_refused(self, name):
        with refused(CalculationError):
            run_calculation('a = 1;', {name: 1}, ['a'])

    @pytest.mark.parametrize('name', ['', '1a', 'a b', 'a\n'])
    def test_an_invalid_output_name_is_refused(self, name):
        with refused(CalculationError):
            run_calculation('a = 1;', {}, [name])

    def test_the_refusal_of_a_name_shows_the_name(self):
        with refused(CalculationError) as caught:
            run_calculation('a = 1;', {'a b': 1}, ['a'])

        assert caught.value.args[0].values == {'name': repr('a b')}

    @pytest.mark.parametrize('value', [True, float('inf'), 10 ** 400, 'text'])
    def test_the_refusal_of_a_value_shows_the_value(self, value):
        with refused(CalculationError) as caught:
            run_calculation('a = x;', {'x': value}, ['a'])

        assert caught.value.args[0].values == {'value': repr(value)}

    def test_an_invalid_name_in_a_change_is_refused(self):
        with refused(CalculationError):
            run_variations('a = 1;', {'x': 1}, [{'bad name': 2}], ['a'])

    def test_a_reserved_word_as_name_is_no_value(self):
        with pytest.raises(CalculationError):
            run_calculation('a = 1;', {'class': 1}, ['a'])

    @pytest.mark.parametrize('value', [True, False, float('inf'), -float('inf'), float('nan'), 2 ** 53 + 1,
                                       -2 ** 53 - 1, 10 ** 400, '5', None, (1,), b'1'])
    def test_an_invalid_input_value_is_refused(self, value):
        with refused(CalculationError):
            run_calculation('a = x;', {'x': value}, ['a'])

    @pytest.mark.parametrize('make', [list, dict, set])
    def test_an_unhashable_input_value_is_refused(self, make):
        with refused(CalculationError):
            run_calculation('a = x;', {'x': make()}, ['a'])

    @pytest.mark.parametrize('value', [2 ** 53, -2 ** 53, 0, -1, 0.5, 1e300, -1e-300, 1e20])
    def test_a_valid_input_value_reaches_the_formula(self, value):
        assert value_of('a = x;', x=value) == value

    def test_an_invalid_input_value_is_refused_in_a_batch_as_well(self):
        with refused(CalculationError):
            run_batch('a = x;', [{'x': 1}, {'x': True}], ['a'])

    def test_an_invalid_base_value_is_refused_in_variations(self):
        with refused(CalculationError):
            run_variations('a = x;', {'x': float('nan')}, [{}], ['a'])

    @pytest.mark.parametrize('text', [None, 5, b'a = 1;', ('a = 1;',)])
    def test_a_missing_formula_is_refused(self, text):
        with refused(CalculationError):
            run_calculation(text, {}, ['a'])

    def test_a_formula_of_the_maximum_length_runs(self):
        text = 'a = 1;'.ljust(script_engine.MAX_TEXT)

        assert value_of(text) == 1

    def test_a_formula_beyond_the_maximum_length_is_refused(self):
        with refused(CalculationError):
            run_calculation('a = 1;'.ljust(script_engine.MAX_TEXT + 1), {}, ['a'])

    @pytest.mark.parametrize('outputs', [(), ''])
    def test_a_formula_without_outputs_is_refused(self, outputs):
        with refused(CalculationError):
            run_calculation('a = 1;', {}, outputs)

    def test_invalid_texts_and_outputs_are_refused_for_batches_too(self):
        with refused(CalculationError):
            run_batch(None, [{}], ['a'])
        with refused(CalculationError):
            run_batch('a = 1;', [{}], [])


class TestRunBatch:
    def test_gives_one_result_per_set_in_order(self):
        sets = [{'x': 1}, {'x': 2}, {'x': 3}]

        assert run_batch('a = x * 10;', sets, ['a']) == [{'a': 10}, {'a': 20}, {'a': 30}]

    def test_an_empty_batch_gives_no_results(self):
        assert run_batch('a = 1;', [], ['a']) == []

    def test_a_set_without_an_input_sees_it_undefined(self):
        text = 'a = (y === undefined) ? -1 : y;'

        assert run_batch(text, [{'y': 5}, {}, {'y': 6}], ['a']) == [{'a': 5}, {'a': -1}, {'a': 6}]

    def test_a_set_whose_formula_throws_gives_none(self):
        text = 'if (x < 0) { throw new Error("negative"); } a = x;'

        assert run_batch(text, [{'x': 1}, {'x': -1}, {'x': 2}], ['a']) == [{'a': 1}, None, {'a': 2}]

    def test_an_output_without_a_finite_number_is_none(self):
        text = 'a = x; b = 1 / x; c = "text"; d = 0 / 0; e = true;'

        result = run_batch(text, [{'x': 0}], ['a', 'b', 'c', 'd', 'e'])

        assert result == [{'a': 0, 'b': None, 'c': None, 'd': None, 'e': None}]

    def test_an_unassigned_output_is_none(self):
        assert run_batch('a = 1;', [{}], ['a', 'b']) == [{'a': 1, 'b': None}]

    def test_the_result_maps_each_output_to_its_own_value(self):
        assert run_batch('a = 1; b = 2; c = 3;', [{}], ['c', 'a', 'b']) == [{'c': 3, 'a': 1, 'b': 2}]

    def test_a_syntax_error_gives_none_for_every_set(self):
        assert run_batch('a = = 1;', [{}, {}, {}], ['a']) == [None, None, None]

    def test_a_formula_cannot_close_its_wrapper(self):
        assert run_batch('a = 1; } return [5]; {', [{}, {}], ['a']) == [None, None]

    def test_an_endless_loop_gives_none_for_every_set(self):
        assert run_batch('while (true) {}', [{}, {}], ['a']) == [None, None]

    def test_the_engine_works_again_after_an_endless_loop(self):
        run_batch('while (true) {}', [{}], ['a'])

        assert run_batch('a = 2;', [{}], ['a']) == [{'a': 2}]

    def test_the_memory_limit_gives_none_for_every_set(self):
        text = 'var s = []; while (true) { s.push(new Array(1000000).fill(1)); }'

        assert run_batch(text, [{}, {}], ['a']) == [None, None]

    def test_a_row_may_not_leak_its_variables_into_the_next(self):
        text = 'if (x == 1) { leak = 5; a = 0; } else { a = typeof leak === "undefined" ? 1 : 0; }'

        assert run_batch(text, [{'x': 1}, {'x': 2}], ['a']) == [{'a': 0}, {'a': 1}]

    def test_a_changed_global_function_is_restored_for_the_next_set(self):
        text = 'if (x == 1) { parseInt = function () { return 7; }; } a = parseInt("5");'

        assert run_batch(text, [{'x': 1}, {'x': 2}], ['a']) == [{'a': 7}, {'a': 5}]

    def test_a_deleted_global_is_restored_for_the_next_set(self):
        text = 'if (x == 1) { delete globalThis.parseFloat; } a = typeof parseFloat === "function" ? 1 : 0;'

        assert run_batch(text, [{'x': 1}, {'x': 2}], ['a']) == [{'a': 0}, {'a': 1}]


class TestRunVariations:
    def test_applies_each_change_to_the_base(self):
        base = {'x': 1, 'y': 2}

        result = run_variations('a = x * 100 + y;', base, [{'x': 10}, {'y': 20}, {}], ['a'])

        assert result == [{'a': 1002}, {'a': 120}, {'a': 102}]

    def test_a_change_may_set_several_inputs(self):
        result = run_variations('a = x + y;', {'x': 1, 'y': 1}, [{'x': 5, 'y': 7}], ['a'])

        assert result == [{'a': 12}]

    def test_a_change_may_introduce_an_input_the_base_lacks(self):
        text = 'a = (y === undefined) ? -1 : x + y;'

        assert run_variations(text, {'x': 1}, [{}, {'y': 5}], ['a']) == [{'a': -1}, {'a': 6}]

    def test_the_inputs_of_the_base_stay_untouched_between_sets(self):
        result = run_variations('a = x;', {'x': 1}, [{'x': 2}, {}, {'x': 3}, {}], ['a'])

        assert result == [{'a': 2}, {'a': 1}, {'a': 3}, {'a': 1}]

    def test_a_set_whose_formula_throws_gives_none_only_for_that_set(self):
        text = 'if (x == 2) { throw 1; } a = x;'

        assert run_variations(text, {'x': 1}, [{}, {'x': 2}, {'x': 3}], ['a']) == [{'a': 1}, None, {'a': 3}]

    def test_without_changes_there_is_no_result(self):
        assert run_variations('a = x;', {'x': 1}, [], ['a']) == []


class TestSandbox:
    @pytest.mark.parametrize('name', REMOVED_GLOBALS)
    def test_unsafe_globals_are_removed(self, name):
        assert value_of(f'a = typeof {name} === "undefined" ? 1 : 0;') == 1

    def test_math_random_is_undefined(self):
        assert value_of('a = typeof Math.random === "undefined" ? 1 : 0;') == 1

    def test_calling_math_random_fails_the_set(self):
        assert run_batch('a = Math.random();', [{}], ['a']) == [None]

    def test_date_cannot_be_used(self):
        assert run_batch('a = new Date().getTime();', [{}], ['a']) == [None]

    def test_math_is_frozen(self):
        assert value_of('Math.floor = function () { return 99; }; a = Math.floor(1.5);') == 1

    def test_shared_prototypes_are_frozen(self):
        text = 'Array.prototype.extra = 1; Object.prototype.extra = 2; a = [].extra === undefined ? 1 : 0;'

        assert value_of(text) == 1

    def test_math_functions_still_work(self):
        assert value_of('a = Math.max(1, Math.floor(x));', x=3.7) == 3

    @pytest.mark.parametrize('name', ['process', 'require', 'window', 'fetch', 'XMLHttpRequest'])
    def test_no_host_objects_exist(self, name):
        assert value_of(f'a = typeof {name} === "undefined" ? 1 : 0;') == 1


class TestChunks:
    def test_sets_beyond_the_chunk_size_keep_order_and_count(self, monkeypatch):
        monkeypatch.setattr(script_engine, 'MAX_SETS_PER_RUN', 3)
        sets = [{'x': number} for number in range(8)]

        result = run_batch('a = x * 2;', sets, ['a'])

        assert result == [{'a': number * 2} for number in range(8)]

    def test_a_chunk_that_fails_gives_none_only_for_its_sets(self, monkeypatch):
        monkeypatch.setattr(script_engine, 'MAX_SETS_PER_RUN', 3)
        text = 'if (x == 4) { while (true) {} } a = x;'
        sets = [{'x': number} for number in range(8)]

        result = run_batch(text, sets, ['a'])

        assert result == [{'a': 0}, {'a': 1}, {'a': 2}, None, None, None, {'a': 6}, {'a': 7}]

    def test_a_chunk_that_fills_exactly_is_not_split_further(self, monkeypatch):
        monkeypatch.setattr(script_engine, 'MAX_SETS_PER_RUN', 4)
        requests = recorded_requests(monkeypatch)

        run_batch('a = x;', [{'x': number} for number in range(4)], ['a'])
        run_batch('a = x;', [{'x': number} for number in range(5)], ['a'])

        assert len(requests) == 3

    def test_an_invalid_value_in_a_later_chunk_is_refused(self, monkeypatch):
        monkeypatch.setattr(script_engine, 'MAX_SETS_PER_RUN', 2)

        with refused(CalculationError):
            run_batch('a = x;', [{'x': 1}, {'x': 2}, {'x': 3}, {'x': float('nan')}], ['a'])

    def test_the_wait_grows_with_the_chunk_but_is_capped(self, monkeypatch):
        requests = recorded_requests(monkeypatch)

        run_batch('a = 1;', [{}], ['a'])
        run_batch('a = 1;', [{}] * 100, ['a'])
        run_batch('a = 1;', [{}] * script_engine.MAX_SETS_PER_RUN, ['a'])

        single, hundred, full = requests
        assert script_engine.TIMEOUT_SECONDS < single < hundred < full
        assert full == script_engine.BATCH_TIMEOUT_SECONDS

    def test_a_single_calculation_waits_the_base_time(self, monkeypatch):
        requests = recorded_requests(monkeypatch)

        run_calculation('a = 1;', {}, ['a'])

        assert requests == [script_engine.TIMEOUT_SECONDS]


def recorded_requests(monkeypatch):
    """The timeouts of the requests that reach the real worker."""
    timeouts = []
    original = script_engine._WORKER.call

    def call(program, timeout):
        timeouts.append(timeout)
        return original(program, timeout)

    monkeypatch.setattr(script_engine._WORKER, 'call', call)
    return timeouts


class Requests(list):
    """The programs of the requests; `timeouts` holds the time limit that came with each of them."""

    def __init__(self):
        super().__init__()
        self.timeouts = []


class TestWorkerFailures:
    @staticmethod
    def fake_calls(monkeypatch, *replies):
        """Replace the worker call: each reply is returned, or raised when it is an exception class."""
        remaining = list(replies)
        seen = Requests()

        def call(program, timeout):
            seen.append(program)
            seen.timeouts.append(timeout)
            reply = remaining.pop(0)
            if isinstance(reply, type) and issubclass(reply, Exception):
                raise reply()
            return reply

        monkeypatch.setattr(script_engine._WORKER, 'call', call)
        return seen

    def test_a_lost_worker_that_restarts_is_a_calculation_error(self, monkeypatch):
        self.fake_calls(monkeypatch, script_engine._WorkerGone, {'id': 2, 'result': 1})

        with refused(CalculationError):
            run_calculation('a = 1;', {}, ['a'])

    def test_a_lost_worker_that_does_not_restart_is_an_unavailable_engine(self, monkeypatch):
        self.fake_calls(monkeypatch, script_engine._WorkerGone, script_engine._WorkerGone)

        with refused(EngineUnavailable):
            run_calculation('a = 1;', {}, ['a'])

    def test_the_engine_is_no_calculation_error(self):
        assert not issubclass(EngineUnavailable, ValueError)

    def test_a_batch_does_not_hide_an_unavailable_engine(self, monkeypatch):
        self.fake_calls(monkeypatch, script_engine._WorkerGone, script_engine._WorkerGone)

        with pytest.raises(EngineUnavailable):
            run_batch('a = 1;', [{}, {}], ['a'])

    def test_a_batch_with_a_lost_worker_gives_none_per_set(self, monkeypatch):
        self.fake_calls(monkeypatch, script_engine._WorkerGone, {'id': 2, 'result': 1})

        assert run_batch('a = 1;', [{}, {}], ['a']) == [None, None]

    def test_the_restart_probe_is_a_trivial_program(self, monkeypatch):
        seen = self.fake_calls(monkeypatch, script_engine._WorkerGone, {'id': 2, 'result': 1})

        with pytest.raises(CalculationError):
            run_calculation('a = 1;', {}, ['a'])

        assert seen[1] == '1'

    def test_the_restart_probe_has_the_normal_time_limit(self, monkeypatch):
        seen = self.fake_calls(monkeypatch, script_engine._WorkerGone, {'id': 2, 'result': 1})

        with pytest.raises(CalculationError):
            run_calculation('a = 1;', {}, ['a'])

        assert seen.timeouts[1] == script_engine.TIMEOUT_SECONDS

    def test_an_error_reply_is_a_calculation_error(self, monkeypatch):
        self.fake_calls(monkeypatch, {'id': 1, 'error': 'JSEvalException'})

        with refused(CalculationError) as caught:
            run_calculation('a = 1;', {}, ['a'])

        assert caught.value.args[0].values == {'error': 'JSEvalException'}

    def test_an_error_reply_gives_none_for_every_set_of_a_batch(self, monkeypatch):
        self.fake_calls(monkeypatch, {'id': 1, 'error': 'JSTimeoutException'})

        assert run_batch('a = 1;', [{}, {}], ['a']) == [None, None]

    @pytest.mark.parametrize('result', [None, 5, '{"a": 1}', '"text"', '[[1]]', '[]', '[[1], [2], [3]]'])
    def test_a_result_of_the_wrong_shape_gives_none_for_every_set(self, monkeypatch, result):
        self.fake_calls(monkeypatch, {'id': 1, 'result': result})

        assert run_batch('a = 1;', [{}, {}], ['a']) == [None, None]

    @pytest.mark.parametrize('row', ['null', '[]', '[1, 2]', '5', '"x"', '{}'])
    def test_a_row_of_the_wrong_shape_gives_none_for_that_set(self, monkeypatch, row):
        self.fake_calls(monkeypatch, {'id': 1, 'result': f'[[1], {row}, [3]]'})

        assert run_batch('a = 1;', [{}, {}, {}], ['a']) == [{'a': 1}, None, {'a': 3}]

    def test_a_calculation_with_a_row_of_the_wrong_shape_is_an_error(self, monkeypatch):
        self.fake_calls(monkeypatch, {'id': 1, 'result': '[[1, 2]]'})

        with refused(CalculationError):
            run_calculation('a = 1;', {}, ['a'])

    def test_a_calculation_with_a_null_value_names_the_failing_output(self, monkeypatch):
        self.fake_calls(monkeypatch, {'id': 1, 'result': '[[1, null]]'})

        with refused(CalculationError) as caught:
            run_calculation('a = 1;', {}, ['a', 'b'])

        assert caught.value.args[0].values == {'name': 'b'}

    def test_a_calculation_without_a_result_row_is_an_error(self, monkeypatch):
        self.fake_calls(monkeypatch, {'id': 1, 'result': '[null]'})

        with refused(CalculationError):
            run_calculation('a = 1;', {}, ['a'])


class FakeProcess:
    """A worker process stand-in: a real pipe for the reply, so that select works."""

    def __init__(self, reply=None, stdin_error=None):
        read, write = os.pipe()
        self.stdout = os.fdopen(read, 'r')
        self._write = os.fdopen(write, 'w')
        if reply is not None:
            self._write.write(reply + '\n')
            self._write.flush()
        self.stdin = _Stdin(stdin_error)
        self.killed = False
        self.pid = 4242

    def poll(self):
        return 0 if self.killed else None

    def kill(self):
        self.killed = True

    def wait(self):
        pass

    def close(self):
        self.stdout.close()
        self._write.close()


class _Stdin(io.StringIO):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def write(self, text):
        if self.error is not None:
            raise self.error
        return super().write(text)


@pytest.fixture
def worker():
    worker = script_engine._Worker()
    worker.fakes = []
    yield worker
    for fake in worker.fakes:
        fake.close()
    if worker.process is not None:
        process = worker.process
        worker._stop()
        process.stdin.close()
        process.stdout.close()


def attach(worker, process):
    worker.process = process
    worker.fakes.append(process)
    return process


class TestWorkerProcess:
    def test_answers_a_program_with_the_matching_reply(self, worker):
        reply = worker.call('6 * 7', 0.05)

        assert reply['result'] == 42
        assert reply['id'] == 1

    def test_numbers_the_requests(self, worker):
        first = worker.call('1', 0.05)['id']
        second = worker.call('2', 0.05)['id']

        assert (first, second) == (1, 2)

    def test_reports_a_js_failure_as_an_error_reply(self, worker):
        assert 'error' in worker.call('throw new Error("x")', 0.05)

    def test_keeps_one_process_for_all_requests(self, worker):
        worker.call('1', 0.05)
        first = worker.process.pid

        worker.call('2', 0.05)

        assert worker.process.pid == first

    def test_a_dead_process_is_replaced(self, worker):
        worker.call('1', 0.05)
        worker.process.kill()
        worker.process.wait()

        assert worker.call('2', 0.05)['result'] == 2

    def test_the_global_worker_has_a_stable_process_id(self):
        first = worker_pid()

        assert isinstance(first, int)
        assert worker_pid() == first

    def test_a_reply_for_another_request_stops_the_worker(self, worker):
        process = attach(worker, FakeProcess('{"id": 99, "result": 1}'))

        with pytest.raises(script_engine._WorkerGone):
            worker.call('1', 0.05)

        assert process.killed
        assert worker.process is None

    @pytest.mark.parametrize('reply', ['[1, 2]', '"text"', '5', 'null', '{"result": 1}'])
    def test_a_reply_that_is_no_matching_object_stops_the_worker(self, worker, reply):
        process = attach(worker, FakeProcess(reply))

        with pytest.raises(script_engine._WorkerGone):
            worker.call('1', 0.05)

        assert process.killed

    def test_a_reply_that_is_no_json_stops_the_worker(self, worker):
        process = attach(worker, FakeProcess('garbage'))

        with pytest.raises(script_engine._WorkerGone):
            worker.call('1', 0.05)

        assert process.killed

    def test_a_missed_deadline_stops_the_worker(self, worker, monkeypatch):
        monkeypatch.setattr(script_engine, 'WORKER_GRACE_SECONDS', 0)
        process = attach(worker, FakeProcess())

        with pytest.raises(script_engine._WorkerGone):
            worker.call('1', 0.01)

        assert process.killed

    def test_a_broken_pipe_stops_the_worker(self, worker):
        process = attach(worker, FakeProcess(stdin_error=BrokenPipeError()))

        with pytest.raises(script_engine._WorkerGone):
            worker.call('1', 0.05)

        assert process.killed

    def test_an_interrupt_stops_the_worker_and_is_not_swallowed(self, worker):
        process = attach(worker, FakeProcess(stdin_error=KeyboardInterrupt()))

        with pytest.raises(KeyboardInterrupt):
            worker.call('1', 0.05)

        assert process.killed

    def test_the_request_carries_program_timeout_and_memory_limit(self, worker):
        process = attach(worker, FakeProcess('{"id": 1, "result": 1}'))

        worker.call('PROGRAM', 0.25)

        assert '"program": "PROGRAM"' in process.stdin.getvalue()
        assert '"timeout": 0.25' in process.stdin.getvalue()
        assert f'"max_memory": {script_engine.MAX_MEMORY}' in process.stdin.getvalue()

    def test_concurrent_calls_get_their_own_replies(self, worker):
        results = {}

        def run(number):
            results[number] = worker.call(f'{number} + 1', 0.5)['result']

        threads = [threading.Thread(target=run, args=(number,)) for number in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert results == {number: number + 1 for number in range(8)}


STUB_WORKER = '''
import json
import os
import sys

sys.stderr.write("diagnostic noise")
sys.stderr.flush()
for line in sys.stdin:
    request = json.loads(line)
    answer = ["stub", os.environ.get("KNXPLAIN_MARKER")]
    sys.stdout.write(json.dumps({"id": request["id"], "result": answer}) + "\\n")
    sys.stdout.flush()
'''


class TestWorkerStart:
    """The worker module is found through the import path of the parent: a stub package ahead of the real one
    answers instead of it, so the answer shows how the process was started."""

    @pytest.fixture
    def stub_first(self, tmp_path, monkeypatch):
        package = tmp_path / 'knxplain' / 'configuration'
        package.mkdir(parents=True)
        (tmp_path / 'knxplain' / '__init__.py').write_text('')
        (package / '__init__.py').write_text('')
        (package / 'formula_worker.py').write_text(STUB_WORKER)
        monkeypatch.syspath_prepend(str(tmp_path))

    def test_the_worker_inherits_the_import_path_and_the_environment_of_its_parent(self, worker, stub_first,
                                                                                    monkeypatch):
        monkeypatch.setenv('KNXPLAIN_MARKER', 'kept')

        assert worker.call('1', 5)['result'] == ['stub', 'kept']

    def test_the_diagnostics_of_the_worker_stay_off_the_console(self, worker, stub_first, capfd):
        worker.call('1', 5)

        assert capfd.readouterr().err == ''


class FakeV8:
    """A stand-in for py_mini_racer. Starting V8 in the test process would keep its heap flags for good."""

    DEFAULT_V8_FLAGS = ['--default-flag']

    def __init__(self, evaluate=lambda program: 42):
        self.evaluate, self.events, self.init_calls, self.contexts = evaluate, [], [], []

    def init_mini_racer(self, **arguments):
        self.events.append('init')
        self.init_calls.append(arguments)

    def MiniRacer(self):
        context = FakeContext(self)
        self.contexts.append(context)
        return context

    def module(self):
        module = types.ModuleType('py_mini_racer')
        module.DEFAULT_V8_FLAGS, module.MiniRacer = self.DEFAULT_V8_FLAGS, self.MiniRacer
        module.init_mini_racer = self.init_mini_racer
        return module


class FakeContext:
    def __init__(self, v8):
        self.v8, self.evaluations, self.closed = v8, [], False

    def eval(self, program, **limits):
        self.evaluations.append((program, limits))
        return self.v8.evaluate(program)

    def close(self):
        self.closed = True


class FlushCounter(io.StringIO):
    flushes = 0

    def flush(self):
        self.flushes += 1


def serve(monkeypatch, v8, *requests, flags='["--max-old-space-size=64"]'):
    """Run the worker loop in this process over the given request lines; returns the output stream."""
    out = FlushCounter()
    monkeypatch.setitem(sys.modules, 'py_mini_racer', v8.module())
    monkeypatch.setattr(formula_worker, 'stop_crash_reports', lambda: v8.events.append('crash reports'))
    monkeypatch.setattr(sys, 'argv', ['formula_worker', flags])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''.join(f'{request}\n' for request in requests)))
    monkeypatch.setattr(sys, 'stdout', out)
    formula_worker.main()
    return out


def request_line(program='1', **fields):
    return json.dumps({'id': 1, 'program': program, 'timeout': 0.5, 'max_memory': 1000, **fields})


class TestWorkerLoop:
    def test_the_crash_reports_are_switched_off_before_v8_starts(self, monkeypatch):
        v8 = FakeV8()

        serve(monkeypatch, v8)

        assert v8.events == ['crash reports', 'init']

    def test_v8_starts_once_with_its_standard_flags_and_the_heap_limit_of_the_parent(self, monkeypatch):
        v8 = FakeV8()

        serve(monkeypatch, v8, request_line(), request_line())

        assert v8.init_calls == [{'flags': ['--default-flag', '--max-old-space-size=64'],
                                  'ignore_duplicate_init': True}]

    def test_a_request_gets_one_reply_line_with_its_result_and_id(self, monkeypatch):
        out = serve(monkeypatch, FakeV8(), request_line('6 * 7', id=17))

        assert out.getvalue().splitlines() == ['{"result": 42, "id": 17}']

    def test_every_reply_is_flushed(self, monkeypatch):
        out = serve(monkeypatch, FakeV8(), request_line(id=1), request_line(id=2))

        assert out.flushes >= 2

    def test_the_program_runs_with_the_limits_of_the_request(self, monkeypatch):
        v8 = FakeV8()

        serve(monkeypatch, v8, request_line('PROGRAM', timeout=0.25, max_memory=777))

        assert v8.contexts[0].evaluations == [('PROGRAM', {'timeout_sec': 0.25, 'max_memory': 777})]

    def test_a_request_without_an_id_is_answered_with_no_id(self, monkeypatch):
        request = json.dumps({'program': '1', 'timeout': 0.5, 'max_memory': 1000})

        out = serve(monkeypatch, FakeV8(), request)

        assert json.loads(out.getvalue()) == {'result': 42, 'id': None}

    def test_a_failing_program_is_answered_with_the_name_of_its_error(self, monkeypatch):
        def fail(program):
            raise KeyError(program)

        out = serve(monkeypatch, FakeV8(fail), request_line(id=3))

        assert json.loads(out.getvalue()) == {'error': 'KeyError', 'id': 3}

    def test_the_loop_goes_on_after_a_failing_program(self, monkeypatch):
        def fail_once(program):
            if program == 'bad':
                raise ValueError()
            return 1

        out = serve(monkeypatch, FakeV8(fail_once), request_line('bad', id=1), request_line('good', id=2))

        assert [json.loads(line) for line in out.getvalue().splitlines()] == [
            {'error': 'ValueError', 'id': 1}, {'result': 1, 'id': 2}]

    def test_every_request_gets_its_own_context_that_is_closed_afterwards(self, monkeypatch):
        def fail_second(program):
            if program == 'bad':
                raise ValueError()
            return 1

        v8 = FakeV8(fail_second)

        serve(monkeypatch, v8, request_line('good'), request_line('bad'), request_line('good'))

        assert len(v8.contexts) == 3
        assert len({id(context) for context in v8.contexts}) == 3
        assert all(context.closed for context in v8.contexts)


class FakeLibrary:
    """A libc stand-in that records the exception port call of `stop_crash_reports`."""

    def __init__(self, result=0):
        self.result = result
        self.calls = []

    def task_set_exception_ports(self, *arguments):
        self.calls.append(arguments)
        return self.result


class FakeTaskPort:
    @staticmethod
    def in_dll(library, name):
        return f'task of {name}'


def stub_libc(monkeypatch, library, machine='arm64', platform='darwin'):
    monkeypatch.setattr(formula_worker.sys, 'platform', platform)
    monkeypatch.setattr(formula_worker.platform, 'machine', lambda: machine)
    monkeypatch.setattr(ctypes, 'CDLL', lambda name: library)
    monkeypatch.setattr(ctypes, 'c_uint', FakeTaskPort)


class TestStopCrashReports:
    """The worker entry itself runs under script_engine; only the macOS crash report switch is tested directly."""

    @pytest.mark.parametrize(('platform', 'machine'), [('linux', 'arm64'), ('win32', 'x86_64'),
                                                       ('darwin', 'ppc'), ('darwin', ''), ('linux', 'x86_64')])
    def test_does_nothing_where_it_is_not_supported(self, monkeypatch, platform, machine):
        library = FakeLibrary()
        stub_libc(monkeypatch, library, machine, platform)

        assert formula_worker.stop_crash_reports() is False
        assert library.calls == []

    @pytest.mark.parametrize('machine', ['arm64', 'x86_64'])
    def test_reports_success_when_the_system_accepts(self, monkeypatch, machine):
        library = FakeLibrary(result=0)
        stub_libc(monkeypatch, library, machine)

        assert formula_worker.stop_crash_reports() is True
        [(task, masks, port, behavior, flavor)] = library.calls
        assert task == 'task of mach_task_self_'
        assert masks == (1 << 6) | (1 << 10) | (1 << 13)
        assert (port, behavior) == (0, 1)
        assert flavor == formula_worker.THREAD_STATE_NONE[machine]

    def test_the_task_port_is_looked_up_in_the_c_library(self, monkeypatch):
        library = FakeLibrary()
        stub_libc(monkeypatch, library)

        class RecordingPort:
            @staticmethod
            def in_dll(source, name):
                return (source, name)

        monkeypatch.setattr(ctypes, 'c_uint', RecordingPort)

        assert formula_worker.stop_crash_reports() is True
        assert library.calls[0][0] == (library, 'mach_task_self_')

    def test_the_flavours_of_the_two_machines_differ(self):
        assert formula_worker.THREAD_STATE_NONE['arm64'] != formula_worker.THREAD_STATE_NONE['x86_64']

    @pytest.mark.parametrize('result', [1, 5, -1])
    def test_reports_failure_when_the_system_refuses(self, monkeypatch, result):
        stub_libc(monkeypatch, FakeLibrary(result=result))

        assert formula_worker.stop_crash_reports() is False

    @pytest.mark.parametrize('error', [OSError, AttributeError, ValueError])
    def test_a_failing_call_leaves_the_reports_on(self, monkeypatch, error):
        stub_libc(monkeypatch, FakeLibrary())

        def fail(name):
            raise error()

        monkeypatch.setattr(ctypes, 'CDLL', fail)

        assert formula_worker.stop_crash_reports() is False

    def test_a_library_without_the_function_leaves_the_reports_on(self, monkeypatch):
        stub_libc(monkeypatch, object())

        assert formula_worker.stop_crash_reports() is False
