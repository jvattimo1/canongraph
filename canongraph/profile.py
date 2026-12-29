"""Profiles + the normative resolver.

A *profile* is a named, self-contained memory living at ``~/.canongraph/<name>/``:
``topology.yaml`` + ``log.sqlite`` + ``graph.kuzu`` + ``profile.json`` (metadata).
The active profile is recorded in ``~/.canongraph/config.json``. Every surface
(serve, CLI, viewer, export) resolves the target through ``resolve_profile`` so
writes can never silently land in the wrong store (spec §6)."""
import json
import os
import re
import shutil
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Optional

from . import osport


class ProfileError(RuntimeError):
    """A profile could not be resolved or created."""


# Names reserved from the retired guided tour; still refused as a rename source or target so an
# older install that has these sandboxes on disk keeps them stable.
TUTORIAL_PROFILES = ("tutorial", "tutorial-2")


# Profile names are joined onto canongraph_home() to form an on-disk path, so an unvalidated
# name like "../../x" or "/abs" would escape ~/.canongraph/. Restrict to a safe character set
# and explicitly reject "."/".."/path separators.
_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\Z")


def _validate_profile_name(name: str) -> str:
    seps = {"/", "\\", os.sep}
    if os.altsep:
        seps.add(os.altsep)
    if (not name or name in (".", "..") or any(s in name for s in seps)
            or not _PROFILE_NAME_RE.match(name)):
        raise ProfileError(
            f"invalid profile name {name!r}: use only letters, digits, '.', '_', '-' "
            "(no path separators, and not '.' or '..')")
    if name.casefold() in RESERVED_FOLDERS:            # cg259: the folder archived projects live in
        raise ProfileError(_RESERVED_SENTENCE.format(name=name))
    return name


# cg290: folders that live beside the projects in the home folder. A project of one of these names
# (or a case twin: the Mac's disk does not tell them apart) would share its folder.
RESERVED_FOLDERS = ("_archive", ".going-away")
_RESERVED_SENTENCE = ("The name {name!r} cannot be used for a project: names starting with a dot, "
                      "and _archive, are kept for CanonGraph's own folders.")


def validate_new_profile_name(name: str) -> str:
    """cg290: the rule for a name a project is about to GET (create, rename to, restore, import).
    On top of `_validate_profile_name`: nothing starting with a dot, and no reserved folder name in
    any case. Projects that already exist under older names are still readable, never created."""
    _validate_profile_name(name)
    if name.startswith("."):
        raise ProfileError(_RESERVED_SENTENCE.format(name=name))
    return name


def _chmod(path: str, mode: int) -> None:
    """Best-effort chmod for data-at-rest hardening. POSIX-only + swallow errors so it never
    crashes on Windows (where chmod is largely a no-op) or on exotic filesystems."""
    if os.name != "posix":
        return
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _secure_dir(path: str, mode: int = 0o700) -> None:
    """makedirs(exist_ok) + lock the directory to owner-only (0o700), so a co-user on a shared
    host can't read a private memory under ~/.canongraph/."""
    os.makedirs(path, exist_ok=True)
    _chmod(path, mode)


class ProfileConflict(ProfileError):
    """The selected profile conflicts with ambient CG_* settings; refuse to proceed."""


@dataclass(frozen=True)
class ResolvedProfile:
    name: str            # "default", a user name, or "adhoc"
    root: str            # profile directory ("" for the ad-hoc env case)
    topology_path: str   # path to the topology YAML to load
    data_dir: str        # where the embedded log + graph live
    backend: str         # "embedded"
    source: str          # which precedence rule resolved it (for `doctor`)
    meta: dict = field(default_factory=dict)


def canongraph_home() -> str:
    """Root dir for all profiles. Honors CANONGRAPH_HOME (tests + power users). Always a
    fully-resolved absolute path (relative CANONGRAPH_HOME values, and symlinks, are
    normalized) so downstream path comparisons don't depend on CWD or symlink layout."""
    home = os.environ.get("CANONGRAPH_HOME") or os.path.expanduser("~/.canongraph")
    return os.path.realpath(home)


def profile_dir(name: str) -> str:
    _validate_profile_name(name)
    return os.path.join(canongraph_home(), name)


def _profile_meta_path(root: str) -> str:
    return os.path.join(root, "profile.json")


def _load_json(path: str):
    """json.load wrapped so a corrupt file raises a friendly, actionable ProfileError
    instead of a raw JSONDecodeError leaking out of an internal read helper."""
    with open(path, encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError as e:
            raise ProfileError(
                f"{path} is corrupt (invalid JSON): {e}; delete or repair it, or run "
                f"`canongraph init`") from e


def _atomic_write_json(path: str, obj: dict, **dump_kwargs) -> None:
    """Write JSON atomically: write to a sibling .tmp file, then os.replace() it into
    place, so readers never observe a partially-written source-of-truth file."""
    # A UNIQUE temp name (cg33): with one shared "<path>.tmp", two concurrent writers truncated
    # each other's file and the second os.replace() raised FileNotFoundError — a fresh engine
    # answered 500 to its first concurrent requests while they all created `default`.
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, **dump_kwargs)
        osport.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    # Data-at-rest hardening: config.json / profile.json can hold private metadata; keep them
    # owner-only (best-effort/POSIX).
    _chmod(path, 0o600)


def read_profile_meta(root: str) -> dict:
    path = _profile_meta_path(root)
    if os.path.exists(path):
        return _load_json(path)
    return {}


def write_profile_meta(root: str, meta: dict) -> None:
    _secure_dir(root)
    _atomic_write_json(_profile_meta_path(root), meta, indent=2, sort_keys=True)


