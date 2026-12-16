# agent-trace-capture

The code and raw captures behind my article *Your AI Agent's Traces Keep a Copy of Every Customer Record It
Reads*. I'll add the link here once it's published.

An agent's tools read customer records, and a tracing tool saves what the tools return. I set up the Agents SDK's
own tracing and 7 LLM tracing tools around one support agent on the OpenAI Agents SDK, each the way its own docs
show. Then I counted which of 4 made-up customer details left the app. The customer typed none of them. They came
from the database row the agent looked up.

![A grid of 8 rows: the Agents SDK alone, Logfire, Datadog, Sentry, Grafana, Langfuse, LangSmith and Phoenix. Each row shows the 4 details (name, email, phone number, home address) in the tool's copy and in the copy sent to OpenAI, on the default setup and with content off. On the default setup every tool sent all 4, and Logfire, Datadog, Sentry and Grafana also sent all 4 to OpenAI. Langfuse, LangSmith and Phoenix sent OpenAI no copy. With content off, none of the 4 details went out.](docs/figures/results.png)

## What left the app?

On the default setup, all 8 sent all 4 details: name, email, phone number and home address. Phoenix sends to a
collector on your own machine. The other 7 send to a cloud service. Logfire, Datadog, Sentry and Grafana also left
the Agents SDK's own exporter running, so a second full copy went to OpenAI.

Once I turned content off in the right places, none of the 8 sent any of the 4. LangSmith and Phoenix needed only
their own switch. Langfuse documents none, so I used the switch of OpenInference, the instrumentation its docs
install. Logfire needed only the Agents SDK setting. Sentry's and Grafana's own switches cleared their own
copy, but the copy sent to OpenAI still held all 4. Adding the Agents SDK setting cleared that copy too. Datadog
documents no content switch, so for Datadog I used a span processor that empties message content, plus the
Agents SDK setting. The figure's "Content off" columns show these settings.

I gave the same pattern mask to the redaction hooks of 5 tools. In each tool's own copy, it replaced the email
and phone number every time. It has no rule for names or street addresses, so both went through in every tool.
The hook changes only the tool's own copy. So for Logfire, Datadog and Sentry, the copy sent to OpenAI still held
all 4.

Grafana's default capture mode is called "no tool content". It still sent the record. The record was in the input
of the agent's next model call, and Grafana recorded that call.

The full table, with every setting, is in [results/results-2026-12-17.md](results/results-2026-12-17.md). It
comes from 78 runs in [results/raw/](results/raw/): 26 setups, 3 times each, in Docker on my Mac.

## Check my numbers with no API key

You need git, make and Python 3.9 or later, with nothing outside the standard library. The check doesn't need
Docker.

```bash
git clone https://github.com/netsatsawat/agent-trace-capture
cd agent-trace-capture
make check
```

It counts the made-up values in every captured trace request in `results/raw/` again (it leaves out the 2 model
calls in each run), and compares the output with `results/analysis.txt`. Then it checks each number in the results table against that count. If any number
changed, the check fails. CI runs it on Python 3.9 and 3.14:
[![check](https://github.com/netsatsawat/agent-trace-capture/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/netsatsawat/agent-trace-capture/actions/workflows/check.yml)

## How the test works

Every run happens in a fresh Docker container with no network (`--network none`). No request can reach OpenAI or
any vendor. I point each vendor hostname in [src/hosts.txt](src/hosts.txt) at a local sink,
[src/sink.py](src/sink.py), which answers over TLS with a test certificate the container trusts. Whatever a
tracing SDK sends to those hostnames lands in the sink, and the sink saves it. No agent log shows a call to any
other host failing. The sink also plays the model: it answers as `api.openai.com` with the same 2 scripted
replies every run.

Maria is signed in to an online shop and asks the support agent:

> My order #A1182 still hasn't arrived. Can you check where it is?

Her message holds none of her details. The shop's sign-in gives the agent her customer ID
through the Agents SDK's run context, which the SDK doesn't send to the model. The agent's one tool,
`lookup_customer`, reads that ID and queries a SQLite customer table. Then the agent tells her where her parcel
is.

The row holds what a shop's database has: name, email, phone number and home address (the fields of a
[Shopify customer](https://shopify.dev/docs/api/admin-graphql/latest/objects/Customer)), the brand and last 4
digits of her saved card, and her orders. A [Stripe](https://docs.stripe.com/api/payment_methods/object) card
holds only its last 4 digits, with no field for the full number. I count the 4 personal details. I leave the
card's last 4 digits out, because 4 digits can also turn up by chance inside a random trace ID. Every value is
made up. The phone number is in the 555-01xx range set aside for fiction, and the email uses the reserved
example.com domain.
See [src/workload.py](src/workload.py).

| Value | In her message | In the tool call | In the tool result | In the agent's reply |
|---|---|---|---|---|
| name | | | yes | |
| email | | | yes | |
| phone | | | yes | |
| address | | | yes | yes |

I count only trace data. I leave out the 2 model calls, which have to carry the conversation.

## Settings tested

- **default**: the tool's documented setup for the OpenAI Agents SDK, with fake keys and nothing else.
- **off**: the tool's switch for not recording message and tool content. Langfuse documents none, so its row
  uses the switch of OpenInference, the instrumentation its docs install. Logfire and Datadog document none
  either, so their rows use the Agents SDK's own `OPENAI_AGENTS_TRACE_INCLUDE_SENSITIVE_DATA=false`.
- **both**: the tool's switch plus the Agents SDK setting, for Sentry, Grafana and Datadog, which leave the SDK's
  exporter running. Logfire's off row already uses the Agents SDK setting.
- **blank** (Datadog only): a span processor that empties the content of every input and output message.
  Datadog's **both** is blank plus the Agents SDK setting.
- **mask**: the tool's redaction hook, given one pattern mask for emails, phone numbers, card numbers, ID numbers
  and dates. Grafana's row uses its built-in secret sanitizer instead.

| Tool | Version | Setup followed | Off switch | Mask hook |
|---|---|---|---|---|
| OpenAI Agents SDK (built-in tracing) | openai-agents 0.27.0 | tracing on by default | `OPENAI_AGENTS_TRACE_INCLUDE_SENSITIVE_DATA=false` | none |
| Langfuse | langfuse 5.3.0 + openinference-instrumentation-openai-agents 2.9.3 | `OpenAIAgentsInstrumentor().instrument()`, `get_client()` | `OPENINFERENCE_HIDE_INPUTS/OUTPUTS` (Langfuse documents none) | `Langfuse(mask_otel_spans=...)` |
| LangSmith | langsmith 0.17.0 | `set_trace_processors([OpenAIAgentsTracingProcessor()])` | `LANGSMITH_HIDE_INPUTS/OUTPUTS` | `Client(hide_inputs=..., hide_outputs=...)` |
| Arize Phoenix | arize-phoenix-otel 0.17.3 + openinference-instrumentation-openai-agents 2.9.3 | `register(auto_instrument=True)` | `OPENINFERENCE_HIDE_INPUTS/OUTPUTS` | none |
| Pydantic Logfire | logfire 6.2.0 | `logfire.configure()`, `instrument_openai_agents()` | none documented (Agents SDK setting used) | `ScrubbingOptions(transform_string=...)` |
| Datadog | ddtrace 4.17.3 | `LLMObs.enable(..., agentless_enabled=True)`, the in-code setup | none documented (span processor and Agents SDK setting used) | `LLMObs.enable(span_processor=...)` |
| Sentry | sentry-sdk 3.1.0 | `sentry_sdk.init(dsn, traces_sample_rate=1.0)` | `data_collection={"gen_ai": {"inputs": False, "outputs": False}}` | `before_send_span` |
| Grafana Agent Observability | agento11y 0.24.0 + agento11y-openai-agents 0.24.0 | `with_agento11y_openai_agents_hooks(...)` | `AGENTO11Y_CONTENT_CAPTURE_MODE=metadata_only`, which the SDK reads for `ClientConfig(content_capture=...)` | built-in `create_secret_redaction_sanitizer()` |

The setup code for every row is in [src/agent_run.py](src/agent_run.py), and the full package list per tool is
in [results/versions.txt](results/versions.txt).

Whether a second copy goes to OpenAI depends on how each tool hooks into the Agents SDK. The SDK hands its spans
to a list of trace processors. By default, the list holds one exporter, and that exporter sends the spans to
OpenAI. I read each tool's source at the tested version to see how it hooks in. The captures match every row
below.

| Tool | Hooks into the Agents SDK through | OpenAI's exporter |
|---|---|---|
| Langfuse, Phoenix | OpenInference's instrumentor, which replaces the processor list by default (`exclusive_processor=True`) | removed |
| LangSmith | `set_trace_processors()`, in its documented setup | removed |
| Datadog | `add_trace_processor()` | kept |
| Logfire | a wrapper around the SDK's trace provider, which builds Logfire's spans from the SDK's span data | kept |
| Sentry | patches on the SDK's runner | kept |
| Grafana | the SDK's run hooks | kept |

## Run it again

You need Docker, make and Python 3.9 or later. The runs call no paid API.

```bash
make run
```

This builds the image and runs every row of [src/runs.txt](src/runs.txt) 3 times, each in a fresh container.
Then it counts the values again and writes `results/analysis.txt`. The image pins its base by digest and every
Python package by version, from [docker/lock/](docker/lock/), so a rebuild installs the packages in
`results/versions.txt`. Each run's requests are in `results/raw/<tool>-<setting>-r<rep>/requests.jsonl`, one per
line. The sink decompresses each body and saves it base64-encoded in the `body_b64` field. A plain `grep` for a
customer value finds nothing, so decode that field first, the way
[tests/test_results.py](tests/test_results.py) does.

## Files

| file | what it holds |
|---|---|
| [src/workload.py](src/workload.py) | the agent, its tool, the customer table and the made-up customer |
| [src/agent_run.py](src/agent_run.py) | one run: sets up one tracing tool with one setting, then runs the agent |
| [src/sink.py](src/sink.py) | the local stand-in for every vendor and for the model |
| [src/analyze.py](src/analyze.py) | counts the made-up values in every captured request |
| [src/runs.txt](src/runs.txt) | the 26 setups, one per line |
| [src/run_all.sh](src/run_all.sh), [src/run_one.sh](src/run_one.sh) | the loop on the host, and one run inside the container |
| [docker/](docker/) | the Dockerfile, the test certificate script, the vendor hostnames and the package locks |
| [results/](results/) | the results table, the full analysis, the run log, the package list and every captured request |
| [tests/](tests/) | the checks behind `make check` |

## What these runs don't show

- One framework (OpenAI Agents SDK 0.27.0, on the Responses API), one language (Python), and the package
  versions and docs as of December 2026. The same tools traced through other integrations may record other
  fields.
- I left out the OpenTelemetry reference instrumentation, `opentelemetry-instrumentation-openai-v2` 2.4b0. Its
  [`instrument()`](https://github.com/open-telemetry/opentelemetry-python-contrib/blob/opentelemetry-instrumentation-openai-v2%3D%3D2.4b0/instrumentation-genai/opentelemetry-instrumentation-openai-v2/src/opentelemetry/instrumentation/openai_v2/__init__.py)
  hooks only Chat Completions and Embeddings, and this agent calls the Responses API.
- Phoenix's 4 of 4 went to a collector on your own machine (`localhost:4317`), its default. I didn't test a
  hosted Phoenix.
- The sink answers 200 with an empty reply (`{}` for JSON), except for the model's replies and a stub `/info` on
  port 8126, where it plays a local Datadog Agent. ddtrace sent its own usage telemetry through that stub, with
  none of the customer's details in it. An SDK that changes what it sends after a real server's reply could
  behave differently against the real service.
- Logfire prints a `KeyError: 'project_name'` from its background token check, because the sink doesn't return a
  real project. It exports the spans anyway.
- LangSmith prints "Run compression is not enabled", because the sink's `/info` reply has no
  `zstd_compression_enabled` flag. It sends the same runs as plain multipart instead.
- The package locks come from a linux/arm64 build. On another platform, a package may need a dependency the
  lock doesn't list.

## License and citation

MIT, see [LICENSE](LICENSE). To cite this repo, use [CITATION.cff](CITATION.cff).
