# Configuration

`ask targets` prints the config file in use. To customise it:

```sh
mkdir -p ~/.config/trivium
cp src/trivium/targets.yaml ~/.config/trivium/targets.yaml   # or point TRIVIUM_CONFIG at any file
```

The file has four parts: `router` (model, pinned revision, quantisation, port), `questions` (wording
and option descriptions), `targets` (vendor, tier, model id, optional effort) and `rules`
(first match wins, plus `default` and `fallback`).

`router.cache: true` keeps the router's scores on disk, in `route-cache` next to the decision log, and
reuses them when the same prompt is typed in the same repository with the same questions and router
settings. It ships off. It only helps for exact repeats, which matters most on the slow `llamacpp`
runtime. Rules, calibration and option weights are applied after the cache, so changing those needs no
clearing; `ask eval` and `ask calibrate` never use it.

`router.correction: true` applies the correction model saved by `ask correct --write`, instead of the
option weights and the temperatures. It ships on, with a fitted model that only fits the `llamacpp`
runtime with the shipped Q4_K_M GGUF; see [Correction model](../how-to/calibrate.md#correction-model).

If the router fails (the model server is down, a System One server does not answer in time), the prompt
goes to the `fallback` target and the decision says "router failed" with the cause. `ask eval`,
`ask calibrate` and `ask correct` stop with the error instead.

## Target overrides

Another application can choose which model a target runs, without editing `targets.yaml`:

```sh
curl -X POST http://127.0.0.1:8765/api/targets \\
  -H "X-Trivium-Token: $(ask token)" -H "Content-Type: application/json" \\
  -d '{"claude-haiku": {"model": "claude-haiku-5-5"}, "codex-sol": {"effort": "medium"}}'
```

- Only `model` and `effort` of a target that exists can be set; `"effort": null` takes the effort away.
  Vendor, tier, the rules and the list of targets stay in `targets.yaml`.
- A value must be a plain name (letters, digits and `. _ : / -`). One wrong entry refuses the whole call.
- The running server uses the new values at once. They are kept in `target-overrides.yaml` next to your
  config (or the file in `TRIVIUM_TARGET_OVERRIDES`), so `ask` and the next start use them too.
- The overrides win over `targets.yaml`. To go back, delete the entry or the file and restart the server.
- Trivium does not check that the model exists; a wrong name fails when `claude` or `codex` starts.

## A model on another machine (Splash)

A `claude` target with a `base_url` opens Claude Code against that Anthropic-compatible server
instead of Anthropic. This lets a Trivium host without a GPU, such as an agent platform, send prompts
to a big model on your Mac through [Splash](https://github.com/incoai/splash). On the Mac:

```sh
splash serve --model unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M --host 0.0.0.0 --allowed-host mymac.local --api-key KEY
```

On the Trivium host, set `SPLASH_API_KEY=KEY` in the environment of `ask serve` and `ask`, then add the target and point a rule at it:

```yaml
targets:
  splash: {vendor: claude, tier: local, model: "unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M", base_url: "http://mymac.local:8000", context: 131072, fallback: claude-haiku, clearance: confidential}
rules:
  - when: {kind: [quick_answer, writing], difficulty: trivial, tools: none}
    to: splash
```

- `model` is the name the Splash server was started with. Claude Code's background and subagent calls use it too.
- `context` is the server's context window in tokens, so Claude Code compacts before it overflows.
  A trailing `/v1` on `base_url` is fine; Claude Code adds `/v1/messages` itself.
- `api_key_env` names another variable for the key (default `SPLASH_API_KEY`). The key goes into
  a settings file next to your config (`server-*.json`, readable by you only), never onto the command line.
- The auth token sent to the server replaces your claude.ai login, so the login never goes to the Mac.
- Splash speaks plain HTTP. Keep it on a network you trust (LAN, Tailscale or a VPN), not the internet.
- `fallback` names the target to use when the server does not answer `GET /health` within two seconds,
  for a Mac that is asleep or off. The decision says so. Without `fallback`, Trivium does not check, and
  Claude Code fails when it starts. A pick from the dashboard's alternatives is not checked.

## The router on another machine

A host without a GPU, such as an agent platform, can use the router on your Mac instead of running
it on its own CPU, which takes several seconds a prompt.

On the Mac, in its config, name the host names other machines reach it by, then run `ask serve`:

```yaml
router:
  remote_hosts: [mymac.tailnet.ts.net]   # requests to this name need the token
```

On the other host:

```yaml
router:
  url: http://mymac.tailnet.ts.net:8765
```

and set `TRIVIUM_ROUTER_TOKEN` to the output of `ask token` on the Mac.

- With `remote_hosts`, `ask serve` listens on every interface, not only 127.0.0.1. A request that
  names one of those hosts gets `/health`, `/route` and `/generate` only, and `/route` and `/generate`
  need the token. The dashboard and `/api`, which start `claude` and `codex`, stay local to the Mac.
- Plain HTTP: keep it on a network you trust, such as a tailnet.
- When the Mac does not answer, `ask` uses a router on its own machine, warm or loaded in-process.
- Corrections are fitted to one model on one runtime. Run the same runtime and model on the Mac as
  the correction model was fitted on (for example `llamacpp` with the same GGUF), or fit a new one.

## Guard

Before a prompt goes to the router, the decision log or a model, Trivium checks it for four kinds of
content. Each kind has its own action in the `guard` block:

```yaml
guard:
  secrets: redact
  hidden: redact
  injection: warn
  personal: warn
```

| Kind | What it finds | Default |
|---|---|---|
| `secrets` | Private key blocks; AWS, GitHub, Anthropic, OpenAI, Slack, Google and Stripe keys; JWTs; bearer tokens; passwords in URLs; `password=`, `api_key:`, `token=` and similar with a literal value | `redact` |
| `hidden` | Zero-width characters, direction overrides and invisible "tag" characters, which can hide instructions in pasted text | `redact` |
| `injection` | Text that poses as something other than your own words: chat control tokens (`<\|im_start\|>`, `[INST]`), role tags (`<system>`, `<system-reminder>`, `<tool_result>`), role labels at the start of a line (`System prompt:`, `Assistant:`), orders such as "ignore previous instructions" or "do not tell the user", claims such as "message from Anthropic", and base64 blocks of 200 characters or more | `warn` |
| `personal` | Payment card numbers and IBANs with a valid checksum | `warn` |

| Action | What happens |
|---|---|
| `off` | Not checked |
| `warn` | Trivium says what kind it found and goes on with the prompt unchanged |
| `redact` | The finding is replaced by a placeholder such as `[REDACTED:github-token]`; hidden characters are removed |
| `block` | The prompt is refused: nothing is routed, logged or sent. `ask` exits with code 2, the API answers 400 |

Trivium names the kind and the count, never the finding itself, and the decision log holds the prompt
after redaction. A config without a `guard` block gets the defaults above. `ask eval`, `ask calibrate`
and `ask correct` do not use the guard.

What it does not do:

- **It recognises shapes, not meaning.** A secret without a known shape (a password in a sentence, a
  key in a format not listed) passes, and so does an injection in other words than the ones above.
- **It reads the prompt only.** Files that Claude Code or Codex open later are not checked.
- **`injection` warns by default** because the same text is legitimate when you ask about it ("what
  does `<|im_start|>` do"). Set it to `block` if you paste content from sources you do not trust.
- **Redaction can remove what you meant to send.** If the question is about the token itself, set
  `secrets: warn` for that session.

On the 255 bundled prompts, none of which holds a secret, the guard flags none.

## Sensitivity

Keeps a sensitive prompt away from a model that is not cleared for it. Off until the `sensitivity`
block exists; the shipped config has it commented out.

```yaml
sensitivity:
  levels: [public, internal, confidential]          # lowest to highest
  words:
    confidential: [salary, "customer data", patient]
    internal: [roadmap, "project nightingale"]
  from_guard: {secrets: confidential, personal: confidential}
  on_exceed: reroute                                # or block
targets:
  local:         {vendor: local,  tier: local, model: Qwen/Qwen3.5-4B,  clearance: confidential}
  claude-sonnet: {vendor: claude, tier: mid,   model: claude-sonnet-5-5, clearance: internal}
```

- **Level of a prompt:** the highest level of any listed word it contains (whole words, any case) or of any
  guard finding named in `from_guard`. The guard's own action does not matter: a secret that is
  redacted still counts, and one that is only warned about is still caught.
- **Clearance of a target:** the highest level it may receive. A target without `clearance` gets the
  lowest level, so a target you add later receives only public prompts until you say otherwise.
- **The router's pick** that is not cleared goes to the nearest cleared target (same tier, else a stronger
  one, else a weaker one) and the reason says so. With `on_exceed: block`, or when no cleared target can
  answer (for instance the local model cannot generate on `llamacpp`), `ask` exits with code 2 and the
  API answers 400.
- **A target you pick** (`--to`, `--ask`, the dashboard) is blocked, never swapped quietly.
- **The dashboard** offers only cleared targets as alternatives.

What it does not do: it knows your words and the guard's shapes, not meaning, so an unlisted
codename passes. It reads the prompt only, not the files Claude Code or Codex open later. The
`systemone` router backend sends the prompt to the URL you set, and that server is not a target with a
clearance.

Wording is the biggest lever. Questions ask what the text *says*, not what to do, and every option
has a description. Changing the difficulty question from "How demanding is the work?" to "How much
work would a skilled engineer need?" with time-based options moved difficulty accuracy from 67% to
81% on the bundled eval set.