def read_embedder_meta(root: str):
    """The recorded embedder identity dict for a profile, or None if none is recorded (the
    reserved profile.json ``"embedder"`` key is absent/null). Thin wrapper over
    read_profile_meta so callers don't reach into the raw meta shape."""
    return read_profile_meta(root).get("embedder")


def write_embedder_meta(root: str, identity: dict) -> None:
    """Record an embedder identity under the profile.json ``"embedder"`` key, preserving the
    rest of the meta. Atomic via write_profile_meta."""
    meta = read_profile_meta(root)
    meta["embedder"] = identity
    write_profile_meta(root, meta)


def read_prune_policy(root: str):
    """The recorded per-instance pruning-policy override dict (reserved profile.json ``"pruning"``
    key), or None if absent. Layered OVER the topology's ``PruningPolicyDef`` and UNDER the
    CG_PRUNE_* environment (Fable #20). Thin wrapper over read_profile_meta so callers don't reach
    into the raw meta shape."""
    return read_profile_meta(root).get("pruning")


def write_prune_policy(root: str, policy: dict) -> None:
    """Record a pruning-policy override under profile.json ``"pruning"``, preserving the rest of the
    meta. Atomic via write_profile_meta."""
    meta = read_profile_meta(root)
    meta["pruning"] = policy
    write_profile_meta(root, meta)


# ── Capture config (Fable F4/P6) ──────────────────────────────────────────────────────────────
# Capture settings (auto-capture on/off, the Stop-hook opt-in, structured-capture mode, the
# demote/promote confidence floor, the substance-gate thresholds, session-doc TTL) used to live
# ONLY in scattered env vars -- invisible and unreachable from a GUI-launched hook, which inherits
# the launching app's environment, not your shell's (F4: "looks on in your terminal, is off in
# reality"). This moves them into a reserved profile.json "capture" key (visible, atomic,
# changeable from chat via `configure_capture`), with env kept as a documented, still-honored
# override for power users. Mirrors the "pruning" override above exactly.

DEFAULT_CAPTURE_CONFIG = {
    "auto": True,            # master on/off for automatic capture (SessionEnd + Stop hooks)
    "stop_hook": False,       # as-you-work incremental capture (mirrors CANONGRAPH_STOP_CAPTURE)
    "structured": "in-session",   # "in-session" | "legacy" | "off" (mirrors
                                   # CANONGRAPH_STRUCTURED_AUTOCAPTURE=legacy/unset/off)
    "demote_floor": 0.35,    # confidence floor for auto-promotion of a demoted target
    # ── D9: the bar a proposal's own confidence must clear to be accepted with no human ──────
    #
    # It lives HERE, in the one capture-config precedence resolver, alongside `demote_floor` and
    # for the same reason cli.py:77 spells out at length: when two resolvers answer "what is this
    # profile's floor?" separately, a CLI write and an MCP write on the SAME memory can materialize
    # different results and nothing notices. A second, parallel config path for a second confidence
    # bar would recreate that bug exactly, so this gets defaults < profile.json `capture` < env
    # (CG_AUTO_ACCEPT_MIN), the same ladder every field above it gets.
    #
    # WHY 0.90, AND WHAT IT IS NOT. The repo's one MEASURED threshold, `_RESOLVE_CONFIDENT_MIN =
    # 0.85`, was chosen as the lowest point of a precision plateau over 35 labelled probes, with
    # the sweep recorded in tests/eval/thresholds.py. That number is NOT transferable here and
    # copying it would borrow its authority without its evidence: 0.85 grades a SIMILARITY SCORE
    # the engine computes itself and can re-measure at will, while this grades an AGENT'S
    # SELF-ASSESSMENT — produced by a process that has read the document, and for which this repo
    # has no calibration data at all. There is no plateau to sit at the bottom of yet.
    # So the bar is set STRICTER than the measured precedent rather than equal to it, because the
    # two errors are not symmetric: a bar set too high costs review clicks, while a bar set too low
    # puts a wrong fact into the graph where `search` and `describe_entity` will hand it to someone
    # as true. 0.90 also sits above the band where self-reported confidence is most obviously
    # uninformative ("0.8, probably") while still clearing the "the document states it outright"
    # case the extraction prompt scores at ~0.95.
    # ⚠️ THIS NUMBER IS PROVISIONAL AND UNMEASURED, and should not be quoted as if it were not.
    # What would settle it: a sweep in the shape of thresholds.py's — a labelled set of agent-scored
    # proposals over a real deck, precision of the auto-accepted set at 0.80/0.85/0.90/0.95 — and
    # then this default moves to the measured plateau, in whichever direction it turns out to be.
    #
    # Set it ABOVE 1.0 (conventionally 2.0) to turn automatic acceptance OFF entirely: a minimum
    # above the top of the confidence range is unreachable by construction, so there is no separate
    # on/off flag to disagree with the number.
    "auto_accept_min": 0.90,
    "min_turns": 3,          # substance-gate: minimum extracted turns to keep a session doc
    "min_chars": 400,        # substance-gate: minimum extracted characters to keep a session doc
    "ttl_days": 45,          # informational default session-doc TTL (topology `pruning:` still
                             # governs actual aging; this is the value docs/`init` point users at)
}

# The only recognized values for the "structured" field.
_VALID_STRUCTURED = {"in-session", "legacy", "off"}


def _env_present(env, name) -> bool:
    v = env.get(name)
    return v is not None and str(v).strip() != ""


def _env_float(env, name):
    try:
        return float(env[name])
    except (KeyError, TypeError, ValueError):
        return None


