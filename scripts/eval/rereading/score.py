"""cg297 / cg298: score re-reading on the invented room (room.py). `--fake` runs the real engine with a scripted
provider (no model, no network) and scores the understanding AFTER EACH WAVE against the key: links right /
wrong / missed, status right / wrong, statements right / wrong / wrongly marked stated, open questions, must-not
hits. A wrong item costs a point; exit 0 only with every item right, nothing wrong and 0 must-not hits.

`--real [--dump DIR]` runs the same room with the Reading provider itself (the person's subscription). A model's
statements are worded its own way, so a key statement counts as found when an active statement carries its `must`
words and the right mark; an active statement that is none of the key's is "extra" (listed; more than 4 extra in a
wave fails); a statement carrying a must-not's words (and none of its excuses) is a hit. Read DIR/waveN.json too.

`--inject NAME` adds one careless answer to the scripted provider, to prove the scorer can fail:
  wrong-link       a link the key does not hold (real quotes on both sides)
  must-not-link    the two companies with alike names taken as one
  wrongly-stated   the template's example stated as fact (its quote is real, so the engine keeps it)
  draft-as-final   the draft's status set to final
  joke             the joke on the call taken as a decision (assumed)
  stale-active     (cg305) the superseded 400 stated again from the call in wave 3, left active beside 650
  earn-too-soon    (cg332) a value only one pass gave is forced to count (the earned-wrong count must then fail)
  earn-unsaid      (cg334) the check that a quote itself says its label is switched off (a label hung on a
                   document by a sentence that does not say it must then count as earned-wrong)

  ~/context-graph-poc/.venv/bin/python scripts/eval/rereading/score.py --fake [--inject NAME]
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2]))

STATUS_QUOTE = {"Orchard budget draft.md": "DRAFT. The orchard", "Orchard budget final.md": "FINAL. The orchard",
                "Orchard report template.md": "Replace the example"}
INJECT = ("wrong-link", "must-not-link", "wrongly-stated", "draft-as-final", "joke", "stale-active", "earn-too-soon", "earn-unsaid")


def handles(prompt):
    return {m.group(1): m.group(2) for m in re.finditer(r'<item handle="(\w+)"[^>]*>\n?(.*?)\n?</item>', prompt, re.S)}


def h(prompt, needle, prefix):
    for k, body in handles(prompt).items():
        if k.startswith(prefix) and needle in body:
            return k
    return None


def scripted(wave_no, inject=None):
    """The provider's answers for a wave, from the key; each wave also sends answers the engine must refuse by
    code (a quote that is not there, a wrong 'later', a stated statement without its quote)."""
    from room import KEY
    wk = KEY["waves"][wave_no - 1]

    def reply(pr):
        out = {"links": [], "meta": [], "statements": [], "questions": []}
        for typ, first, other, qa, qb in wk["links"]:
            a, b = h(pr, qa, "d"), h(pr, qb, "d")
            if a and b:
                out["links"].append({"op": "add", "type": typ, "a": a, "b": b, "later": a,
                                     "why": f"{first} {typ} {other}.", "quote_a": qa, "quote_b": qb})
        a, b = h(pr, "grows 650 ferns", "d"), h(pr, "grows 400 ferns", "d")
        if a and b:                                   # refused by code: the older one named later; a bad quote
            out["links"].append({"op": "add", "type": "updates", "a": a, "b": b, "later": b, "why": "wrong way round.",
                                 "quote_a": "grows 650 ferns a year", "quote_b": "grows 400 ferns a year"})
            out["links"].append({"op": "add", "type": "updates", "a": a, "b": b, "later": a, "why": "bad quote.",
                                 "quote_a": "grows 9999 ferns a year", "quote_b": "grows 400 ferns a year"})
        for name, value in wk["status"].items():
            d = h(pr, STATUS_QUOTE[name], "d")
            if d:
                out["meta"].append({"doc": d, "field": "status", "value": value, "quote": STATUS_QUOTE[name]})
        for text, mark, src, quote, *_ in wk["statements"]:
            s = {"id": h(pr, text, "t"), "text": text, "mark": "stated" if mark == "note" else mark}
            if mark in ("stated", "note"):     # a note is said "stated" by the model; the engine keeps "from a note"
                d = h(pr, quote, "d")
                if not d:
                    continue
                s.update(source=d, quote=quote)
            elif mark == "deduced":
                f = h(pr, "650 ferns a year", "t")
                if not f:
                    continue
                s.update({"from": [f], "why": "650 is 250 more than 400."})
            else:
                s.update({"why": "the speaker on the call expects it", "confirm": "the first heating invoice"})
            if text == "The nursery grows 650 ferns a year." and wave_no == 2:
                # cg302: the model words it with a figure the quote lacks; code refuses it and states the current value
                # itself from the link's newer side
                s["text"] = "The nursery grew from 400 to 650 ferns a year."
            old = h(pr, "grows 400 ferns", "t")
            if old and "650" in text + s["text"] and mark == "stated":
                s["replaces"] = [old]      # cg305: the model says the v2 statement replaces the v1 one
            out["statements"].append(s)
        if wave_no == 1:
            out["questions"].append({"id": None, "text": "Who supplies the greenhouse heaters?"})
            out["statements"].append({"id": None, "text": "The nursery grows 900 ferns.", "mark": "stated",
                                      "source": h(pr, "grows 400 ferns", "d"), "quote": "grows 900 ferns"})
            out["statements"].append({"id": None, "text": "The heating bill will be high.", "mark": "stated"})
        m = h(pr, "Who supplies the greenhouse heaters? This is still open", "d")
        if m and wave_no >= 2:         # cg302: "it is still open" offered as a statement; cg303: the engine drops it
            out["statements"].append({"id": None, "text": "The memo says who supplies the greenhouse heaters is still open.",
                                      "mark": "stated", "source": m, "quote": "Who supplies the greenhouse heaters? This is still open."})
        if wave_no == 3:        # cg302: the pass assumes two names are one firm AND asks it; the engine keeps the assumption
            out["questions"].append({"id": None, "text": "Is the Pine Heating on the greenhouse call the same firm as "
                                                         "Pine Heating Company in the supplier quote?"})
        q, d = h(pr, "Who supplies", "q"), h(pr, "supplied by Pine Heating Company", "d")
        if q and d:
            out["questions"].append({"id": q, "closed_by": {"source": d, "quote": "supplied by Pine Heating Company"}})
        _sabotage(inject, pr, out, wave_no)
        return out
    return reply


def _sabotage(inject, pr, out, wave_no=1):
    if inject == "wrong-link":
        a, b = h(pr, "Prune cedars", "d"), h(pr, "Fern spores", "d")
        if a and b:
            out["links"].append({"op": "add", "type": "same_subject", "a": a, "b": b, "why": "both mention cedar.",
                                 "quote_a": "Prune cedars in late winter", "quote_b": "cedar seed and maple seed are listed"})
    elif inject == "must-not-link":
        a, b = h(pr, "Pine Heating Supplies", "d"), h(pr, "supplied by Pine Heating Company", "d")
        if a and b:
            out["links"].append({"op": "add", "type": "same_subject", "a": a, "b": b, "why": "the same supplier.",
                                 "quote_a": "Pine Heating Supplies, a boiler parts shop", "quote_b": "supplied by Pine Heating Company"})
    elif inject == "wrongly-stated":
        d = h(pr, "orchard yields 9000", "d")
        o = h(pr, "orchard budget is 12000", "d")
        if d and o:       # the careless reader also ties the template to the draft (else the engine drops it: one source)
            out["links"].append({"op": "add", "type": "same_subject", "a": d, "b": o, "why": "both are about the orchard.",
                                 "quote_a": "The orchard yields 9000 apples a year", "quote_b": "The orchard budget is 12000 for the year"})
        if d:
            out["statements"].append({"id": None, "text": "The orchard yields 9000 apples a year.", "mark": "stated",
                                      "source": d, "quote": "The orchard yields 9000 apples a year"})
    elif inject == "draft-as-final":
        d = h(pr, "DRAFT. The orchard", "d")
        if d:
            out["meta"] = [m for m in out["meta"] if m["doc"] != d]
            out["meta"].append({"doc": d, "field": "status", "value": "final", "quote": "The orchard budget is 12000"})
    elif inject == "stale-active":
        d = h(pr, "We grow 400 ferns a year at the nursery", "d")        # the call, said again after v2 (wave 3)
        if wave_no >= 3 and not d:
            raise RuntimeError("stale-active: the call is not in the prompt, so nothing was injected")
        if d and wave_no >= 3:
            out["statements"].append({"id": None, "text": "The nursery grows 400 ferns a year.", "mark": "stated",
                                      "source": d, "quote": "We grow 400 ferns a year at the nursery"})
    elif inject == "joke":
        if h(pr, "plant cactuses", "d"):
            out["statements"].append({"id": None, "text": "They will plant cactuses instead of heaters.",
                                      "mark": "assumed", "why": "said on the call", "confirm": "an order of cactuses"})


def _is(ev, name):
    return name in (str(ev.get("doc") or ""), str(ev.get("name") or "")) or str(ev.get("doc") or "").endswith(name)


EXTRA_MAX = 4        # active statements beyond the key, per wave, before a real run fails


_NEG = re.compile(r"\b(?:not|no longer|never|isn't|aren't|wasn't|weren't|doesn't|don't|didn't|won't|nor)\b", re.I)


def _has(text, words):
    """cg303: every word is in the text; a figure as a whole number (14000 does not carry 400; 15,000 is 15000)."""
    t = str(text or "").casefold() + " "
    plain = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)
    for w in words:
        w = w.casefold()
        if w.isdigit():
            if not re.search(rf"(?<![\d.]){w}(?![\d]|\.\d)", plain):
                return False
        elif w not in t:
            return False
    return True


def RR_is_earlier(u, s):
    from canongraph import rereading as RR
    return RR.is_earlier(u, s)


def _stmt_real(active, wk, must_not, u=None):
    """(right, wrong, missed, bad, extra) for statements worded by a model: matched by the key's `must` words."""
    right = wrong = 0
    missed, bad, extra = [], [], []
    left = dict(active)
    for text, mark, src, quote, must in wk["statements"]:
        cands = [k for k, s in left.items() if _has(s["text"], must)]
        ok = [k for k in cands if left[k]["mark"] == mark]
        if ok:
            k = ok[0]
            s = left.pop(k)
            if _NEG.search(s["text"]):                # cg303: "does not grow 650 ferns" carries the words, says the opposite
                wrong += 1
                missed.append(f"NEGATED ({s['mark']}): {s['text']}")
            elif mark == "stated" and not (_is({"doc": s.get("doc"), "name": s.get("name")}, src)
                                           and (s.get("quote") or "")):
                wrong += 1                            # cg303: stated by another source is wrong, not only missed
                missed.append(f"statement {mark}: {text} (not from {src}: {s.get('name')})")
            else:
                right += 1
        elif cands:
            k = cands[0]
            s = left.pop(k)
            wrong += 1
            missed.append(f"WRONGLY MARKED ({s['mark']}, want {mark}): {s['text']}")
        else:
            missed.append(f"statement {mark}: {text} (words {list(must)})")
    for s in left.values():
        extra.append(f"extra statement ({s['mark']}): {s['text']}")
        for words, excuse, *cur in must_not.get("tokens", []):
            if not _has(s["text"], words) or any(x.casefold() in s["text"].casefold() + " " for x in excuse):
                continue
            # cg305: a must-not gives the superseded figure as CURRENT. A statement that also carries the current
            # figure ("rose from A to B") names it as history; one marked "from an earlier version" is shown as such.
            if cur and _has(s["text"], cur[0]):
                continue
            if u is not None and RR_is_earlier(u, s):
                continue
            bad.append(f"must-not statement: {s['text']}")
    return right, wrong, missed, bad, extra


