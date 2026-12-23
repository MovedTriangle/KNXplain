"""Product formulas (ParameterCalculation) in a fresh, bounded JavaScript context (spec 2026-11-25).

knxplain uses V8 through mini-racer: one context per call,
only the input variables of the formula in it, a hard time and memory limit, no host objects. Only the output
variables of the direction count, and only as finite numbers. Anything else is a CalculationError, never a value.

The formula text is compiled on its own with `new Function`, so it cannot close the wrapper. Before it runs, the
context loses the objects that allocate memory outside the V8 heap limit (typed arrays, WebAssembly) and the
sources of non-reproducible results (Date, Math.random). Math, JSON and the shared prototypes are frozen, and after
each input set every global name is restored to its state before the first set (created ones are removed).
"""
import json
import math
import os
import re
import select
import subprocess
import sys
import threading

from knxplain.i18n import t

TIMEOUT_SECONDS = 0.05
MAX_MEMORY = 16 * 1024 * 1024
MAX_TEXT = 65536
TIMEOUT_PER_SET_SECONDS = 0.001
BATCH_TIMEOUT_SECONDS = 1.0
MAX_SETS_PER_RUN = 2048
MAX_EXACT_INTEGER = 2 ** 53
IDENTIFIER = re.compile(r'[A-Za-z_$][A-Za-z_$0-9]*')
V8_FLAGS = ('--max-old-space-size=64', '--max-semi-space-size=4')
WORKER_GRACE_SECONDS = 10
REMOVED = (
    'ArrayBuffer',
    'SharedArrayBuffer',
    'DataView',
    'WebAssembly',
    'Atomics',
    'Date',
    'Int8Array',
    'Uint8Array',
    'Uint8ClampedArray',
    'Int16Array',
    'Uint16Array',
    'Int32Array',
    'Uint32Array',
    'Float16Array',
    'Float32Array',
    'Float64Array',
    'BigInt64Array',
    'BigUint64Array',
)
HARNESS = (
    '''(function () {
var __names = Object.getOwnPropertyNames, __String = String, __isFinite = isFinite, __global = globalThis,
    __describe = Object.getOwnPropertyDescriptor, __define = Object.defineProperty, __freeze = Object.freeze;
%(removed)s.forEach(function (name) { delete __global[name]; });
Math.random = undefined;
[Math, JSON, Object.prototype, Array.prototype, Function.prototype, Number.prototype, String.prototype,
 Boolean.prototype].forEach(function (shared) { __freeze(shared); });
var __formula = new Function(%(parameters)s);
var __saved = Object.create(null), __initial = __names(__global);
for (var __n = 0; __n < __initial.length; __n++) { __saved[__initial[__n]] = __describe(__global, __initial[__n]); }
function __restore() {
  var __now = __names(__global);
  for (var __a = 0; __a < __now.length; __a++) { if (!(__now[__a] in __saved)) { delete __global[__now[__a]]; } }
  for (var __name in __saved) {
    var __current = __describe(__global, __name), __before = __saved[__name];
'''
    '    if (!__current || __current.value !== __before.value || __current.get !== __before.get) { '
    '__define(__global, __name, __before); }\n'
    '''  }
}
var __base = %(base)s, __changes = %(changes)s, __width = %(width)d, __text = "[";
for (var __i = 0; __i < __changes.length; __i++) {
  var __row = "null", __arguments = [], __change = __changes[__i];
  for (var __b = 0; __b < __base.length; __b++) { __arguments[__b] = __base[__b]; }
  for (var __k = 0; __k < __change.length; __k += 2) { __arguments[__change[__k]] = __change[__k + 1]; }
  try {
    var __result = __formula.apply(undefined, __arguments);
    __row = "[";
    for (var __j = 0; __j < __width; __j++) {
      var __value = __result[__j];
      __row += (__j ? "," : "") + (typeof __value === "number" && __isFinite(__value) ? __String(__value) : "null");
    }
    __row += "]";
  } catch (__error) { __row = "null"; }
  __restore();
  __text += (__i ? "," : "") + __row;
}
return __text + "]";
})()'''
)


class CalculationError(ValueError):
    pass


class EngineUnavailable(RuntimeError):
    """The formula worker does not start; derived values would silently go missing, so this is never a
    CalculationError."""


def _check_names(names):
    for name in names:
        if not IDENTIFIER.fullmatch(name):
            raise CalculationError(t('Invalid variable name in a product formula: {name}', name=repr(name)))


def _number(value):
    try:
        valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or (isinstance(value, int) and abs(value) > MAX_EXACT_INTEGER):
        raise CalculationError(t('Invalid input value of a product formula: {value}', value=repr(value)))
    return json.dumps(value)


def _check_text(text, outputs):
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        raise CalculationError(t('The product formula is missing or too long.'))
    if not outputs:
        raise CalculationError(t('The product formula has no output.'))


class _WorkerGone(Exception):
    pass


