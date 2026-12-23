#!/usr/bin/env bash
# Run mutmut with fixed resource limits: at most MUTMUT_WORKERS forked mutants (default 4), lower CPU priority, and
# no system sleep while it runs. mutmut_nested.py adds the mutants of the web routes. tests/conftest.py ends a mutant above KNXPLAIN_MUTANT_MEMORY_MB (default 1536).
#
#   scripts/verification/run_mutmut.sh knxplain.downloads.plan knxplain.downloads.resources
#
# Each argument is a module, and the script adds ".*", or the full name of one mutant. Without arguments it runs
# every mutant of the configured source paths. It refuses to start while another mutmut run is active.
set -euo pipefail

cd "$(dirname "$0")/../.."
workers="${MUTMUT_WORKERS:-4}"

if pgrep -f "(bin/mutmut|mutmut_nested\.py) run" >/dev/null; then
    echo "Another mutmut run is active. Stop it first." >&2
    exit 1
fi

filters=()
for name in "$@"; do
    case "$name" in
        *__mutmut_*) filters+=("$name") ;;
        *) filters+=("${name}.*") ;;
    esac
done

started=$(date +%s)
nice -n 10 .venv/bin/python scripts/verification/mutmut_nested.py run --max-children "$workers" ${filters[@]+"${filters[@]}"} &
pid=$!
if command -v caffeinate >/dev/null; then
    caffeinate -i -w "$pid" &
fi
status=0
wait "$pid" || status=$?
echo "mutmut ended with exit code $status after $(( ($(date +%s) - started) / 60 )) min (workers: $workers)."
exit "$status"