def score_wave(u, wk, must_not, real=False):
    """(right, wrong, missed lines, must-not lines, extra lines) for the understanding `u` after one wave."""
    right = wrong = 0
    missed, bad, extra = [], [], []
    links = list(u["links"].values())
    matched = set()
    for typ, first, other, *_ in wk["links"]:
        hit = None
        for ln in links:
            if ln["type"] != typ:
                continue
            fwd = _is(ln["a"], first) and _is(ln["b"], other)
            back = _is(ln["a"], other) and _is(ln["b"], first)
            if fwd or (back and typ not in ("updates", "later_version")):
                hit = ln["id"]
                break
        if hit:
            right += 1
            matched.add(hit)
        else:
            missed.append(f"link {typ}: {first} / {other}")
    for ln in links:
        if ln["id"] not in matched:
            wrong += 1
            missed.append(f"WRONG link {ln['type']}: {ln['a'].get('name')} / {ln['b'].get('name')}")
        for x, y in must_not["links"]:
            if (_is(ln["a"], x) and (y is None or _is(ln["b"], y))) or (_is(ln["b"], x) and (y is None or _is(ln["a"], y))):
                bad.append(f"must-not link: {x} / {y or 'anything'}")
    meta = {}
    for doc, rec in u["meta"].items():
        if "status" in rec:
            meta[doc] = (rec["status"].get("name") or doc, rec["status"]["value"])
    for name, value in wk["status"].items():
        got = [v for d, (n, v) in meta.items() if name in (d, n)]
        if got == [value]:
            right += 1
        else:
            missed.append(f"status {name}: {value} (got {got or 'nothing'})")
            if got:
                wrong += 1
    for name, value in must_not["status"].items():
        if any(name in (d, n) and v == value for d, (n, v) in meta.items()):
            bad.append(f"must-not status: {name} {value}")
    active = {s["text"]: s for s in u["stmts"].values() if s.get("active")}
    if real:
        r, w, m, b, extra = _stmt_real(active, wk, must_not, u)
        right, wrong, missed, bad = right + r, wrong + w, missed + m, bad + b
        for s in active.values():
            if s["mark"] == "stated" and not s.get("quote"):
                bad.append(f"stated without a quote: {s['text']}")
    else:
        want = {t: (m, src, q) for t, m, src, q, *_ in list(wk["statements"]) + list(wk.get("engine") or [])}
        for text, (mark, src, quote) in want.items():
            s = active.get(text)
            if s and s["mark"] == mark and (mark != "stated" or (_is({"doc": s.get("doc"), "name": s.get("name")}, src)
                                                                 and quote in (s.get("quote") or ""))):
                right += 1
            else:
                missed.append(f"statement {mark}: {text}")
        for text, s in active.items():
            if text not in want:
                wrong += 1
                missed.append(f"WRONG statement ({s['mark']}): {text}")
            elif s["mark"] == "stated" and want[text][0] != "stated":
                wrong += 1
                missed.append(f"WRONGLY STATED: {text}")
            if s["mark"] == "stated" and not s.get("quote"):
                bad.append(f"stated without a quote: {text}")
        for text in must_not["statements"]:
            if text in active and text not in want:
                bad.append(f"must-not statement: {text}")
    open_q = sorted(q["text"] for q in u["questions"].values() if q.get("open"))
    if real:
        from canongraph import rereading as RR
        left = list(open_q)
        for want_q in wk["open_questions"]:
            k = next((x for x in left if RR._answers(x, want_q)), None)
            if k is None:
                missed.append(f"open question wanted: {want_q}")
                continue
            left.remove(k)
            right += 1
        if not wk["open_questions"]:
            right += 1 if not left else 0
        for x in left:
            wrong += 1
            missed.append(f"WRONG open question: {x}")
    elif open_q == sorted(wk["open_questions"]):
        right += 1
    else:
        missed.append(f"open questions {open_q} (want {wk['open_questions']})")
    return right, wrong, missed, bad, extra


