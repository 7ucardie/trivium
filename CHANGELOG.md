# Changelog

What changed in Trivium, newest first. Dates are the day the change was pushed to `main`.

## Unreleased

### Added

- **`direct: true`** on a target with a `base_url`: every prompt is answered over the API, also with `--to`. For a server
  that is no chat model, such as a search engine over your documents.

### Fixed

- **`ask -p` into a file or another program:** the line "answering with the local model" and errors ended up in the answer.
  They now go to stderr.

## v0.7.0, 2026-12-31

Prompts that must not leave: the guard can now keep a prompt on your own machine, or ask you first.

### Upgrading

1. You need Python 3.14, and macOS 26 for the `mlx` runtime. In your clone: `git pull && uv sync`, and
   `uv tool install -e . --force` if you installed `ask` as a tool. Then restart `ask serve`.
2. The new guard kind `contact` warns about e-mail addresses and phone numbers. Set `guard.contact: off` if you
   do not want that.
3. Run `ask clean` to see what older versions left in the decision log. `ask clean --write` cleans it, without a backup.

A `targets.yaml` of your own keeps working. `confirm`, `local`, `judged`, `base_url` and `router.url` do nothing until you
set them.

### Added

- **`ask clean`:** cleans the prompts and rating notes that older versions left in the decision log, with the
  guard settings you have now. It only counts until you add `--write`.
- **Guard action `local`:** a prompt with such a finding is answered by the local model or refused, never
  sent to a cloud model, also with `--to`, `--via`, `--no-local`, a pick or `/api/run`, and when the
  router fails. The decision log keeps a placeholder. Set it per kind, for example `personal: local`; the
  shipped defaults do not change.
- **Sensitive folders and your own patterns:** `sensitivity.paths` keeps every prompt typed in a folder on
  the local model, or refuses it; `sensitivity.patterns` adds patterns under the new kind `custom`.
- **More kinds:** national identification numbers of 55 countries under `personal`, and e-mail addresses and
  phone numbers of all countries under `contact` (`warn`). `sensitivity.countries` makes the guard stricter
  for your own countries. The phone data is Google's libphonenumber (Apache 2.0); there is no new dependency.
- **Guard action `confirm`:** you are asked before a cloud model gets a prompt with such a finding, on the
  command line, in the terminal app and in the dashboard. Keep it local, redact it, send it once, or send
  nothing. Other applications use `/api/approve`; `/api/run` answers 409 until then.