def _env_int(env, name):
    try:
        return int(env[name])
    except (KeyError, TypeError, ValueError):
        return None


def capture_config(root: str):
    """The recorded per-instance capture-config override dict (reserved profile.json ``"capture"``
    key), or None if absent. Layered OVER ``DEFAULT_CAPTURE_CONFIG`` and UNDER the
    CANONGRAPH_*/CAPTURE_*/CG_PRUNE_MIN_CONFIDENCE environment by ``effective_capture_config``
    (Fable F4/P6). Thin wrapper over read_profile_meta, mirroring ``read_prune_policy``."""
    return read_profile_meta(root).get("capture")


def write_capture_config(root: str, capture: dict) -> None:
    """Record a capture-config override under profile.json ``"capture"``, preserving the rest of
    the meta. Atomic via write_profile_meta (owner-only, 0600). Mirrors ``write_prune_policy``."""
    meta = read_profile_meta(root)
    meta["capture"] = capture
    write_profile_meta(root, meta)


def capture_env_overrides(env=None) -> dict:
    """The capture-config fields the AMBIENT ENVIRONMENT explicitly overrides right now, as a
    plain ``{field: value}`` dict (only fields an env var actually sets are present) — the env
    HALF of ``effective_capture_config``'s precedence (defaults < profile < env), factored out so
    both the resolver and `canongraph capture config`'s human-readable "show" output (which wants
    to explain WHY a value is what it is) share the exact same env-detection logic.

    Mapping (documented once, here):
      stop_hook   <- CANONGRAPH_STOP_CAPTURE   ("1" -> True, anything else set -> False)
      auto        <- CANONGRAPH_NO_AUTOCAPTURE ("1" -> auto False, anything else set -> True)
      structured  <- CANONGRAPH_STRUCTURED_AUTOCAPTURE ("legacy" -> "legacy"; "0"/"off" -> "off";
                     any other set value, e.g. the RETIRED plain "1", is not a recognized token and
                     is ignored -- F4/P3: a bare "1" no longer activates anything)
      demote_floor <- CG_PRUNE_MIN_CONFIDENCE, else the legacy CANONGRAPH_DEMOTE_FLOOR alias
      min_turns   <- CAPTURE_MIN_TURNS
      min_chars   <- CAPTURE_MIN_CHARS
      auto_accept_min <- CG_AUTO_ACCEPT_MIN (D9; > 1.0 disables automatic acceptance)
    ``ttl_days`` has no env override today (profile-only)."""
    env = os.environ if env is None else env
    out = {}
    if _env_present(env, "CANONGRAPH_STOP_CAPTURE"):
        out["stop_hook"] = str(env["CANONGRAPH_STOP_CAPTURE"]).strip() == "1"
    if _env_present(env, "CANONGRAPH_NO_AUTOCAPTURE"):
        out["auto"] = str(env["CANONGRAPH_NO_AUTOCAPTURE"]).strip() != "1"
    if _env_present(env, "CANONGRAPH_STRUCTURED_AUTOCAPTURE"):
        raw = str(env["CANONGRAPH_STRUCTURED_AUTOCAPTURE"]).strip()
        if raw == "legacy":
            out["structured"] = "legacy"
        elif raw in ("0", "off"):
            out["structured"] = "off"
        # any other value (notably the retired plain "1") is not a recognized token -> no override
    floor = None
    if _env_present(env, "CG_PRUNE_MIN_CONFIDENCE"):
        floor = _env_float(env, "CG_PRUNE_MIN_CONFIDENCE")
    elif _env_present(env, "CANONGRAPH_DEMOTE_FLOOR"):
        floor = _env_float(env, "CANONGRAPH_DEMOTE_FLOOR")
    if floor is not None:
        out["demote_floor"] = floor
    if _env_present(env, "CG_AUTO_ACCEPT_MIN"):
        # No legacy alias: this field is new with D9, so there is no older spelling to honour.
        # A MALFORMED value is ignored (no override) rather than treated as 0 — `_env_float`
        # returns None — because a typo'd env var must never silently LOWER the bar on automatic
        # writes into the graph; the profile/default value stands and the user sees the old
        # behaviour rather than a permissive one.
        v = _env_float(env, "CG_AUTO_ACCEPT_MIN")
        if v is not None:
            out["auto_accept_min"] = v
    if _env_present(env, "CAPTURE_MIN_TURNS"):
        v = _env_int(env, "CAPTURE_MIN_TURNS")
        if v is not None:
            out["min_turns"] = v
    if _env_present(env, "CAPTURE_MIN_CHARS"):
        v = _env_int(env, "CAPTURE_MIN_CHARS")
        if v is not None:
            out["min_chars"] = v
    return out


def resolve_capture_config(capture_override: Optional[dict], env=None) -> dict:
    """The PURE precedence resolver behind ``effective_capture_config`` (Fable F4/P6/P6-review):
    built-in defaults < ``capture_override`` (a plain ``{field: value}`` dict, typically
    ``profile_meta.get("capture")``) < ambient environment (env WINS -- a documented power-user
    escape hatch). Factored out so a caller that ALREADY has ``profile_meta`` in memory (notably
    ``prune.PrunePolicy.resolve``, which is handed ``profile_meta`` rather than a profile ``root``
    path) resolves the EXACT same precedence WITHOUT a second disk read of profile.json -- so the
    demote (prune) and promote (server) sides can never observe two different reads of the same
    profile and disagree. ``effective_capture_config`` is now a thin ``root``-reading wrapper over
    this."""
    env = os.environ if env is None else env
    cfg = dict(DEFAULT_CAPTURE_CONFIG)
    for k, v in (capture_override or {}).items():
        if k in cfg and v is not None:
            cfg[k] = v
    cfg.update(capture_env_overrides(env))
    return cfg


