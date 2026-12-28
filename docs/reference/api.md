# JSON API

The dashboard is a client of a small JSON API on the same server, so another dashboard can use the API
directly:

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/status` | | model, backend, runtime, uptime, counters, routing latencies |
| GET | `/api/decisions?limit=25` | | recent decisions with picks and ratings |
| GET | `/api/projects` | | folders for a project picker |
| GET | `/api/targets` | | every target with vendor, model and tier, `where` it runs, and `stays_local`: whether the guard counts it as local |
| POST | `/api/targets` | `{target: {model?, effort?}}` | sets the model and effort of existing targets and returns every target; see [Target overrides](configuration.md#target-overrides) |
| POST | `/api/decide` | `{prompt, cwd}` | the decision: `id`, `target`, `answers`, `alternatives`, and `guard` (what the [guard](configuration.md#guard) found; `prompt` is the prompt after redaction). `kept_local` is true when the guard allows only the local model; picking or running another target then gives 400. `needs_approval` is null, or says what was `found` and which `choices` there are. 400 when the guard blocks |
| POST | `/api/pick` | `{id, target}` | records choosing another target |
| POST | `/api/run` | `{id, target?, mode}` | `mode: "oneshot"` streams text; `"terminal"` opens a window. 409 when a person must agree first |
| POST | `/api/approve` | `{id, target?, choice}` | records and carries out what a person chose, one of the `choices`: `local`, `redact` or `once`. Returns the `target` to run and the `prompt` as it will be sent |
| POST | `/api/rate` | `{id, verdict, should?}` | records `good` or `bad` |

Every `/api` call needs the header `X-Trivium-Token` with the value from `ask token`, and POST bodies
must be `application/json`. The server only answers on 127.0.0.1 or localhost, and refuses browser
requests from other sites unless their origin is listed in `router.allowed_origins`. That matters,
because `/api/run` starts `claude` and `codex`: keep the token private, and only list origins you
control. The dashboard page itself cannot be framed by another site.

## Approval from another application

When `needs_approval` is not null, show `found` and the destination to a person, call `/api/approve` with the
choice, and then `/api/run`. `once` covers one run on one target.

Trivium cannot tell who calls: the token proves which program it is, not that a person agreed. If an AI
assistant uses this API, keep the token away from the assistant itself. Let a service in between call
`/api/approve`, after its own check of the person, such as a 2FA code.
