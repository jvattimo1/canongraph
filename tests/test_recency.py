"""CG 2.7 — the recency rule (canongraph/docdates/recency.py): newer wins at ANY gap when the two
sources' intervals do not overlap and the property can change; otherwise a person decides."""
import pytest
from starlette.testclient import TestClient

from canongraph.docdates import recency as R


def o(y, m):
    return y * 12 + m - 1


MAR, APR, MAY = (o(2026, 3),) * 2, (o(2026, 4),) * 2, (o(2026, 5),) * 2
Q2 = (o(2026, 4), o(2026, 6))


# ── the pure rule ───────────────────────────────────────────────────────────────────────────

def test_a_clear_before_after_of_a_changeable_value_is_an_update_at_any_gap():
    """DELIBERATE-BREAK (applied, failed, restored): `interval_order` requiring the old 18-month
    gap — March then May read as unordered and the first assert failed."""
    d = R.decide(MAR, MAY, prop="arr")
    assert d == {"order": "a_then_b", "update": True, "held": None}
    assert R.decide(MAY, MAR, prop="headcount")["order"] == "b_then_a"
    assert R.decide(MAR, APR, prop="role")["update"]                     # one month apart


def test_the_same_period_or_an_undated_side_stays_a_conflict():
    assert R.decide(Q2, MAY, prop="arr") == {"order": None, "update": False, "held": None}
    assert R.decide(MAR, MAR, prop="arr")["update"] is False
    assert R.decide(None, MAY, prop="arr")["update"] is False


@pytest.mark.parametrize("prop,desc,vtype", [
    ("founded", None, None), ("date_of_birth", None, None), ("legal_name", None, None),
    ("registration_number", None, None), ("company_number", None, None),
    ("close_date", None, "date"),                          # any event date
    ("incorporated_on", "the date it was incorporated", None),
    ("crn_code", "companies house registration number", None),
])
def test_a_fixed_fact_never_changes(prop, desc, vtype):
    """DELIBERATE-BREAK (applied, failed, restored): `fixed_reason` returning None — every case
    read as an update."""
    d = R.decide(MAR, MAY, prop=prop, description=desc, vtype=vtype)
    assert d["update"] is False and ("fixed" in d["held"] or "date" in d["held"]), d


def test_a_price_description_is_not_mistaken_for_a_fixed_fact():
    assert R.fixed_reason("price", "the fixed fee per month, in dollars") is None
    assert R.decide(MAR, MAY, prop="price", description="the fixed fee per month")["update"]


def test_a_status_does_not_move_back_out_of_a_terminal_state():
    assert R.decide(MAR, APR, prop="status", values=("complete", "in_progress"))["held"]
    assert R.decide(MAR, APR, prop="status", values=("in progress", "cancelled"))["update"]
    assert R.decide(MAR, APR, prop="stage", values=("approved", "pending review"))["held"]


def test_a_person_or_agent_written_older_value_is_held_unless_both_are():
    held = R.decide(MAR, MAY, prop="role", trusts=("confirmed", None))
    assert held["update"] is False and "person" in held["held"]
    assert "agent" in R.decide(MAR, MAY, prop="role", trusts=("agent", "auto"))["held"]
    assert R.decide(MAR, MAY, prop="role", trusts=("confirmed", "confirmed"))["update"]
    assert R.decide(MAR, MAY, prop="role", trusts=(None, "confirmed"))["update"]


def test_a_materially_less_reliable_newer_source_is_held():
    assert "wrong or outdated" in R.decide(MAR, MAY, prop="arr", weights=(1.0, 0.667))["held"]
    assert R.decide(MAR, MAY, prop="arr", weights=(1.0, 0.8))["update"]


def test_a_period_measure_with_no_stated_period_needs_the_older_document_gap():
    """Revenue / a margin / an average ticket stated with no period in two documents two months
    apart most likely describe the same fiscal year — a disagreement, not a change."""
    for prop, kind in (("revenue", "flow"), ("gross_margin", "stock"), ("average_ticket", None),
                       ("net_revenue_retention", None)):
        assert R.decide(MAR, MAY, prop=prop, kind=kind)["held"], prop
    far = (o(2027, 6),) * 2
    assert R.decide(MAR, far, prop="gross_margin")["update"]              # a year and more apart
    assert R.decide(MAR, MAY, prop="gross_margin", bound=(True, False))["update"]
    assert not R.is_period_measure("arr") and not R.is_period_measure("headcount")


# ── the conflicts engine: updates, Keep older, same-period disputes ─────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_OLDER_MONTHS"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("r", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("r")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Acme Corp",
                 "payload": {"properties": {"name": "Acme Corp"}}}])
    yield Srv
    Srv._reset_backend()


MARCH = "# Acme Corp overview, March 2026\n\nAcme Corp reported ARR of $38.4M."
MAY_ = "# Acme Corp board pack, May 2026\n\nAcme Corp ARR is $41.0M."
Q2_PACK = "# Acme Corp finance pack, Q2 2026\n\nAcme Corp ARR is $38.4M."


