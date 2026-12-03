"""Separate read scope for TP/PL/RF/IP and the TP/RF coupler."""


def for_definition(identifier):
    if identifier == 'MV-2920':
        return frozenset({'filter_table', 'order_info'})
    return (frozenset({'program_identity', 'tables', 'order_info', 'configuration'})
            if identifier in {'MV-07B0', 'MV-17B0', 'MV-27B0', 'MV-57B0'} else frozenset())
