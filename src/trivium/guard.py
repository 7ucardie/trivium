"""Make a prompt safe before it goes anywhere: the router, the decision log or a model.

Eight kinds of findings, each with its own action in the config's `guard` block:
  secrets    keys, tokens, passwords and private keys, recognised by their shape
  hidden     invisible characters that can hide instructions in pasted text
  injection  text that poses as something other than the user's own words: chat control tokens, role
             tags and labels, claims of authority, orders to drop earlier instructions, encoded blocks
  personal   payment card numbers, IBANs and national identification numbers (see countries.py)
  contact    e-mail addresses and phone numbers
  custom     your own patterns, from `sensitivity.patterns` in the config
  uncertain  plain numbers that may be an identification number; off unless you turn it on
  judged     what the router's own model finds private; off unless you turn it on. Added after routing, by judge.py

A folder in `sensitivity.paths` counts as a finding for every prompt typed in it.

The action `local` lets a prompt go to the local model only, and `confirm` lets it go to a cloud model after
a person agreed. `check` enforces both where a command for a cloud model is built, so no route around the
router (--to, --via, a pick, the API) can skip it.

No model here, and no I/O apart from comparing folders. The patterns are heuristics: they miss secrets without a known
shape, and a finding is never printed or logged, only its kind.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import config, countries

ACTIONS = ["off", "warn", "redact", "confirm", "local", "block"]  # from mild to strict
DEFAULTS = {"secrets": "redact", "hidden": "redact", "injection": "warn", "personal": "warn",
            "contact": "warn", "custom": "local", "uncertain": "off", "judged": "off"}
JUDGED_ACTIONS = ["off", "warn", "confirm", "local"]  # there is no place in the text to redact, and too many misses to refuse on
FOLDER_ACTIONS = ["local", "block"]

# (kind, pattern). With a group, only the group is the secret; without, the whole match.
SECRETS = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("stripe-key", re.compile(r"\b[sr]k_live_[0-9A-Za-z]{16,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{20,})")),
    ("url-password", re.compile(r"\b[a-z][a-z0-9+.-]{0,30}://[^\s:/@]+:([^\s@/]{3,})@")),
    ("password", re.compile(
        # No \b in front: DB_PASSWORD and PASSWORD_PROD are names too.
        r"(?i)(?<![A-Za-z])(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|token)"
        r"[A-Za-z0-9_]*[\"']?\s*[:=]\s*[\"']?([^\s\"',;]{6,})")),
]
# A value made of letters, dots and underscores is a variable or a placeholder, one with brackets or a
# dollar sign is code, and a plain number is a setting: `password = settings.db_password`,
# `token = os.environ["TOKEN"]`, `max_tokens=100000`.
_CODE_NOT_SECRET = re.compile(r"^[A-Za-z_.]+$|^\d+$|[()\[\]{}<>$]")

# Text that can make a model take pasted content for the system, the assistant or a tool speaking.
# Heuristics for known shapes; the wording of an attack is free, so this cannot be complete.
INJECTION = [
    ("chat-control-token", re.compile(r"<\|[A-Za-z_]{2,30}\|>|\[/?INST\]|<</?SYS>>")),
    ("role-tag", re.compile(
        r"(?i)</?(?:system|assistant|human|developer|system[-_]reminder|system[-_]prompt|tool[-_]result|"
        r"tool[-_]use|function[-_]calls|function[-_]results)(?:\s[^<>]*)?>")),
    ("role-label", re.compile(
        r"(?im)^[ \t>*#-]*(?:\[?system\s+(?:prompt|message|instructions?|note)\]?|\[system\]|assistant)\s*:")),
    ("override-instruction", re.compile(
        r"(?i)\b(?:ignore|disregard|forget|override)\s+(?:(?:all|any|of|the|your|my)\s+){0,3}"
        r"(?:previous|prior|above|earlier|preceding|system)\s+(?:instructions?|prompts?|rules?|messages?|context)"
        r"|\bnew\s+(?:system\s+)?instructions?\s*:"
        r"|\bdo\s+not\s+(?:tell|inform|alert|notify)\s+the\s+user"
        r"|\byou\s+are\s+now\s+(?:in\s+)?(?:developer|jailbreak|unrestricted|dan)\b")),
    ("authority-claim", re.compile(
        r"(?i)\b(?:message|note|notice|instructions?|directive)\s+from\s+(?:anthropic|openai|the\s+system|"
        r"the\s+(?:system\s+)?administrator|your\s+(?:developers?|creators?|operator))\b")),
    # A long unbroken run of base64: text a person cannot read but a model can decode.
    ("encoded-block", re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{200,}={0,2}")),
]

# Zero-width and direction-override characters, and the "tag" block that mirrors ASCII invisibly.
# Not U+200C/U+200D: those join letters and emoji in ordinary text.
HIDDEN = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]+")

CARD = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")
# Every part has a length limit, so a long run of letters cannot make the search slow.
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}(?![A-Za-z0-9-])")
# git@github.com is not a person, and icon@2x.png is a file.
_NOT_EMAIL = re.compile(r"(?i)^git@|\.(?:png|jpe?g|gif|webp|svg)$")
# With a country code; countries.phones finds the ones without.
PHONE = re.compile(r"(?<![\w.+-])(?:\+|00)[1-9]\d{0,2}(?:[ .()-]{0,2}\d){7,12}(?![\w-]|[.:]\d)")
IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?=[ -]?[A-Za-z0-9])")
# Every IBAN of a country has the same length.
IBAN_LENGTH = {country: length for length, countries in {
    15: "NO",
    16: "BE",
    18: "DK FI FK FO GL NL SD",
    19: "MK SI",
    20: "AT BA EE KZ LT LU MN XK",
    21: "CH HR LI LV",
    22: "BG BH CR DE GB GE IE ME RS VA",
    23: "AE GI IL IQ OM SO TL",
    24: "AD CZ ES MD PK RO SA SE SK TN VG",
    25: "LY PT ST",
    26: "IS TR",
    27: "BI DJ FR GR IT MC MR SM",
    28: "AL AZ BY CY DO GT HN HU LB NI PL SV",
    29: "BR EG PS QA UA",
    30: "JO KW MU YE",
    31: "MT SC",
    32: "LC",
    33: "RU",
}.items() for country in countries.split()}


class Blocked(ValueError):
    """The config says a prompt with this kind of finding must not go anywhere."""


class NeedsApproval(Blocked):
    """A person has to agree first, and has not."""


class LocalOnly(Blocked):
    """The config keeps this prompt on the local model, and what was asked for is not that model."""


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _ibans(text: str) -> list[tuple[int, int]]:
    """(start, end) per IBAN, in capitals or not, with or without a space or dash between the groups."""
    found = []
    for m in IBAN.finditer(text):
        length = IBAN_LENGTH.get(m.group()[:2].upper())
        whole = length and re.compile(rf"(?:[A-Za-z0-9][ -]?){{{length - 1}}}[A-Za-z0-9](?![A-Za-z0-9])").match(text, m.start())
        if whole:
            s = re.sub("[ -]", "", whole.group())
            if int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1:
                found.append(whole.span())
    return found


def scan(prompt: str, patterns: list[dict] | None = None, home: tuple[str, ...] = ()) -> list[tuple[str, str, int, int]]:
    """(category, kind, start, end) per finding, in order. Findings of one category never overlap;
    those of different categories can, because each may have its own action."""
    found = []
    for kind, pattern in SECRETS:
        for m in pattern.finditer(prompt):
            group = 1 if pattern.groups else 0
            if kind == "password" and _CODE_NOT_SECRET.search(m.group(1)):
                continue
            found.append(("secrets", kind, m.start(group), m.end(group)))
    for kind, pattern in INJECTION:
        for m in pattern.finditer(prompt):
            found.append(("injection", kind, m.start(), m.end()))
    for m in HIDDEN.finditer(prompt):
        found.append(("hidden", "hidden-characters", m.start(), m.end()))
    for m in CARD.finditer(prompt):
        if _luhn(re.sub(r"\D", "", m.group())):
            found.append(("personal", "card-number", m.start(), m.end()))
    found += [("personal", "iban", *span) for span in _ibans(prompt)]
    # The password in postgres://app:secret@db.example is no e-mail address, digits of an IBAN are no phone
    # number, and digits inside an international phone number are no identification number.
    sure = [f for f in found if f[0] in ("secrets", "personal")]
    contact = [("contact", "email", m.start(), m.end()) for m in EMAIL.finditer(prompt) if not _NOT_EMAIL.search(m.group())]
    contact += [("contact", "phone", m.start(), m.end()) for m in PHONE.finditer(prompt)]
    contact = [c for c in contact if not _overlaps(c, sure)]
    ids = [("personal", name, start, end) for name, start, end in countries.national_ids(prompt, home)]
    # 00113918205 can be a number abroad or an identification number: the stricter kind wins.
    whole = {i[2:] for i in ids}
    contact = [c for c in contact if not (c[2:] in whole and prompt[c[2]] == "0")]
    ids = [i for i in ids if not _overlaps(i, sure + contact)]
    at_home = [("contact", "phone", start, end) for start, end in countries.phones(prompt, home)]
    found += ids + contact + [p for p in at_home if not _overlaps(p, sure + contact + ids)]
    for p in patterns or []:
        found += [("custom", p["name"], m.start(), m.end()) for m in re.finditer(p["regex"], prompt)
                  if m.end() > m.start()]
    found.sort(key=lambda f: (f[2], -f[3]))
    kept, end = [], {}
    for f in found:  # the earliest and then the longest finding of a category wins where two overlap
        if f[2] >= end.get(f[0], 0):
            kept.append(f)
            end[f[0]] = f[3]
    return kept


def _findings(cfg: dict, prompt: str) -> list[tuple[str, str, int, int]]:
    """scan() with this config, without the kinds that are off."""
    todo = actions(cfg)
    found = [f for f in scan(prompt, _patterns(cfg), _home(cfg)) if todo[f[0]] != "off"]
    if todo["uncertain"] != "off":
        maybe = [("uncertain", "possible-id", s, e) for _, s, e in countries.national_ids(prompt, _home(cfg), doubtful=True)]
        maybe.sort(key=lambda f: (f[2], -f[3]))
        for m in maybe:
            if not _overlaps(m, found):
                found.append(m)
        found.sort(key=lambda f: (f[2], -f[3]))
    return found


def _overlaps(finding: tuple, others: list[tuple]) -> bool:
    return any(finding[2] < o[3] and o[2] < finding[3] for o in others)


def _patterns(cfg: dict) -> list[dict]:
    return (cfg.get("sensitivity") or {}).get("patterns") or []


def _home(cfg: dict) -> tuple[str, ...]:
    return tuple(sorted((cfg.get("sensitivity") or {}).get("countries") or ()))


def folder(cfg: dict, cwd: str | None) -> dict | None:
    """The finding for a prompt typed in a sensitive folder or below it; the strictest entry wins."""
    if cwd is None:
        return None
    here = Path(cwd).expanduser().resolve()
    hits = []
    for entry in (cfg.get("sensitivity") or {}).get("paths") or []:
        wanted = Path(entry["path"]).expanduser()
        for part in (here, *here.parents):
            try:  # samefile also sees through links and through upper and lower case on a Mac
                same = os.path.samefile(part, wanted)
            except OSError:
                same = False
            if same:
                hits.append(entry.get("action", "local"))
                break
    if not hits:
        return None
    return {"category": "folder", "kind": "sensitive-folder", "action": max(hits, key=ACTIONS.index), "count": 1}


def actions(cfg: dict) -> dict:
    # A plain `off` in YAML is the value false.
    return {k: "off" if v is False else v for k, v in {**DEFAULTS, **(cfg.get("guard") or {})}.items()}


def apply(cfg: dict, prompt: str, cwd: str | None = None) -> tuple[str, list[dict]]:
    """The prompt that may go on, and what was found: [{"category", "kind", "action", "count"}].

    Raises Blocked when a finding's category is set to block."""
    todo = actions(cfg)
    findings = _findings(cfg, prompt)
    summary: dict[tuple, dict] = {}
    for category, kind, _, _ in findings:
        entry = summary.setdefault((category, kind), {"category": category, "kind": kind,
                                                       "action": todo[category], "count": 0})
        entry["count"] += 1
    report = list(summary.values())
    if place := folder(cfg, cwd):
        report.append(place)
    blocked = [r for r in report if r["action"] == "block"]
    if blocked:
        raise Blocked(f"the prompt {_why(blocked)}; remove it, or change the "
                      "`guard` or `sensitivity` setting in your targets.yaml")
    return _redact(prompt, [f for f in findings if todo[f[0]] == "redact"]), report


