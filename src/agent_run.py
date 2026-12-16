"""Run the test agent once with one tracing tool set up the way its docs show.

Usage: python agent_run.py TOOL SETTING   (one of the pairs in runs.txt)
  default  the documented setup, nothing else
  off      the tool's switch for not recording message and tool content. Langfuse uses
           OpenInference's switch. Logfire and Datadog use the Agents SDK's
           OPENAI_AGENTS_TRACE_INCLUDE_SENSITIVE_DATA=false.
  both     the tool's switch (Datadog: blank) plus the Agents SDK setting
  blank    Datadog only: a span processor that empties input and output message content
  mask     the tool's redaction hook, given the pattern mask in workload.py. Grafana uses
           its built-in secret sanitizer.

Every key below is a made-up test value. The container has no network, and the vendor
hostnames resolve to the local sink.
"""
import asyncio
import os
import sys

import workload

FAKE = {
    "LANGFUSE_PUBLIC_KEY": "pk-lf-test-0000", "LANGFUSE_SECRET_KEY": "sk-lf-test-0000",
    "LANGSMITH_API_KEY": "lsv2_pt_test0000", "LANGSMITH_TRACING": "true",
    "LOGFIRE_TOKEN": "pylf_v1_us_test0000000000000000000000000000000000",
    "AGENTO11Y_ENDPOINT": "https://agento11y-prod-us-east-0.grafana.net",
    "AGENTO11Y_PROTOCOL": "http", "AGENTO11Y_AUTH_MODE": "basic",
    "AGENTO11Y_AUTH_TENANT_ID": "100000", "AGENTO11Y_AUTH_TOKEN": "glc_test0000",
    "DD_SERVICE": "support-agent", "DD_LLMOBS_ML_APP": "support-agent",
}
SDK_SETTING = "OPENAI_AGENTS_TRACE_INCLUDE_SENSITIVE_DATA"


def parse_args(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "runs.txt")) as f:
        pairs = {tuple(line.split()) for line in f if line.strip()}
    if len(argv) != 3 or tuple(argv[1:]) not in pairs:
        sys.exit("usage: agent_run.py TOOL SETTING (one of the pairs in runs.txt)")
    return argv[1], argv[2]


