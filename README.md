# Profile LLM Router

[中文指南](README.zh-CN.md) · Python 3.11+ · [MIT](LICENSE)

A local HTTP router for short, single-turn text tasks. Define which models may see each
task in TOML, then rehearse a provider outage before sending a real prompt.

For example, a summary job can switch providers after a rate limit. An internal job
can stay on one endpoint even when the caller requests fallback. Both use the same
`POST /chat` interface.

## Try a failure in one minute

From the repository root, create a virtual environment and install the project.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
profile-router rehearse examples/routes.toml summary 429 200 --allow-fallback
```

The CLI feeds simulated results into the same decision loop used by the HTTP server.
This command needs no API keys or network access after installation.

```json
{
  "status": 200,
  "content": "simulated",
  "target": "backup",
  "attempts": [
    {"target": "fast", "outcome": 429},
    {"target": "backup", "outcome": 200}
  ]
}
```

Change one input to see how the policy behaves.

| Profile | Simulated outcomes | Allow fallback | Result |
| --- | --- | --- | --- |
| summary | 429 200 | yes | backup succeeds |
| summary | timeout 200 | yes | backup succeeds within the remaining budget |
| summary | 401 200 | yes | stop at fast |
| summary | 429 200 | no | stop at fast |
| internal | 503 200 | yes | stop at fast |

Use HTTP status codes, `timeout`, `network` or `invalid_response`. A simulated timeout
consumes its target's time allowance. Other simulated outcomes are instantaneous.
Exit codes are 0 for success, 1 for a simulated failure and 2 for invalid input.
Extra outcomes are ignored once routing stops.

To exercise both HTTP adapters and the server with temporary loopback ports and
fake credentials, run `python examples/smoke.py` after installation.

## Configure a real route

Copy [the sample](examples/routes.toml) to `routes.local.toml`. Replace the placeholder
endpoint and model names with values supported by your providers. Keep this file private.
The operator controls the endpoint, credential environment variable, model and timeout
for each target. Clients choose a profile by name.

```toml
[profiles.summary]
targets = ["fast", "backup"]
budget_s = 10

[profiles.internal]
targets = ["fast"]
budget_s = 5
```

| Protocol | Appended path | Authentication |
| --- | --- | --- |
| [chat](https://platform.openai.com/docs/api-reference/chat/create) | `/chat/completions` | Bearer token |
| [gemini](https://ai.google.dev/api/generate-content) | `/models/{model}:generateContent` | `x-goog-api-key` |

Include the API version in each base URL. Use HTTPS, or HTTP with a loopback IP for
local testing. Each target needs a key at startup. Inject `PRIMARY_API_KEY` and
`BACKUP_API_KEY` through your shell or secret manager for the sample configuration.
The router does not load .env files. Generate a separate client token and start the server.

```sh
export ROUTER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
profile-router serve routes.local.toml --port 8765
```

In a client process with the same ROUTER_TOKEN, send a request. This can incur provider charges.

```sh
curl --fail-with-body http://127.0.0.1:8765/chat \
  -H "Authorization: Bearer $ROUTER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"task_profile_id":"summary","message":"Summarize the idea of a deadline.","use_fallback":true}'
```

A successful response contains `content`, the final `target` and ordered `attempts`.
The public loopback check `GET /health` reports process liveness only.

## Routing contract

- Send a UTF-8 JSON object up to 64 KiB with a non-empty `message`, a configured
  `task_profile_id`, an optional `system_prompt` string and an optional boolean
  `use_fallback` (default `false`). Unknown fields are rejected.
- With fallback enabled, the next target receives the full prompt on HTTP 408, 429,
  5xx, a network failure or timeout. Each named target is attempted at most once.
  The first success ends the request. A timed-out provider may still bill for a request.
- Other 4xx responses, redirects, empty or malformed replies stop the chain.
  The service expects uncompressed JSON responses up to 2 MiB.
- Timeouts are in seconds. Each attempt gets the smaller of its target timeout and
  the remaining profile budget. The budget starts after client input validation.
- The router returns 400 for bad input, 401 for failed client authentication, 413 for
  oversized requests, 504 for a final timeout or exhausted budget and 502 for other
  upstream failures. The trace records upstream statuses without upstream error bodies.

## Scope

This service binds to 127.0.0.1. Anyone with the client token can select **any**
configured profile. For separate trust domains, use separate instances, tokens and
configs. Review [security boundaries](SECURITY.md) before using sensitive prompts.

This first release handles text only. It has no streaming, tools, chat history,
per-user quotas or public ingress. Tests use simulated upstreams. Model availability
and live provider behavior depend on your configuration.

See [CONTRIBUTING.md](CONTRIBUTING.md) for development and test commands.