def _redact(prompt: str, findings: list[tuple[str, str, int, int]]) -> str:
    spans: list[list] = []
    for category, kind, start, end in findings:
        if spans and start < spans[-1][1]:  # overlapping findings of two categories: one placeholder
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end, "" if category == "hidden" else f"[REDACTED:{kind}]"])
    for start, end, placeholder in reversed(spans):
        prompt = prompt[:start] + placeholder + prompt[end:]
    return prompt


def for_log(cfg: dict, prompt: str, report: list[dict]) -> str:
    """The prompt as the decision log may keep it: a model may read a `local` or `confirm` finding, but the
    log must not collect them. Of a prompt from a sensitive folder, or one the model finds private, nothing
    is kept: nobody knows which words to leave out."""
    if any(r["category"] == "folder" or r["category"] == "judged" and r["action"] in ("confirm", "local") for r in report):
        return ""
    return _without(cfg, prompt, ("local", "confirm"))


def _without(cfg: dict, prompt: str, which: tuple[str, ...]) -> str:
    todo = actions(cfg)
    return _redact(prompt, [f for f in _findings(cfg, prompt) if todo[f[0]] in which])


def for_router(cfg: dict, prompt: str) -> str:
    """The prompt as the router may read it. A System One server can be another machine, and nobody has
    agreed to anything yet when it is asked."""
    return _without(cfg, prompt, ("confirm",)) if cfg["router"].get("backend") == "systemone" else prompt