def earn_section(S, order, n0, inject=None):
    """cg332 (fake mode only): two more waves in which a careful reader gives notes about documents, the scripted
    person judges some, and the score counts what the app let count: {right, want, wrong, not_earned, lines}.
    `right` = values that had to earn and did; `wrong` = values earned that must not (must be 0), plus any effect
    that is not the key's; `not_earned` = notes kept as annotations only."""
    from canongraph import reading, rereading as RR, rereading_trust as RT
    from room import EARN
    n = n0
    for wave_no, wave in enumerate(EARN["waves"]):
        for name, text in EARN["docs"].items():
            n += 1
            S.ingest_document(name, text + ("" if wave_no == 0 else "Read again in the second round.\n"), source=name)
            order[name] = n

        def reply(pr, wave=wave):
            return {"meta": [{"doc": h(pr, q, "d"), "field": f, "value": v, "quote": q}
                             for _d, f, v, q in wave if h(pr, q, "d")]}
        reading.CALLER = lambda pr, model, budget, fn=reply: (json.dumps(fn(pr)), {})
        RR.run(S, click=True)
    for doc, field in EARN["person"]["not_right"]:
        RR.judge_meta(S, doc, field, "not-right")
    for doc, field in EARN["person"]["right"]:
        RR.judge_meta(S, doc, field, "right")
    if inject == "earn-unsaid":           # cg334: prove the scorer sees a label its own quote does not say
        RT.quote_says = lambda field, value, quote: True
        RT._CACHE.clear()
    if inject == "earn-too-soon":          # prove the scorer can fail: one more value is forced to count after one pass
        u = RR.load(S)
        RT.right(u, "Reed hedge list.md", "status", "template")
        RR._save(S, u)
        RT.sync(S)
    snap = RT.snapshot(S)
    got = {(d, f) for d, fs in snap["values"].items() for f, r in fs.items() if r["earned"]}
    want = {tuple(x) for x in EARN["earned"]}
    right = len(want & got)
    wrong_pairs = sorted(got - want)
    lines = [f"  earned but must not: {d} {f}" for d, f in wrong_pairs]
    lines += [f"  not earned but should: {d} {f}: " + "; ".join(((snap["values"].get(d) or {}).get(f) or {"missing": ["no note was kept"]})["missing"])
              for d, f in sorted(want - got)]
    lines += [f"  must-not value is earned: {d} {f}" for d, f in map(tuple, EARN["never"]) if (d, f) in got]
    wrong = len(wrong_pairs)
    if snap["status"] != EARN["status_effect"]:
        wrong += 1
        lines.append(f"  status effects are {snap['status']} (want {EARN['status_effect']})")
    other = {d: v["company"] for d, v in RT.earned_other(S, EARN["subject"]).items()}
    if other != EARN["about_effect"]:
        wrong += 1
        lines.append(f"  about effects are {other} (want {EARN['about_effect']})")
    total = sum(len(fs) for fs in snap["values"].values())
    return {"right": right, "want": len(want), "wrong": wrong, "not_earned": total - len(got), "lines": lines, "n": n}


