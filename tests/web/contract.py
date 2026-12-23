"""The API contract of the web frontend (`web/static/api-contract.json`) and the check of a value against a shape.

`problems` follows the rules of `Api.validateShape` in `static/api.js`: extra fields are allowed, and `?` marks a
primitive value that can be absent or null.
"""
import json
from pathlib import Path

import knxplain.web

STATIC = Path(knxplain.web.__file__).parent / 'static'
CONTRACT = json.loads((STATIC / 'api-contract.json').read_text(encoding='utf-8'))
ENDPOINTS = CONTRACT['endpoints']


def _kind(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, (int, float)):
        return 'number'
    return {str: 'string', list: 'array', dict: 'object'}[type(value)]


def _primitive(shape, value, path):
    base = shape.removesuffix('?')
    if value is None:
        return [] if shape.endswith('?') else [f'{path}: {base} is missing']
    return [] if base in ('any', _kind(value)) else [f'{path}: {_kind(value)} instead of {base}']


def _object(fields, value, path):
    if not isinstance(value, dict):
        return [f'{path}: {_kind(value)} instead of object']
    found = []
    for name, shape in fields.items():
        if name in value:
            found += problems(shape, value[name], f'{path}.{name}')
        elif not (isinstance(shape, str) and shape.endswith('?')):
            found.append(f'{path}.{name}: missing')
    return found


def problems(shape, value, path='$'):
    """Every place where `value` does not fit `shape`; empty if it fits."""
    if isinstance(shape, str):
        return _primitive(shape, value, path)
    if 'object' in shape:
        return _object(shape['object'], value, path)
    if 'array' in shape:
        if not isinstance(value, list):
            return [f'{path}: {_kind(value)} instead of array']
        return [p for i, item in enumerate(value) for p in problems(shape['array'], item, f'{path}[{i}]')]
    if 'enum' in shape:
        known = not isinstance(value, (list, dict, type(None))) and (shape.get('open') or value in shape['enum'])
        return [] if known else [f'{path}: value {value!r} is not allowed']
    same = type(value) is type(shape['const']) and value == shape['const']
    return [] if same else [f'{path}: must be {shape["const"]!r}']


def assert_as_contracted(response, name):
    """The status code and the body of a real answer fit the entry `name`."""
    entry = ENDPOINTS[name]
    assert response.status_code == entry['status'], f'{name}: {response.status_code} {response.text[:300]}'
    if entry.get('content_type'):
        assert response.headers['content-type'] == entry['content_type'] and response.content, name
    elif entry['response'] is None:
        assert response.content == b'', name
    else:
        assert problems(entry['response'], response.json()) == [], name
