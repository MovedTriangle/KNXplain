"""Validate explicit connection sections before any exchange; never replay one."""
from knxplain.transport.apdu import check

LOCAL = {'LdCtrlProgressText', 'LdCtrlDelay', 'LdCtrlMapError'}


def validate_sections(operations, coupled=None):
    """`coupled` maps an LSM to the LSMs its LoadCompleted also completes when they were only unloaded
    (simulated BCU2, simulation.system2.coupled_lsms); without it every touched LSM must complete itself."""
    coupled = coupled or {}
    connected = False
    phases = {}
    explicit_reconnect = set()
    sections = 0
    for i, op in enumerate(operations):
        name = op['operation']; a = op.get('prepared_attributes', op['attributes'])
        if name == 'LdCtrlConnect':
            check(not connected, 'Connection opened twice')
            connected = True; sections += 1
        elif name in {'LdCtrlDisconnect', 'LdCtrlRestart'}:
            check(connected and all(state == 'loaded' for state in phases.values()),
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
    check(sections > 0 and any(o['operation']=='LdCtrlRestart' for o in operations), 'Incomplete completion protocol')
    return explicit_reconnect