class _Worker:
    """One formula worker process (formula_worker.py), replaced when V8 aborts it or it misses the deadline.

    A separate process, started explicitly: mini-racer refuses a timed eval in a thread with a running event loop
    (the web server), V8 aborts its whole process beyond the heap limit, and multiprocessing would import the main
    module of the calling program again.
    """

    def __init__(self):
        self.process = None
        self.sequence = 0
        self.lock = threading.Lock()

    def _start(self):
        if self.process is not None and self.process.poll() is None:
            return
        env = {**os.environ, 'PYTHONPATH': os.pathsep.join(path for path in sys.path if path)}
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'knxplain.configuration.formula_worker', json.dumps(V8_FLAGS)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env=env,
        )

    def _stop(self):
        if self.process is not None:
            self.process.kill()
            self.process.wait()
            self.process = None

    def pid(self):
        with self.lock:
            self._start()
            return self.process.pid

    def call(self, program, timeout):
        """One request and its reply. Any failure stops the worker, so a late reply never answers the next call;
        the sequence number proves that the reply belongs to this request."""
        with self.lock:
            self._start()
            self.sequence += 1
            try:
                request = {'id': self.sequence, 'program': program, 'timeout': timeout, 'max_memory': MAX_MEMORY}
                self.process.stdin.write(json.dumps(request) + '\n')
                self.process.stdin.flush()
                ready, _, _ = select.select([self.process.stdout], [], [], timeout + WORKER_GRACE_SECONDS)
                reply = json.loads(self.process.stdout.readline()) if ready else None
            except BaseException as error:
                self._stop()
                if not isinstance(error, Exception):
                    raise
                raise _WorkerGone() from error
            if not isinstance(reply, dict) or reply.get('id') != self.sequence:
                self._stop()
                raise _WorkerGone()
            return reply


_WORKER = _Worker()


def worker_pid():
    return _WORKER.pid()


def _evaluate(program, timeout):
    try:
        reply = _WORKER.call(program, timeout)
    except _WorkerGone as gone:
        try:
            _WORKER.call('1', TIMEOUT_SECONDS)
        except _WorkerGone as error:
            raise EngineUnavailable(t('The formula engine does not start.')) from error
        raise CalculationError(t('The product formula exceeds the memory or time limit.')) from gone
    if 'error' in reply:
        raise CalculationError(t('The product formula cannot be evaluated: {error}', error=reply['error']))
    return reply['result']


def _program(text, names, base, changes, outputs):
    """The base row and, per input set, the (index, value) pairs that override it."""
    locals_ = ''.join(f'var {name};\n' for name in outputs if name not in names)
    body = f'{locals_}{text}\n;return [{", ".join(outputs)}];'
    encoded, index = {}, {name: position for position, name in enumerate(names)}

    def literal(value):
        if not isinstance(value, (int, float)):
            return _number(value)
        key = (type(value), value)
        if key not in encoded:
            encoded[key] = _number(value)
        return encoded[key]

    base_row = '[' + ', '.join(literal(base[name]) if name in base else 'undefined' for name in names) + ']'
    rows = (
        '[' + ', '.join(f'{index[name]}, {literal(value)}' for name, value in change.items()) + ']'
        for change in changes
    )
    parameters = ', '.join([*(json.dumps(name) for name in names), json.dumps(body)])
    return HARNESS % {'removed': json.dumps(list(REMOVED)), 'parameters': parameters, 'base': base_row,
                      'changes': '[' + ', '.join(rows) + ']', 'width': len(outputs)}


def _prepare(text, base, changes, outputs):
    """The program; invalid text, names or input values raise CalculationError."""
    _check_text(text, outputs)
    names = sorted(set(base).union(*changes))
    _check_names([*names, *outputs])
    return _program(text, names, base, changes, outputs)


def _collect(raw, count, outputs):
    results = json.loads(raw) if isinstance(raw, str) else None
    if not isinstance(results, list) or len(results) != count:
        return [None] * count
    return [dict(zip(outputs, result)) if isinstance(result, list) and len(result) == len(outputs) else None
            for result in results]


def run_variations(text: str, base: dict[str, float], changes: list[dict[str, float]],
                   outputs: list[str]) -> list[dict[str, float | None] | None]:
    """One formula for many input sets; each set is the base with one change applied.

    The sets run in chunks of MAX_SETS_PER_RUN, each in a fresh context, so the result text of a large batch stays
    within the memory limit of one context (1.1.13 lost eight batches to JSOOMException before). Per set: None
    when the formula throws, else every output, None where it is no finite number. A timeout, an out-of-memory
    stop or a syntax error gives None for every set of its chunk. Invalid names or inputs raise CalculationError.
    """
    results = []
    for start in range(0, len(changes), MAX_SETS_PER_RUN):
        chunk = changes[start:start + MAX_SETS_PER_RUN]
        program = _prepare(text, base, chunk, outputs)
        timeout = min(BATCH_TIMEOUT_SECONDS, TIMEOUT_SECONDS + len(chunk) * TIMEOUT_PER_SET_SECONDS)
        try:
            results += _collect(_evaluate(program, timeout), len(chunk), outputs)
        except CalculationError:
            results += [None] * len(chunk)
    return results


def run_batch(text: str, sets: list[dict[str, float]], outputs: list[str]) -> list[dict[str, float | None] | None]:
    """run_variations for complete input sets."""
    return run_variations(text, {}, sets, outputs)


def run_calculation(text: str, inputs: dict[str, float], outputs: list[str]) -> dict[str, float]:
    result = _collect(_evaluate(_prepare(text, inputs, [{}], outputs), TIMEOUT_SECONDS), 1, outputs)[0]
    if result is None:
        raise CalculationError(t('The product formula cannot be evaluated.'))
    for name, value in result.items():
        if value is None:
            raise CalculationError(t('The product formula gives no finite number for {name}.', name=name))
    return result
