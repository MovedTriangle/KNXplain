"""Shared test setup: a memory guard for mutation runs.

Some mutants turn a loop into an endless one that appends to a list. mutmut stops a mutant only by its CPU time
limit, and a process that waits on swap uses no CPU time. One such mutant grew by about 270 MB per second and
filled the memory of the machine. In every process that mutmut forks for a mutant, a thread checks the peak
resident memory every 100 ms. Above the limit it ends the process with exit code 36, which mutmut counts as a
timeout (`mutmut/stats.py`), the same as its CPU limit. Normal test runs never fork with mutmut loaded, so the
guard stays off for them. The limit in MB can be changed with the variable `KNXPLAIN_MUTANT_MEMORY_MB`.

mutmut shows a CPU stop and a memory stop both as "timeout". The guard writes each mutant that it stops to
`memory-guard.log` in the working folder of the run (`mutants/` for mutmut).
"""
import os
import resource
import sys
import threading
import time

MEMORY_LIMIT_MB = int(os.environ.get('KNXPLAIN_MUTANT_MEMORY_MB', '1536'))
CHECK_SECONDS = 0.1
MEMORY_EXIT_CODE = 36
GUARD_LOG = 'memory-guard.log'


def _peak_megabytes():
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == 'darwin' else peak / 1024


def _record_stop(peak):
    mutant = os.environ.get('MUTANT_UNDER_TEST', '?')
    try:
        with open(GUARD_LOG, 'a', encoding='utf-8') as log:
            log.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")} {mutant} {peak:.0f} MB\n')
    except OSError:
        pass


def _watch():
    while True:
        peak = _peak_megabytes()
        if peak > MEMORY_LIMIT_MB:
            _record_stop(peak)
            os._exit(MEMORY_EXIT_CODE)
        time.sleep(CHECK_SECONDS)


def _guard_forked_mutant():
    if 'mutmut' in sys.modules:
        threading.Thread(target=_watch, name='mutant-memory-guard', daemon=True).start()


os.register_at_fork(after_in_child=_guard_forked_mutant)