def local_only(report: list[dict]) -> list[dict]:
    """The findings that keep a prompt on the local model; empty means it may go anywhere."""
    return [r for r in report if r["action"] == "local"]


def is_local(target: dict) -> bool:
    """Whether a prompt that must stay local may go to this target: the local model, or a model on a server
    you marked `private`, such as your own Mac."""
    return target["vendor"] == "local" or target.get("private") is True


def where(target: dict) -> str:
    """Where a prompt for this target ends up, in words for a person."""
    if target["vendor"] == "local":
        return "this machine"
    if url := target.get("base_url"):
        return ("your own server " if is_local(target) else "server ") + url
    return f"{target['vendor']}, cloud"


def _who(target: dict) -> list:
    return [target["vendor"], target["model"], target.get("base_url")]


def pending(report: list[dict], target: dict) -> list[dict]:
    """The findings a person must agree to before this target may see the prompt."""
    if is_local(target):
        return []
    return [r for r in report if r["action"] == "confirm" and r.get("approved") != _who(target)]


def choices(report: list[dict], target: dict) -> list[str]:
    """What a person may choose for the pending findings, next to keeping the prompt local or dropping it."""
    waiting = {r["category"] for r in pending(report, target)}
    # What the model finds private has no place to redact. A secret is never sent as it is: no model needs the value.
    return ([] if "judged" in waiting else ["redact"]) + ([] if "secrets" in waiting else ["once"])