def effective_capture_config(root: str, env=None) -> dict:
    """The ONE place capture-config precedence is resolved (Fable F4/P6): built-in defaults <
    profile.json ``"capture"`` override < ambient environment (env WINS -- a documented power-user
    escape hatch). ``root`` may be falsy (an ad-hoc env-only target, e.g. ``ResolvedProfile.root ==
    ""``) -- then only defaults + env apply, matching a no-profile-block resolution exactly.

    A profile with NO ``"capture"`` key and no relevant env var set returns
    ``DEFAULT_CAPTURE_CONFIG`` unchanged -- BYTE-IDENTICAL to every consumer's pre-P6 hardcoded
    default, which is the load-bearing regression guard for this whole feature: existing
    deployments with no profile capture block and no env override must see NO behavior change."""
    return resolve_capture_config(capture_config(root) if root else None, env=env)


def capture_demote_floor_override(capture_override: Optional[dict], env=None) -> Optional[float]:
    """None UNLESS something EXPLICITLY sets a demote floor -- a profile.json
    ``capture.demote_floor`` override, or the ``CG_PRUNE_MIN_CONFIDENCE`` / legacy
    ``CANONGRAPH_DEMOTE_FLOOR`` environment -- as distinct from the value
    ``resolve_capture_config``/``DEFAULT_CAPTURE_CONFIG`` always returns (which falls back to a
    baked-in 0.35 even with no override at all). ``prune.PrunePolicy.resolve`` uses THIS (not the
    always-defined resolved value) to decide whether to lift an EXEMPT default/document tier to
    'soft' (the "confidence-only" shortcut) -- so a stock profile with no pruning policy and no
    capture override still prunes NOTHING (today's behavior; see
    ``test_default_exempt_selects_nothing``), while an explicit override -- profile OR env --
    engages the shortcut exactly as the pre-existing ``CG_PRUNE_MIN_CONFIDENCE``-only behavior did."""
    env = os.environ if env is None else env
    env_over = capture_env_overrides(env)
    if "demote_floor" in env_over:
        return env_over["demote_floor"]
    val = (capture_override or {}).get("demote_floor")
    return float(val) if val is not None else None


def _coerce_capture_bool(v):
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"expected a boolean (true/false), got {v!r}")


def validate_capture_fields(fields: dict) -> dict:
    """Validate + coerce a ``{field: raw_value}`` dict (as given to the ``configure_capture`` MCP
    tool or the CLI's ``capture config --set key=value``) into properly-typed values. Rejects an
    unknown field, or a value out of range/malformed, with a ``ValueError`` naming the offending
    field -- raised BEFORE anything is returned, so a caller never persists a half-valid update."""
    out = {}
    for k, v in fields.items():
        if k not in DEFAULT_CAPTURE_CONFIG:
            raise ValueError(
                f"unknown capture config field {k!r}; valid fields: "
                + ", ".join(sorted(DEFAULT_CAPTURE_CONFIG)))
        if v is None:
            out[k] = None
            continue
        if k in ("auto", "stop_hook"):
            out[k] = _coerce_capture_bool(v)
        elif k == "demote_floor":
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be a number, got {v!r}")
            if not (0.0 <= f <= 1.0):
                raise ValueError(f"{k} must be between 0.0 and 1.0, got {f}")
            out[k] = f
        elif k == "auto_accept_min":
            # Deliberately NOT capped at 1.0 the way demote_floor is: a minimum above the top of
            # the confidence range is how automatic acceptance is turned OFF (see
            # DEFAULT_CAPTURE_CONFIG), and rejecting it would leave a user who wants the old
            # human-approves-everything behaviour with no way to ask for it. Negative is refused —
            # a minimum below the bottom of the range would auto-accept every SCORED proposal
            # whatever it said, which nobody means to type.
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be a number, got {v!r}")
            if f != f or f in (float("inf"), float("-inf")):
                raise ValueError(f"{k} must be a finite number, got {v!r}")
            if f < 0.0:
                raise ValueError(
                    f"{k} must be >= 0.0, got {f} (use a value above 1.0 to turn automatic "
                    f"acceptance off)")
            out[k] = f
        elif k in ("min_turns", "min_chars"):
            try:
                i = int(v)
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be an integer, got {v!r}")
            if i < 0:
                raise ValueError(f"{k} must be >= 0, got {i}")
            out[k] = i
        elif k == "ttl_days":
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be a number, got {v!r}")
            if f < 0:
                raise ValueError(f"{k} must be >= 0, got {f}")
            out[k] = f
        elif k == "structured":
            s = str(v).strip()
            if s not in _VALID_STRUCTURED:
                raise ValueError(
                    f"structured must be one of {sorted(_VALID_STRUCTURED)}, got {v!r}")
            out[k] = s
        else:   # pragma: no cover -- every DEFAULT_CAPTURE_CONFIG key is handled above
            out[k] = v
    return out


def read_migration(root: str):
    """The recorded migration marker dict for a profile (reserved profile.json ``"migration"``
    key), or None if absent. Used to detect a crashed `embeddings migrate` that stamped the new
    embedder dim into a fresh graph but never completed — see write_migration."""
    return read_profile_meta(root).get("migration")