def setup(tool, cfg):
    """Returns (run kwargs, flush function)."""
    env = os.environ
    if tool == "openai":
        if cfg == "off":
            env[SDK_SETTING] = "false"
        from agents.tracing import get_trace_provider
        return {}, lambda: get_trace_provider().force_flush()

    if tool == "langfuse":
        env.update({k: FAKE[k] for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")})
        if cfg == "off":  # Langfuse documents no switch, so use OpenInference's own
            env.update(OPENINFERENCE_HIDE_INPUTS="true", OPENINFERENCE_HIDE_OUTPUTS="true")
        from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor
        OpenAIAgentsInstrumentor().instrument()
        from langfuse import Langfuse, get_client
        if cfg == "mask":
            # The legacy `mask` skips third-party spans. mask_otel_spans covers them.
            Langfuse(mask_otel_spans=_langfuse_mask_spans)
        lf = get_client()
        return {}, _chain(lf.flush, _agents_flush)

    if tool == "langsmith":
        env.update({k: FAKE[k] for k in ("LANGSMITH_API_KEY", "LANGSMITH_TRACING")})
        if cfg == "off":
            env.update(LANGSMITH_HIDE_INPUTS="true", LANGSMITH_HIDE_OUTPUTS="true")
        from agents import set_trace_processors
        from langsmith import Client
        from langsmith.integrations.openai_agents_sdk import OpenAIAgentsTracingProcessor
        if cfg == "mask":
            client = Client(hide_inputs=workload.mask, hide_outputs=workload.mask)
        else:
            client = Client()
        set_trace_processors([OpenAIAgentsTracingProcessor(client=client)])
        return {}, _chain(client.flush, _agents_flush)

    if tool == "phoenix":
        if cfg == "off":
            env.update(OPENINFERENCE_HIDE_INPUTS="true", OPENINFERENCE_HIDE_OUTPUTS="true")
        from phoenix.otel import register
        tp = register(project_name="support-agent", auto_instrument=True)
        return {}, _chain(tp.force_flush, _agents_flush)

    if tool == "logfire":
        env["LOGFIRE_TOKEN"] = FAKE["LOGFIRE_TOKEN"]
        if cfg == "off":  # Logfire documents no switch here, so use the Agents SDK's own
            env[SDK_SETTING] = "false"
        import logfire
        kw = {}
        if cfg == "mask":
            # The callback gets a StringValue, whose text is in .value.
            kw["scrubbing"] = logfire.ScrubbingOptions(
                transform_string=lambda sv: workload.mask_text(getattr(sv, "value", sv))
            )
        logfire.configure(service_name="support-agent", **kw)
        logfire.instrument_openai_agents()
        return {}, _chain(logfire.force_flush, _agents_flush)

    if tool == "datadog":
        if cfg in ("off", "both"):  # Datadog documents no content switch
            env[SDK_SETTING] = "false"
        from ddtrace.llmobs import LLMObs
        kw = {}
        if cfg == "mask":
            kw["span_processor"] = _datadog_mask
        if cfg in ("blank", "both"):
            kw["span_processor"] = _datadog_blank
        LLMObs.enable(
            ml_app="support-agent", api_key="0" * 32, site="datadoghq.com",
            agentless_enabled=True, **kw
        )
        return {}, _chain(LLMObs.flush, _agents_flush)

    if tool == "sentry":
        import sentry_sdk
        kw = {}
        if cfg in ("off", "both"):
            kw["data_collection"] = {"gen_ai": {"inputs": False, "outputs": False}}
        if cfg == "both":
            env[SDK_SETTING] = "false"
        if cfg == "mask":
            # Sentry 3.x streams spans and removed before_send_transaction, so the span
            # hook is before_send_span.
            kw["before_send_span"] = _sentry_mask
        sentry_sdk.init(
            dsn="https://abc0000@o0.ingest.sentry.io/0", traces_sample_rate=1.0, **kw
        )
        return {}, _chain(lambda: sentry_sdk.flush(timeout=10), _agents_flush)

    if tool == "grafana":
        env.update({k: v for k, v in FAKE.items() if k.startswith("AGENTO11Y_")})
        if cfg in ("off", "both"):
            env["AGENTO11Y_CONTENT_CAPTURE_MODE"] = "metadata_only"
        if cfg == "both":
            env[SDK_SETTING] = "false"
        from agento11y import Client, ClientConfig
        from agento11y_openai_agents import with_agento11y_openai_agents_hooks
        if cfg == "mask":
            from agento11y import create_secret_redaction_sanitizer
            client = Client(
                ClientConfig(generation_sanitizer=create_secret_redaction_sanitizer())
            )
        else:
            client = Client()
        hooks = with_agento11y_openai_agents_hooks(
            None, client=client, provider_resolver="auto"
        )["hooks"]
        return {"hooks": hooks}, _chain(client.flush, client.shutdown, _agents_flush)

    raise SystemExit(f"unknown tool {tool}")


def _datadog_mask(span):
    """Masks every input and output message."""
    for m in list(span.input or []) + list(span.output or []):
        if isinstance(m, dict):
            m.update(workload.mask(dict(m)))
    return span


KEEP = ("role", "name", "type", "id", "tool_id")


def _empty(o):
    if isinstance(o, dict):
        return {k: (v if k in KEEP else _empty(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [_empty(x) for x in o]
    return "" if isinstance(o, str) else o


def _datadog_blank(span):
    """Empties the content of every input and output message.

    The tool result goes out inside the next model call's input, so outputs alone are not
    enough.
    """
    for m in list(span.input or []) + list(span.output or []):
        if isinstance(m, dict):
            m.update(_empty(dict(m)))
    return span


def _sentry_mask(span, hint):
    attrs = span.get("attributes") or {}
    for k, v in list(attrs.items()):
        attrs[k] = workload.mask(v)
    return span


def _langfuse_mask_spans(*, params):
    from langfuse.types import MaskOtelSpansResult, OtelSpanPatch
    patches = {}
    for ident, span in params.spans.items():
        sets = {}
        for k, v in span.attributes.items():
            if isinstance(v, str) and workload.mask_text(v) != v:
                sets[k] = workload.mask_text(v)
            elif isinstance(v, (list, tuple)) and v and all(isinstance(x, str) for x in v):
                mv = [workload.mask_text(x) for x in v]
                if mv != list(v):
                    sets[k] = mv
        if sets:
            patches[ident] = OtelSpanPatch(set_attributes=sets)
    return MaskOtelSpansResult(span_patches=patches)


def _agents_flush():
    from agents.tracing import get_trace_provider
    get_trace_provider().force_flush()


def _chain(*fns):
    def f():
        for fn in fns:
            try:
                fn()
            except Exception as e:
                name = getattr(fn, "__name__", fn)
                print(f"flush error in {name}: {type(e).__name__}: {e}")
    return f


async def main(tool, cfg):
    run_kw, flush = setup(tool, cfg)
    from agents import Runner
    result = await Runner.run(
        workload.build_agent(), workload.USER_MSG, context=workload.SIGNED_IN, **run_kw
    )
    ok = workload.C["address"] in str(result.final_output)
    # The scripted model replies the same either way, so check that the tool really
    # returned the database row.
    got_row = any(
        workload.C["email"] in str(getattr(i, "output", "")) for i in result.new_items
    )
    flush()
    print("tool returned the record" if got_row else "TOOL RESULT MISSING")
    print("agent reply ok" if ok else f"agent reply WRONG: {result.final_output!r}")
    if not (got_row and ok):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main(*parse_args(sys.argv)))
