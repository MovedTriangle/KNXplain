"""cEMI server management is distinct from application management."""


def for_definition(identifier):
    return frozenset({'cemi_server_info'}) if identifier in {'MV-0310', 'MV-1310'} else frozenset()