def write_migration(root: str, migration: dict) -> None:
    """Record the migration marker under profile.json ``"migration"``, preserving the rest of the
    meta. `embeddings migrate` sets ``{"status":"migrating","target":<identity>}`` BEFORE the
    graph rebuild and ``{"status":"committed"}`` on success, so an interrupted migrate leaves a
    'migrating' marker that `serve` turns into a friendly 're-run' prompt instead of a raw
    dim-mismatch error. Atomic via write_profile_meta."""
    meta = read_profile_meta(root)
    meta["migration"] = migration
    write_profile_meta(root, meta)


# ── Instance identity + team-sync key (Fable #17) ────────────────────────────────────────────
# The per-instance actor (attribution) and the shared team HMAC key (signed replication) are
# configuration, resolved from the environment first (never committed) and then, as a fallback,
# from the profile's profile.json (which lives owner-only under ~/.canongraph/, outside any repo).


def configured_actor(meta: dict = None):
    """The EXPLICITLY configured instance identity, or None when unset. Precedence: the CG_ACTOR
    env var, then the profile.json ``"actor"`` field. Returns None (not a default) when neither is
    set, so the write paths keep their legacy 'assistant'/'user' actor — absent CG_ACTOR is exactly
    the pre-Fable-#17 behavior (backward compatible). Attribution: when set, every event this
    instance writes records this real actor as its author."""
    env = os.getenv("CG_ACTOR")
    if env and env.strip():
        return env.strip()
    if meta and meta.get("actor"):
        return meta["actor"]
    return None


def instance_actor(meta: dict = None) -> str:
    """A CONCRETE instance identity for surfaces that always need one (the sync export manifest's
    'who exported this'): the configured actor, else the OS login name, else 'user'. Never None."""
    actor = configured_actor(meta)
    if actor:
        return actor
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        return "user"


def sync_key(meta: dict = None):
    """The shared team HMAC key for signed log replication (Fable #17), or None when unset.
    Precedence: the CG_SYNC_KEY env var, then the profile.json ``"sync_key"`` field. NEVER
    committed — env is the recommended source; the profile.json fallback lives owner-only under
    ~/.canongraph/, outside any repository."""
    env = os.getenv("CG_SYNC_KEY")
    if env and env.strip():
        return env.strip()
    if meta and meta.get("sync_key"):
        return meta["sync_key"]
    return None


def _config_path() -> str:
    return os.path.join(canongraph_home(), "config.json")


def read_active_profile():
    path = _config_path()
    if os.path.exists(path):
        return _load_json(path).get("active")
    return None


def set_active_profile(name: str, by_ai_app: bool = False) -> None:
    """Move the on-disk active pointer. cg356: `by_ai_app` marks a pointer an AI app's switch wrote, so it is
    not taken for "the project the person has open" (`active_set_by_person`); the desktop page, the CLI and
    everything else write it unmarked."""
    _secure_dir(canongraph_home())
    _atomic_write_json(_config_path(), {"active": name, **({"set_by": "ai_app"} if by_ai_app else {})},
                       indent=2)


def active_set_by_person() -> bool:
    """cg356: was the on-disk pointer last written by the person (the desktop page, the CLI), not by an AI
    app's own switch? Unreadable or missing counts as not the person's (fail closed)."""
    try:
        path = _config_path()
        if not os.path.exists(path):
            return False
        v = _load_json(path)
        return isinstance(v, dict) and bool(v.get("active")) and v.get("set_by") != "ai_app"
    except Exception:  # noqa: BLE001
        return False


# CG 2.1 B1 — the zero-configuration default. A memory someone CREATES without choosing a shape
# (the app's first run, `canongraph init`, `create_profile` with no template) starts from the
# universal base ontology (topologies/universal.yaml) and specializes additively from its documents.
# `CG_DEFAULT_TEMPLATE` overrides it (any bundled template name).
DEFAULT_TEMPLATE = "universal"


def default_template() -> str:
    return (os.getenv("CG_DEFAULT_TEMPLATE") or "").strip() or DEFAULT_TEMPLATE


# Graph Build 2.0 (A3): a DATA-ROOM memory (a diligence folder: one target, its group, products,
# customers, lenders and advisers) is built against the `diligence` topology — a small set of entity
# types and a closed relation vocabulary — instead of the universal core. Setup offers it as a
# profile choice; a memory created some other way keeps whatever topology it has (migrating existing
# memories is a separate step, never a side effect of a new template existing).
DATA_ROOM_TEMPLATE = "diligence"
_DATA_ROOM_CHOICES = frozenset({"data-room", "data_room", "dataroom", "data room", "diligence"})


def template_for_choice(choice: Optional[str] = None) -> str:
    """The bundled template a setup / profile choice names. "data room" (any spelling) -> the
    `diligence` topology; any other bundled template name passes through unchanged; nothing ->
    the zero-config default (`default_template()`)."""
    c = (choice or "").strip().casefold()
    if not c:
        return default_template()
    return DATA_ROOM_TEMPLATE if c in _DATA_ROOM_CHOICES else (choice or "").strip()


def _bundled_default_topology_to(dst: str) -> None:
    """The topology an AUTO-created profile (the implicit `default` the CLI/plugin falls back to)
    is seeded with: the personal/component starter the Claude Code plugin's capture skills expect —
    unless `CG_DEFAULT_TEMPLATE` names a bundled template (the desktop sidecar sets `universal`, so
    the app's first memory is zero-config)."""
    import importlib.resources as ir
    name = (os.getenv("CG_DEFAULT_TEMPLATE") or "").strip()
    if name and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name):
        cand = ir.files("canongraph").joinpath("topologies").joinpath(f"{name}.yaml")
        if cand.is_file():
            with ir.as_file(cand) as p:
                shutil.copyfile(str(p), dst)
            return
    with ir.as_file(ir.files("canongraph").joinpath("default_topology.yaml")) as p:
        shutil.copyfile(str(p), dst)


