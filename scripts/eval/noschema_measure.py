"""cg80 — what the person is asked, and how noisy the graph is, on one memory (counts only).

    python scripts/eval/noschema_measure.py <home> <memory> [--json out.json] [--refresh]

<home> is a CANONGRAPH_HOME holding <memory> (a COPY — never under ~/.canongraph). Reports, never
naming anything (a report about any memory can be pasted anywhere):

  needs_you           the person's queue as the app's badge counts it (curator/queues.counts)
                      + open conflicts for the person, + the subject question when it is asked
  pending_by_category the policy's reason per pending row (autonomy/needs.py)
  pending_by_kind     entity / relationship / merge / alias / extend / ...
  identity_questions  pending merge / alias / duplicate rows ("same thing?")
  nodes / edges       live graph (spine-admitted when the memory has a spine)
  entities_by_type    live entities per type (nodes + mentions)
  junk_rate           share of live entities whose name reads as junk (canongraph/salience_gate
                      `junk_name`): table furniture, generic words, id-like strings
  mentions_per_chunk  mention rows / chunks
  index               file sizes of log.sqlite / chunk_vec.sqlite, mention rows

`--refresh` runs the post-import passes the app runs at the end of a batch (review volume,
self-resolve, subject) before counting — what the person would see after the next import.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
from typing import Any, Dict

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)


def _bind(home: str, name: str):
    owner = os.path.realpath(os.path.expanduser("~/.canongraph"))
    if os.path.realpath(home).startswith(owner):
        raise SystemExit("refusing to measure a memory inside ~/.canongraph")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": os.path.realpath(home), "CG_SPOTTER": "on",
                       "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "inline",
                       "CG_REINDEX": "off"})
    from canongraph import llm as _llm, profile as P
    import canongraph.server as S
    _llm.clear_endpoint()
    P.set_active_profile(name)
    S._reset_backend()
    return S


def measure(S) -> Dict[str, Any]:
    from canongraph.curator import queues
    from canongraph.autonomy import needs as _needs
    from canongraph import health
    out: Dict[str, Any] = {}
    s = S._store()
    q = queues.counts(S)
    out["queues"] = q
    pend = S.list_proposals("pending", None, 10 ** 6)["proposals"]
    out["pending_total"] = len(pend)
    kinds = collections.Counter((r.get("change") or {}).get("kind") or "?" for r in pend)
    out["pending_by_kind"] = dict(kinds.most_common())
    origins = collections.Counter(r.get("origin") or "?" for r in pend)
    out["pending_by_origin"] = dict(origins.most_common())
    _needs.annotate(S, pend)
    cats = collections.Counter((r.get("needs_you") or {}).get("category") or "?" for r in pend)
    out["pending_by_category"] = dict(cats.most_common())
    out["identity_questions"] = sum(1 for r in pend if (r.get("change") or {}).get("kind")
                                    in ("merge", "alias") or r.get("origin") == "duplicate")
    try:
        from canongraph import subject_rest as SR
        st = SR.status(S)
        # the app's prompt (desktop/app/src/lib/subject.ts promptWanted): an INFERRED subject over
        # real documents is a question in Needs you
        out["subject"] = {"state": st.get("state"),
                          "asks": bool(st.get("state") == "inferred" and st.get("subject")
                                       and (st.get("documents") or 0) > 0),
                          "confirmed_by": st.get("confirmed_by"),
                          "candidates": len(st.get("candidates") or [])}
    except Exception as exc:  # noqa: BLE001
        out["subject"] = {"error": type(exc).__name__}
    subj_q = 1 if (out["subject"].get("asks")) else 0
    out["needs_you"] = int(q.get("person") or 0) + int(q.get("conflicts_person") or 0) + subj_q
    try:
        rep = health.report(S)
        g = rep.get("graph") or rep
        out["graph"] = {k: g.get(k) for k in ("nodes", "edges", "isolated_share", "mentions_kept",
                                              "edges_per_node") if k in g}
    except Exception as exc:  # noqa: BLE001
        out["graph"] = {"error": type(exc).__name__}
    ents = s.query("SELECT entity_type, properties, natural_key, demoted FROM entity")
    live = [r for r in ents if not r["demoted"]]
    out["entities_live"] = len(live)
    out["entities_by_type"] = dict(collections.Counter(r["entity_type"] for r in live)
                                   .most_common())
    try:
        from canongraph.salience_gate import junk_name
    except Exception:  # noqa: BLE001 - before cg80 the gate does not exist: the same rules inline
        junk_name = None
    if junk_name is not None:
        def _name(r):
            try:
                return (json.loads(r["properties"] or "{}") or {}).get("name") or r["natural_key"]
            except Exception:  # noqa: BLE001
                return r["natural_key"]
        j = sum(1 for r in live if junk_name(str(_name(r) or ""), r["entity_type"]))
        out["junk_rate"] = round(j / len(live), 4) if live else None
        out["junk_entities"] = j
    rels = s.query("SELECT COUNT(*) AS n FROM relationship WHERE demoted = 0")
    out["relationships_live"] = rels[0]["n"] if rels else 0
    try:
        m = s.query("SELECT COUNT(*) AS n FROM mention")[0]["n"]
        c = s.query("SELECT COUNT(*) AS n FROM document_chunk")[0]["n"]
        out["mentions"] = m
        out["chunks"] = c
        out["mentions_per_chunk"] = round(m / c, 3) if c else None
        bys = s.query("SELECT source, COUNT(*) AS n FROM mention GROUP BY source")
        out["mentions_by_source"] = {r["source"]: r["n"] for r in bys}
    except Exception as exc:  # noqa: BLE001
        out["mentions"] = {"error": type(exc).__name__}
    dd = getattr(S._resolved(), "data_dir", None)
    if dd:
        out["index_bytes"] = {f: os.path.getsize(os.path.join(dd, f)) for f in
                              ("log.sqlite", "chunk_vec.sqlite") if os.path.exists(
                                  os.path.join(dd, f))}
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("home")
    ap.add_argument("memory")
    ap.add_argument("--json")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args(argv)
    S = _bind(a.home, a.memory)
    t0 = time.monotonic()
    if a.refresh:
        S._post_import_passes() if hasattr(S, "_post_import_passes") else None
    rep = measure(S)
    rep["seconds"] = round(time.monotonic() - t0, 1)
    txt = json.dumps(rep, indent=1, sort_keys=True)
    if a.json:
        with open(a.json, "w") as fh:
            fh.write(txt)
    print(txt)


if __name__ == "__main__":
    main()
