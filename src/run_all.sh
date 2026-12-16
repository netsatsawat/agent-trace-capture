#!/bin/bash
# On the host: every tool and setting in runs.txt, 3 repeats, each in a fresh container with no network.
set -u
cd "$(dirname "$0")/.."
HA=()
while read -r h; do HA+=(--add-host "$h:127.0.0.1"); done < src/hosts.txt
for rep in 1 2 3; do
  while read -r tool cfg; do
    [ -n "$tool" ] || continue
    docker run --rm --network none "${HA[@]}" \
      -v "$PWD/src:/w/src:ro" -v "$PWD/results:/w/results" agent-trace-capture:1 \
      bash run_one.sh "$tool" "$cfg" "$tool-$cfg-r$rep" < /dev/null
    echo "$tool $cfg r$rep: $(tail -1 "results/raw/$tool-$cfg-r$rep/agent.log")"
  done < src/runs.txt
done
docker run --rm --network none agent-trace-capture:1 cat /build/freeze.txt > results/versions.txt
