# MatriBridge

MatriBridge is an OpenAI-compatible API relay built on New API, PostgreSQL, and Redis. This repository records the build and acceptance tests, with scripts and aggregate evidence for the gateway's JSON and Server-Sent Events (SSE) paths.

- [Development log](DEVELOPMENT_LOG.md) documents the major build, testing, and operational decisions.
- [Acceptance summary](reports/acceptance-summary.json) records the verified scope, measured results, and remaining work.
- [Test scripts](scripts/) include a local mock upstream and the bounded Flash verification runners.

The source archive is a project handoff. It contains test tools, documentation, and evidence. The deployed New API application, infrastructure configuration, and server backups are maintained separately. This package omits raw conversations, credentials, operational identifiers, and private screenshots.

## Local test

The scripts use Python 3 and the standard library. Run the mock server on the loopback interface.

```sh
python scripts/mock_openai.py --port 18999
```

In another terminal, send a JSON request to the mock.

```sh
curl -sS http://127.0.0.1:18999/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"mock-ai-100","messages":[{"role":"user","content":"Hello"}],"stream":false}'
```

Set `stream` to `true` and add `-N` to observe SSE. The mock returns synthetic output and usage.

## Gateway acceptance scripts

Set `MB_ORIGIN` to the origin of a gateway you administer, without a trailing `/v1`. The Flash runners use `deepseek-flash` by default. Keep API keys outside the repository and enter them at the prompt. The concurrency runner prompts for optional Access credentials on routes that require them. The multi-user runner reads optional Access credentials from its environment.

```sh
python scripts/verify-flash-concurrency.py
python scripts/verify-multi-user.py
```

These commands print the plan. Add `--apply` to send requests. The concurrency run covers ordinary and SSE requests at concurrency 1, 3, and 5. The multi-user run defaults to 10 minutes with one request per minute per account. Both estimate upstream usage costs and write local JSON results. Reconcile billable traffic with your gateway's usage ledger. A successful run establishes behavior at the tested load and configuration.
