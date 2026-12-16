#!/bin/bash
# Inside the container: start the sink, run the agent with one tool and one setting (it flushes every
# exporter before it exits), then give the sink a moment to finish writing.
set -u
: "${3:?usage: run_one.sh TOOL SETTING RUN_NAME}"
TOOL=$1 CFG=$2 OUT=/w/results/raw/$3
rm -rf "$OUT"; mkdir -p "$OUT"
/venv/sink/bin/python sink.py "$OUT" > "$OUT/sink.log" 2>&1 &
for i in $(seq 100); do [ -f "$OUT/sink.ready" ] && break; sleep 0.1; done
env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/root \
  SSL_CERT_FILE="$SSL_CERT_FILE" REQUESTS_CA_BUNDLE="$REQUESTS_CA_BUNDLE" \
  OPENAI_API_KEY=sk-test-not-a-real-key \
  timeout 120 "/venv/$TOOL/bin/python" agent_run.py "$TOOL" "$CFG" > "$OUT/agent.log" 2>&1
echo "exit $?" >> "$OUT/agent.log"
sleep 3
rm -f "$OUT/sink.ready"
[ -s "$OUT/sink.log" ] || rm -f "$OUT/sink.log"