def _arr(S):
    from canongraph.conflicts import service
    return [c for c in service.index(S)["conflicts"] if c["aspect"] == "arr"]


def test_the_engine_reports_an_update_and_keep_older_reverts_it(S):
    """DELIBERATE-BREAK (applied, failed, restored): `newer_wins` returning its input — the pair
    read `conflict` and the verdict assert failed."""
    S.ingest_document("m.md", MARCH, source="m.md")
    S.ingest_document("y.md", MAY_, source="y.md")
    (c,) = _arr(S)
    assert c["verdict"] == "change_over_time" and c["basis"] == "newer_source"
    assert c["sides"][c["current"]]["doc_id"] == "y.md"
    assert c["update"]["sentence"] == "updated from $38.4M (Mar 2026) to $41.0M (May 2026)"
    assert c["update"]["from"]["document"] == "m.md"
    client = TestClient(S.build_rest_app())
    body = client.get("/v1/conflicts?status=updates").json()
    assert body["count"] == 1 and body["updates"] == 1
    assert client.get("/v1/conflicts").json()["total"] == 0            # not a blocking conflict
    # Keep older = pick the older side: resolved, the newer document counts against once
    older = 1 - c["current"]
    r = client.post("/v1/conflicts/resolve", json={"id": c["id"], "resolution": "pick",
                                                   "pick": older})
    assert r.status_code == 200, r.text
    assert client.get("/v1/conflicts?status=updates").json()["count"] == 0
    rel = {d["doc_id"]: d for d in client.get("/v1/reliability").json()["documents"]}
    assert rel["y.md"]["contradicted"] == 1
    assert client.post("/v1/conflicts/undo", json={"id": c["id"]}).status_code == 200
    assert client.get("/v1/conflicts?status=updates").json()["count"] == 1
    rep = client.get("/v1/documents/y.md/consistency").json()
    assert rep["updated"] == 1 and "· 1 updated" in rep["summary"]


def test_an_update_whose_newer_value_is_disputed_in_its_own_period_is_a_conflict(S):
    """March $38.4M, then May $41.0M — but the Q2 finance pack (which overlaps May) still says
    $38.4M: the May figure is disputed, so neither pair is an automatic update."""
    S.ingest_document("m.md", MARCH, source="m.md")
    S.ingest_document("y.md", MAY_, source="y.md")
    S.ingest_document("q.md", Q2_PACK, source="q.md")
    got = {tuple(sorted(sd["doc_id"] for sd in c["sides"])): c for c in _arr(S)}
    assert got[("q.md", "y.md")]["verdict"] == "conflict"
    assert got[("m.md", "y.md")]["verdict"] == "conflict"
    assert "still states the older value" in got[("m.md", "y.md")]["held"]


def test_updates_are_replayed_identically(S):
    S.ingest_document("m.md", MARCH, source="m.md")
    S.ingest_document("y.md", MAY_, source="y.md")
    before = [(c["id"], c["verdict"], c.get("update")) for c in _arr(S)]
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    assert [(c["id"], c["verdict"], c.get("update")) for c in _arr(S)] == before


def test_the_older_badge_is_twelve_months_and_configurable(S, monkeypatch):
    from canongraph.docdates import staleness
    assert staleness.older_months() == 12
    monkeypatch.setenv("CG_OLDER_MONTHS", "18")
    assert staleness.older_months() == 18
    monkeypatch.delenv("CG_OLDER_MONTHS")
    S.ingest_document("old.md", "# Acme Corp review, February 2025\n\nAcme Corp ARR was $30M.",
                      source="old.md")
    S.ingest_document("new.md", MAY_, source="new.md")
    rows = {r["doc_id"]: r for r in S.list_documents()["documents"]}
    assert rows["old.md"]["older"] and "a year older" in rows["old.md"]["older"]["sentence"] \
        or "over a year older" in rows["old.md"]["older"]["sentence"]
    assert rows["new.md"]["older"] is None


def test_date_values_read_fy_labels_under_the_memorys_fiscal_year():
    """The conflicts engine reads an FY label in a VALUE with the memory's fiscal-year start
    (docdates/fiscal.py): "FY26" and "June 2025" are the same period for an April year, not for
    a calendar year.

    DELIBERATE-BREAK (applied, failed, restored): `judge` parsing without `fy_start` — the
    April pair read `conflict`."""
    from canongraph.conflicts.detect import judge

    def c(v, fy):
        return {"vtype": "date", "value_text": v, "kind": "state", "scope": {}, "fy_start": fy,
                "entity_id": "e", "aspect": "close_date"}
    assert judge(c("FY26", 4), c("June 2025", 4))["verdict"] == "rounding"
    assert judge(c("FY26", 1), c("June 2025", 1))["verdict"] == "conflict"
