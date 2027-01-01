"""Load and validate targets.yaml."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from importlib.resources import files
from pathlib import Path

import yaml

USER_CONFIG = Path.home() / ".config" / "trivium" / "targets.yaml"
VENDORS = {"local", "claude", "codex"}
BACKENDS = ["semif", "laya", "systemone"]
# Backends that no longer exist, with what to tell someone whose config still names one.
REMOVED_BACKENDS = {
    "hybrid": "the hybrid backend (Laya for some questions, semif for the rest) was removed on 2026-11-24: "
              "on the 28 held-out prompts it routed 57.1% to the right target against 71.4% for semif. "
              "Set router.backend to semif; see CHANGELOG.md",
}
RUNTIMES = ["mlx", "torch", "llamacpp"]


def answers_locally(cfg: dict) -> bool:
    """Whether local targets can be answered: Laya, a System One server and llama.cpp only decide."""
    router = cfg["router"]
    return (router.get("backend", "semif") not in ("laya", "systemone")
            and router.get("runtime", "mlx") != "llamacpp")


def config_path() -> Path:
    if env := os.environ.get("TRIVIUM_CONFIG"):
        return Path(env).expanduser()
    if USER_CONFIG.exists():
        return USER_CONFIG
    return Path(str(files("trivium") / "targets.yaml"))


def calibration_path() -> Path:
    """Where `ask calibrate --write` keeps fitted temperatures, apart from the hand-edited config."""
    if env := os.environ.get("TRIVIUM_CALIBRATION"):
        return Path(env).expanduser()
    return USER_CONFIG.parent / "calibration.yaml"


def overrides_path() -> Path:
    """Where POST /api/targets keeps the model and effort another application chose per target."""
    if env := os.environ.get("TRIVIUM_TARGET_OVERRIDES"):
        return Path(env).expanduser()
    return USER_CONFIG.parent / "target-overrides.yaml"


# Only what to run, not where a rule points: vendor, tier and the rules stay in the hand-edited config.
OVERRIDABLE = ("model", "effort")
# The value ends up on a command line and in a launch script.
_PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}")


def apply_overrides(cfg: dict, overrides: dict) -> None:
    """Set model and effort per target, in place. `effort: null` takes the effort away."""
    if not isinstance(overrides, dict):
        raise ValueError("target overrides: needs {target: {model, effort}}")
    for name, fields in overrides.items():
        if name not in cfg["targets"]:
            raise ValueError(f"target override {name!r}: unknown target, choose from {sorted(cfg['targets'])}")
        if not isinstance(fields, dict) or not fields or set(fields) - set(OVERRIDABLE):
            raise ValueError(f"target override {name!r}: needs one or both of {list(OVERRIDABLE)}")
        for key, value in fields.items():
            if value is None and key == "effort":
                continue
            if not isinstance(value, str) or not _PLAIN.fullmatch(value):
                raise ValueError(f"target override {name!r}: {key} must be a plain name such as claude-haiku-5-5")
        cfg["targets"][name] = {**cfg["targets"][name], **fields}


def write_overrides(cfg: dict, overrides: dict) -> Path:
    """Apply the overrides to cfg and keep them for the next start. Nothing is written if one is wrong."""
    path = overrides_path()
    kept = (yaml.safe_load(path.read_text()) if path.exists() else None) or {}
    apply_overrides({"targets": dict(cfg["targets"])}, overrides)  # all or nothing
    for name, fields in overrides.items():
        kept[name] = {**kept.get(name, {}), **fields}
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".tmp")
    scratch.write_text("# Written by POST /api/targets. Per target: the model and effort to use instead of\n"
                       "# the ones in targets.yaml. Delete a line, or this file, to go back.\n"
                       + yaml.safe_dump(kept, sort_keys=False))
    os.replace(scratch, path)  # a reader never sees half a file
    apply_overrides(cfg, overrides)
    return path


def load(path: Path | None = None) -> dict:
    cfg = yaml.safe_load((path or config_path()).read_text())
    chosen = overrides_path()
    if chosen.exists():
        try:
            apply_overrides(cfg, yaml.safe_load(chosen.read_text()) or {})
        except (ValueError, yaml.YAMLError) as error:
            raise ValueError(f"{chosen}: {error}") from error
    written = calibration_path()
    if written.exists():
        # Fitted values override the config's calibration block, backend by backend.
        cfg["calibration"] = {**(cfg.get("calibration") or {}), **(yaml.safe_load(written.read_text()) or {})}
    validate(cfg)
    for entry in (cfg.get("sensitivity") or {}).get("paths") or []:
        if not Path(entry["path"]).expanduser().is_dir() and entry["path"] not in _warned:
            _warned.add(entry["path"])
            print(f"trivium: sensitivity.paths: {entry['path']} is not a folder here, so it protects nothing",
                  file=sys.stderr)
    return cfg


def write_calibration(backend: str, temperatures: dict) -> Path:
    path = calibration_path()
    current = yaml.safe_load(path.read_text()) if path.exists() else {}
    current = current or {}
    current[backend] = {q: round(float(t), 4) for q, t in temperatures.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Written by `ask calibrate --write`. Per backend, per question: p ** (1/T).\n"
                    + yaml.safe_dump(current, sort_keys=False))
    return path


def correction_path() -> Path:
    """Where `ask correct --write` keeps the fitted correction models, one per backend."""
    if env := os.environ.get("TRIVIUM_CORRECTION"):
        return Path(env).expanduser()
    return USER_CONFIG.parent / "correction.json"


def measured_router(cfg: dict, backend: str) -> dict:
    """What a correction model's scores depend on: the router, its weights and the question wording."""
    r = cfg["router"]
    return {"backend": backend, "runtime": r.get("runtime", "mlx"), "model": r.get("model"),
            "revision": r.get("revision"), "gguf": r.get("gguf"), "gguf_repo": r.get("gguf_repo"),
            "questions": hashlib.sha256(json.dumps(cfg["questions"], sort_keys=True).encode()).hexdigest()[:16]}


