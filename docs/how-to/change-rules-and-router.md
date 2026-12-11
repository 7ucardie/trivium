# Change a rule, or the router's model

Three jobs, in the order you will probably need them: edit a rule, change the model that decides, and
run that model on a local GPU.

## Change a rule

The router answers three questions per prompt (`kind`, `difficulty`, `tools`). A rule maps answers to a
target. The decision line names the rule that fired: `rule 5: {'kind': 'design', 'difficulty': 'hard'}`.

1. Find your config. `ask targets` prints the file in use. If it is the one inside the package, copy it
   first (see [Configuration](../reference/configuration.md)):

   ```sh
   mkdir -p ~/.config/trivium && cp src/trivium/targets.yaml ~/.config/trivium/targets.yaml
   ```

2. Open the `rules:` list. A rule's number is its **position, counting from 1**. The first rule whose
   `when` matches wins, so **order matters**: a narrow rule must sit above a wider one.

   ```yaml
   rules:
     - when: {kind: [quick_answer, writing], difficulty: trivial, tools: none}   # rule 1
       to: local
     ...
     - when: {kind: design, difficulty: hard}                                    # put it above...
       to: claude-fable
     - when: {difficulty: hard}                                                  # ...the wider rule
       to: claude-opus
   ```

3. Edit one of three things:
   - **Where it goes:** change `to:` to any name under `targets:`.
   - **What it matches:** change `when:`. A value is one option or a list (`kind: [design, review]`), and
     a question you leave out matches anything. Options are the ones defined under `questions:`.
   - **A new rule:** add it, above any rule that would catch the same prompts first.

4. Check it. A typo in a target or option name stops `ask` with a message naming the rule.

   ```sh
   ask why "compare event sourcing with a plain audit table for billing"   # which rule fired?
   ask eval evals/calibration-100.jsonl --show-misses                      # did the right target rate change?
   ```

Notes:

- **The shipped rule 5 is `{difficulty: hard}` → `claude-opus`.** Before v0.6.0 rule 5 was
  `{kind: design, difficulty: hard}` → `claude-fable`. Old entries in the decision log still say so. The
  rule was removed because Fable is rarely needed; the example above puts it back.
- **A config of your own keeps its rules** when Trivium updates, so a changed default never reaches you
  by itself. Compare with `src/trivium/targets.yaml` after an upgrade.
- **`--to` skips the rules.** `ask --to claude-fable "..."` reaches a target no rule names.
- **Rules are applied after the router**, so changing them needs no new scores and no cache clearing.
- **A rule is only as good as the answers it reads.** If prompts you call "design, hard" are answered
  "moderate", editing the rule changes nothing. See [Calibrate the router](calibrate.md#option-weights).

## What changes when the decision model changes

The rules do not change; the probabilities they read do. A new model answers `difficulty` differently,
so a prompt that fired rule 5 may now fire rule 3 or 6. Plan for three things:

- **Corrections do not carry over, and Trivium will not always stop you.** Temperatures, option weights
  and the correction model are fitted to one model on one runtime. The *shipped* correction model is
  applied only to the router it was measured on. A correction model you saved with
  `ask correct --write` is keyed by backend only, so it **keeps being applied to the new model** and
  skews its scores. Before measuring, set `router.correction: false` or move
  `~/.config/trivium/correction.json` aside, and fit a new one. Check `calibration.yaml` the same way.
- **Pinned revision.** `router.revision` is a commit hash; semif requires it.
- **Measure before you trust it.** Same prompts, same rules, the old model against the new one:

  ```sh
  ask eval evals/calibration-100.jsonl --split test      # right target, per question and per target
  ask correct evals/calibration-100.jsonl --write        # fit a correction model on its scores
  ask calibrate evals/calibration-100.jsonl --split train
  ask eval evals/calibration-100.jsonl --sweep           # then re-choose min_confidence
  ```

  Write the result to `evals/results/`, as the earlier model comparisons do, and look at the prompts
  sent to a model that is too weak as well as at the headline rate. See
  [Measure and improve the router](measure-the-router.md).

## Run a local GPU model as the router

The one local model both decides and answers the trivial questions (`local` target), so changing
`router.model` changes both. The `llamacpp` runtime only decides, so local targets go to Claude;
`torch` on a CUDA GPU can answer.

1. Install the GPU runtime: `uv sync --extra torch`.
2. Find the model on Hugging Face and copy the **commit hash** of the revision you want (the model's
   *Files and versions* page, then *History*). Use the exact repository name; this guide does not
   assume any particular model exists.
3. Edit `router:` in your config:

   ```yaml
   router:
     backend: semif
     runtime: torch
     device: cuda                 # auto picks CUDA, else MPS
     dtype: bfloat16
     model: <owner>/<model-name>
     revision: <commit hash>
   targets:
     local: {vendor: local, tier: local, model: <owner>/<model-name>, clearance: confidential}
   ```

   `bits` is for `mlx` only and `gguf` for `llamacpp` only; both are ignored here.
4. Restart the server (`ask service uninstall` then `install`, or stop and run `ask serve`). The first
   run downloads the weights.
5. Measure and fit it as in the section above, then check the rules with `ask why`.

Limits: `torch` on CUDA is untested in this repository (Apple MPS only). The model must be a causal
language model that `transformers` loads and whose chat template accepts `enable_thinking=False`. A
model that has not been through `ask eval` is a guess, whatever its size.
