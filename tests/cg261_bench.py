"""cg261 — an invented benchmark project shaped like a real one (about 1,500 documents of 30,000
characters, 12,000 named nodes of which 3,000 are organizations with two or three forms each, a long
tail of mentions, a hundred names in titles only). Plant and tree names only. Used by
tests/test_cg261_subject_speed.py and by the timing script; nothing here touches a real memory.

`make(scale)` returns what `server._subject_inputs()` returns (the keys `subject_rest._status`
reads): `{"orgs", "docs", "by_doc", "ents"}`; scale 1.0 is the full shape, 0.1 a tenth of it.
"""
from __future__ import annotations

import random
from typing import Any, Dict, List

PLANTS = ("Alder Aspen Bay Beech Birch Cedar Clover Cypress Elder Elm Fennel Fern Fir Gorse Hazel "
          "Heather Holly Ivy Juniper Larch Laurel Linden Maple Mallow Myrtle Oak Olive Pine Poplar "
          "Reed Rowan Sage Sorrel Spruce Teasel Thyme Willow Yarrow Yew Bramble Burdock Campion "
          "Dock Foxglove Hemlock Lupin Nettle Orchid Primrose Quince Rush Sedge Tansy Vetch Wisteria "
          "Zinnia Acorn Basil Cumin Dill Endive").split()
TAILS = "Systems Analytics Logistics Marine Freight Software Labs Networks Holdings Partners".split()
FILLER = ("the of and to in for on with as by at from this that these those is are was were will "
          "be has have had report review quarter revenue growth margin customer contract supply "
          "plan budget forecast team region market product service delivery risk issue action "
          "update summary table figure note meeting agenda appendix section chapter page").split()


def _org_names(n: int) -> List[tuple]:
    out = []
    i = 0
    while len(out) < n * 2 + 50:
        a, b = PLANTS[i % len(PLANTS)], PLANTS[(i // len(PLANTS) + 7 * (i % 5)) % len(PLANTS)]
        t = TAILS[(i // 3) % len(TAILS)]
        tag = "" if i < len(PLANTS) * len(PLANTS) else f" {chr(65 + i % 26)}{i // 26 % 10}"
        if a != b:
            legal = f"{a} {b} {t}{tag} Ltd"
            short = f"{a} {b}{tag}"
            ini = "".join(w[0] for w in (a, b, t)).upper()
            out.append((legal, short, ini))
        i += 1
    seen, uniq = set(), []
    for o in out:
        if o[1] not in seen:          # short names are unique: no two nodes share a form
            seen.add(o[1])
            uniq.append(o)
    return uniq[:n]


def make(scale: float = 1.0, seed: int = 261) -> Dict[str, Any]:
    rnd = random.Random(seed)
    n_docs = max(20, int(1500 * scale))
    doc_len = 30000 if scale >= 1 else max(3000, int(30000 * max(scale, 0.1)))
    n_orgs = max(40, int(3000 * scale))
    n_other = max(100, int(9000 * scale))
    n_title_only = max(4, int(100 * scale))
    names = _org_names(n_orgs + 5)
    ents: Dict[str, Dict[str, Any]] = {}
    orgs: Dict[str, List[str]] = {}
    for k, (legal, short, ini) in enumerate(names[:n_orgs]):
        eid = f"o{k}"
        forms = [short, legal] + ([ini] if k % 2 == 0 else [])
        orgs[eid] = forms
        ents[eid] = {"type": "organization", "name": short, "demoted": False,
                     "props": {"legal_name": legal}}
    for k in range(n_other):
        eid = f"p{k}"
        typ = ("person", "product", "project")[k % 3]
        m = 7 + k // len(PLANTS) % 5
        nm = f"{PLANTS[k % len(PLANTS)]} {PLANTS[(k * m + 3) % len(PLANTS)]}"
        ents[eid] = {"type": typ, "name": nm, "demoted": False, "props": {}}
    subject = "o0"
    subj_short = orgs[subject][0]
    # names that sit in titles only (organizations, never in body text)
    title_only = [f"o{k}" for k in range(n_orgs - n_title_only, n_orgs)]
    pool = max(3, n_other // 30)
    docs, by_doc = [], {}
    org_ids = [e for e in orgs if e not in title_only]
    for d in range(n_docs):
        did = f"d{d}"
        cnt: Dict[str, int] = {}
        # a long tail: each organization sits in a handful of documents
        mention = {rnd.choice(org_ids) for _ in range(40)}
        if d % 3 == 0:
            mention.add(subject)
        title = None
        body_extra = None
        if d % 3 == 0:
            title = f"{subj_short} - Report {d}"
        elif d % 17 == 0:
            t = title_only[d // 17 % max(1, len(title_only) // 3)]
            title = f"{orgs[t][0]} review {d}"
        else:
            j = d % pool
            title = f"{ents[f'p{3 * j + 2}']['name']} note {d}"
            if j % 5 == 0:                     # some of those names also sit in a body
                body_extra = ents[f"p{3 * j + 2}"]["name"]
        parts = [title, "", ""]
        if body_extra:
            parts.append(f"We also discussed {body_extra} at length.")
        size = 0
        words = FILLER
        body_names = sorted(mention)
        while size < doc_len:
            sent = " ".join(rnd.choices(words, k=rnd.randint(8, 18)))
            if body_names and rnd.random() < 0.05:
                e = rnd.choice(body_names)
                f = rnd.choice(orgs[e])
                sent = f"{sent} {f} {rnd.choice(words)}"
                cnt[e] = cnt.get(e, 0) + 1
            parts.append(sent.capitalize() + ".")
            size += len(sent) + 2
        src = f"{title.replace(' ', '_')}.txt" if d % 2 else f"doc{d}.txt"
        docs.append({"doc_id": did, "source": src, "text": "\n".join(parts)})
        by_doc[did] = cnt
    return {"orgs": orgs, "docs": docs, "by_doc": by_doc, "ents": ents, "subject": subject}
