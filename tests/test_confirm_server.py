"""The up-pole over MCP: `confirm` (vouch for a fact) + `shaky_facts` (what needs a verdict).

End-to-end through the real server tools — ingest -> prune -> shaky_facts -> confirm -> promoted,
plus the registration/read-only gating contract. The pure-fold unit tests live in
test_confirm_verification.py.
"""
import pytest

import canongraph.cli as C
import canongraph.server as S


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_BACKEND", "CG_EMBEDDER", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_DATA_DIR",
                "CG_PRUNE_MIN_CONFIDENCE", "CANONGRAPH_DEMOTE_FLOOR", "CG_PRUNE_TTL_DAYS"):
        monkeypatch.delenv(var, raising=False)
    S._reset_backend()
    C.main(["init", "--name", "default"])
    S._reset_backend()
    yield tmp_path
    S._reset_backend()


def _org(name, confidence):
    return {"kind": "entity", "entity_type": "organization", "entity_key": name,
            "payload": {"properties": {"name": name}}, "confidence": confidence}


def _demoted(name):
    """Is the organization currently demoted? Matched on the RESOLUTION-derived natural key
    (`organization` resolves on `name`, so "Acme" materializes as `name=acme`)."""
    s = S._store()
    nk = s._natural_key("organization", name)
    return [e for e in s.current_entities()
            if e["entity_type"] == "organization" and e["natural_key"] == nk and e["demoted"]]


# ── registration + gating ────────────────────────────────────────────────────────────────────────
def test_confirm_and_shaky_facts_are_off_the_mcp_surface(home):
    """Phase 2: vouching for a fact is a HUMAN act (`canongraph confirm` / `canongraph shaky`), so
    neither is an agent tool any more — "permanently trusted" is what injected content would want."""
    S._register_write_tools()
    names = set(S.mcp._tool_manager._tools)
    assert "confirm" not in names and "shaky_facts" not in names

