# MatriBridge development log

Dates below are workspace milestone dates. Results reflect the configuration used for each run.

## November 21–29, 2026 · Bring up the host and data services

The project started with a dedicated self-hosted server. A graphics hardware issue blocked POST during assembly. After isolating the issue, the team brought up Ubuntu and Docker, then deployed New API with PostgreSQL and Redis. The production gateway and the isolated benchmark gateway used separate application and data services.

Prometheus, Grafana, and Uptime Kuma were added for service health, database monitoring, and alerting. The database dashboard reached 10 panels. A PostgreSQL restore drill compared six original and restored checks, which matched. The maintainer also recalculated SHA-256 checksums for three backup artifacts. Bringing up the complete application on a second host remained open.

## November 30–December 1, 2026 · Establish the gateway and validate the mock workload

The gateway gained an Nginx reverse proxy and a Cloudflare Tunnel. The isolated benchmark progressed from 100 to 1,000 and then 5,000 concurrent clients using a mock upstream. In the six-hour run it processed 12,155,946 requests at 560.6 requests per second, with no recorded failures. An audit across two rounds reconciled 12,528,658 successful requests across 5,000 modeled users. The mock removed upstream variability so gateway throughput and billing could be measured separately.

## December 1, 2026 · Validate the production route with real upstreams

The protected production route passed ordinary JSON and SSE smoke checks. The short OpenAI acceptance covered concurrency 1, 3, and 5 and retained 60 successful requests. Three HTTP 429 responses during the broader campaign identified the per-account success limit. The remaining requests ran in paced batches, and accepted requests were reconciled with console billing.

The long OpenAI SSE run completed all 15 requests across those same concurrency levels. Every stream ended with `stop` and `[DONE]`, with no truncation. The run cost USD 0.19635 in the gateway ledger.

DeepSeek Flash was then selected for lower-cost gateway testing. Its first ordinary and SSE calls both returned HTTP 200. The SSE response delivered 107 content chunks and reached the client in 1.78 seconds, with a 0.96-second time to first content. The gateway billed USD 0.000138 for the two calls.

## December 2, 2026 · Verify Flash concurrency and sustained traffic

The Flash concurrency run completed 30 of 30 requests across JSON and SSE at concurrency 1, 3, and 5. An ordinary request took 10.67 seconds at concurrency 1, which remains a latency observation worth resampling. A five-account trial then completed 50 of 50 calls over 10 minutes. A separate 30-minute run completed 450 of 450 long-answer SSE calls, 90 per account, with no HTTP 429 responses or interrupted streams recorded.

The console reconciliation included 460 calls across the same accounts because ten additional checks fell inside the billing sample. That console sample debited USD 0.134404. The client estimate for the 450-request run was USD 0.132955, so the two amounts have different scopes.

## December 2, 2026 · Verify customer access, throttling, and billing

The customer inference route was checked with an API key alone. The acceptance record shows HTTP 200 with a valid key, HTTP 401 with an invalid key, HTTP 403 for the management path on the API host, and normal SSE completion. The administrative route retained its independent access policy.

The per-account one-minute policy was adjusted to 120 total attempts and 60 successful requests. A controlled check returned 60 successes and then HTTP 429 on the 61st request. Client documentation calls for backing off when a request is throttled.

The team checked ordinary Flash and a separately scoped reasoning model, then reconciled peak, off-peak, and cache pricing for Flash and DeepSeek V4 Pro. The pricing exercise caught a rule that combined alternative peak windows with AND. The corrected rules were exercised across both windows and against the off-peak fallback.

## December 17, 2026 · Prepare the handoff

The archive records a working gateway, operational monitoring, repeatable acceptance procedures, and billing checks. Remaining launch work includes a full off-host application recovery drill, a power-loss recovery drill, and a customer onboarding pilot. Payment, marketplace, and sales documents in the handoff describe plans and execution checklists. They provide no record of a completed commercial launch.
