"""BCU1 has a run-control byte, not a property load-state machine."""
STATE_RESOURCE = 'ApplicationRunStatus'
MANAGEMENT_STYLE = None
PARAMETER_KINDS = frozenset({'absolute'})


def accepts_state(raw):
    # BCUs §3.1.10.2.1.2: UE (bit5) or serial PEI application (bit4).
    return len(raw) == 1 and bool(raw[0] & 0x30)
