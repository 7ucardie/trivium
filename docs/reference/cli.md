# CLI

```sh
ask "fix the flaky test in tests/test_auth.py"   # route, then open an interactive session
ask -p "regex for a semver string"               # one-shot: print the answer and exit
ask why "plan the billing architecture"          # show the decision and probabilities only
ask why --json "plan the billing architecture"   # the same as JSON, for scripts and editors
ask --ask "refactor the auth module"             # show the likeliest targets and pick one
ask --to opus "..."                              # skip the router: target, short name or model id
ask --via codex "..."                            # keep the routed tier, use the other vendor
ask --no-local "..."                             # never answer with the local model
ask targets                                      # list targets and the config file in use
ask clean                                        # count old prompts in the log to clean; --write does it
```

`--ask` shows the three likeliest targets with their probability, computed by routing the top
two answers of every question through the rules, and lets you pick one or keep the router's choice.
Set `router.ask_when_unsure: true` to get that prompt automatically whenever the router is unsure,
instead of the fallback.

`--via` keeps the strength and swaps the vendor: a route to Claude Opus becomes Codex gpt-6-astra, and a
route to Codex gpt-6-sol becomes Claude Sonnet.

## Measuring and fitting

```sh
ask eval evals/prompts.jsonl                # how often the router picks the right answers and target
ask calibrate evals/prompts.jsonl --write   # fit one temperature per question
ask correct evals/scores/qwen3.5-4b-llamacpp-q4.jsonl --write   # fit a correction model on the scores
ask judge evals/sensitivity-120.jsonl --write   # can the model tell that a prompt is private? keep the threshold
ask export --out mine.jsonl                 # decision log -> labelled prompts, with the router's scores
```

See [Measure and improve the router](../how-to/measure-the-router.md) and
[Calibrate the router](../how-to/calibrate.md).

## Service

`ask` works without `ask serve`, but then it loads the model for every prompt, which takes several
seconds. To start the server at every login instead of by hand:

```sh
ask service install        # macOS: a launchd agent, logs to ~/Library/Logs/trivium.log
                           # Windows: a logon task, logs to %LOCALAPPDATA%	rivium	rivium.log
ask service status
ask token                  # the token for the JSON API; --router: the one for another machine
ask service uninstall
```