_CREATE_LOCK = threading.Lock()


@contextmanager
def _creation_lock(home: str):
    """Serialize profile creation across threads AND processes (cg33): a lock file in the home
    (flock), plus a thread lock for the threads of this process."""
    with _CREATE_LOCK:
        fh = None
        try:
            try:
                from canongraph import osport as fcntl
                fh = open(os.path.join(home, ".profile-create.lock"), "a+")
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            except (ImportError, OSError):
                fh = None                    # no flock (not POSIX): the thread lock still holds
            yield
        finally:
            if fh is not None:
                try:
                    from canongraph import osport as fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except (ImportError, OSError):
                    pass
                fh.close()


def create_profile(name: str, topology_src: str = None, backend: str = "embedded") -> str:
    """Create (idempotently) a profile dir with a topology + profile.json. Returns the dir.

    Safe under concurrency (cg33): creation holds a cross-process lock, and every file is written
    to a unique temp name and renamed into place, so a reader never sees a half-written topology
    or profile.json and two creators never trip over each other."""
    fresh = not os.path.exists(os.path.join(profile_dir(name), "topology.yaml"))
    if not os.path.exists(os.path.join(profile_dir(name), "topology.yaml")):
        validate_new_profile_name(name)                # cg290: an existing project is returned unchanged
    root = profile_dir(name)
    # Lock down the home + profile dirs to owner-only so a co-user on a shared host can't read
    # the private memory (data-at-rest hardening). Best-effort/POSIX.
    home = canongraph_home()
    _secure_dir(home)
    with _creation_lock(home):
        _secure_dir(root)
        dst = os.path.join(root, "topology.yaml")
        if not os.path.exists(dst):
            tmp = f"{dst}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp"
            try:
                if topology_src:
                    shutil.copyfile(topology_src, tmp)
                else:
                    _bundled_default_topology_to(tmp)
                _chmod(tmp, 0o600)
                os.replace(tmp, dst)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        meta = read_profile_meta(root)
        if not meta:
            meta = {"name": name, "backend": backend, "embedder": None,
                    "migration": {"status": "committed"}}
            write_profile_meta(root, meta)
    if fresh:                                          # cg350: a NEW project inherits no link a card
        try:                                           # still names it by (a deletion before cg348
            from . import cards as _cards              # never cleaned `linked`)
            _cards.drop_project(name)
        except Exception:  # noqa: BLE001
            pass
    return root


# ── the person's one-line description of a project ("about") ────────────────────────────────────
# Lives in profile.json (a plain file, read without opening the store, so a project that is not the
# open one can show and take it). It is the PERSON'S OWN WORDS: data an AI app is shown, never an
# instruction, so it is stripped of control characters, folded to one line and capped.
ABOUT_MAX = 200


def clean_about(text) -> str:
    """One line, no control or invisible-format characters, at most ABOUT_MAX characters.
    Anything that is not text -> ''."""
    import unicodedata
    if not isinstance(text, str):
        return ""
    keep = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch in "\r\n\t\u2028\u2029" or cat in ("Zs", "Zl", "Zp"):
            keep.append(" ")
        elif cat[0] != "C":                  # drops controls, format (zero-width, bidi), unassigned
            keep.append(ch)
    return " ".join("".join(keep).split())[:ABOUT_MAX].rstrip()


def read_about(name: str) -> str:
    """The project's about line, or '' (none set, or the project cannot be read). Never raises."""
    try:
        return clean_about(read_profile_meta(profile_dir(_validate_profile_name(name))).get("about"))
    except Exception:  # noqa: BLE001 - an unreadable description is no description
        return ""


def write_about(name: str, text) -> str:
    """Set (or, with an empty text, clear) the about line. Returns what was stored."""
    root = profile_dir(_validate_profile_name(name))
    if not os.path.isdir(root):
        raise ProfileError(f"profile {name!r} does not exist")
    about = clean_about(text)
    meta = read_profile_meta(root)
    if about:
        meta["about"] = about
    else:
        meta.pop("about", None)
    write_profile_meta(root, meta)
    return about


def delete_profile(name: str) -> None:
    """Permanently remove a profile — its whole ``~/.canongraph/<name>`` dir (topology, log, graph,
    embed cache, profile.json). Raises ProfileError on a bad/nonexistent name. IRREVERSIBLE.

    Active-pointer safety: if `name` was the ACTIVE profile, clear the active pointer afterward.
    Leaving it dangling would make ``resolve_profile`` raise "profile <name> does not exist" on
    every unqualified resolve (CLI, serve, viewer, capture) — a footgun. Cleared, the next resolve
    falls back to the auto-created ``default``."""
    _validate_profile_name(name)                       # rejects path-escape / bad chars
    if name == "default":                              # defense-in-depth (review #4): 'default'
        raise ProfileError("the 'default' profile cannot be deleted (it auto-recreates)")
    root = profile_dir(name)
    if not os.path.isdir(root) or not os.path.exists(os.path.join(root, "topology.yaml")):
        raise ProfileError(f"profile {name!r} does not exist")
    # Clear the active pointer BEFORE rmtree (review #2): if rmtree then fails midway, the profile
    # is already de-referenced, so no unqualified resolve hard-errors on a half-deleted dir (the
    # next resolve falls back to the auto-created 'default'). Clearing an already-correct pointer
    # is harmless.
    if read_active_profile() == name:
        _secure_dir(canongraph_home())
        _atomic_write_json(_config_path(), {}, indent=2)
    osport.rmtree(root)
    try:                                               # cg348: no card keeps the deleted name in a link
        from . import cards as _cards
        _cards.drop_project(name)
    except Exception:  # noqa: BLE001
        pass


