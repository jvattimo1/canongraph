"""cg251 - review of cg249 (the sample project): each test fails without its fix.

1. A project of the person's that already holds the sample's name is never made the sample (and never deleted
   when the sample cannot be started): `create_profile` returns an existing project unchanged.
2. `ingest_file(path, profile=...)` decides the sample's refusal for the project the file goes INTO.
"""
import os

import pytest

from tests.test_cg249_sample_project import _drain, api, bundle  # noqa: F401 - fixtures


def _make(client, S):
    r = client.post("/api/v1/sample")
    assert r.status_code == 200, r.text
    name = r.json()["name"]
    _drain(S, name)
    return name


@pytest.mark.parametrize("theirs", ["Sample-Linden", "sample-linden"])
def test_a_project_of_the_persons_with_the_samples_name_is_never_made_the_sample(api, theirs):
    client, S, _sent, _ = api
    from canongraph import profile as P, sample
    P.create_profile(theirs)
    root = P.profile_dir(theirs)
    made = _make(client, S)
    assert made.casefold() != theirs.casefold()
    assert not os.path.exists(os.path.join(root, sample.MARK))
    assert not P.read_profile_meta(root).get("sample")
    assert sample.is_sample_name(made)
    with S._bind_profile(theirs):
        assert S._store().current_documents() == []        # none of the sample's files went into it


def test_a_sample_that_cannot_be_started_never_deletes_the_persons_project(api, monkeypatch):
    client, S, _sent, _ = api
    from canongraph import import_queue, profile as P

    P.create_profile("Sample-Linden")

    def broken(*a, **k):
        raise RuntimeError("the queue is broken")
    monkeypatch.setattr(import_queue, "enqueue", broken)
    with pytest.raises(Exception):
        client.post("/api/v1/sample")
    assert "Sample-Linden" in P.list_profiles()


def test_a_file_named_for_the_sample_while_another_project_is_open_is_refused(api):
    client, S, _sent, tmp = api
    name = _make(client, S)
    mine = tmp / "mine.txt"
    mine.write_text("My own notes about a real client.")
    with pytest.raises(S.IngestPathRefused):
        S.ingest_file(str(mine), profile=name)
    with S._bind_profile(name):
        assert "mine.txt" not in {d["doc_id"] for d in S._store().current_documents()}


def test_a_file_for_another_project_while_the_sample_is_open_is_not_refused(api):
    client, S, _sent, tmp = api
    from canongraph import profile as P
    name = _make(client, S)
    P.set_active_profile(name)
    S._reset_backend()
    mine = tmp / "mine.txt"
    mine.write_text("My own notes about a real client.")
    out = S.ingest_file(str(mine), profile="Mine")
    assert out.get("doc_id") == "mine.txt", out


# ── 3. a session of the person's is never captured into the sample ─────────────────────────────

_SESSION = [
    {"type": "user", "sessionId": "sess-mine", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user", "content": "Notes on my own client's pricing review for next week."}},
    {"type": "assistant", "sessionId": "sess-mine", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "Noted the pricing review."}]}},
]


def _docs(S, name):
    with S._bind_profile(name):
        return {d["doc_id"] for d in S._store().current_documents()}


def test_a_session_captured_while_the_sample_is_open_is_not_filed_into_it(api, monkeypatch):
    import json as _json
    client, S, _sent, tmp = api
    from canongraph import profile as P
    monkeypatch.setenv("CAPTURE_FORCE", "1")
    name = _make(client, S)
    before = _docs(S, name)
    tp = tmp / "sess-mine.jsonl"
    tp.write_text("\n".join(_json.dumps(r) for r in _SESSION) + "\n")
    out = S.ingest_transcript(str(tp), profile=name)          # named
    assert out.get("skipped") and "own" in out["reason"], out
    P.set_active_profile(name)
    S._reset_backend()
    out = S.ingest_transcript(str(tp))                         # the open project
    assert out.get("skipped"), out
    with pytest.raises(ValueError):
        S._drain_ingest_document("session-sess-mine", "Notes on my own client.")
    assert _docs(S, name) == before


# ── 4. the sample is never a linked project, nor opened from another ───────────────────────────

def test_the_sample_is_never_linked_nor_opened_from_another_project(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    from canongraph import cards, profile as P, sample
    for n in ("Mine", "Sample-Linden"):
        P.create_profile(n)
    sample.mark("Sample-Linden")
    with pytest.raises(ValueError):
        cards.link("Mine", "Sample-Linden")
    both = {"Mine": {"memory": "Mine", "names": [["Alderline"]], "linked": ["Sample-Linden"], "share": "open"},
            "Sample-Linden": {"memory": "Sample-Linden", "names": [["Linden Hydraulics"]], "linked": ["Mine"],
                              "share": "open"}}
    assert cards.related("Mine", "What does Linden Hydraulics make?", cards=both) == []
    assert cards.related("Sample-Linden", "What runs on Alderline?", cards=both) == []


# ── 5. the shipped app reads only its own bundle ───────────────────────────────────────────────

def _fake_bundle(root):
    os.makedirs(os.path.join(root, "files"))
    with open(os.path.join(root, "answers.json"), "w") as fh:
        fh.write('{"version": 1, "answers": {}}')
    return root


def test_the_frozen_engine_ignores_cg_sample_dir(tmp_path, monkeypatch):
    import sys as _sys
    from canongraph import sample
    exe_dir = tmp_path / "engine"
    exe_dir.mkdir()
    (exe_dir / "cg-sidecar").write_text("")
    own = _fake_bundle(str(exe_dir / "sample-project"))
    other = _fake_bundle(str(tmp_path / "elsewhere"))
    monkeypatch.setenv("CG_SAMPLE_DIR", other)
    monkeypatch.setattr(_sys, "frozen", True, raising=False)
    monkeypatch.setattr(_sys, "executable", str(exe_dir / "cg-sidecar"))
    assert os.path.realpath(sample.bundle_dir()) == os.path.realpath(own)
    import shutil
    shutil.rmtree(own)
    assert sample.bundle_dir() is None


# ── 6. what an AI app is served for the sample says it is the sample ───────────────────────────

def test_the_text_an_ai_app_is_served_says_it_is_the_sample():
    from canongraph import sample
    from canongraph.overview import text as TX
    ov = {"header": {"project": "Sample-Linden", "sample": True, "sample_note": sample.LABEL},
          "as_of": "2026-12-01", "tiles": []}
    assert any(sample.LABEL in ln for ln in TX.lines(ov))
    assert sample.LABEL in TX.session_text(ov)
    plain = {"header": {"project": "Mine"}, "as_of": "2026-12-01", "tiles": []}
    assert not any("SAMPLE" in ln for ln in TX.lines(plain))


# ── 7. the bundle step fails the build rather than ship a sample with no answers ───────────────

def test_the_bundle_step_fails_when_the_engine_made_no_answers(tmp_path, monkeypatch):
    from sampleroom import bundle as SB
    monkeypatch.setattr(SB, "_answers", lambda key, src, work: {})
    with pytest.raises(SystemExit):
        SB.build(str(tmp_path / "out"), str(tmp_path / "work"))
    assert not os.path.exists(tmp_path / "out" / "sample-project" / "answers.json")
