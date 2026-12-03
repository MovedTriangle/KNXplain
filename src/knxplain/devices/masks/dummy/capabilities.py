"""Dummy descriptor requires no subsequent request."""


def for_definition(identifier):
    return frozenset({'dummy'}) if identifier == 'MV-0001' else frozenset()
