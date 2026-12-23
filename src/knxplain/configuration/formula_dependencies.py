"""Which inputs each output of a product formula reads, taken from the formula text (spec 2026-11-25).

Only for a plain list of assignments `NAME = expression;` (optionally with var/let/const) whose expressions use
names, numbers, operators, parentheses and a few pure functions. Every other formula returns None and the
derivation keeps finding dependencies by variation. The result is conservative: an output that mentions an input
counts as depending on it, an output that does not mention it cannot depend on it.
"""
import re
from functools import lru_cache

COMMENTS = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)
ASSIGNMENT = re.compile(r'(?:(?:var|let|const)\s+)?([A-Za-z_$][\w$]*)\s*=(?!=)(.*)', re.S)
NAME = re.compile(r'(?<![\w$.])[A-Za-z_$][\w$]*')
FORBIDDEN = re.compile(r'[{}\[\]"\'`]|(?<![=!<>])=(?!=)|<<=|>>=|\+\+|--|=>')
CONSTANTS = {'true', 'false', 'null', 'undefined', 'NaN', 'Infinity'}
FUNCTIONS = {'parseInt', 'parseFloat', 'Number', 'isNaN', 'isFinite'}
MATH = re.compile(r'\bMath\.(abs|ceil|floor|round|trunc|min|max|pow|sqrt|sign|log|exp)\s*\(')
KEYWORDS = {'if', 'else', 'for', 'while', 'do', 'function', 'return', 'switch', 'case', 'break', 'continue', 'new',
            'this', 'typeof', 'instanceof', 'in', 'of', 'delete', 'void', 'throw', 'try', 'catch', 'finally', 'with',
            'yield', 'await', 'class', 'var', 'let', 'const', 'Math'}
RESERVED = CONSTANTS | FUNCTIONS | KEYWORDS


def _reads(expression):
    """The names an expression reads, or None when it uses anything beyond the plain subset."""
    if FORBIDDEN.search(expression):
        return None
    expression = MATH.sub('(', expression)
    names = set()
    for match in NAME.finditer(expression):
        name, rest = match.group(), expression[match.end():].lstrip()
        if name in KEYWORDS or rest.startswith('.'):
            return None
        if rest.startswith('('):
            if name not in FUNCTIONS:
                return None
        elif name not in CONSTANTS:
            names.add(name)
    return names


class _Unsupported(Exception):
    pass


class _Parser:
    """Statements: `NAME = expression`, `if (condition) statement-or-block [else ...]`. Anything else is unsupported."""

    def __init__(self, text):
        self.text, self.pos = COMMENTS.sub('', text), 0
        if '\\' in self.text or not self.text.isascii():
            raise _Unsupported()

    def skip(self):
        while self.pos < len(self.text) and (self.text[self.pos].isspace() or self.text[self.pos] == ';'):
            self.pos += 1

    def keyword(self, word):
        self.skip()
        end = self.pos + len(word)
        if self.text.startswith(word, self.pos) and (
            end == len(self.text) or not (self.text[end].isalnum() or self.text[end] in '_$')
        ):
            self.pos = end
            return True
        return False

    def enclosed(self, opening, closing):
        """The text between a bracket pair at the current position."""
        self.skip()
        if not self.text.startswith(opening, self.pos):
            raise _Unsupported()
        depth, start = 0, self.pos
        for index in range(self.pos, len(self.text)):
            depth += {opening: 1, closing: -1}.get(self.text[index], 0)
            if depth == 0:
                self.pos = index + 1
                return self.text[start + 1:index]
        raise _Unsupported()

    def block(self, env, guard):
        while True:
            self.skip()
            if self.pos >= len(self.text) or self.text[self.pos] == '}':
                return
            self.statement(env, guard)

    def statement(self, env, guard):
        if self.keyword('if'):
            return self.condition(env, guard)
        self.skip()
        if self.text.startswith('{', self.pos):
            inner = _Parser(self.enclosed('{', '}'))
            inner.block(env, guard)
            if inner.pos < len(inner.text):
                raise _Unsupported()
            return
        end = min(
            (i for i in (self.text.find(';', self.pos), self.text.find('}', self.pos)) if i >= 0),
            default=len(self.text),
        )
        match = ASSIGNMENT.fullmatch(self.text[self.pos:end].strip())
        reads = _reads(match.group(2)) if match and match.group(1) not in RESERVED else None
        if reads is None:
            raise _Unsupported()
        self.pos = end
        env[match.group(1)] = frozenset(guard).union(*(env.get(name, {name}) for name in reads))

    def condition(self, env, guard):
        reads = _reads(self.enclosed('(', ')'))
        if reads is None:
            raise _Unsupported()
        inner_guard = frozenset(guard).union(*(env.get(name, {name}) for name in reads))
        taken, skipped = dict(env), dict(env)
        self.statement(taken, inner_guard)
        if self.keyword('else'):
            self.statement(skipped, inner_guard)
        for name in set(taken) | set(skipped):
            env[name] = (
                taken.get(name, {name})
                | skipped.get(name, {name})
                | (inner_guard if taken.get(name) != skipped.get(name) else frozenset())
            )


@lru_cache(maxsize=1024)
def _analyse(text):
    env = {}
    try:
        parser = _Parser(text)
        parser.block(env, frozenset())
    except _Unsupported:
        return None
    return env if parser.pos >= len(parser.text) else None


def dependencies(text: str) -> dict[str, set[str]] | None:
    """Output name to the input names it reads, through temporaries; None when the text is no plain assignment list."""
    known = _analyse(text) if isinstance(text, str) else None
    return None if known is None else {name: set(reads) for name, reads in known.items()}
