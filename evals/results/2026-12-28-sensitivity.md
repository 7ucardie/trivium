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