def test_confirm_refuses_under_read_only_at_the_call(home, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    out = S.confirm("company:Acme")
    assert "CG_READ_ONLY" in out.get("error", "")

# ── the loop: shaky_facts hands you a target that confirm accepts ────────────────────────────────
def test_shaky_facts_surfaces_a_demoted_fact_and_confirm_promotes_it(home, monkeypatch):
    S.ingest([_org("Acme", 0.1)])
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.5")
    S.prune()
    assert _demoted("Acme"), "precondition: the low-confidence fact should be demoted"

    shaky = S.shaky_facts()
    assert shaky["count"] >= 1
    row = next(r for r in shaky["facts"] if r["target"].startswith("organization:"))
    assert row["status"] == "demoted"

    # The target string round-trips straight into confirm — the closed loop.
    res = S.confirm(row["target"])
    assert res["confirmed"] == 1
    assert res["promoted"] == 1
    assert not _demoted("Acme"), "confirming a demoted fact must promote it back"


def test_confirmed_fact_is_excluded_from_shaky_facts(home, monkeypatch):
    S.ingest([_org("Acme", 0.1)])
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.5")
    S.prune()
    target = next(r["target"] for r in S.shaky_facts()["facts"]
                  if r["target"].startswith("organization:"))

    S.confirm(target)
    remaining = {r["target"] for r in S.shaky_facts()["facts"]}
    assert target not in remaining, "a fact that has had its verdict must leave the queue"


def test_confirmed_fact_survives_a_later_prune(home, monkeypatch):
    """The whole point of the shield: pruning must not re-demote what a human vouched for."""
    S.ingest([_org("Acme", 0.1)])
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.5")
    S.confirm("organization:Acme")
    S.prune()
    assert not _demoted("Acme")


# ── withdrawal ───────────────────────────────────────────────────────────────────────────────────
def test_undo_withdraws_the_confirmation_without_demoting(home, monkeypatch):
    S.ingest([_org("Acme", 0.1)])
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.5")
    S.confirm("organization:Acme")

    res = S.confirm("organization:Acme", undo=True)
    assert res["withdrawn"] == 1
    assert res["promoted"] == 0
    assert not _demoted("Acme"), "withdrawing is not itself a demotion"

    S.prune()   # ...but the fact is back under the pruner's normal judgment
    assert _demoted("Acme")


# ── honest refusals ──────────────────────────────────────────────────────────────────────────────
def test_confirm_refuses_an_unparseable_target(home):
    res = S.confirm("not-a-target")
    assert res["confirmed"] == 0
    assert "unrecognized target" in res["message"]


def test_confirm_refuses_a_nonexistent_fact(home):
    res = S.confirm("organization:NoSuchCompany")
    assert res["confirmed"] == 0
    assert "no such fact" in res["message"]


def test_confirm_records_actor_and_note(home):
    S.ingest([_org("Acme", 0.9)])
    res = S.confirm("organization:Acme", note="checked against the signed contract")
    assert res["note"] == "checked against the signed contract"
    assert res["actor"]

    ev = [e for e in S._store().read_events() if e["kind"] == "verification"][-1]
    assert ev["payload"]["note"] == "checked against the signed contract"
    assert ev["payload"]["verified"] is True


# ── target specs round-trip in BOTH shapes (regression: `_natural_key` is not idempotent) ────────
def test_target_spec_round_trips_in_raw_and_derived_form(home, monkeypatch):
    """`organization` resolves on `name`, so "Acme" materializes as natural_key `name=acme`, and
    `_natural_key` is NOT idempotent ("name=acme" would re-derive to "name=name=acme").

    Both spellings must reach the same fact: the raw name a human types, AND the derived key that
    `shaky_facts`/`prune_preview` actually print (which is what a user copy-pastes)."""
    S.ingest([_org("Acme", 0.9)])
    for spec in ("organization:Acme", "organization:name=acme"):
        res = S.confirm(spec)
        assert res["confirmed"] == 1, f"{spec!r} should name the real fact"
        assert res["target"] == "organization:name=acme"


def test_prune_undo_accepts_the_derived_key_it_printed(home, monkeypatch):
    """The same regression on the pre-existing `prune_undo --target` path: the key `prune_preview`
    reports is the derived one, so undo must accept it."""
    S.ingest([_org("Acme", 0.1)])
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.5")
    S.prune()
    assert _demoted("Acme")

    key = S.prune_preview()["candidates"][0]["key"]        # 'name=acme', as printed
    S.prune_undo(target=f"organization:{key}")
    assert not _demoted("Acme")


def test_confirming_a_document_does_not_alter_its_text(home):
    S.ingest_document("memo-1", "the original text")
    S.confirm("document:memo-1")
    doc = next(d for d in S._store().current_documents() if d["doc_id"] == "memo-1")
    assert doc["text"] == "the original text"


# ── CLI parity (`canongraph shaky` / `canongraph confirm`) ───────────────────────────────────────
def test_cli_shaky_and_confirm_round_trip(home, monkeypatch, capsys):
    S.ingest([_org("Acme", 0.1)])
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.5")
    S.prune()
    S._reset_backend()          # the CLI opens its own log-store handle

    assert C.main(["shaky"]) == 0
    out = capsys.readouterr().out
    assert "organization:name=acme" in out
    assert "[demoted]" in out

    assert C.main(["confirm", "organization:name=acme"]) == 0
    assert "confirmed" in capsys.readouterr().out

    assert C.main(["shaky"]) == 0
    assert "nothing shaky" in capsys.readouterr().out


def test_cli_confirm_refuses_under_read_only(home, monkeypatch, capsys):
    S.ingest([_org("Acme", 0.9)])
    S._reset_backend()
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert C.main(["confirm", "organization:Acme"]) == 3
    assert "CG_READ_ONLY" in capsys.readouterr().err


def test_cli_confirm_refuses_a_nonexistent_fact(home, capsys):
    S._reset_backend()
    assert C.main(["confirm", "organization:Ghost"]) == 2
    assert "no such fact" in capsys.readouterr().err