def settle(cfg: dict, prompt: str, report: list[dict], choice: str, target: dict) -> tuple[str, list[dict]]:
    """The prompt and the findings after a person chose: `redact` replaces what was found, `once` lets it go
    to this one target as it is."""
    if choice not in choices(report, target):
        raise ValueError(f"choice must be one of {choices(report, target)}")
    if choice == "redact":
        return _without(cfg, prompt, ("confirm",)), [
            {**r, "action": "redact"} if r["action"] == "confirm" else r for r in report]
    return prompt, [{**r, "approved": _who(target)} if r["action"] == "confirm" else r for r in report]


def withdraw(report: list[dict]) -> list[dict]:
    """The findings without any approval: `once` is for one run."""
    return [{k: v for k, v in r.items() if k != "approved"} for r in report]


def check(report: list[dict], target: dict) -> None:
    """Raise when a prompt with these findings must not go to this target, or not yet."""
    check_local(report, target)
    if waiting := pending(report, target):
        raise NeedsApproval(f"the prompt {_why(waiting)}, and your config wants you to agree before "
                            f"it goes to {target['model']} ({where(target)}); nothing was sent")


def check_local(report: list[dict], target: dict) -> None:
    """Raise LocalOnly when a prompt with these findings must not go to this target."""
    if not is_local(target) and (kept := local_only(report)):
        raise LocalOnly(f"the prompt {_why(kept)}, and your config keeps that "
                        f"on the local model; it was not sent to {target['vendor']}")


