"""Concrete BCU1 application and coupler procedures, separately verified."""
APPLICATIONS = {'MV-0010', 'MV-0011', 'MV-0012', 'MV-0013', 'MV-1011', 'MV-1012', 'MV-1013'}
COUPLERS = {'MV-0900', 'MV-0910', 'MV-0911', 'MV-0912', 'MV-091A'}
# serial_identity is only an upper bound: the catalog drops it where the mask file has no remote DeviceSerialNumber.
COUPLER_CAPABILITIES = frozenset({'filter_table', 'serial_identity', 'coupler_address'})


def for_definition(identifier):
    if identifier in APPLICATIONS:
        return frozenset({'program_identity', 'tables', 'configuration'})
    return COUPLER_CAPABILITIES if identifier in COUPLERS else frozenset()
