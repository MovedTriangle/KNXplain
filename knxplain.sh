#!/usr/bin/env bash
# Starts KNXplain with the project list and shows the address of the web page.
# Without KNXPLAIN_PROJECT: no project is opened and no bus connection is made until you open a project.
# Port and host: KNXPLAIN_PORT and KNXPLAIN_HOST before knxplain.toml (template: knxplain.example.toml) before 127.0.0.1:5697.
# Ctrl+C stops the server.
set -euo pipefail

cd "$(dirname "$0")"
PYTHON=".venv/bin/python"

if [[ ! -x "$PYTHON" ]]; then
  echo "The Python environment (.venv) is missing. Please set it up first, then start again." >&2
  exit 1
fi
# The same order of settings as the server itself; a broken knxplain.toml stops here with its message.
read -r HOST PORT < <(PYTHONPATH=src "$PYTHON" -m knxplain.settings) || exit 2
URL="http://${HOST}:${PORT}"
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "A server is already running on port ${PORT}. KNXplain may already be started: ${URL}" >&2
  echo "A second server would occupy another tunnel on the gateway. Nothing was started." >&2
  exit 1
fi

unset KNXPLAIN_PROJECT
export KNXPLAIN_HOST="$HOST" KNXPLAIN_PORT="$PORT"
PYTHONPATH=src "$PYTHON" -m knxplain &
SERVER=$!
stop() { kill "$SERVER" 2>/dev/null || true; wait "$SERVER" 2>/dev/null || true; echo; echo "KNXplain has stopped. See you soon!"; }
trap stop INT TERM

for _ in $(seq 1 60); do
  if curl -sf -o /dev/null "${URL}/"; then
    cat <<EOF

  ✔  Welcome to KNXplain! The user interface is ready.

  ➜  Open in your browser:  ${URL}

     Choose or create a project there. Stop with Ctrl+C.

EOF
    wait "$SERVER"
    exit $?
  fi
  if ! kill -0 "$SERVER" 2>/dev/null; then
    echo "KNXplain could not start. The messages are shown above." >&2
    exit 1
  fi
  sleep 0.5
done
echo "KNXplain still does not respond at ${URL} after 30 seconds. The server keeps running, stop with Ctrl+C." >&2
wait "$SERVER"
