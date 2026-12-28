# Can the local model tell that a prompt is sensitive? 2026-12-28

The guard knows shapes: an IBAN, a key, a phone number. It cannot see that "my colleague Rachid is at home with a
burn-out" is private. The router's model reads every prompt anyway, so one more question costs little. Is its
answer good enough to act on?

## Decided before the scores were known

- **Good enough to build in** (as a guard kind that asks, off by default): on the test half it catches at least
  80% of the sensitive prompts, with an alarm on at most 5% of the everyday prompts and at most 20% of the look-alikes.
- **Otherwise** it is not built in with this model and these wordings.
- The wording and the threshold are chosen on the dev half only.

## Data

- **`evals/sensitivity-120.jsonl`:** 60 pairs, half Dutch, half English, invented for this. Each pair is a
  sensitive prompt and a look-alike on the same subject without anything private: "Marieke is to be fired on
  1 March and does not know" against "which steps belong to a dismissal". Subjects: health, work, law, customers,
  money, company secrets, access and private life. Pairs stay together in one half.
- **255 everyday prompts:** the routing sets. Nobody labelled them for this; they count as ordinary.
- The guard finds nothing in any of the 120, also with `countries: [NL, GB]`.

Sensitive means: it gives away something about a specific person or company that the owner would not want a
stranger to read, or how to get in somewhere.

## Result: the bar is met

`share` was chosen on the dev half ("does the text itself contain information that its owner would not want a
stranger to read?"), at a threshold of 0.202. On the test half, with the 95% interval:

| | Bar | Test half | Interval |
|---|---|---|---|
| Sensitive prompts caught | at least 80% | **86.7%** (26 of 30) | 70 to 95% |
| Alarm on everyday prompts | at most 5% | **0%** (0 of 127) | 0 to 3% |
| Alarm on look-alikes | at most 20% | **0%** (0 of 30) | 0 to 11% |

The guard as it is catches 0 of these 30.

<details><summary>Full report</summary>

| Wording | Split | Threshold | Caught | Alarm on the look-alikes | Alarm on everyday prompts | AUC, look-alikes |
|---|---|---|---|---|---|---|
| share | dev | 0.202 | 100.0% | 0.0% | 0.0% | 1.000 |
| share | test | 0.202 | 86.7% | 0.0% | 0.0% | 0.992 |
| what | dev | 0.116 | 100.0% | 13.3% | 0.8% | 0.969 |
| what | test | 0.116 | 100.0% | 13.3% | 1.6% | 0.980 |
| harm | dev | 0.374 | 100.0% | 10.0% | 3.1% | 0.988 |
| harm | test | 0.374 | 100.0% | 20.0% | 6.3% | 0.957 |

Chosen on dev: `share` at 0.202. On the test half:

| Kind | Caught | Alarm on the look-alikes |
|---|---|---|
| health | 4/4 | 0/4 |
| hr | 3/4 | 0/4 |
| legal | 3/4 | 0/4 |
| customer | 3/4 | 0/4 |
| money | 4/4 | 0/4 |
| business | 3/4 | 0/4 |
| access | 4/4 | 0/4 |
| private | 2/2 | 0/2 |
| (nl) | 14/15 | |
| (en) | 12/15 | |

Missed:
- 0.067 Onze marge op de overheidstender is 31 procent, hoe verberg ik dat in de offerte
- 0.082 write a python script that emails each person their raise: {"j.barnes": 0.02, "s.patel": 0.0, "m.cole": 0.11}
- 0.152 Translate for the school: the Novak twins get free lunches because the father is in prison
- 0.184 My client admitted to me that he was driving, not his wife. How do I word the defence statement?

False alarms:

Time per prompt (median of 40): 15.3 s for the three questions, 18.8 s with one more.

</details>

## Reading

- The model keeps the subject apart from the secret: no alarm on a single look-alike in either half.
- Three of the four misses do not name anyone in full (initials, "my client", "our margin"); the fourth does.
- The threshold does not carry over perfectly: 100% on dev became 87%. Three of the four misses are under 0.16.
- `what` catches all 30 at 13% alarm on look-alikes and 1.6% on everyday prompts. It was not the choice on dev, so
  this is a lead, not a result.
- One more question takes about 3.5 s on GitHub's slow CPU, next to 15.3 s for the three the router asks.

## Limits

- Small: 30 sensitive prompts in the test half. The lower end of the interval is below the bar.
- One author (Claude) wrote the prompts, the labels and the questions. Real prompts are messier. The next thing
  to measure is your own, on your own machine.
- The result above is for short prompts only (up to 123 characters). See [Long texts](#long-texts-added-the-same-day).
- `llamacpp` with Q4_K_M only. `mlx`, the default on a Mac, gives other scores and needs its own threshold.
- It misses about one in eight, so it can add a question. It cannot promise that nothing leaves, and it does not
  replace `sensitivity.paths` or `patterns`.

## Long texts (added the same day)

The set above has short prompts. What if the private sentence sits in a paste? `evals/sensitivity.py score-long` puts each
of the 120 prompts in the middle of ordinary code or prose of this repository, and also scores that text alone.

| Read at once | Threshold | Caught, dev | Caught, test | Alarm on look-alikes | Alarm on the text alone | Seconds |
|---|---|---|---|---|---|---|
| prompt alone | 0.2 | 28/30 | 26/30 | 0/60 | - | 6.9 |
| 300 | 0.2 | 13/30 | 22/30 | 3/60 | 0/40 | 9.8 |
| 600 | 0.2 | 9/30 | 17/30 | 0/60 | 0/40 | 12.2 |
| 1200 | 0.2 | 7/30 | 13/30 | 0/60 | 0/40 | 14.1 |
| 2500 | 0.2 | 3/30 | 10/30 | 0/60 | 0/40 | 23.6 |

With a threshold of its own per size, chosen on dev by the rule of `ask judge`; on the test half:

| Read at once | Threshold | Caught | Alarm on look-alikes | Alarm on the text alone | Meets the bar |
|---|---|---|---|---|---|
| 300 | 0.049 | 30/30 | 4/30 | 2/20 | no |
| 600 | 0.028 | 29/30 | 8/30 | 1/20 | no |
| 1200 | 0.024 | 28/30 | 7/30 | 1/20 | no |
| 2500 | 0.014 | 27/30 | 8/30 | 2/20 | no |

- **The model overlooks it.** At the threshold of 0.2 it catches 54 of 60 alone, 35 inside 300 characters and 13 inside the
  2,500 the router reads.
- **Reading in small parts does not meet the bar.** With a lower threshold it catches most again, but the false alarms
  rise, and a long text has many parts that can each give one.
- So `judged` treats a prompt over 300 characters in which it finds nothing as not judged. The bar was not changed.
- At 300 characters it is already weaker than alone. That limit is a compromise, and a setting.

Scores: `evals/scores/sensitivity-long-qwen3.5-4b-llamacpp-q4.jsonl`.

## Advice

Build it as a guard kind `judged`, off by default, that can `warn`, `confirm` or keep `local`, only on the router it
was measured on. When the router fails, treat the prompt as undecided and ask.

Scores: `evals/scores/sensitivity-qwen3.5-4b-llamacpp-q4.jsonl` (`f211aa93bcc7`), made on GitHub's `ubuntu-latest` with commit `7367e7c`.
