"""System 7 interpretation rules; no System B fallback."""


def property_count(raw, limit, index, pid):
    return int.from_bytes(raw, 'big'), 'big'


def identity_object_type(index):
    return {3: 3}.get(index)