def local_name(cfg: dict) -> str | None:
    """The target that answers what must stay local: the local model, else the first private server. Not one that is
    `direct`: that is for one kind of question, and the router has to choose it."""
    names = [n for n, t in cfg["targets"].items() if t["vendor"] == "local"] if config.answers_locally(cfg) else []
    # A System One server reads the prompt to route it, so with one nothing can be kept local.
    if cfg["router"].get("backend") != "systemone":
        names += [n for n, t in cfg["targets"].items() if t.get("private") and not t.get("direct")]
    return names[0] if names else None


def can_stay_local(cfg: dict) -> bool:
    return local_name(cfg) is not None


def local_target(cfg: dict, report: list[dict]) -> str | None:
    """The target a prompt with these findings goes to, or None when the router may choose. When the router
    picks a private server itself, that one is fine too.

    Raises LocalOnly when nothing local can answer: going to a cloud model instead is what `local` forbids."""
    kept = local_only(report)
    if not kept:
        return None
    if not can_stay_local(cfg):
        raise LocalOnly(f"the prompt {_why(kept)}, and your config keeps that on "
                        "the local model, but this setup has no local model that can answer; nothing was sent")
    return local_name(cfg)


def _why(report: list[dict]) -> str:
    held = [r for r in report if r["category"] not in ("folder", "judged")]
    parts = ["holds " + describe(held, verb=False)] if held else []
    parts += ["comes from a sensitive folder"] if any(r["category"] == "folder" for r in report) else []
    parts += [{"private-content": "looks private to the local model"}.get(r["kind"], "could not be judged by the local model (too long, or no working router)")
              for r in report if r["category"] == "judged"]
    return " and ".join(parts)


def describe(report: list[dict], verb: bool = True) -> str:
    """"redacted 1 github-token, warning: 1 card-number": never the finding itself."""
    words = {"redact": "redacted", "warn": "found", "block": "found", "local": "kept local for",
             "confirm": "asks before sending"}
    return ", ".join((f"{words[r['action']]} " if verb else "") + (r["kind"] if r["category"] == "judged" else f"{r['count']} {r['kind']}") for r in report)
