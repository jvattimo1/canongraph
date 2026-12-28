"""The policy engine: per (kind, type), may the engine accept an extractor finding by itself?

MODES
  off      always review. Nothing of this type lands unseen.
  earning  the default. Auto-accept ONLY a finding with a verified quote that at least TWO
           INDEPENDENT SOURCES state (every claim in it — the entity and each property value, or
           the edge). Corroboration does not need calibration: two unrelated documents reading
           the same way is evidence the extractor did not invent it.
  on       earned. Auto-accept a verified-quote finding whose score clears the type's threshold,
           corroborated or not — allowed only because spot-checks MEASURED this type's precision.

PROMOTION / DEMOTION are the engine's, and they are EVENTS. `earning -> on` when the Wilson lower
bound of the type's spot-check precision reaches the bar (default 0.90) over at least `min_n`
answers (default 20); `on -> earning` as soon as the bound falls below it. Only `spotcheck_answered`
events feed the statistics — a review accept is the user choosing what to look at, and a bulk
accept is not looking at all, so neither is calibration data. The Wilson bound is ONE-SIDED 95%
(z = 1.645): with no errors that needs 25 answers to clear 0.90 (n / (n + z²) >= 0.9), which is
why `min_n` alone never promotes.

OVERRIDES are a person's: `review` pins a type to always-review whatever the statistics say;
`trust` pins it to `on` without calibration (the user takes responsibility — recorded as theirs).

PRECISION-FIRST (cg36, canongraph/precision.py): a finding whose extraction path (extractor x kind x
class or relation x workbook/prose) is measured below the bar (95% by default) is never written
automatically — not `auto`, not `tentative` — whatever the mode or override; `below_bar` says why.

HARD EXCLUSIONS, at any mode or override: merge, alias, extend, schema_change (identity and schema
decisions — `proposals.NEVER_AUTO_ACCEPT_KINDS`) and deletions (the engine never proposes one). A
relationship additionally needs ONE quoted sentence naming both endpoints, and both endpoints
already in the graph; one whose quote only REFERS to an endpoint ("she", "the company" —
`basis: coref`, canongraph/coref.py) always goes to a person. A finding that would CHANGE a value the graph already holds, that conflicts
with it, or that re-opens an `auto` value, always goes to a person — the engine may add, never
overwrite. ONE exception (CG 2.6, the owner's newer-source rule): when every disagreement is with
a value only the ENGINE vouched for and the finding's document is dated at least the
older-document gap after that value's documents (`newer_source_wins`), the newer value may land
like any new fact — the older one stays in the property's history. A person's or an agent's
value is never overwritten this way.

`decide` is a PURE function of the finding's features and the type's state — no store, no clock,
nothing from the document except what `features` measured — so a hostile document can at most get
itself reviewed.
"""
from __future__ import annotations

import math
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..proposals import NEVER_AUTO_ACCEPT_KINDS

OFF, EARNING, ON = "off", "earning", "on"
REVIEW, TRUST = "review", "trust"
DEFAULT_MODE = EARNING


def _env_float(name: str, default: float) -> float:
    try:
        v = os.getenv(name)
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def bar() -> float:
    return _env_float("CG_AUTONOMY_BAR", 0.90)


def min_n() -> int:
    return int(_env_float("CG_AUTONOMY_MIN_N", 20))


def z() -> float:
    return _env_float("CG_AUTONOMY_Z", 1.645)


def on_threshold() -> float:
    """The score an `on` type's finding must reach. Replaces the spotter's old fixed 0.95
    (`CG_SPOTTER_ACCEPT_MIN` is still honoured as the fallback, so an existing setting keeps its
    meaning); calibration then decides whether the population above it is precise enough."""
    return _env_float("CG_AUTONOMY_ON_MIN", _env_float("CG_SPOTTER_ACCEPT_MIN", 0.95))