_warned: set = set()


def correction(cfg: dict, backend: str) -> dict | None:
    """The correction model for this backend when router.correction is on: your own fit
    (`ask correct --write`) first, else the shipped one if this is the router it was measured on."""
    if not cfg["router"].get("correction"):
        return None
    from . import correct

    path = correction_path()
    model = (json.loads(path.read_text()) if path.exists() else {}).get(backend)
    if not model:
        path = "the shipped correction model"
        shipped = json.loads((files("trivium") / "correction.json").read_text()).get(backend)
        # Scores of another runtime, model or question wording differ: never apply it there.
        if shipped and shipped["fitted_for"] == measured_router(cfg, backend):
            model = shipped
    if not model:
        if backend not in _warned:
            _warned.add(backend)
            print(f"trivium: router.correction is on, but no correction model fits this {backend} router; "
                  "routing uncorrected. Fit one with `ask correct <labelled prompts> --write`", file=sys.stderr)
        return None
    if model["layout"] != correct.layout(cfg["questions"]):
        raise ValueError(f"the correction model in {path} was fitted for other questions or options; "
                         "fit it again with `ask correct <labelled prompts> --write`")
    return model


def write_correction(backend: str, model: dict) -> Path:
    path = correction_path()
    current = json.loads(path.read_text()) if path.exists() else {}
    current[backend] = model
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current))
    return path


def option_weights(cfg: dict) -> dict:
    """{question: {option: weight}} from `option_weights`; empty means none."""
    return cfg.get("option_weights") or {}


def temperatures(cfg: dict, backend: str) -> dict:
    """Per-question temperatures fitted by `ask calibrate` for this backend; empty means raw."""
    return (cfg.get("calibration") or {}).get(backend) or {}


ROUTER_IDENTITY = ("runtime", "model", "revision", "gguf", "gguf_repo")  # which router scores come from


def listen_address(cfg: dict) -> tuple[str, int] | None:
    """(address, port) of router.remote_listen, or None when no other machine may use this router."""
    value = cfg["router"].get("remote_listen")
    if not value:
        return None
    host, _, port = str(value).rpartition(":")
    return host, int(port)


