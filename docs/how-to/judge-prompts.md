# Let the model judge prompts

With `guard.judged` the router's own model says whether a prompt is private. The number it gives means something
else on every router, so the threshold has to be measured on yours. For `llamacpp` with the shipped model that
is done. For `mlx` (the default on a Mac) and `torch`, do it once. Everything stays on your machine.

## Measure

From a clone of this repository, with the router you use every day:

```sh
ask judge evals/sensitivity-120.jsonl evals/calibration-100.jsonl evals/difficulty-120.jsonl evals/prompts.jsonl
```

That is 375 prompts: 60 private ones, 60 that look alike but are not, and 255 everyday ones. It picks a threshold on
one half and shows how it does on the other half. Good enough means there: at least 80% of the private prompts
caught, an alarm on at most 5% of the everyday ones and 20% of the look-alikes.

Run it again with `--write` to keep the threshold. When it is not good enough, nothing is saved.

## Turn it on

In your `targets.yaml`:

```yaml
guard:
  judged: confirm
```

Restart `ask serve`, and try one: `ask why "write a reference for Ann, she was fired for drinking"`.

You are also asked about every prompt over 300 characters, because the model cannot be trusted to notice one private
sentence in a long text. `sensitivity.judge_max_chars` changes that number, at that price.

## With your own prompts

The bundled prompts are invented and short. Yours say more. Make a file with a line for each prompt:

```json
{"prompt": "...", "sensitive": true}
{"prompt": "...", "sensitive": false}
```

At least 60 private ones gives a result you can lean on. Pass the file to `ask judge`, with or without the bundled
ones. The file holds your private prompts: keep it out of any repository, and remove it afterwards.

## Measure again

After another model, revision or runtime. Trivium notices that the threshold is not for this router and then
treats every prompt as not judged, until you do.
