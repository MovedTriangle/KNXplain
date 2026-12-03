"""BCU2 read evidence is independent of programming support."""


def for_definition(identifier):
    return (frozenset({'program_identity', 'tables', 'order_info', 'configuration'})
            if identifier in {'MV-0020', 'MV-0021', 'MV-0025'} else frozenset())
