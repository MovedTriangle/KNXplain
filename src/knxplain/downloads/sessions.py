"""Validate explicit connection sections before any exchange; never replay one."""
from knxplain.transport.apdu import check

LOCAL = {'LdCtrlProgressText', 'LdCtrlDelay', 'LdCtrlMapError'}


def unload_only_lsms(operations):
    """LSMs the plan unloads and never loads or completes."""
    touched = {(op['operation'], int(op['attributes']['LsmIdx'])) for op in operations
               if op['operation'] in {'LdCtrlUnload', 'LdCtrlLoad', 'LdCtrlLoadCompleted'}}
    unloaded = {ref for name, ref in touched if name == 'LdCtrlUnload'}
    return frozenset(unloaded - {ref for name, ref in touched if name != 'LdCtrlUnload'})


def validate_sections(operations, coupled=None, unload_only=frozenset()):
    """`coupled` maps an LSM to the LSMs its LoadCompleted also completes when they were only unloaded
    (simulated BCU2, simulation.system2.coupled_lsms); without it every touched LSM must complete itself.
    `unload_only` names LSMs a first programming only unloads (ETS on the GVS 1.1.5): they may end unloaded."""
    coupled = coupled or {}

    def finished(ref, state):
        return state == 'loaded' or (state == 'unloaded' and ref in unload_only)
    connected = False
    phases = {}
    explicit_reconnect = set()
    for i, op in enumerate(operations):
        name = op['operation']; a = op.get('prepared_attributes', op['attributes'])
        if name == 'LdCtrlConnect':
            check(not connected, 'Connection opened twice')
            connected = True
        elif name in {'LdCtrlDisconnect', 'LdCtrlRestart'}:
            check(connected and all(finished(ref, state) for ref, state in phases.items()),
                  'Connection completion with unfinished load phases')
            connected = False
            if name == 'LdCtrlRestart':
                following = next((x['operation'] for x in operations[i+1:] if x['operation'] not in LOCAL), None)
                if following == 'LdCtrlConnect':
                    explicit_reconnect.add(op['index'])
                else:
                    # Existing terminal completion performs a checked reconnect.
                    check(following in {None, 'LdCtrlDisconnect'}, 'Restart lacks explicit reconnect')
                    connected = True
        elif name not in LOCAL:
            check(connected, 'Device operation outside connection section')
            if name in {'LdCtrlLoad', 'LdCtrlUnload', 'LdCtrlLoadCompleted'}:
                ref = int(a['LsmIdx'])
                phases[ref] = {'LdCtrlLoadCompleted': 'loaded', 'LdCtrlUnload': 'unloaded'}.get(name, 'loading')
                if name == 'LdCtrlLoadCompleted':
                    phases.update({t: 'loaded' for t in coupled.get(ref, ()) if phases.get(t) == 'unloaded'})
    # A restart needs an open connection (above), so it always follows a connect.
    check(any(o['operation']=='LdCtrlRestart' for o in operations), 'Incomplete completion protocol')
    return explicit_reconnect