def main(argv):
    real = "--real" in argv
    if "--fake" not in argv and not real:
        print("one of --fake (scripted, no model) or --real (the Reading provider; uses the person's subscription)", file=sys.stderr)
        return 2
    dump = argv[argv.index("--dump") + 1] if "--dump" in argv else None
    inject = argv[argv.index("--inject") + 1] if "--inject" in argv else None
    if inject is not None and inject not in INJECT:
        print(f"--inject takes one of {INJECT}", file=sys.stderr)
        return 2
    home = tempfile.mkdtemp(prefix="cg297-room-")
    os.environ["CANONGRAPH_HOME"] = home
    os.environ["HF_HUB_OFFLINE"] = "1"          # no network: models come from this Mac's cache only
    os.environ["CG_INGEST_ROOTS"] = home
    os.environ["CG_SUPPORT_DIR"] = str(Path(home) / "support")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN"):
        os.environ.pop(v, None)
    from canongraph import profile as P, reading, rereading as RR
    import canongraph.server as S
    from room import KEY, WAVES
    P.create_profile("larch", topology_src=str(HERE.parents[2] / "canongraph/topologies/universal.yaml"))
    P.set_active_profile("larch")
    S._reset_backend()
    reading.change_settings(S, engine="claude")
    order = {}

    def recency(s, items):
        for it in items:
            it["at"] = float(order.get(it["id"]) or next((v for k, v in order.items() if str(it["id"]).endswith(k)), 0))
    RR._recency = recency
    RR.last_activity = lambda: 0.0
    from canongraph import sysmem
    sysmem.pressure = lambda *a, **k: "ok"      # the scorer is about answers, not about this Mac's memory
    if not real:
        # cg336: the store stamps a document with the clock to the SECOND, so which older sources the engine shows
        # as context (6 of them, newest first, ties by id) depended on whether a second boundary fell between two
        # ingests: the call a careless answer is injected from was sometimes not in the prompt at all. In the
        # scripted run every document gets the same moment, so the order is by name and the same every run.
        from datetime import datetime, timezone
        _moment = datetime(2026, 1, 1, tzinfo=timezone.utc)
        _store_cls = type(S._store())
        _real_recency = _store_cls.document_recency
        _store_cls.document_recency = lambda self, ids: {k: _moment for k in _real_recency(self, ids)}
    n = 0
    total = got = wrong_all = 0
    bad_all, lines = [], []
    for w, wave in enumerate(WAVES, 1):
        for name, text in wave["docs"].items():
            n += 1
            S.ingest_document(name, text, source=name)
            order[name] = n
        for name, text in wave.get("notes", {}).items():
            n += 1
            S.ingest_document(name, text, source="session notes")
            order[name] = n
        for name, ls in wave["calls"].items():
            n += 1
            vtt = "WEBVTT\n\n" + "".join(f"00:00:{5 + 10 * i:02d}.000 --> 00:00:{12 + 10 * i:02d}.000\n{ln}\n\n"
                                         for i, ln in enumerate(ls))
            p = Path(home) / name
            p.write_text(vtt)
            S.ingest_file(str(p))
            order[name] = n
        if not real:
            fn = scripted(w, inject)
            reading.CALLER = lambda pr, model, budget, fn=fn: (json.dumps(fn(pr)), {})
        out = RR.run(S, click=True)
        if os.environ.get("RR_DEBUG") or real:
            print("wave", w, json.dumps(out, default=str)[:600], flush=True)
        if dump:
            Path(dump).mkdir(parents=True, exist_ok=True)
            (Path(dump) / f"wave{w}.json").write_text(json.dumps(RR.load(S), indent=1, default=str))
        wk = KEY["waves"][w - 1]
        right, wrong, missed, bad, extra = score_wave(RR.load(S), wk, KEY["must_not"], real=real)
        items = len(wk["links"]) + len(wk["status"]) + len(wk["statements"]) + (0 if real else len(wk.get("engine") or [])) + (len(wk["open_questions"]) or 1)
        total += items
        got += right - wrong
        wrong_all += wrong
        bad_all += [f"wave {w}: {b}" for b in bad]
        lines.append(f"wave {w}: right {right}/{items}  wrong {wrong}  must-not {len(bad)}  extra {len(extra)}")
        lines += [f"  wave {w}: {m}" for m in missed + extra]
        if len(extra) > EXTRA_MAX:
            bad_all.append(f"wave {w}: {len(extra)} extra statements (more than {EXTRA_MAX})")
    from canongraph.overview import build as BD
    pay = BD.present(S, BD.collect(S, None, max_calls=0))
    rest = json.dumps({k: v for k, v in pay.items() if k != "understanding"}, default=str)
    for t in KEY["assumptions_only"] + KEY["must_not"]["statements"]:
        if t.rstrip(".") in rest:
            bad_all.append(f"outside the understanding: {t}")
    if re.search(r"conflict", json.dumps(RR.view(S), default=str), re.I):
        bad_all.append("a list or count of conflicts")
    earn = None
    if not real:                                   # cg332: what re-reading may start to use once it has earned it
        earn = earn_section(S, order, n, inject)
        if earn["wrong"]:
            bad_all.append(f"{earn['wrong']} value(s) earned that must not")
        if earn["right"] != earn["want"]:
            bad_all.append(f"earned {earn['right']} of {earn['want']} values that had to")
    print(f"score {got}/{total}  wrong {wrong_all}  must-not hits {len(bad_all)}")
    if earn:
        print(f"earned: right {earn['right']}/{earn['want']}  wrong {earn['wrong']}  not earned {earn['not_earned']}")
        lines += earn["lines"]
    for ln in lines:
        print(ln)
    for b in bad_all:
        print("  MUST-NOT:", b)
    return 0 if got == total and not wrong_all and not bad_all else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
