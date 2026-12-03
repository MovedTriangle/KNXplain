"""Worker process for product formulas, started by script_engine. One JSON request per stdin line, one reply per line.

V8 runs here with a hard heap limit (flags in argv[1]). Beyond it V8 aborts this process, never the server.
"""
import json
import platform
import sys

EXC_MASK_BREAKPOINT, EXC_MASK_CRASH, EXC_MASK_CORPSE_NOTIFY = 1 << 6, 1 << 10, 1 << 13
EXCEPTION_DEFAULT = 1
THREAD_STATE_NONE = {'arm64': 5, 'x86_64': 13}
MACH_PORT_NULL = 0


def stop_crash_reports():
    """The planned V8 abort is no crash: without this, macOS writes a crash report for every abort.
    Returns whether the reports are off; any failure leaves them on and changes nothing else."""
    flavor = THREAD_STATE_NONE.get(platform.machine())
    if sys.platform != 'darwin' or flavor is None:
        return False
    try:
        import ctypes
        libc = ctypes.CDLL(None)
        task = ctypes.c_uint.in_dll(libc, 'mach_task_self_')
        masks = EXC_MASK_BREAKPOINT | EXC_MASK_CRASH | EXC_MASK_CORPSE_NOTIFY
        return libc.task_set_exception_ports(task, masks, MACH_PORT_NULL, EXCEPTION_DEFAULT, flavor) == 0
    except (OSError, AttributeError, ValueError):
        return False


def main():
    stop_crash_reports()
    from py_mini_racer import DEFAULT_V8_FLAGS, MiniRacer, init_mini_racer
    init_mini_racer(flags=[*DEFAULT_V8_FLAGS, *json.loads(sys.argv[1])], ignore_duplicate_init=True)
    for line in sys.stdin:
        request = json.loads(line)
        context = MiniRacer()
        try:
            reply = {'result': context.eval(request['program'], timeout_sec=request['timeout'],
                                            max_memory=request['max_memory'])}
        except Exception as error:
            reply = {'error': type(error).__name__}
        finally:
            context.close()
        sys.stdout.write(json.dumps({**reply, 'id': request.get('id')}) + '\n')
        sys.stdout.flush()


if __name__ == '__main__':
    main()
