"""Check the committed results against the raw captures in results/raw/.

Runs offline with the standard library only.
"""
import base64
import gzip
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
RAW = os.path.join(ROOT, "results", "raw")
sys.path.insert(0, os.path.join(ROOT, "src"))
import sink  # noqa: E402
import workload  # noqa: E402

NAMES = {
    "OpenAI Agents SDK": "openai", "Langfuse": "langfuse", "LangSmith": "langsmith",
    "Phoenix": "phoenix", "Logfire": "logfire", "Datadog": "datadog", "Sentry": "sentry",
    "Grafana": "grafana",
}


def read(*parts):
    with open(os.path.join(ROOT, *parts)) as f:
        return f.read()


def setups():
    return [tuple(line.split()) for line in read("src", "runs.txt").splitlines() if line.strip()]


def runs():
    return sorted(d for d in os.listdir(RAW) if os.path.isdir(os.path.join(RAW, d)))


def requests(run):
    with open(os.path.join(RAW, run, "requests.jsonl")) as f:
        for line in f:
            r = json.loads(line)
            body = base64.b64decode(r["body_b64"]) if r.get("body_b64") else b""
            r["body"] = body.decode("utf-8", "replace")
            yield r


def cell(text):
    """'Sentry: 2 of 4 (name, addr)' -> (2, {'name', 'addr'}), 'not sent' -> 'not sent',
    '-' -> None."""
    text = text.strip()
    if text in ("", "-", "(this is the tool)"):
        return None
    if text.startswith("not sent"):
        return "not sent"
    n = int(re.search(r"(\d) of 4", text).group(1))
    found = re.search(r"\(([^)]*)\)\s*$", text)
    names = set()
    if found:
        names = {x.strip().replace("address", "addr") for x in found.group(1).split(",")}
    return n, names


def run_py(*args):
    return subprocess.run(
        [sys.executable, *args], capture_output=True, text=True
    )


class TestResults(unittest.TestCase):
    def test_analysis_reproduces(self):
        out = run_py(os.path.join(ROOT, "src", "analyze.py"), RAW)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, read("results", "analysis.txt"))

    def test_every_run_finished(self):
        want = sorted(f"{tool}-{cfg}-r{rep}" for tool, cfg in setups() for rep in (1, 2, 3))
        self.assertEqual(runs(), want)
        for run in runs():
            log = read("results", "raw", run, "agent.log").strip().splitlines()
            self.assertEqual(
                log[-3:], ["tool returned the record", "agent reply ok", "exit 0"], run
            )
        run_log = read("results", "run_all.log")
        self.assertEqual(len(re.findall(r": exit 0$", run_log, re.M)), len(want))

    def test_datadog_agent_got_no_values(self):
        # analyze.py leaves the local Datadog Agent out of the summary table, so check it here.
        lines = [
            line for line in read("results", "analysis.txt").splitlines()
            if " Datadog Agent " in line
        ]
        self.assertEqual(len(lines), 3 * sum(1 for tool, _ in setups() if tool == "datadog"))
        for line in lines:
            self.assertIn(" 0/4 ", line)

    def test_unknown_setup_is_refused(self):
        out = run_py(os.path.join(ROOT, "src", "agent_run.py"), "phoenix", "mask")
        self.assertEqual(out.returncode, 1)
        self.assertIn("usage:", out.stderr)

    def test_empty_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as empty:
            out = run_py(os.path.join(ROOT, "src", "analyze.py"), empty)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no runs found", out.stderr)

    def test_repeats_agree(self):
        self.assertIn("repeats agree: all", read("results", "analysis.txt"))

    def test_results_table_matches_analysis(self):
        analysis = {}
        for line in read("results", "analysis.txt").splitlines():
            parts = [p.strip() for p in line.strip("|").split("|")]
            if line.startswith("| ") and len(parts) == 4 and parts[0] in NAMES.values():
                analysis[(parts[0], parts[1])] = (
                    cell(parts[2].split(": ", 1)[-1]), cell(parts[3])
                )
        written, tool = {}, None
        results = read("results", "results-2026-12-17.md")
        table = results.split("| Tool | Setting |", 1)[1].split("\n\n", 1)[0]
        for line in table.splitlines()[2:]:
            parts = [p.strip() for p in line.strip("|").split("|")]
            tool = NAMES[parts[0]] if parts[0] else tool
            own = parts[2].split(": ", 1)[-1] if ": " in parts[2] else parts[2]
            written[(tool, parts[1].split()[0])] = (cell(own), cell(parts[3]))
        self.assertEqual(len(analysis), len(setups()))
        self.assertEqual(written, analysis)

    def test_run_context_never_reaches_the_model(self):
        # The customer ID reaches the model only inside the tool result (her database row),
        # never from the run context: a model call with no tool output in it never carries
        # the ID.
        checked = 0
        for run in runs():
            for r in requests(run):
                if r["kind"] == "model" and "function_call_output" not in r["body"]:
                    self.assertNotIn(workload.SIGNED_IN["customer_id"], r["body"], run)
                    checked += 1
        self.assertEqual(checked, len(runs()))

    def test_mask_misses_name_and_address(self):
        # The headline mask result rests on this: the pattern mask replaces the email and
        # phone number and has no rule that touches the name or the street address.
        row = workload.mask_text(json.dumps(workload.lookup(workload.SIGNED_IN["customer_id"])))
        self.assertIn("[EMAIL]", row)
        self.assertIn("[PHONE]", row)
        self.assertNotIn(workload.C["email"], row)
        self.assertNotIn(workload.C["phone"], row)
        self.assertIn(workload.C["name"], row)
        self.assertIn(workload.C["address"], row)

    def test_sink_decodes_bodies(self):
        self.assertEqual(sink.decode(gzip.compress(b"maria"), "gzip"), b"maria")
        self.assertEqual(sink.decode(zlib.compress(b"maria"), "deflate"), b"maria")
        self.assertEqual(sink.decode(gzip.compress(b"maria"), None), b"maria")
        broken = sink.decode(b"not gzip", "gzip")
        self.assertTrue(broken.startswith(b"not gzip"))
        self.assertIn(b"[sink: could not decode gzip", broken)

    def test_user_message_holds_no_detail(self):
        for value in workload.C.values():
            self.assertNotIn(value, workload.USER_MSG)

    def test_customer_is_made_up(self):
        self.assertRegex(workload.C["phone"], r"55501\d\d$")
        self.assertTrue(workload.C["email"].endswith("@example.com"))

    def test_hosts_lists_match(self):
        self.assertEqual(read("src", "hosts.txt"), read("docker", "hosts.txt"))


if __name__ == "__main__":
    unittest.main()
