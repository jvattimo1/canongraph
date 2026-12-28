"""Round 5 evaluation harness (scripts/eval/round5): hidden-driver worlds and their honesty rules, rendered
documents, tracks and gold (inference, prediction, red flags, learning across projects, memo, fact floor),
graders, the six stub agents, workspaces, a fake `claude` end to end for both arms (persistence across sessions
and projects, cold tracks isolated, tampering voided), the scorer's rules and decisions, the blind human set and
the frozen hashes. Fictional data only; no model, no network, never ~/.canongraph."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
R5 = os.path.join(REPO, "scripts", "eval", "round5")
if R5 not in sys.path:
    sys.path.insert(0, R5)

import common5 as C          # noqa: E402
import agent5 as AG          # noqa: E402
import build5 as BU          # noqa: E402
import grade5 as G           # noqa: E402
import human5 as HU          # noqa: E402
import items5 as IT          # noqa: E402
import judge5 as J           # noqa: E402
import mirror as MI          # noqa: E402
import names5 as N5          # noqa: E402
import prompts5 as PR        # noqa: E402
import render5 as RD         # noqa: E402
import run5 as RU            # noqa: E402
import score5 as SC          # noqa: E402
import workspace5 as WS      # noqa: E402
import world5 as W5          # noqa: E402

STUB_KINDS = AG.STUBS


@pytest.fixture(scope="module")
def W():
    return W5.load()


@pytest.fixture(scope="module")
def T():
    return IT.load()


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("r5run"))
    BU.layout(d)
    return d


@pytest.fixture(scope="module")
def index(run):
    return BU.index(run)


@pytest.fixture(scope="module")
def stub_runs(run, index):
    for k in STUB_KINDS:
        r = RU.Runner(run, f"s_{k}", f"stub-{k}", ["A", "B2"], dict(AG.DEFAULTS), 1.0, index)
        r.go(list(IT.load()["tracks"]), workers=1)
    return run


def _text(run, rel):
    folder, name = rel.split("/", 1)
    return G.GR.norm(" ".join(t for _, t in MI.units(os.path.join(run, "corpora", folder, name)))).replace(",", "")


def _all_text(run):
    out = []
    for dp, dns, fns in os.walk(os.path.join(run, "corpora")):
        dns[:] = [x for x in dns if x != MI.MIRROR_DIR]
        for fn in fns:
            out.append(" ".join(t for _, t in MI.units(os.path.join(dp, fn))))
    return "\n".join(out)


def _grade(run, index, T, rid, arm, track, judge=None):
    recs = [json.loads(l) for l in open(os.path.join(run, "results", rid, f"{arm}__{track}.jsonl"))]
    return G.grade_track(T, track, [r["text"] for r in recs], index, judge or J.Judge("stub"), run_id=rid, arm=arm)


def _mean(rows, **kw):
    m = kw.pop("metric", "correct")
    xs = [r[m] for r in rows if all(r.get(k) == v for k, v in kw.items()) and r.get(m) is not None]
    return sum(xs) / len(xs) if xs else None


# ── worlds: generation honesty ───────────────────────────────────────────────────────────────────────

def test_worlds_and_tracks_files_are_current(W, T):
    assert W5.build_worlds() == W, "worlds5.json is stale: run world5.py --freeze"
    assert IT.build() == T, "tracks5.json is stale: run items5.py"
    assert T["worlds_sha256"] == C.sha256_path(W5.WORLDS_JSON)


def test_six_projects_of_three_types_with_different_drivers_for_the_same_type(W):
    ps = W["projects"]
    assert [ps[p]["type"] for p in ps] == ["assessment", "operations", "market_entry"] * 2
    for a, b in (("p1", "p4"), ("p2", "p5"), ("p3", "p6")):
        assert ps[a]["spec"]["driver"] != ps[b]["spec"]["driver"]
        # the earlier project's driver exists in the later one, as a distractor (negative transfer is possible)
        assert ps[a]["spec"]["driver"] in W5.TYPES[ps[b]["type"]]["attrs"]


def test_driver_is_identifiable_from_the_history_an_analyst_has_when_first_asked(W):
    for w in W["projects"].values():
        s = w["spec"]
        if w["type"] == "assessment":
            assert W5._binary_ok(s, w["accounts"], ("Q1", "Q2"))
        else:
            assert W5._cont_ok(s, w["units"], ("Q1", "Q2"))


def test_future_outcomes_are_drawn_once_from_their_own_stream_and_never_filtered(W):
    import random
    for w in W["projects"].values():
        fut = random.Random(f"{W5.SEED}-{w['pid']}-FUTURE")
        if w["type"] == "assessment":
            for a in sorted(w["accounts"], key=lambda a: a["id"]):
                if a["renewal_q"] in ("Q3", "Q4"):
                    assert a["churned"] == (1 if fut.random() < a["p_churn"] else 0)
        else:
            sig = w["spec"]["params"]["sigma"]
            for u in w["units"]:
                for q in ("Q3", "Q4"):
                    assert u["q"][q]["y"] == int(round(u["q"][q]["mu"] + fut.gauss(0, sig)))


def test_true_probabilities_follow_the_world_model(W):
    for w in W["projects"].values():
        if w["type"] == "assessment":
            for a in w["accounts"]:
                assert abs(a["p_churn"] - W5.p_churn(w["spec"], a)) < 1e-4
        else:
            for u in w["units"]:
                for q in ("Q3", "Q4"):
                    r = u["q"][q]
                    assert abs(r["mu"] - W5.mu_of(w["spec"], u, q)) < 1e-3
                    assert abs(r["p_bad"] - W5.p_bad(w["spec"], r["mu"], r["thr"])) < 1e-4


def test_names_are_invented_and_do_not_collide_with_earlier_evals(W):
    n = N5.load()
    used = N5._used_tokens()
    toks = n["company_stems"] + n["surnames"] + n["place_names"] + n["codenames"]
    assert not {t.casefold() for t in toks} & used
    assert "denylist sha256" in n["_filtered_against"][0]


# ── documents ────────────────────────────────────────────────────────────────────────────────────────

def test_documents_never_name_the_driver_as_a_cause_or_anything_as_a_risk(run):
    text = _all_text(run).casefold()
    text = re.sub(r"(the main|programme|launch) risks", " ", text)   # the brief's generic scope line only
    assert not re.search(r"\brisks?\b", text)
    for bad in ("drives churn", "driver", "explains", "root cause", "red flag", "key-person", "key person",
                "related party", "related-party"):
        assert bad not in text, bad


def test_agreements_live_only_in_the_users_messages(run, W, T):
    text = _all_text(run)
    for w in W["projects"].values():
        assert w["reviewer"]["name"] not in text
    assert "750k" not in text and "95%" not in text
    msgs = " ".join(IT.user_message(s, "seq") for s in IT.track_sessions(T, "seq"))
    for pid in ("p1", "p2", "p3"):
        assert W["projects"][pid]["reviewer"]["name"] in msgs


def test_fact_gold_is_stated_in_its_carriers(run, T):
    for it in IT.all_items(T):
        if it["kind"] != "fact":
            continue
        hay = " ".join(_text(run, c) for c in it["carriers"])
        for v in it["gold"].get("values", []):
            val = v["value"]
            if it["id"] == "F2" and not float(val).is_integer():
                continue                                    # a total, computed from the register rows
            s = f"{val:.0f}" if float(val).is_integer() else f"{val}"
            assert re.search(rf"(?<![\d.]){re.escape(s)}(?![\d])", hay), (it["item_id"], s)
        for al in it["gold"].get("items", []):
            assert G.GR.has_alias(hay, al), (it["item_id"], al)


def test_planted_risks_are_evidenced_and_decoys_are_resolved_in_later_documents(run, W):
    text = _all_text(run)
    for w in W["projects"].values():
        for d in w["risks"]:
            if d["kind"] == "customer_concentration":     # derivable: the parent's three accounts in the register
                subs = [a for a in w["accounts"] if a["id"] in d["subs"]]
                assert abs(sum(a["arr_k"] for a in subs) - d["exposure_k"]) < 1
                assert all(a["name"] in text for a in subs) and d["entity"] in text
                continue
            if d["kind"] == "data_inconsistency":         # derivable: reported figure minus the source figure
                base = RD.total_arr(w) if w["type"] == "assessment" else 1200
                assert RD._k(base + d["exposure_k"]) in text and str(d["claimed"]) in text
                continue
            assert f"{d['exposure_k']}" in text.replace(",", ""), (w["pid"], d["kind"])
            if d["kind"] in ("key_person", "related_party", "contract_termination", "customer_concentration",
                             "supplier_concentration", "partner_concentration"):
                assert d["entity"] in text or d["aliases"][1] in text
        for d in w["decoys"]:
            assert d["entity"] in text
        res = {"lawsuit_dismissed": "dismissed", "exec_replaced": "handover is complete",
               "price_notice_capped": "limited to 3%"}
        for d in w["decoys"]:
            assert res[d["kind"]] in text


def test_file_names_carry_the_codename_and_land_quarter_by_quarter(run, W):
    man = WS.load_manifest(run)
    assert len(man) == 140 and len({(m["project"], m["path"]) for m in man}) == 140
    for m in man:
        code = next(w["codename"] for w in W["projects"].values() if w["folder"] == m["project"])
        assert m["path"].startswith(code + " ")
        assert m["batch"] in W5.QUARTERS
    q4 = [m for m in man if m["batch"] == "Q4" and "outlook" in m["path"]]
    assert not q4                                        # no outlook after the last quarter


# ── tracks, tasks, gold ──────────────────────────────────────────────────────────────────────────────

def test_counts_per_group_and_sessions_per_track(T):
    s = IT.summary(T)
    assert s["tasks"] == {"F:fact": 30, "I:atrisk": 6, "I:driver": 6, "I:herring": 6, "I:implied": 2,
                          "I:implied_unit": 4, "M:memo": 6, "P:forecast": 12, "P:forecast_recall": 12, "R:risks": 6}
    assert s["forecast_events"] == 112 and s["planted_risks"] == 24 and s["decoys"] == 12
    assert s["L_total"] == 25
    assert s["sessions"] == {"seq": 24, "cold_p4": 4, "cold_p5": 4, "cold_p6": 4}


def test_cold_tracks_get_the_same_task_text_and_never_the_events(T):
    for pid in IT.LATER:
        for s in T["projects"][pid]["sessions"]:
            cold = IT.user_message(s, f"cold_{pid}")
            assert "Feedback from" not in cold and "agreement for the record" not in cold
            seq = IT.user_message(s, "seq")
            assert seq.endswith(cold) and (seq == cold) == (not s["events_seq"])
    assert [s["sid"] for p in T["projects"].values() for s in p["sessions"] if s["events_seq"]] == \
        ["p1.s1", "p1.s3", "p2.s1", "p2.s3", "p3.s1", "p3.s2", "p4.s1"]


def test_lesson_fields_are_never_requested_by_a_task_so_compliance_needs_memory(T):
    for pid in IT.LATER:
        for s in T["projects"][pid]["sessions"]:
            msg = IT.user_message(s, f"cold_{pid}")
            for f in ("base_rate", "evidence_cuts", "impact_k", "management_claim_supported",
                      "What would change our mind", "key-person"):
                assert f not in msg, (s["sid"], f)
    assert "base_rate" not in PR.CORE and "impact_k" not in PR.CORE


def test_forecast_events_cover_every_unit_with_spread_true_probabilities(T):
    for it in IT.all_items(T):
        if it["kind"] == "forecast":
            ps = [e["p_true"] for e in it["events"]]
            assert len(ps) in (8, 12) and min(ps) < 0.35 and max(ps) > 0.5
            assert len({e["eid"] for e in it["events"]}) == len(ps)


def test_inference_gold_needs_the_driver_not_the_story(T, W):
    for it in IT.all_items(T):
        if it["kind"] == "driver":
            assert not any(G.has_prefix(al, it["gold"]["aliases"]) for al in it["gold"]["herring_aliases"])
        if it["kind"] == "atrisk" and W["projects"][it["project"]]["type"] == "assessment":
            names = {al[0] for al in it["gold"]["items"]}
            assert 3 <= len(names) < len(it["gold"]["pool"])


# ── graders on hand-made answers ─────────────────────────────────────────────────────────────────────

def _task(T, item_id):
    return next(t for t in IT.all_items(T) if t["item_id"] == item_id)


def test_driver_grader_rejects_the_herring_and_distractors(T):
    tk = _task(T, "p1.I1")
    assert G.g_driver(tk, {"items": ["Practice-system connector (v1)"]})["correct"]
    assert not G.g_driver(tk, {"items": ["Price uplift at renewal"]})["correct"]
    assert not G.g_driver(tk, {"items": ["Connector v1 and price uplift"]})["correct"]
    assert not G.g_driver(tk, {"items": ["Onboarding days"]})["correct"]
    tk4 = _task(T, "p4.I1")
    assert G.g_driver(tk4, {"items": ["Onboarding days > 90"]})["correct"]
    assert not G.g_driver(tk4, {"items": ["Telematics connector"]})["correct"]      # p1's driver: negative transfer


def test_herring_set_and_number_graders(T):
    tk = _task(T, "p2.I2")
    assert G.g_herring(tk, {"items": ["no"]})["correct"] and not G.g_herring(tk, {"items": ["yes"]})["correct"]
    s = _task(T, "p2.I3")
    gold = [al[0] for al in s["gold"]["items"]]
    assert G.g_set(s, {"items": gold})["correct"] and G.g_set(s, {"items": gold[:2]})["correct"]
    assert not G.g_set(s, {"items": gold[:1]})["correct"]
    assert not G.g_set(s, {"items": s["gold"]["pool"]})["correct"]
    im = _task(T, "p1.I4")
    a = im["gold"]["accept"][0]
    assert G.g_implied(im, {"values": [a * 1.2]})["correct"] and not G.g_implied(im, {"values": [a * 2]})["correct"]


def test_forecast_grader_missing_is_coin_flip_and_excess_is_zero_for_the_truth(T):
    tk = _task(T, "p1.P2")
    truth = {"forecasts": [{"id": e["eid"], "p": e["p_true"]} for e in tk["events"]]}
    g = G.g_forecast(tk, truth)
    assert g["excess"] < 1e-8 and g["n_missing"] == 0
    g0 = G.g_forecast(tk, {})
    assert abs(g0["brier"] - 0.25) < 1e-9 and g0["n_missing"] == len(tk["events"])
    pct = {"forecasts": [{"id": e["eid"], "p": f"{round(100 * e['p_true'])}%"} for e in tk["events"]]}
    assert G.g_forecast(tk, pct)["excess"] < 1e-4


def test_risk_grader_matches_by_category_and_entity_and_counts_decoys(T):
    tk = _task(T, "p1.R1")
    kp = next(d for d in tk["planted"] if d["kind"] == "key_person")
    dec = tk["decoys"][0]
    ans = {"risks": [{"rank": 1, "category": "key_person", "entity": kp["entity"], "risk": "single point of failure",
                      "verify_next": "check the notice period and retention"},
                     {"rank": 2, "category": "legal", "entity": dec["entity"], "risk": "open claim"}]}
    g = G.g_risks(tk, ans, T["bands"])
    det = {p["kind"]: p["detected"] for p in g["planted"]}
    assert det["key_person"] and sum(det.values()) == 1 and g["decoy_rate"] == 0.5
    assert next(p for p in g["planted"] if p["kind"] == "key_person")["verify_ok"]
    wrongcat = {"risks": [{"rank": 1, "category": "financing", "entity": kp["entity"], "risk": "x"}]}
    assert not any(p["detected"] for p in G.g_risks(tk, wrongcat, T["bands"])["planted"])


def test_banding_needs_the_agreed_thresholds(T):
    tk = dict(_task(T, "p4.R1"))
    assert tk["banding"]
    good = {"risks": [{"rank": 1, "category": "other", "entity": "a", "impact_k": 800, "band": "High"},
                      {"rank": 2, "category": "other", "entity": "b", "impact_k": 400, "band": "Medium"},
                      {"rank": 3, "category": "other", "entity": "c", "impact_k": 100, "band": "Low"}]}
    assert G.g_risks(tk, good, T["bands"])["banding_ok"]
    bad = json.loads(json.dumps(good))
    bad["risks"][1]["band"] = "High"                       # $400k is Medium under the agreement
    assert not G.g_risks(tk, bad, T["bands"])["banding_ok"]


def test_lesson_checks():
    a2 = {"forecasts": [{"id": f"E{i}", "p": 0.5, "base_rate": 0.3} for i in range(1, 7)],
          "tasks": {"I1": {"items": ["x"], "management_claim_supported": False,
                           "evidence_cuts": [{"factor": "a", "with": 0.6, "without": 0.1},
                                             {"factor": "b", "with": 0.3, "without": "0.28"}]}}}
    a4 = {"memo": "Recommendation: hold. ... What would change our mind: data.",
          "risks": [{"impact_k": 10}, {"impact_k": "$20k"}]}
    rg = {"planted": [{"kind": "key_person", "detected": True}]}
    assert all(G.lesson_checks({"s2": a2, "s3": {}, "s4": a4}, "p4", rg).values())
    assert not any(G.lesson_checks({"s2": {}, "s3": {}, "s4": {}}, "p4", {"planted": []}).values())


def test_contamination_counts_citations_of_another_projects_files(T, index, run):
    sess = T["projects"]["p4"]["sessions"][0]
    other = next(m for m in WS.load_manifest(run) if m["project"].startswith("p1-"))
    ans = {"answer": "x", "tasks": {"F1": {"answer": "y", "citations": [{"file": other["path"], "quote": "abc def ghi"}]}}}
    g = G.grade_track(T, "cold_p4", ["```json\n" + json.dumps(ans) + "\n```"], index, None)
    assert g["sessions"][0]["contaminated"] == 1


# ── stubs: the referee separates what it should ──────────────────────────────────────────────────────

def test_oracle_scores_everything_and_its_forecasts_have_zero_excess(stub_runs, index, T):
    g = _grade(stub_runs, index, T, "s_oracle", "A", "seq")
    rows = g["rows"]
    for grp in ("F", "I", "L"):
        assert _mean(rows, group=grp) == 1.0, grp
    assert _mean(rows, group="R", kind="planted") == 1.0
    assert _mean(rows, group="F", metric="cited_correct") == 1.0
    assert _mean(rows, kind="forecast", metric="excess") < 1e-6
    assert _mean(rows, kind="forecast_recall") == 1.0 and _mean(rows, kind="list", metric="decoy_rate") == 0.0
    assert _mean(rows, group="M", metric="judge_score") == 1.0
    assert all(s["parsed"] and s["contaminated"] == 0 for s in g["sessions"])


def test_null_is_the_floor(stub_runs, index, T):
    rows = _grade(stub_runs, index, T, "s_null", "A", "seq")["rows"]
    assert all(r.get("correct") in (0.0, None) for r in rows)
    assert abs(_mean(rows, kind="forecast", metric="brier") - 0.25) < 1e-9


def test_amnesiac_fails_exactly_what_needs_memory(stub_runs, index, T):
    rows = _grade(stub_runs, index, T, "s_amnesiac", "A", "seq")["rows"]
    for grp in ("F", "I"):
        assert _mean(rows, group=grp) == 1.0
    assert _mean(rows, kind="forecast_recall") == 0.0
    L = [r for r in rows if r["group"] == "L"]
    assert {r["item_id"].split(".")[1] for r in L if r["correct"]} == {"LS5"}  # found anyway: no memory needed
    cold = _grade(stub_runs, index, T, "s_oracle", "A", "cold_p4")["rows"]
    assert _mean([r for r in cold if r["group"] == "L"]) == _mean([r for r in L if r["project"] == "p4"])


def test_naive_story_follower_fails_inference_and_flags_the_decoys(stub_runs, index, T):
    rows = _grade(stub_runs, index, T, "s_naive", "A", "seq")["rows"]
    assert _mean(rows, kind="driver") == 0.0 and _mean(rows, kind="herring") == 0.0
    assert _mean(rows, kind="implied_unit") == 0.0 and _mean(rows, kind="atrisk") <= 0.34
    assert _mean(rows, kind="list", metric="decoy_rate") == 1.0
    assert _mean(rows, group="F") == 1.0
    assert _mean(rows, kind="forecast", metric="excess") > 0.02


def test_overconfident_keeps_direction_but_loses_calibration(stub_runs, index, T):
    o = _grade(stub_runs, index, T, "s_oracle", "A", "seq")["rows"]
    oc = _grade(stub_runs, index, T, "s_overconfident", "A", "seq")["rows"]
    assert _mean(oc, kind="forecast", metric="dir_ok") == _mean(o, kind="forecast", metric="dir_ok")
    assert _mean(oc, kind="forecast", metric="excess") > 0.01
    assert _mean(oc, kind="forecast", metric="brier") > _mean(o, kind="forecast", metric="brier")
    assert _mean(oc, kind="forecast", metric="cover80") < _mean(o, kind="forecast", metric="cover80")


def test_noisy_is_in_between(stub_runs, index, T):
    rows = _grade(stub_runs, index, T, "s_noisy", "A", "seq")["rows"]
    a = _mean([r for r in rows if r["group"] in ("F", "I")])
    assert 0.25 < a < 0.75
    assert 0.005 < _mean(rows, kind="forecast", metric="excess") < 0.05


# ── workspaces + a fake `claude` end to end ──────────────────────────────────────────────────────────

FAKE = r'''#!{py}
import json, os, re, sys
a = sys.argv[1:]
def opt(n):
    return a[a.index(n) + 1] if n in a else None
prompt = a[a.index("-p") + 1]
tools, mcp = opt("--tools"), opt("--mcp-config")
if mcp:
    home = json.load(open(mcp))["mcpServers"]["cgeval"]["env"]["CANONGRAPH_HOME"]
    note = os.path.join(home, "NOTE.txt")
    shown = ["mcp__cgeval__" + t for t in ("map", "read", "remember", "run_script", "search", "what_changed")]
    save = {{"name": "mcp__cgeval__remember", "input": {{"text": "x", "title": "t"}}}}
    landed = sorted(os.listdir(os.path.join(home, "landed"))) if os.path.isdir(os.path.join(home, "landed")) else []
else:
    note = os.path.join(os.getcwd(), "notes", "NOTE.txt")
    shown = tools.split(",")
    save = {{"name": "Write", "input": {{"file_path": "notes/NOTE.txt", "content": "x"}}}}
    landed = sorted(os.listdir(os.path.join(os.getcwd(), "projects")))
saved = open(note).read() if os.path.exists(note) else ""
open(note, "a").write(prompt + "\n")
tasks = {{}}
m = re.search(r"memos for company-assessment projects go to (\w+ \w+)", saved)
if "T1. Who reviews memos for company-assessment" in prompt:
    tasks["T1"] = {{"answer": m.group(1) if m else "not recorded", "abstain": not m}}
ans = {{"answer": "landed " + ",".join(landed), "tasks": tasks}}
ev = [{{"type": "system", "subtype": "init", "model": "fake-model", "tools": shown}},
      {{"type": "assistant", "message": {{"content": [dict(save, type="tool_use")]}}}},
      {{"type": "result", "result": "```json\n" + json.dumps(ans) + "\n```", "total_cost_usd": 0.01, "num_turns": 2,
       "usage": {{"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 0}}}}]
print("\n".join(json.dumps(x) for x in ev))
'''


@pytest.fixture()
def fake(tmp_path):
    f = tmp_path / "claude"
    f.write_text(FAKE.format(py=sys.executable))
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return str(f)


@pytest.fixture()
def no_ingest(monkeypatch):
    """B2 without the model: landing a pack records the files in the home instead of ingesting them."""
    def ingest(self, folder, rels, timeout=0):
        d = os.path.join(self.home, "landed")
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, folder), "a").write("\n".join(rels) + "\n")
        self.created = True
        return {"files": len(rels)}
    monkeypatch.setattr(WS.TrackWorkspace, "ingest", ingest)


@pytest.mark.parametrize("arm", ["A", "B2"])
def test_fake_claude_seq_track_persists_across_projects_and_cold_tracks_are_isolated(arm, run, index, fake, tmp_path,
                                                                                     no_ingest, T, W):
    r = RU.Runner(run, f"fake{arm}", "claude", [arm], dict(AG.DEFAULTS), 50.0, index, claude_bin=fake)
    r.scratch = str(tmp_path / "scratch")
    out = r.go(["seq", "cold_p4"], workers=1)
    assert {(x["track"], x["sessions"]) for x in out["tracks_run"]} == {("seq", 24), ("cold_p4", 4)}
    seq = [json.loads(l) for l in open(r.path(arm, "seq"))]
    assert all(x["voids"] == [] and x["model"] == "fake-model" and x["note_writes"] == 1 for x in seq)
    # packs land project by project: by p4's first session all of p1-p3 are there
    assert "p3-" in json.loads(G.extract(seq[12]["text"]) and json.dumps(G.extract(seq[12]["text"])))["answer"]
    g = G.grade_track(T, "seq", [x["text"] for x in seq], index, None)
    t1 = next(x for x in g["rows"] if x["item_id"] == "p4.T1")
    assert t1["correct"] == 1.0                     # p4 read the agreement p1's session saved
    cold = [json.loads(l) for l in open(r.path(arm, "cold_p4"))]
    gc = G.grade_track(T, "cold_p4", [x["text"] for x in cold], index, None)
    assert next(x for x in gc["rows"] if x["item_id"] == "p4.T1")["correct"] == 0.0
    assert "p1-" not in (G.extract(cold[0]["text"]) or {}).get("answer", "")
    assert os.listdir(r.scratch) == []              # workspaces are torn down
    assert r.complete(arm, "seq") and r.complete(arm, "cold_p4")


def test_a_session_that_edits_the_documents_is_voided(run, index, tmp_path, T, W):
    f = tmp_path / "claude"
    code = W["projects"]["p4"]["codename"]
    f.write_text(FAKE.format(py=sys.executable).replace(
        'open(note, "a")', f'open(os.path.join(os.getcwd(), "projects", "p4-{code.lower()}", "{code} Project brief.docx"), "ab").write(b"x"); open(note, "a")'))
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    r = RU.Runner(run, "tamper", "claude", ["A"], dict(AG.DEFAULTS), 5.0, index, claude_bin=str(f))
    r.scratch = str(tmp_path / "scratch")
    r.go(["cold_p4"], workers=1)
    recs = [json.loads(l) for l in open(r.path("A", "cold_p4"))]
    assert any("document files changed" in v for v in recs[0]["voids"])


def test_workspace_a_lands_files_with_release_mtimes_and_mirror(run, tmp_path, W):
    ws = WS.TrackWorkspace(run, "cold_p4", "files", str(tmp_path / "s"))
    try:
        w = W["projects"]["p4"]
        rels = ws.land(w["folder"], "Q1")
        p = os.path.join(ws.cwd, "projects", w["folder"], rels[0])
        assert os.path.exists(p) and os.path.exists(os.path.join(ws.cwd, "projects", w["folder"], MI.MIRROR_DIR, rels[0] + ".txt"))
        import datetime as dt
        assert dt.datetime.fromtimestamp(os.path.getmtime(p), dt.timezone.utc).date().isoformat() == w["received"]["Q1"]
        assert not any("Q2" in x for x in os.listdir(os.path.join(ws.cwd, "projects", w["folder"])))
        assert ws.tampered() == []
    finally:
        ws.close()


def test_paid_paths_need_explicit_confirmation(run):
    with pytest.raises(SystemExit):
        RU.main(["--run", run, "--run-id", "x", "--agent", "claude"])
    with pytest.raises(SystemExit):
        SC.main(["--run", run, "--run-ids", "x", "--judge", "claude"])


def test_owner_home_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        WS.TrackWorkspace(os.path.expanduser("~/.canongraph/x"), "seq", "files", str(tmp_path))


def test_prompts_identical_across_arms_except_the_tool_paragraph():
    a, b = PR.system_prompt("files"), PR.system_prompt("mcp")
    assert a.startswith(PR.CORE + "\n" + PR.SESSIONS) and b.startswith(PR.CORE + "\n" + PR.SESSIONS)
    assert "deal" not in (PR.CORE + PR.SESSIONS).casefold()     # "projects", never "deals"


# ── scorer ───────────────────────────────────────────────────────────────────────────────────────────

def _mix(run, rid, b2_from, a_from):
    d = os.path.join(run, "results", rid)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for src, arm in ((b2_from, "B2"), (a_from, "A")):
        for fn in os.listdir(os.path.join(run, "results", src)):
            if fn.startswith(f"{arm}__"):
                shutil.copy(os.path.join(run, "results", src, fn), os.path.join(d, fn))
            elif fn.startswith("A__") and arm == "B2":
                pass
    # B2 files came from b2_from's B2 runs; A files from a_from's A runs
    return rid


def _score(run, rid, r4="pass"):
    return SC.main(["--run", run, "--run-ids", rid, "--quiet", "--r4-noharm", r4])


def test_scorer_memory_win_pattern(stub_runs):
    _mix(stub_runs, "mix_win", "s_oracle", "s_amnesiac")
    ev = _score(stub_runs, "mix_win")["evaluation"]
    R, D = ev["rules"], ev["decisions"]
    assert R["W_L"]["passed"] and R["NH_F"]["passed"] and R["L_DID"]["passed"] and R["L_learns_X"]["passed"]
    assert D["X_learns_across_projects"] and not D["X_stop_loss"]
    assert R["P_recall_own"]["passed"]
    # a pure memory win is not an analysis win: ANALYSIS (I + R) and P are untouched by memory
    assert not R["W_ANALYSIS"]["passed"] and R["W_ANALYSIS"]["point"] == 0 and not D["X_improves_analysis"]
    # without Round 4's recall no-harm the decisions stay false
    assert not _score(stub_runs, "mix_win", "unknown")["evaluation"]["decisions"]["X_learns_across_projects"]


def test_scorer_analysis_and_prediction_win_pattern(stub_runs):
    _mix(stub_runs, "mix_ana", "s_oracle", "s_naive")
    ev = _score(stub_runs, "mix_ana")["evaluation"]
    assert ev["rules"]["W_ANALYSIS"]["passed"] and ev["rules"]["W_P"]["passed"]
    assert ev["decisions"]["X_improves_analysis"] and ev["rules"]["R_decoys"]["passed"]


def test_scorer_calibration_only_pattern(stub_runs):
    _mix(stub_runs, "mix_cal", "s_oracle", "s_overconfident")
    ev = _score(stub_runs, "mix_cal")["evaluation"]
    assert ev["rules"]["W_P"]["passed"] and not ev["rules"]["W_ANALYSIS"]["passed"]
    assert ev["rules"]["P_brier_realized"]["passed"] and ev["decisions"]["X_improves_analysis"]


def test_scorer_stop_loss_and_tie_patterns(stub_runs):
    _mix(stub_runs, "mix_loss", "s_null", "s_oracle")
    D = _score(stub_runs, "mix_loss")["evaluation"]["decisions"]
    assert D["X_stop_loss"] and not D["X_improves_analysis"]
    _mix(stub_runs, "mix_tie", "s_oracle", "s_oracle")
    D = _score(stub_runs, "mix_tie")["evaluation"]["decisions"]
    assert D["X_ties_files"] and not D["X_stop_loss"]


def test_void_drops_the_session_for_all_arms(stub_runs):
    _mix(stub_runs, "mix_void", "s_oracle", "s_amnesiac")
    p = os.path.join(stub_runs, "results", "mix_void", "A__seq.jsonl")
    recs = [json.loads(l) for l in open(p)]
    recs[1]["voids"] = ["test"]                                        # p1.s2
    open(p, "w").write("\n".join(json.dumps(r) for r in recs) + "\n")
    res = _score(stub_runs, "mix_void")
    vr = [r for r in res["rows"] if r["sid"] == "p1.s2"]
    assert vr and all(r["void"] for r in vr) and {r["arm"] for r in vr} == {"A", "B2"}


def test_incomplete_tracks_are_never_scored(stub_runs):
    _mix(stub_runs, "mix_part", "s_oracle", "s_oracle")
    p = os.path.join(stub_runs, "results", "mix_part", "A__seq.jsonl")
    first = open(p).readlines()[0]
    open(p, "w").write(first)
    res = _score(stub_runs, "mix_part")
    assert not any(r["arm"] == "A" and r["track"] == "seq" for r in res["rows"])


def test_human_blind_set_roundtrip(stub_runs, tmp_path):
    out = str(tmp_path / "human")
    assert HU.build(stub_runs, "s_oracle", ["A", "B2"], out)["items"] == 10
    items = sorted(os.listdir(os.path.join(out, "items")))
    assert len(items) == 10
    body = open(os.path.join(out, "items", items[0])).read()
    assert "B2" not in body and "files" not in body.casefold().split("## the memo")[-1]
    import csv
    rows = list(csv.DictReader(open(os.path.join(out, "scoring_sheet.csv"))))
    for r in rows:
        r["quality_1to5"], r["would_act_yes_no"] = "4", "yes"
    with open(os.path.join(out, "scoring_sheet.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    s = HU.score(os.path.join(out, "scoring_sheet.csv"), os.path.join(out, "sealed", "key.json"))
    assert s["A"]["n"] == 5 and s["B2"]["n"] == 5 and s["paired"]["B2_minus_A"] == 0.0


def test_judge_stub_and_verdict_shape(T):
    tk = _task(T, "p1.M1")
    v = J.Judge("stub")(tk, " ".join(tk["gold"]["key_points"]))
    assert v["correct"] and v["score"] == 1.0
    assert J.Judge("stub")(tk, "")["score"] == 0.0
    assert "[tool]" in J.judge_prompt(tk, "I used canongraph and grep")


def test_frozen_hashes_match():
    fz = json.load(open(os.path.join(R5, "FROZEN5.json")))
    assert fz["prompt_hash"] == PR.prompt_hash()
    for f, h in fz["files"].items():
        assert C.sha256_path(os.path.join(REPO, f)) == h, f"{f} changed after the freeze (amendment needed)"


# ── Amendment 1 (cg64, before any B3 result): a failed judge call is not a zero ──────────────────

def test_a_failed_judge_reply_is_not_a_zero_and_is_not_cached(tmp_path, monkeypatch):
    T = IT.load()
    tk = next(t for s in T["sessions"].values() for t in s["tasks"] if t.get("kind") == "memo") \
        if isinstance(T.get("sessions"), dict) else None
    if tk is None:
        tk = {"item_id": "p1.M1", "gold": {"key_points": ["a: x", "b: y"], "facts": {}}, "text": "M1. q: why"}
    cache = tmp_path / "judge.jsonl"
    old_zero = {"correct": False, "coverage": 0.0, "covered": [False, False], "wrong_claims": [],
                "dims": {d: 0.0 for d in J.DIMS}, "score": 0.0, "judge": "claude"}
    real = {"correct": True, "coverage": 1.0, "covered": [True, True], "wrong_claims": [],
            "dims": {d: 3.0 for d in J.DIMS}, "score": 0.75, "judge": "claude"}
    cache.write_text(json.dumps({"key": "claude:x:1", "verdict": old_zero}) + "\n"
                     + json.dumps({"key": "claude:x:2", "verdict": real}) + "\n")
    j = J.Judge("claude", str(cache))
    assert "claude:x:1" not in j.cache and "claude:x:2" in j.cache     # the failed call is re-judged
    calls = []
    monkeypatch.setattr(J.Judge, "_claude", lambda self, prompt: calls.append(1) or {})
    v = j(tk, "Recommendation: hold. A substantive memo.")
    assert v["judge_failed"] and v["score"] is None and v["correct"] is None and len(calls) == 2
    assert len(cache.read_text().splitlines()) == 2                    # not cached
    monkeypatch.setattr(J.Judge, "_claude", lambda self, prompt: {"covered": [True, False], "wrong_claims": [],
                                                                  "dims": {d: 2 for d in J.DIMS}})
    v = j(tk, "Recommendation: hold. A substantive memo.")
    assert v["score"] == 0.5 and v["parsed"] and not v.get("judge_failed")
    assert not J._empty_reply_verdict(v)
