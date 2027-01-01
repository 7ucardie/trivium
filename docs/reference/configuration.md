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

A `claude` target with a `base_url` uses that Anthropic-compatible server instead of Anthropic, for example a
big model on your Mac through [Splash](https://github.com/incoai/splash). On the Mac:

```sh
splash serve --model unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M --host 0.0.0.0 --allowed-host mymac.local --api-key KEY
```

Where Trivium runs, set `SPLASH_API_KEY=KEY` for `ask serve` and `ask`, add the target and point a rule at it:

```yaml
targets:
  splash: {vendor: claude, tier: local, model: "unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M", base_url: "http://mymac.local:8000", context: 131072, fallback: claude-haiku, private: true}
rules:
  - when: {kind: [quick_answer, writing], difficulty: trivial, tools: none}
    to: splash
```

| Setting | Meaning |
|---|---|
| `base_url` | Root of the server; a trailing `/v1` is fine |
| `context` | The server's context window in tokens, so Claude Code compacts in time |
| `api_key_env` | Another variable for the key than `SPLASH_API_KEY` |
| `fallback` | Target to use when the server does not answer `/health` within two seconds; without it Trivium does not check |
| `private` | `true`: the server is yours, see below. Default `false` |
| `direct` | `true`: answer every prompt over the API and never open Claude Code, for a server that is no chat model, such as a search engine. It never stands in for the local model: without one, a prompt that must stay local is refused. Default `false` |

- A prompt the router reads as needing no tools is answered over the server's API. Other prompts open Claude
  Code against the server.
- The key is in a settings file next to your config (`server-*.json`, readable by you only), not on the command
  line. Your claude.ai login and `ANTHROPIC_API_KEY` are not sent to the server.
- `--via claude` and `--no-local` mean Anthropic, never this server.
- A target picked in the dashboard or the terminal app is not checked first; you see the error.
- Splash speaks plain HTTP. Keep it on a network you trust, such as Tailscale, not the internet.

### Your own server and sensitive prompts

To the [guard](#guard), a server is a cloud model: it never gets a prompt that must stay local, and `confirm`
asks first. With `private: true` it counts as local:

- When the router picks it, a prompt with a `local` finding goes there, and `confirm` does not ask.
- When the router picks a cloud model, such a prompt goes to the local model, or to the private server if the
  local model cannot answer (`llamacpp`, `laya`).
- When it is down, such a prompt goes to the local model or is refused. A `fallback` in the cloud never gets a
  `local` finding, and gets a `confirm` finding only after you agree.
- With `systemone` as the router it does not help: that server would read the prompt first.

Set it only for a machine you control. Trivium believes what you write, it cannot check whose server it is.
Claude Code keeps its own tools there: web search or an MCP server you connected can still send text elsewhere.
Direct answers have no tools.

## The router on another machine

A machine without a GPU can use the router of another machine of yours, such as a Mac, instead of taking
seconds per prompt on its own CPU.

On the Mac, set an address of the Mac itself and a free port, and restart `ask serve`:

```yaml
router:
  remote_listen: 100.64.0.5:8766   # for example its Tailscale address
```

On the other machine:

```yaml
router:
  url: http://100.64.0.5:8766
```

and set `TRIVIUM_ROUTER_TOKEN` there to what `ask token --router` prints on the Mac.

- **What is open:** a second server on that port, with `/health`, `/route` and `/generate`. Each needs the router
  token. The dashboard and `/api`, which start `claude` and `codex`, stay on 127.0.0.1, and the router token
  does not work there.
- **Every prompt goes to that machine**, also one that must stay local: by setting `router.url` you say it is
  yours. The `local` target answers there too. Do not point it at someone else's machine.
- It is plain HTTP. Listen on a VPN address such as Tailscale's. `0.0.0.0` listens on every network you join.
- `ask serve` keeps trying when the address is not there yet, for example before Tailscale is up.
- Both machines need the same `router.backend`. Runtime and model are taken from the Mac, and so is the choice of
  the shipped correction model. One you saved with `ask correct --write` is applied to any router: remove it
  if you fitted it on another one.
- When the Mac does not answer or refuses the token, Trivium says so and uses the router on this machine. Without
  one, prompts go to `fallback`, and a prompt that must stay local is refused.
- `ask serve` on this machine uses the Mac too. Started while the Mac is down, it needs its own router, and keeps
  that until you restart it.

## Guard

Before a prompt goes to the router, the decision log or a model, Trivium checks it for eight kinds of
content. Each kind has its own action in the `guard` block:

```yaml
guard:
  secrets: redact
  hidden: redact
  injection: warn
  personal: warn
  contact: warn
  custom: local
  judged: off
  uncertain: off
```

| Kind | What it finds | Default |
|---|---|---|
| `secrets` | Private key blocks; AWS, GitHub, Anthropic, OpenAI, Slack, Google and Stripe keys; JWTs; bearer tokens; passwords in URLs; `password=`, `api_key:`, `token=` and similar with a literal value | `redact` |
| `hidden` | Zero-width characters, direction overrides and invisible "tag" characters, which can hide instructions in pasted text | `redact` |
| `injection` | Text that poses as something other than your own words: chat control tokens (`<\|im_start\|>`, `[INST]`), role tags (`<system>`, `<system-reminder>`, `<tool_result>`), role labels at the start of a line (`System prompt:`, `Assistant:`), orders such as "ignore previous instructions" or "do not tell the user", claims such as "message from Anthropic", and base64 blocks of 200 characters or more | `warn` |
| `personal` | Payment card numbers, IBANs of all 89 countries that use them, and national identification numbers of 55 countries, see [Countries](#countries) | `warn` |
| `contact` | E-mail addresses and phone numbers of all countries, see [Countries](#countries) | `warn` |
| `custom` | Your own patterns, see [Sensitive folders and patterns](#sensitive-folders-and-patterns) | `local` |
| `judged` | What the router's own model finds private, whatever its shape, see [Judged by the model](#judged-by-the-model) | `off` |
| `uncertain` | Plain numbers that are a valid identification number in some country, while nothing else says they are one | `off` |

| Action | What happens |
|---|---|
| `off` | Not checked |
| `warn` | Trivium says what kind it found and goes on with the prompt unchanged |
| `redact` | The finding is replaced by a placeholder such as `[REDACTED:github-token]`; hidden characters are removed |
| `confirm` | You are asked before a cloud model gets the prompt; see [Approval](#approval) |
| `local` | Only the local model may answer; see below |
| `block` | The prompt is refused: nothing is routed, logged or sent. `ask` exits with code 2, the API answers 400 |

With `local`, for example `personal: local`, the router still answers its questions, but the target is
always the local one, or [your own server](#your-own-server-and-sensitive-prompts):

- `--to`, `--via` and `--no-local` with a cloud model, `/api/pick` and `/api/run` are refused too. The
  check sits where the command for `claude` or `codex` is built.
- If nothing local can answer (`llamacpp`, `laya` and `systemone` only decide) or the router fails, the
  prompt is refused. It never goes to `fallback`. A System One server is not called.
- The decision log keeps a placeholder instead of the finding.
- The local model cannot read your files; the decision says so when the prompt seems to need them.

Trivium names the kind and the count, never the finding itself, and the decision log holds the prompt
after redaction. A config without a `guard` block gets the defaults above. `ask eval`, `ask calibrate`
and `ask correct` do not use the guard.

### Approval

With `confirm`, for example `contact: confirm`, nothing goes to a cloud model until you agree. The question
comes after routing, and only when the target is a cloud model:

```text
trivium: may be sensitive: 1 iban
  destination: gpt-6-sol (codex, cloud)
  l) keep it local   r) redact it and send   o) send it as it is, once   Enter) send nothing:
```

- Any other answer, no terminal, or no answer within `sensitivity.confirm_timeout` seconds (60) sends nothing.
  The terminal app and the dashboard wait without a limit.
- `once` is for this prompt, this target and one run. It is not offered when a secret was found.
- The decision log and the history keep a placeholder, and the log records what you chose.
- The router reads the prompt before you are asked. That happens on your machine, except with `systemone`:
  that server gets the prompt with placeholders.
- When several kinds are found, the strictest action counts: `block`, then `local`, then `confirm`.

`uncertain: confirm` asks about doubtful numbers. Expect many questions if your prompts hold order numbers
or ids: about 30% of all nine-digit numbers are valid somewhere.

Approval in the terminal protects against mistakes, not against a program that runs as you: it could type the
answer or start `claude` itself. For an assistant, see [Approval from another application](api.md#approval-from-another-application).

### Judged by the model

The other kinds know shapes. "Marieke is to be fired and does not know yet" has none, but the router's model can
tell that it is private. Off by default:

```yaml
guard:
  judged: confirm    # or warn, or local
```

- **How good it is:** on prompts it was not tuned on it caught 26 of 30 private ones, with no alarm on 127
  everyday prompts and 30 that looked alike ([measurement](../../evals/results/2026-12-28-sensitivity.md)). So it
  misses about one in eight. It adds a question; it does not promise that nothing leaves. Keep `paths` and
  `patterns` for what must never go out.
- **Which routers:** the threshold belongs to one router. `llamacpp` has one. For `mlx` and `torch`, measure it
  once: [Let the model judge prompts](../how-to/judge-prompts.md). `laya` and `systemone` cannot do it.
- **Short prompts only.** In a long text the model overlooks a private sentence: alone it caught 54 of 60, inside 300
  characters of other text 35, inside 2,500 only 13. So a prompt longer than `sensitivity.judge_max_chars` (300) in which it
  finds nothing counts as not judged. A higher number asks you less often and misses more.
- **Not judged counts as private.** Also when the router fails or no threshold was measured, the finding is
  `unjudged-content` and gets the same action. With `confirm` you are therefore asked about every long paste. With
  `local` every long prompt stays on the local model, which cannot read your files: `confirm` suits most people better.
- **`--to` and `--via` do not skip it.** With `--to` the router's model is asked this one question, so `ask --to`
  becomes slower, most of all without `ask serve`.
- There is no place to redact, so `redact` and `block` do not exist for it, and the choice "redact it and send" is
  not offered. With `confirm` and `local` the decision log keeps nothing of the text.
- `ask clean` and the history of older sessions do not use it.

### Countries

Every country is checked. But worldwide about 30% of all nine-digit numbers are a valid identification
number somewhere, so a plain number counts only when something else points to it:

| | Anywhere | In your own countries |
|---|---|---|
| Phone, with country code (`+31 6 ...`) | yes | yes |
| Phone, without | after a word such as `tel` or `phone` | also when written in groups or with its leading 0 |
| Identification number with a recognisable shape (`85.07.30-033.28`, a Codice Fiscale) | yes | yes |
| Identification number that is just digits, such as a BSN | after a word such as `id`, `BSN` or `tax` | every valid number |

```yaml
sensitivity:
  countries: [NL, BE]    # quote 'NO' for Norway: a plain NO is "false" in YAML
```

Set this to the countries your customers live in. More countries means more false alarms: about one in
eleven plain nine-digit numbers passes the Dutch check alone.

Identification numbers are known for: AR, AT, AU, BA, BE, BG, BR, CA, CH, CL, CN, CZ, DE, DK, DO, EC, EE, ES, FI, FR, GB, GR, HR, ID, IE, IL, IN, IS, IT, JP, KR, LT, LV, ME, MK, MX, MY, NL, NO, NZ, PK, PL, PT, RO, RS, RU, SE, SI, SK, TH, TR, TW, UA, US, ZA. For the UK, India (PAN) and Pakistan only the shape is
checked, because those numbers have no public check digit. Names, addresses, passport numbers and dates of
birth are not recognised.

### Sensitive folders and patterns

```yaml
sensitivity:
  paths:
    - {path: ~/work/customers}                 # and every folder below it
    - {path: ~/work/secrets, action: block}
  patterns:
    - {name: customer-number, regex: '\bCUST-\d{6}\b'}
```

- A prompt typed in a listed folder stays on the local model (`local`, the default) or is refused
  (`block`), whatever it says. Links to the folder count too. The decision log keeps no prompt text.
- Trivium looks at the folder you are in, not at paths you name in a prompt typed elsewhere.
- A folder that does not exist protects nothing; Trivium says so when it starts.
- The name of a pattern is shown and logged, so do not put anything sensitive in it.

The terminal app's history keeps the same text as the decision log. Older history is cleaned the next
time the app starts.

The decision log is not cleaned by itself. `ask clean` counts the old records that hold something the guard
would not log today, and `ask clean --write` changes them:

- It uses your settings of this moment. A kind set to `warn` stays in the log, as it does for new prompts;
  set it to `redact` or `local` first if you want it out.
- Decisions, scores and ratings stay. A prompt from a sensitive folder, or one that would be refused today,
  loses its whole text. A line that cannot be read is removed.
- There is no backup, because that would keep the secrets. Copies made earlier (Time Machine, `ask export`)
  are not touched.

What it does not do:

- **It recognises shapes, not meaning,** except for `judged`. A secret without a known shape (a password in a sentence, a
  key in a format not listed) passes, and so does an injection in other words than the ones above.
- **It reads the prompt only.** Files that Claude Code or Codex open later are not checked.
- **`injection` warns by default** because the same text is legitimate when you ask about it ("what
  does `<|im_start|>` do"). Set it to `block` if you paste content from sources you do not trust.
- **Redaction can remove what you meant to send.** If the question is about the token itself, set
  `secrets: warn` for that session.

On the 255 bundled prompts, none of which holds a secret, the guard flags none.

Wording is the biggest lever. Questions ask what the text *says*, not what to do, and every option
has a description. Changing the difficulty question from "How demanding is the work?" to "How much
work would a skilled engineer need?" with time-based options moved difficulty accuracy from 67% to
81% on the bundled eval set.