def list_profiles() -> list:
    home = canongraph_home()
    if not os.path.isdir(home):
        return []
    return sorted(
        d for d in os.listdir(home)
        if os.path.isdir(os.path.join(home, d))
        and os.path.exists(os.path.join(home, d, "topology.yaml")))


def graph_in_use(resolved: ResolvedProfile) -> bool:
    """Best-effort probe: is ANOTHER live canongraph process serving this profile right now?

    Every open embedded backend holds a shared advisory lock on `<data_dir>/engine.lock`
    (canongraph/engine_lock.py); this asks for an exclusive one without blocking. It used to try
    to OPEN Kùzu's `graph.kuzu` and read a lock error — the embedded graph no longer uses Kùzu, and
    two engines may now serve one memory concurrently (SQLite serializes their writes), so the
    only question left is the one rename/delete need answered: is anyone using it?

    Returns False for an ad-hoc profile, a memory nobody has opened
    since the lock file existed, and — as with Kùzu's per-process lock — for this process's own
    handles (callers drop theirs first via the server's `_reset_backend()`).

    KNOWN LIMITATIONS (unchanged in kind): a server that has not opened its backend yet holds no
    lock (`serve()` warms the backend at startup); TOCTOU between probe and rename/rmtree; POSIX
    only."""
    if not resolved.data_dir:
        return False
    from . import engine_lock
    return engine_lock.in_use(resolved.data_dir)


def rename_profile(old: str, new: str) -> None:
    """Rename a profile: move its dir ``~/.canongraph/<old>`` -> ``<new>`` and repoint the active
    pointer if it named `old`. A profile is position-independent on disk (data_dir == root, every
    path is derived at runtime, nothing stores an absolute path), and both dirs live under the same
    home dir (same filesystem), so a single ``os.rename`` is atomic and sufficient; the cosmetic
    ``profile.json`` "name" is rewritten too.

    Refuses (ProfileError, mutating nothing): a reserved name (default / tutorial / tutorial-2) as
    SOURCE or TARGET, a no-op (old == new), a nonexistent source, or an already-existing target.
    Does NOT itself check whether the profile is in use by a running server — callers (CLI / MCP)
    must probe with `graph_in_use` first (a dir move out from under a live server would corrupt it)."""
    _validate_profile_name(old)
    validate_new_profile_name(new)                     # cg290
    # Refuse the reserved names as EITHER side: `default` auto-recreates, and the retired tour's
    # sandboxes keep their names. (Stricter than delete_profile, which only refuses `default`.)
    reserved = ("default",) + tuple(TUTORIAL_PROFILES)
    for n, role in ((old, "source"), (new, "target")):
        if n in reserved:
            raise ProfileError(f"cannot rename {role} profile {n!r}: it is reserved")
    if old == new:
        raise ProfileError("the new profile name is the same as the old one")
    old_root, new_root = profile_dir(old), profile_dir(new)
    if not os.path.isdir(old_root) or not os.path.exists(os.path.join(old_root, "topology.yaml")):
        raise ProfileError(f"profile {old!r} does not exist")
    if os.path.exists(new_root):
        raise ProfileError(f"profile {new!r} already exists")
    # Repoint the active pointer to `new` BEFORE the destructive move: on a handled failure of the
    # move (or the repoint itself) the pointer is restored to the still-present `old`, so an
    # interrupted rename leaves `old` intact AND active. (The tiny crash window between the repoint
    # and the rename can still leave the pointer naming a not-yet-existing `new` — an unqualified
    # resolve then errors until `profile use` is run; this is the same class of dangling-pointer
    # exposure the old move-first order had, just on the other name, and is not made worse here.)
    # The whole destructive sequence is wrapped so ANY OSError surfaces as a clean ProfileError.
    # cg363: the pointer keeps WHO set it. Rewritten unmarked, a pointer an AI app's own switch wrote
    # became "the project the person has open" (`active_set_by_person`) by a rename alone. One read
    # of the file gives both the name and the marker, so they are never of two different pointers.
    _ptr = _load_json(_config_path()) if os.path.exists(_config_path()) else {}
    was_active = isinstance(_ptr, dict) and _ptr.get("active") == old
    by_ai_app = was_active and _ptr.get("set_by") == "ai_app"
    try:
        if was_active:
            set_active_profile(new, by_ai_app=by_ai_app)
        osport.rename(old_root, new_root)      # atomic, same-fs (both under canongraph_home())
    except OSError as e:
        if was_active:
            try:
                set_active_profile(old, by_ai_app=by_ai_app)    # restore the pointer to the still-present `old`
            except OSError:
                pass
        raise ProfileError(f"could not rename profile {old!r} -> {new!r}: {e}")
    try:                                               # cg348: the old name leaves every link
        from . import cards as _cards
        try:                                           # cg351: links go with the project, both kinds
            _cards.rename_project(old, new)
        except Exception:  # noqa: BLE001 - fail safe: drop the old name everywhere (grants nothing)
            _cards.drop_project(old, renamed_to=new)
    except Exception:  # noqa: BLE001
        pass
    # Move committed. The cosmetic profile.json "name" is advisory (nothing authoritative reads it),
    # so NO failure here — including a ProfileError from a corrupt destination profile.json — may
    # change the reported outcome of the already-completed move.
    try:
        meta = read_profile_meta(new_root)
        if meta and meta.get("name") == old:
            meta["name"] = new
            write_profile_meta(new_root, meta)
    except Exception:
        pass


