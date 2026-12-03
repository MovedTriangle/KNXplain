"""Only a live descriptor selects a System 300 table procedure."""


def for_definition(identifier):
    return (frozenset({'program_identity', 'tables', 'order_info', 'configuration'})
            if identifier in {'MV-0300-01000000000000000000', 'MV-0300-01000001000000000000'}
            else frozenset({'management_descriptor'}) if identifier == 'MV-0300' else frozenset())