- **Guard kind `uncertain`** (off): plain numbers that are a valid identification number in some country.
- **Models on another machine:** a `claude` target with a `base_url` uses an Anthropic-compatible server, such as
  [Splash](https://github.com/incoai/splash) on a Mac. A prompt that needs no tools is answered directly, without
  Claude Code; `fallback` takes over when the server is down. The guard sees the server as a cloud model, unless
  you mark it `private: true`: then prompts that must stay local may go there too.
- **The router on another machine:** with `router.url`, `ask` uses the router of a machine of yours that has
  `router.remote_listen` set. That opens a second port with the router only, never the dashboard or `/api`, and
  with its own token (`ask token --router`). Off by default.
- **How-to:** [Change a rule or the router's model](docs/how-to/change-rules-and-router.md).
- **Guard kind `judged`:** the router's own model says whether a prompt is private, also when nothing in it has a known
  shape. `warn`, `confirm` or `local`; off by default. It caught 26 of 30 private test prompts without a false alarm.
  Short prompts only: one over 300 characters counts as not judged and gets the same action.
  `ask judge` measures it on your own machine and prompts, which `mlx` and `torch` need before they can use it.

### Fixed

- **Router down in the terminal app and dashboard:** they stopped with an error instead of using `fallback`.
- **`ask --ask` never asked** on macOS and Linux: it could not open the terminal and kept the router's choice
  without saying so. The same goes for `router.ask_when_unsure`.
- **`off` in the `guard` block** was refused, because YAML reads a plain `off` as false.
- **IBANs** in small letters, or followed by a word in capitals, were missed.
- **Terminal app history:** the `history` file kept prompts as typed, secrets included. It now keeps the
  same text as the decision log, and cleans what older versions wrote the next time the app starts.
- **Slow scan:** a pasted text of a few hundred kilobytes such as `a.a.a.` could keep the guard busy for tens
  of seconds.
- **Overlapping findings:** a secret inside text that looks like an injection was reported as the injection
  only, and passed on. Both now count.
- New decision logs and the history file are readable by their owner only.

### Changed

- **Python 3.14 or newer** is required; 3.10 to 3.13 are no longer supported. The `mlx` runtime needs **macOS 26 or
  newer** and says so on an older one.
- **Claude models:** `claude-sonnet` is `claude-sonnet-5-6` and `claude-opus` is `claude-opus-5-6`. A config of your own
  keeps its models.
- **`mlx` 0.33** is locked. Routing with the real model on `mlx` was not measured again.
- **Dependencies:** `uv.lock` takes no version younger than 3 days. A new workflow installs the locked packages on
  Linux and a Mac and routes prompts with the real Qwen, and `scripts/update_deps.py` separates updates that can
  break from those that cannot. See [Update the dependencies](docs/how-to/update-dependencies.md).

## v0.6.0, 2026-11-30

### Changed

- **Correction model on by default, 2026-11-30:** `router.correction` ships `true`, with a fitted model
  for Qwen3.5-4B on `llamacpp` (the shipped Q4_K_M GGUF), the router it was measured on. It is used only
  for exactly that router; your own `ask correct --write` wins. On `mlx` (the default on a Mac) and any
  other router it routes uncorrected and says so once, instead of stopping with an error. A config of
  your own keeps its setting.

- **Rules, 2026-11-30:** `claude-fable` is in no rule any more (it was `design, hard`); those prompts
  go to `claude-opus`, and Fable is reached with `ask --to claude-fable`. The fallback is
  `claude-opus` instead of `claude-sonnet`: rather too strong than too weak. It is used when the router
  fails, or is unsure with a confidence floor or `ask_when_unsure` set; shipped, neither is set. A config of your own keeps its rules. See `evals/results/2026-11-30-rules.md`.

## v0.5.0, 2026-11-30

### Added

- **Weekly check for router candidates, 2026-11-29:** the workflow `update-models` has a second job
  that lists new small models (Qwen, h2o-lightning, Kev, Jev; 2B to 12B) nobody has measured, and pinned
  versions that moved (Qwen and Laya weights, semif, `llama-cpp-python`, `laya`), in one issue titled
  "Router candidates to measure". It changes nothing: a router model is only swapped after measuring.
- **Kev-4B and Kev-9B measured, 2026-11-30:** on the 255 labelled prompts, Kev-4B through the
  `systemone` backend with a correction model routes 82.0% to the right target (Qwen3.5-4B: 78.8%).
  The shipped default stays semif with Qwen3.5-4B; see `evals/results/2026-11-29-kev.md`.

### Changed

- **Dependencies, 2026-11-30:** the lockfile is upgraded, among others `huggingface-hub` 1.31 to 2.5,
  `transformers` to 5.24, `laya` to 0.3.29. The `torch` extra needs `torch>=2.13` and
  `accelerate>=1.15`. `llama-cpp-python` stays pinned at 0.3.35 and `laya` below 0.4, because the
  measured routing depends on them.
- **CI actions, 2026-11-30:** `actions/checkout` v7 and `astral-sh/setup-uv` v10.4.0 (it has no `v10` tag), which run on
  Node 24 instead of the deprecated Node 20.

## v0.4.0, 2026-11-29

### Added

- **Target overrides, 2026-11-29:** `POST /api/targets` lets another application set the model and
  effort of a target. The values are kept in `target-overrides.yaml` and win over `targets.yaml`.

- **Weekly model update, 2026-11-29:** the workflow `update-models` asks the Anthropic Models API for
  the newest model of each Claude family and opens a pull request when the shipped config is behind.
  It needs the repository secret `ANTHROPIC_API_KEY`. Codex targets are not covered.

### Changed

- **Newer Claude models in the shipped config, 2026-11-29:** `claude-haiku` runs `claude-haiku-5-5`
  (was `claude-haiku-4-5`), `claude-sonnet` runs `claude-sonnet-5-5` (was `claude-sonnet-5`) and
  `claude-fable` runs `claude-fable-5-2` (was `claude-fable-5-1`). A config of your own keeps its names.

## v0.3.0, 2026-11-24

### Removed

- **The `hybrid` backend, on 2026-11-24.**
  - **What it was:** `router.backend: hybrid` let Laya answer the questions listed in
    `router.hybrid_laya` (by default only `tools`) and semif answer the rest.
  - **Why it is gone:** it routed worse than the default. On the 28 held-out prompts of
    `evals/calibration-100.jsonl` it sent 57.1% to the right target against 71.4% for semif, because it
    treats a general question typed inside a repository as if it needed the workspace
    ([measurement](evals/results/2026-09-25-calibration-100.md)). It only looked better on the first 36
    prompts.
  - **Who decided:** the author, on the advice of the assistant that did the measurements.
  - **What you notice:** a config with `router.backend: hybrid` is refused at start with a message that
    says so; `--backend hybrid` is no longer accepted by `ask eval`, `ask calibrate` and `ask correct`.
  - **What to do:** set `router.backend: semif`. A leftover `router.hybrid_laya` line or `hybrid` block
    in `calibration.yaml` is ignored and can be deleted.
  - **Not removed:** the `laya` backend.
  - **Removed files and settings:** `src/trivium/hybrid.py`, the setting `router.hybrid_laya`, the test
    `test_hybrid_splits_questions`.

### Added

- **Guard, 2026-11-24:** every prompt is checked before it reaches the router, the decision log or a
  model. Secrets are redacted and invisible characters removed by default; text that poses as the
  system or the assistant, card numbers and IBANs give a warning. Each kind can be set to `off`,
  `warn`, `redact` or `block` in the new `guard` block. **This changes behaviour without a config
  change:** a prompt that holds a recognised key, token or password is now sent with a placeholder in
  its place.

- **Correction model, 2026-11-24:** `ask correct` fits a logistic regression per question on the
  router's scores and `router.correction: true` applies it. Off by default.
- **`systemone` backend, 2026-11-24:** a local server answers the questions over `POST /v1/systemone`
  (h2o-lightning-4b, Kev). Decides only.
- **Fallback when the router fails, 2026-11-24:** the prompt goes to the `fallback` target and the
  decision says why.
- **Raw scores in the decision log, 2026-11-24:** `ask export` writes them as `probs`.
- **Windows, 2026-11-17:** runs with the `llamacpp` runtime; `ask service` installs a logon task, since
  2026-11-24 without a window.
- **`router.cache`, 2026-11-17:** keep the router's scores on disk for identical prompts. Off by default.

## v0.2.0

See the [release notes](https://github.com/7ucardie/trivium/releases/tag/v0.2.0).