def validate(cfg: dict) -> None:
    questions, targets = cfg["questions"], cfg["targets"]
    if removed := REMOVED_BACKENDS.get(cfg["router"].get("backend", "semif")):
        raise ValueError(f"router.backend: {removed}")
    if cfg["router"].get("backend", "semif") not in BACKENDS:
        raise ValueError(f"router.backend must be one of {BACKENDS}")
    url, listen = cfg["router"].get("url"), cfg["router"].get("remote_listen")
    if url and not re.fullmatch(r"https?://[^\s/\"'@]+/?", str(url)):
        raise ValueError("router.url needs the root of `ask serve` on another machine, e.g. http://100.64.0.5:8766")
    if listen and not re.fullmatch(r"[A-Za-z0-9.-]+:\d{1,5}", str(listen)):
        raise ValueError("router.remote_listen needs an address of this machine and a port, e.g. 100.64.0.5:8766")
    if listen and listen_address(cfg)[1] == cfg["router"].get("port"):
        raise ValueError("router.remote_listen needs another port than router.port")
    if url and listen:
        raise ValueError("router.url and router.remote_listen exclude each other: one machine has the model")
    if cfg["router"].get("runtime", "mlx") not in RUNTIMES:
        raise ValueError(f"router.runtime must be one of {RUNTIMES}")
    for backend, temps in (cfg.get("calibration") or {}).items():
        if backend in REMOVED_BACKENDS:
            continue  # temperatures left over in calibration.yaml: unused, not worth refusing to start for
        if backend not in BACKENDS:
            raise ValueError(f"calibration: unknown backend {backend!r}")
        for q, t in (temps or {}).items():
            if q not in questions or not (isinstance(t, (int, float)) and t > 0):
                raise ValueError(f"calibration.{backend}.{q}: needs a known question and a positive number")
    for qid, q in questions.items():
        if not 2 <= len(q["options"]) <= 16:
            raise ValueError(f"question {qid}: needs 2-16 options (semif limit)")
    for name, t in targets.items():
        if t.get("vendor") not in VENDORS:
            raise ValueError(f"target {name}: vendor must be one of {sorted(VENDORS)}")
        if not t.get("model") or not t.get("tier"):
            raise ValueError(f"target {name}: needs model and tier")
        if "base_url" in t:
            if t["vendor"] != "claude" or not re.fullmatch(r"https?://[^\s\"']+", str(t["base_url"])):
                raise ValueError(f"target {name}: base_url needs vendor claude and an http(s) URL, e.g. http://mymac.local:8000")
        elif only := {"private", "fallback", "context", "api_key_env", "direct"} & set(t):
            raise ValueError(f"target {name}: {', '.join(sorted(only))} needs a base_url")
        for flag in ("private", "direct"):
            if not isinstance(t.get(flag, False), bool):
                raise ValueError(f"target {name}: {flag} must be true or false")
        if "fallback" in t and "base_url" in targets.get(t["fallback"], {"base_url": None}):
            raise ValueError(f"target {name}: fallback needs a target without a base_url, e.g. claude-haiku")
    for key in ("default", "fallback"):
        if cfg[key] not in targets:
            raise ValueError(f"{key}: unknown target {cfg[key]!r}")
    for i, rule in enumerate(cfg["rules"]):
        if rule["to"] not in targets:
            raise ValueError(f"rule {i}: unknown target {rule['to']!r}")
        for qid, want in rule["when"].items():
            if qid not in questions:
                raise ValueError(f"rule {i}: unknown question {qid!r}")
            for option in want if isinstance(want, list) else [want]:
                if option not in questions[qid]["options"]:
                    raise ValueError(f"rule {i}: {qid} has no option {option!r}")
    for qid, weights in (cfg.get("option_weights") or {}).items():
        if qid not in questions:
            raise ValueError(f"option_weights: unknown question {qid!r}")
        for option, w in (weights or {}).items():
            if option not in questions[qid]["options"] or not (isinstance(w, (int, float)) and w > 0):
                raise ValueError(f"option_weights.{qid}.{option}: needs a known option and a positive number")
    from .guard import ACTIONS, DEFAULTS, FOLDER_ACTIONS, JUDGED_ACTIONS

    for category, action in (cfg.get("guard") or {}).items():
        if category not in DEFAULTS or (action is not False and action not in ACTIONS):  # YAML reads off as false
            raise ValueError(f"guard.{category}: needs one of {sorted(DEFAULTS)} and one of {ACTIONS}")
    judged = (cfg.get("guard") or {}).get("judged") or "off"
    if judged not in JUDGED_ACTIONS:
        raise ValueError(f"guard.judged: needs one of {JUDGED_ACTIONS}")
    if judged != "off" and cfg["router"].get("backend", "semif") != "semif":
        raise ValueError("guard.judged needs the semif router: the others cannot answer an extra question here")
    sensitivity = cfg.get("sensitivity") or {}
    if not isinstance(sensitivity, dict) or set(sensitivity) - {"countries", "paths", "patterns", "confirm_timeout", "judge_max_chars"}:
        raise ValueError("sensitivity: needs `countries`, `paths`, `patterns`, `confirm_timeout` or `judge_max_chars`")
    timeout = sensitivity.get("confirm_timeout", 60)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError(f"sensitivity.confirm_timeout: {timeout!r} needs a number of seconds above 0")
    longest = sensitivity.get("judge_max_chars", 300)
    if isinstance(longest, bool) or not isinstance(longest, int) or longest < 0:
        raise ValueError(f"sensitivity.judge_max_chars: {longest!r} needs a number of characters")
    from .countries import known

    home = sensitivity.get("countries") or []
    # A plain NO in YAML is the value false, not Norway.
    if not isinstance(home, list) or any(not isinstance(c, str) or c not in known() for c in home):
        raise ValueError(f"sensitivity.countries: {home!r} needs two-letter codes such as NL or 'NO' (with quotes)")
    for entry in sensitivity.get("paths") or []:
        if (not isinstance(entry, dict) or set(entry) - {"path", "action"} or not isinstance(entry.get("path"), str)
                or not Path(entry["path"]).expanduser().is_absolute()
                or entry.get("action", "local") not in FOLDER_ACTIONS):
            raise ValueError(f"sensitivity.paths: {entry!r} needs an absolute `path` and an action from {FOLDER_ACTIONS}")
    for entry in sensitivity.get("patterns") or []:
        if (not isinstance(entry, dict) or set(entry) != {"name", "regex"} or not isinstance(entry["regex"], str)
                or not isinstance(entry["name"], str) or not _PLAIN.fullmatch(entry["name"])):
            raise ValueError(f"sensitivity.patterns: {entry!r} needs a plain `name` and a `regex`")
        try:
            empty = re.compile(entry["regex"]).search("")
        except re.error as error:
            raise ValueError(f"sensitivity.patterns.{entry['name']}: {error}") from error
        if empty:
            raise ValueError(f"sensitivity.patterns.{entry['name']}: the regex also matches empty text")
    for qid in cfg.get("min_confidence", {}):
        if qid not in questions:
            raise ValueError(f"min_confidence: unknown question {qid!r}")