def tentative_mode(setting: Optional[str] = None, model_can_veto: bool = False) -> Dict[str, Any]:
    """Is the tentative tier on for this memory, and why? (round 3)

    Precedence: `CG_AUTONOMY_TENTATIVE=on|off` (an operator's explicit choice) > the memory's own
    setting (`autonomy_setting` event, admin) > `auto`. In `auto`, tentative writes are ON — with or
    without the local model. Measured on the labelled corpus: tentative facts are ~74% right
    without the model's check and ~91% after its veto (which runs AFTER the write). Off-without-
    model was tried (round 3) and left a new user's graph nearly empty — 12 entities and 0
    relations from 7 documents, against 37 and 9 with it on — because nothing reaches the graph
    until a second document confirms it. Tentative facts are always marked unreviewed, weighted
    down in search, reachable by spot-checks and undoable, so showing them is the honest default;
    the reason string says whether the local model is checking them."""
    env = (os.getenv("CG_AUTONOMY_TENTATIVE") or "").strip().lower()
    if env in ("1", "on", "true", "yes"):
        return {"enabled": True, "setting": "on", "source": "env",
                "reason": "CG_AUTONOMY_TENTATIVE=on"}
    if env in ("0", "off", "false", "no"):
        return {"enabled": False, "setting": "off", "source": "env",
                "reason": "CG_AUTONOMY_TENTATIVE=off"}
    if setting in ("on", "off"):
        return {"enabled": setting == "on", "setting": setting, "source": "memory",
                "reason": f"this memory's setting is {setting}"}
    if model_can_veto:
        return {"enabled": True, "setting": "auto", "source": "auto", "model_checks": True,
                "reason": "tentative facts are written at once; the local model double-checks "
                          "each one and moves any it doubts to Needs you"}
    return {"enabled": True, "setting": "auto", "source": "auto", "model_checks": False,
            "reason": "tentative facts are written at once, unchecked by a local model — turn "
                      "the local model on to have it double-check them (~74% → ~90% right)"}