def resolve_read_profile(name: str) -> ResolvedProfile:
    """Resolve a NAMED profile purely from its own on-disk state, for a READ-ONLY cross-profile
    open (pre-launch #59). Unlike ``resolve_profile``, this DELIBERATELY ignores the ambient CG_*
    environment: those variables describe the ACTIVE write target of this process, not the read
    target requested here, so honoring them would either raise a spurious ProfileConflict or
    (worse, with override) redirect the read to the wrong memory and break isolation. Validates
    the profile exists (raises ProfileError otherwise) and always resolves the profile's OWN
    topology/data-dir/backend, so the caller can open its log store read-only, coexistence-safe."""
    _validate_profile_name(name)
    if name not in list_profiles():
        raise ProfileError(
            f"profile {name!r} does not exist; create it with "
            f"`canongraph init --name {name}`, or list existing memories with the "
            f"list_profiles tool / `canongraph profile ls`")
    root = profile_dir(name)
    meta = read_profile_meta(root)
    return ResolvedProfile(
        name=name, root=root,
        topology_path=os.path.join(root, "topology.yaml"),
        data_dir=root, backend=meta.get("backend") or "embedded",
        source="cross-profile-read", meta=meta)


def resolve_profile(explicit: str = None, allow_env_override: bool = False,
                    create: bool = True) -> ResolvedProfile:
    """Resolve the target memory for this invocation. See spec §6 for precedence.
    `create=False` (cg277, a background thread): never auto-creates "default"; with no active
    project and no "default" on disk it raises ProfileError."""
    env_topo = os.getenv("CG_TOPOLOGY")
    env_data = os.getenv("CG_DATA_DIR")
    env_backend = os.getenv("CG_BACKEND")
    explicit = explicit or os.getenv("CANONGRAPH_PROFILE")

    # (2) ad-hoc env override: both topology and data dir given, no named profile.
    if not explicit and env_topo and env_data:
        return ResolvedProfile(
            name="adhoc", root="", topology_path=env_topo,
            data_dir=os.path.expanduser(env_data),
            backend=env_backend or "embedded", source="env-adhoc", meta={})

    # (1)/(3)/(4): a named profile.
    if explicit:
        name, source = explicit, "explicit-profile"
    else:
        active = read_active_profile()
        if active:
            name, source = active, "active-pointer"
        else:
            name, source = "default", "default-autocreate"

    root = profile_dir(name)
    topology_missing = not os.path.exists(os.path.join(root, "topology.yaml"))
    if name == "default" and topology_missing and not create:
        raise ProfileError("there is no project: none is active and none is called 'default'")
    if name == "default" and topology_missing:
        # Auto-create/seed the default profile even if `root` already exists (e.g. an
        # upgrade from a pre-A1 install left log.sqlite/graph.kuzu there but no
        # topology.yaml) — create_profile() is idempotent for anything already present.
        create_profile("default")
    elif name != "default" and (not os.path.isdir(root) or topology_missing):
        # Same "valid profile" bar as list_profiles(): dir AND topology.yaml present. A dir
        # that exists but lacks topology.yaml (partial/crashed init) gets the same friendly
        # error as a missing dir, instead of "resolving" to a topology_path that will 404
        # deep inside topology loading.
        raise ProfileError(
            f"profile {name!r} does not exist; create it with "
            f"`canongraph init --name {name}`")

    meta = read_profile_meta(root)
    topology_path = os.path.join(root, "topology.yaml")
    data_dir = root
    # meta.get(..., "embedded") only substitutes the default when the key is ABSENT; a
    # corrupted/partial profile.json with "backend": "" (or null) must fall back too.
    backend = meta.get("backend") or "embedded"

    # --- conflict detection (fail closed) — replaces the plain return from Task 4 ---
    def _norm(p):
        # realpath (not abspath) so identical-on-disk paths reached through a symlink
        # (e.g. macOS/Docker /tmp -> /private/tmp) don't register as a false conflict.
        return os.path.realpath(os.path.expanduser(p)) if p else p

    conflicts = []
    if env_topo and _norm(env_topo) != _norm(topology_path):
        conflicts.append(f"CG_TOPOLOGY={env_topo} != profile topology {topology_path}")
    if env_data and _norm(env_data) != _norm(data_dir):
        conflicts.append(f"CG_DATA_DIR={env_data} != profile data dir {data_dir}")
    if env_backend and env_backend != backend:
        conflicts.append(f"CG_BACKEND={env_backend} != profile backend {backend}")

    if conflicts and not allow_env_override:
        raise ProfileConflict(
            "ambiguous configuration; refusing to start so writes don't land in the "
            f"wrong memory:\n  " + "\n  ".join(conflicts) +
            "\nUnset the CG_* vars, or pass --allow-env-override to use them.")
    if conflicts:  # allow_env_override -> the explicit env wins
        topology_path = env_topo or topology_path
        data_dir = os.path.expanduser(env_data) if env_data else data_dir
        backend = env_backend or backend

    return ResolvedProfile(name=name, root=root, topology_path=topology_path,
                           data_dir=data_dir, backend=backend, source=source, meta=meta)


def describe_resolution(explicit: str = None, allow_env_override: bool = False) -> dict:
    """The effective target as a plain dict, for `doctor` / readiness output so
    'where do my writes go?' is never ambiguous. `allow_env_override` threads through to
    ``resolve_profile`` so callers that pass --allow-env-override see the env-winning target
    instead of a ProfileConflict."""
    rp = resolve_profile(explicit=explicit, allow_env_override=allow_env_override)
    return {"profile": rp.name, "source": rp.source, "backend": rp.backend,
            "topology_path": rp.topology_path, "data_dir": rp.data_dir}
