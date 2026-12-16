"""Count which made-up customer values left the app, per tool, setting and destination.

Reads results/raw/<tool>-<setting>-r<rep>/requests.jsonl, written by the sink. The 2 model
calls in each run are left out, because they have to carry the conversation. Everything
else is trace data.

Usage: python analyze.py [RAW_DIR]   (default: results/raw)
"""
import base64
import collections
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import workload  # noqa: E402

KEYS = list(workload.C)
SHORT = {"name": "name", "email": "email", "phone": "phone", "address": "addr"}
N = len(KEYS)


def dest(rec):
    h, p, path = rec["host"], rec["port"], rec["path"]
    if h == "api.openai.com":
        return "OpenAI traces" if "/traces" in path else f"OpenAI {path}"
    if "langfuse" in h:
        return "Langfuse Cloud"
    if "smith.langchain" in h:
        return "LangSmith"
    if "pydantic.dev" in h:
        return "Logfire"
    if "sentry.io" in h:
        return "Sentry"
    if "grafana.net" in h:
        return "Grafana Cloud"
    if p in (4317, 6006):
        return "Phoenix (local)"
    if "datadoghq" in h:
        return "Datadog (cloud)"
    if p == 8126:
        return "Datadog Agent"
    if p == 4318:
        return "OTLP collector"
    return f"{h}:{p}"


def cell(v):
    found = [SHORT[k] for k in KEYS if k in v["found"]]
    return f"{len(found)} of {N}" + (f" ({', '.join(found)})" if 0 < len(found) < N else "")


def main(raw):
    rows = {}
    for f in sorted(glob.glob(os.path.join(raw, "*", "requests.jsonl"))):
        run = os.path.basename(os.path.dirname(f))
        tool, cfg, rep = run.rsplit("-", 2)
        per = collections.defaultdict(lambda: {"n": 0, "bytes": 0, "found": set()})
        with open(f) as fh:
            lines = fh.readlines()
        for line in lines:
            r = json.loads(line)
            if r["kind"] == "model":
                continue
            body = base64.b64decode(r["body_b64"])
            d = per[dest(r)]
            d["n"] += 1
            d["bytes"] += len(body)
            for k in KEYS:
                if workload.C[k].encode() in body:
                    d["found"].add(k)
        with open(os.path.join(os.path.dirname(f), "agent.log")) as fh:
            log = fh.read()
        rows[(tool, cfg, rep)] = (per, log.strip().splitlines()[-1] if log.strip() else "")

    if not rows:
        sys.exit(f"no runs found in {raw}")
    print(
        f"{'tool':10} {'setting':8} {'rep':3} {'destination':16} {'reqs':>4} {'KB':>6} "
        f"{'found':>5}  which"
    )
    for (tool, cfg, rep), (per, ex) in rows.items():
        if not per:
            print(
                f"{tool:10} {cfg:8} {rep:3} {'(nothing sent)':16} {'':>4} {'':>6} {'':>5}  [{ex}]"
            )
        for dname, d in sorted(per.items()):
            which = " ".join(SHORT[k] for k in KEYS if k in d["found"])
            print(
                f"{tool:10} {cfg:8} {rep:3} {dname:16} {d['n']:4d} {d['bytes'] / 1024:6.1f} "
                f"{len(d['found']):2d}/{len(KEYS)}  {which}  [{ex}]"
            )
    # The repeats should agree exactly. Say so if they don't.
    by = collections.defaultdict(set)
    for (tool, cfg, rep), (per, _) in rows.items():
        by[(tool, cfg)].add(tuple(sorted((k, tuple(sorted(v["found"]))) for k, v in per.items())))
    odd = [k for k, v in by.items() if len(v) > 1]
    print("\nrepeats agree:", "all" if not odd else f"NO for {odd}")

    # One line per tool and setting: the customer values that reached each destination.
    # The Datadog Agent on localhost:8126 got only /info checks and ddtrace usage pings, so
    # it is left out (a test checks that it got none of the values). The repeats agree
    # (checked above), so the summary reads the first one.
    print("\n| Tool | Setting | Tool's own destination | OpenAI Agents SDK exporter |")
    print("|---|---|---|---|")
    order = {}
    for tool, cfg, _ in rows:
        order.setdefault((tool, cfg), None)
    for tool, cfg in order:
        first = sorted(r for t, c, r in rows if (t, c) == (tool, cfg))[0]
        per = rows[(tool, cfg, first)][0]
        own = [(k, v) for k, v in per.items() if k not in ("OpenAI traces", "Datadog Agent")]
        own_txt = "; ".join(f"{k}: {cell(v)}" for k, v in own) or "none"
        oai = per.get("OpenAI traces")
        print(
            f"| {tool} | {cfg} | {own_txt if tool != 'openai' else '-'} | "
            f"{cell(oai) if oai else 'not sent'} |"
        )


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] in ("-h", "--help"):
        print(__doc__.strip())
        sys.exit(0)
    here = os.path.dirname(__file__)
    main(args[0] if args else os.path.join(here, "..", "results", "raw"))