def tentative(f: Dict[str, Any], state: Dict[str, Any],
              mode: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Round 2 — may this finding, which the policy does NOT accept outright, be written at once as
    TENTATIVE? Yes when it passes every gate `gates_pass` names (a verified quote, typed and
    in-graph endpoints, no ambiguity, a name not a common noun, no model veto, not a conflict /
    history / change of an existing value, never a merge/alias/schema decision) and its type is
    not set to always-review. The review queue then holds only what needs a person."""
    base = {"tentative": False, "mode": state.get("effective", DEFAULT_MODE)}
    mode = mode if mode is not None else tentative_mode()
    if not enabled() or not mode["enabled"]:
        return {**base, "reason": "tentative writes are off: " + mode["reason"]}
    if f.get("extractor") not in ("gliner2", "table", "pattern"):
        return {**base, "reason": f"{f.get('extractor')} findings are never written unseen"}
    # VETO AFTER, NOT BEFORE (2.1): a tentative write does NOT wait for the local model's check —
    # the graph fills in seconds, as it does with no model. The check runs later in the model's
    # lane and a veto DEMOTES the fact (engine.apply_vetoes). Only `auto` still waits for it.
    ok, why = gates_pass({**f, "awaiting_scorer": False})
    if not ok:
        return {**base, "reason": why}
    if state.get("effective") == OFF:
        return {**base, "reason": f"{state.get('type')!r} is set to always review"}
    return {**base, "tentative": True,
            "reason": ("passes every gate with a verified quote; written as tentative until a "
                       "second independent source, an earned type or a spot-check settles it")}


def enabled() -> bool:
    """The memory-wide switch. `CG_AUTONOMY=off` sends every extractor finding to review."""
    return (os.getenv("CG_AUTONOMY") or "on").strip().lower() not in ("0", "off", "false", "no")


def wilson_lower(right: int, n: int, zz: Optional[float] = None) -> float:
    """Lower bound of the Wilson score interval for a binomial proportion right/n."""
    if n <= 0:
        return 0.0
    zz = z() if zz is None else zz
    p = right / n
    denom = 1 + zz * zz / n
    centre = p + zz * zz / (2 * n)
    margin = zz * math.sqrt(p * (1 - p) / n + zz * zz / (4 * n * n))
    return max(0.0, (centre - margin) / denom)


# cg32 — EXTRACTOR STRATA. A table row's finding is not GLiNER2's: its precision was measured on
# its own (docs/cg2/GRAPH_REVIEW_R4.md: table nodes 49/50, table edges 26/26 by hand), so it earns
# autonomy in its OWN stratum `(kind, type, "table")`, from spot-checks of table findings only.
# The measured counts SEED that stratum's prior (capped at the prior strength, like the machine
# pool — `calibration.posterior`), so 5 consecutive local `right` answers promote it instead of
# 25; one `wrong` among them does not. A person's override on `(kind, type)` still applies to
# it. Never a merge, alias, schema change or delete (`gates_pass`). `CG_AUTONOMY_TABLE_SEED=off`
# drops the seed (the stratum then earns from local answers alone, like GLiNER2's).
CALIBRATED_EXTRACTORS = ("table",)
SEEDS = {"table": {"right": 75, "wrong": 1, "memories": 0,
                   "source": "GRAPH_REVIEW_R4: table nodes 49/50 + table edges 26/26"}}


def seed_for(key: Tuple) -> Optional[Dict[str, int]]:
    if len(key) != 3 or key[2] not in SEEDS:
        return None
    if (os.getenv("CG_AUTONOMY_TABLE_SEED") or "on").strip().lower() in ("0", "off", "false"):
        return None
    s = SEEDS[key[2]]
    return {"right": s["right"], "wrong": s["wrong"], "unsure": 0, "memories": 0}


def stratum_of(change: Dict, extractor: Optional[str] = None) -> Optional[Tuple]:
    """(kind, type) — or (kind, type, extractor) for an extractor that earns autonomy in its own
    stratum (CALIBRATED_EXTRACTORS)."""
    kind = (change or {}).get("kind")
    ext = (extractor,) if extractor in CALIBRATED_EXTRACTORS else ()
    if kind == "entity":
        return ("entity", change.get("entity_type") or "") + ext
    if kind == "relationship":
        return ("relationship", change.get("rel_key") or "") + ext
    return None


def _ev_key(ev: Dict) -> Tuple:
    ex = ev.get("extractor")
    return (ev.get("kind"), ev.get("type")) + ((ex,) if ex in CALIBRATED_EXTRACTORS else ())


# ── the per-type state, folded from the log ─────────────────────────────────────────────────

def quantile() -> float:
    """The posterior quantile used as the lower bound: one-sided, from `CG_AUTONOMY_Z` (1.645 ->
    the 5% quantile, the same confidence the round-1 Wilson bound used)."""
    return 0.5 * math.erfc(z() / math.sqrt(2))


def stats(spotcheck_events: Iterable[Dict],
          pool: Optional[Dict[Tuple[str, str], Dict[str, int]]] = None
          ) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """{(kind, type): {right, wrong, unsure, n, precision, lower, wilson, pooled…}} — this
    memory's spot-check answers (ONLY those: one per proposal, the first) combined with `pool`,
    the other memories' answers for the same extractor (canongraph/autonomy/calibration.py).
    `lower` is the lower bound of the pooled+local Beta posterior; `n` stays LOCAL and
    `effective_n` counts the pool at its capped weight."""
    from .calibration import beta_lower, posterior
    seen, out = set(), {}
    for ev in spotcheck_events:
        pid = ev.get("proposal_id")
        if pid in seen or ev.get("calibrates") is False:
            continue
        seen.add(pid)
        key = _ev_key(ev)
        row = out.setdefault(key, {"right": 0, "wrong": 0, "unsure": 0})
        row[ev.get("verdict")] = row.get(ev.get("verdict"), 0) + 1
    for key in (pool or {}):
        out.setdefault(key, {"right": 0, "wrong": 0, "unsure": 0})
    q = quantile()
    for key, row in out.items():
        n = row["right"] + row["wrong"]
        row["n"] = n
        row["precision"] = (row["right"] / n) if n else None
        row["wilson"] = wilson_lower(row["right"], n)
        post = posterior(row, (pool or {}).get(key) or seed_for(key))
        if seed_for(key) and not (pool or {}).get(key):
            row["seeded"] = SEEDS[key[2]]["source"]
        post["lower"] = beta_lower(post["alpha"], post["beta"], q)
        row.update({k: post[k] for k in ("alpha", "beta", "pool_weight", "pooled_right",
                                         "pooled_wrong", "pooled_memories", "effective_n",
                                         "mean")})
        row["lower"] = post["lower"]
    return out


def modes(policy_events: Iterable[Dict]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """{(kind, type): {mode, override}} — the latest engine transition and the latest override."""
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for ev in policy_events:
        key = _ev_key(ev)
        row = out.setdefault(key, {"mode": DEFAULT_MODE, "override": None})
        if ev.get("cause") == "override":
            row["override"] = ev.get("override")
        else:
            row["mode"] = ev.get("mode")
    return out


def state_for(key: Tuple, mode_rows: Dict, stat_rows: Dict) -> Dict[str, Any]:
    key = tuple(key)
    m = dict(mode_rows.get(key) or {"mode": DEFAULT_MODE, "override": None})
    if len(key) == 3 and not m.get("override"):
        # an extractor stratum inherits a person's override on its (kind, type)
        m["override"] = (mode_rows.get(key[:2]) or {}).get("override")
    s = stat_rows.get(key) or {"right": 0, "wrong": 0, "unsure": 0, "n": 0, "precision": None,
                               "lower": 0.0}
    effective = m["mode"]
    if m.get("override") == REVIEW:
        effective = OFF
    elif m.get("override") == TRUST:
        effective = ON
    return {"kind": key[0], "type": key[1], "mode": m["mode"], "override": m.get("override"),
            "effective": effective, **({"extractor": key[2]} if len(key) == 3 else {}), **s}


def transitions(mode_rows: Dict, stat_rows: Dict) -> List[Dict[str, Any]]:
    """The promotions/demotions the statistics now call for — payloads for
    `autonomy_policy_changed` events. Deterministic (sorted by stratum). Promotion needs the
    pooled+local lower bound >= the bar over an effective n >= `min_n`, AND at least
    `calibration.local_min()` answers in THIS memory."""
    from .calibration import local_min
    out = []
    b, need, loc = bar(), min_n(), local_min()
    for key in sorted(set(stat_rows) | set(mode_rows)):
        m = (mode_rows.get(key) or {}).get("mode", DEFAULT_MODE)
        s = stat_rows.get(key)
        if not s or m == OFF:
            continue
        info = {"n": s["n"], "right": s["right"], "wrong": s["wrong"],
                "lower": round(s["lower"], 4), "bar": b, "min_n": need, "local_min": loc,
                "z": z(), "effective_n": s.get("effective_n", s["n"]),
                "pooled_right": s.get("pooled_right", 0), "pooled_wrong": s.get("pooled_wrong", 0),
                "pooled_memories": s.get("pooled_memories", 0),
                "pool_weight": s.get("pool_weight", 0.0)}
        ex = {"extractor": key[2]} if len(key) == 3 else {}
        if s.get("seeded"):
            info["seeded"] = s["seeded"]
        if m == EARNING and s["n"] >= loc and s.get("effective_n", s["n"]) >= need \
                and s["lower"] >= b:
            out.append({"kind": key[0], "type": key[1], **ex, "mode": ON, "previous": EARNING,
                        "cause": "promotion", "stats": info})
        elif m == ON and s["lower"] < b:
            out.append({"kind": key[0], "type": key[1], **ex, "mode": EARNING, "previous": ON,
                        "cause": "demotion", "stats": info})
    return out


# ── the decision ────────────────────────────────────────────────────────────────────────────

def on_eligible(f: Dict[str, Any]) -> bool:
    """Would `on` mode accept this finding? The SAME predicate defines the spot-check population,
    so the precision that promotes a type is measured on exactly the findings `on` would accept."""
    if f.get("extractor") in CALIBRATED_EXTRACTORS:
        return gates_pass(f)[0]             # cg32: a table row is cell-cited; no score to clear
    return (f.get("extractor") == "gliner2" and gates_pass(f)[0]
            and (f.get("policy_score") or 0.0) >= on_threshold())


def gates_pass(f: Dict[str, Any]) -> Tuple[bool, str]:
    """The conditions EVERY automatic acceptance needs, whatever the mode."""
    if f.get("change_kind") in NEVER_AUTO_ACCEPT_KINDS or f.get("change_kind") not in (
            "entity", "relationship"):
        return False, (f"{f.get('change_kind')} findings are never accepted automatically — "
                       "identity and schema decisions are a person's")
    if f.get("undone"):
        return False, "an automatic acceptance of this finding was undone — it stays with a person"
    if f.get("coref"):
        # 2.1 reference resolution (canongraph/coref.py): the quote says "she" or "the company"
        # and a RULE resolved it. Nothing has measured those rules' precision on this memory's
        # findings, so this is never "fully verified" — it goes to a person until a coref stratum
        # is spot-checked and earns it (not built yet).
        return False, ("the quote refers to it (\"she\", \"the company\") rather than naming it — "
                       "resolved by a rule, which has not earned automatic acceptance")
    if f.get("shape"):
        # Graph 2.0 G3: the fact breaks the shape the topology declares — a doubt, never written
        return False, f["shape"]
    if not f.get("verified_quote"):
        return False, "no quoted span states it"
    if f.get("below_bar"):
        # cg36 (canongraph/precision.py): its extraction path is measured below the bar for
        # automatic writing — it waits for review (the curator's doubts, or Needs you)
        return False, (f["below_bar"].get("reason") or "its extraction path is below the "
                       "precision bar for automatic writing")
    if f.get("awaiting_scorer"):
        return False, "waiting for the local model's check of the quote before deciding"
    if f.get("verifier_veto"):
        return False, f"the verifier read the quote as not stating this ({f['verifier_veto']})"
    if f.get("scorer_veto"):
        p_no = ((f.get("scorer") or {}).get("probs") or {}).get("no")
        return False, (f"the local model reads the quote as not stating this "
                       f"(p(no) = {p_no:.2f})" if isinstance(p_no, (int, float)) else
                       "the local model reads the quote as not stating this")
    if f.get("ambiguous"):
        return False, "the extractor read the same span as more than one type"
    if not f.get("name_like"):
        return False, "it does not read as a name (a common noun is still a common noun)"
    if f.get("change_kind") == "relationship":
        if f.get("far"):
            return False, "no single sentence names both endpoints"
        if f.get("unsupported") and not f.get("corroborated"):
            return False, ("the words between the two names do not state this relation — "
                           "held for a person or a second source")
        if not f.get("ends_exist"):
            return False, "an endpoint is not in the graph yet"
    if f.get("conflict"):
        return False, "it disagrees with a value the graph holds — a disagreement is a person's call"
    if f.get("ends_existing"):
        return False, "it states a value the graph holds as over (former / until) — a person's call"
    if f.get("history") and not f.get("newer_source_wins"):
        return False, ("it dates a new value for a single-valued property (a history) — "
                       "suggested, not applied")
    if f.get("changes_existing") and not f.get("newer_source_wins"):
        return False, "it would change a value the graph already holds"
    return True, ""


def decide(f: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """One finding + its type's state -> `{auto, reason, rule, mode}`."""
    mode = state.get("effective", DEFAULT_MODE)
    base = {"auto": False, "mode": mode, "rule": None, "override": state.get("override")}
    if not enabled():
        return {**base, "reason": "automatic acceptance is switched off for this memory"}
    ok, why = gates_pass(f)
    if not ok:
        return {**base, "reason": why}
    if mode == OFF:
        return {**base, "reason": (f"{state.get('kind')} {state.get('type')!r} is set to always "
                                   "review")}
    if f.get("corroborated"):
        return {**base, "auto": True, "rule": "corroborated",
                "reason": (f"stated by {f.get('min_independent')} independent sources, with a "
                           "verified quote")}
    if mode == ON and f.get("extractor") in CALIBRATED_EXTRACTORS and \
            state.get("extractor") == f.get("extractor"):
        why = ("measured precision of table rows " + (
            f"{state['precision']:.2f}" if state.get("precision") is not None else "n/a")
            + f" (lower bound {state.get('lower', 0):.2f} over {state.get('n', 0)} spot-checks"
            + (", seeded by the measured table review" if state.get("seeded") else "") + ")")
        if state.get("override") == TRUST:
            why = "you chose to trust this type"
        return {**base, "auto": True, "rule": "calibrated", "reason": why}
    if mode == ON:
        if f.get("extractor") != "gliner2":
            return {**base, "reason": ("this type earned autonomy for the bundled extractor; "
                                       f"{f.get('extractor')} findings still need corroboration")}
        score, t = f.get("policy_score"), on_threshold()
        if score is not None and score >= t:
            why = ("measured precision " + (f"{state['precision']:.2f}" if state.get("precision")
                                            is not None else "n/a")
                   + f" (lower bound {state.get('lower', 0):.2f} over {state.get('n', 0)} "
                   f"spot-checks); score {score:.3f} >= {t}")
            if state.get("override") == TRUST:
                why = f"you chose to trust this type; score {score:.3f} >= {t}"
            return {**base, "auto": True, "rule": "calibrated", "reason": why}
        return {**base, "reason": f"score {score} is below this type's threshold {t}"}
    return {**base, "reason": (f"only one independent source so far — {state.get('kind')} "
                               f"{state.get('type')!r} is still earning autonomy "
                               f"({state.get('n', 0)} spot-checks)")}
