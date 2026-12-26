# Connecting an agent to a model

CallBraid 0.2 accepts non-streaming Chat Completions function calls. Each assistant turn can ask for several independent calls. CallBraid waits for that batch, restores request order by call ID and submits the results in the next turn. A tool that needs another tool's output belongs in a later turn or in an explicit DAG.

## Run a small check

The default live CLI sends a fixed inventory question, a function schema and synthetic stock results to DeepSeek. Each model response has a 512-token cap. The demo allows at most four requests and three lookups and checks the answer against the inventory. Even a failed run can incur charges. There are no automatic model retries.

```sh
python -m callbraid live --key-file ../my-deepseek-key.txt
python -m callbraid stats out/live/trace.json
```

The key file must contain only one key in UTF-8. Keep it outside the checkout. With no file, use DEEPSEEK_API_KEY for DeepSeek or OPENAI_API_KEY for OpenAI. Never pass a literal key as a CLI argument. No credentials are required for tests, replay or the local demo.

| Factory | Destination | Options |
|---|---|---|
| ChatClient.deepseek() | api.deepseek.com/chat/completions | deepseek-flash, non-thinking mode, max_tokens |
| ChatClient.openai(model) | api.openai.com/v1/chat/completions | User-specified Chat Completions function model, max_completion_tokens |

The Flash alias can change over time. Check [DeepSeek's model table](https://api-docs.deepseek.com/quick_start/pricing) and [function calls](https://api-docs.deepseek.com/guides/tool_calls). For OpenAI, choose a compatible model and an adequate completion budget. See [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create). The OpenAI adapter has offline protocol tests. This release's live smoke test used DeepSeek only.

## Bring your own tools

See [the complete Python example](../examples/model_loop.py). Use async functions that check input values and permissions, and pass their JSON object schemas to agent(). Handlers must have the same names as the advertised functions. Signature validation checks argument binding, not JSON Schema constraints. Calls within one batch are independent and must be safe to run together. Never expose unrestricted shell or file access to an untrusted model.

| Setting | Default | Meaning |
|---|---:|---|
| workers | 4 | Max simultaneous tool calls |
| limits | none | Optional map of function names to concurrency caps |
| max_requests | 4 | Total model requests, including the answer |
| max_calls | 12 | Total tool calls across all turns |
| tool_timeout | 10 | Seconds per async tool attempt |
| ChatClient.max_tokens | 512 | Output token budget per request |
| ChatClient.socket_timeout | 30 | Socket operation timeout in seconds |

The built-in client uses a direct TLS connection in a worker thread. It ignores proxy environment variables and rejects redirects. The socket timeout is not an end-to-end deadline. Cancellation stops further scheduling but cannot recall an already sent request or undo tool effects.

For a custom provider, pass an async callable accepting (messages, tools) and returning a decoded Chat Completions dictionary with one assistant choice, a finish_reason of stop or tool_calls and optional usage counters. Custom providers receive message contents. Only use providers you trust.

## Outcomes and privacy

- A successful Session has ok=true and an in-memory answer. A direct answer without tools is valid for agent(). The inventory check requires all three lookups.
- On a tool failure, all siblings finish, the session records tool_error, and no next model request is sent. On the last permitted request, further requested tools are left unexecuted and the session records request_limit.
- A bad registration or batch raises ValueError. Exceeding the call budget, an incomplete response, or a provider failure raises ChatError. Do not assume a raised error means earlier tool calls were rolled back.
- The provider receives prompts, schemas and successful batches of tool results. The exported trace omits message bodies, arguments, API credentials and provider request IDs. It contains tool names, timing, dependencies, exception classes and token counts. Review before sharing. Keep the client object private.
- The trace includes optional turns. Each entry references a model step by name with prompt_tokens and completion_tokens. Null means unknown, and totals stay unknown if any request omitted that counter. Counts include repeated context. A model step includes network and server time. Replay fixes those durations and reschedules the recorded tool work without making API calls.

## Reproduce the bundled run without credentials

```sh
python -m callbraid report examples/deepseek-trace.json -o out/recorded.html
python -m callbraid stats examples/deepseek-trace.json
```

The recorded session used 817 prompt tokens and 92 completion tokens over two DeepSeek requests. Three synthetic stock reads each slept for 120 ms and returned 12, 7 and 4. The client verified the answer 23. Model requests took about 2.95 s of the 3.08 s end-to-end time. With one worker the forecast is 3.33 s. This is a single example of how the model limits potential speedup, not a provider benchmark.
