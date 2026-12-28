"""cg261 - the functions as they were before the speed-up, kept verbatim so the tests can compare
old against new on the same input. Do not use outside tests."""
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from canongraph import identity, subject as _subj
from canongraph.subject import names_in, title_region
from canongraph.subject_links import (ORG, _CODENAME, _DESCRIPTORS, _BRAND, _PART, _PRODUCT,
                                      _OTHER_ENTITY, _WORD, _core, _extras, acronyms,
                                      title_line, title_text)


def form_spans_old(text: str, forms: Iterable[str]) -> List[Tuple[int, int]]:
    """Where `text` names one of `forms`: case-insensitive, flexible spacing/punctuation between
    words, whole words only. A form of fewer than five letters (an acronym) matches only as written
    in capitals — "TOA" names the company, "toa" in a sentence does not."""
    out: Set[Tuple[int, int]] = set()
    for f in forms or []:
        words = _WORD.findall(f or "")
        if not words:
            continue
        letters = sum(len(w) for w in words)
        if letters < 2 or (letters < 3 and not all(w.isupper() for w in words)):
            continue
        pat = r"(?<![\w])" + r"[\s\-–—.&'’]*".join(re.escape(w) for w in words) + r"(?![\w])"
        # an acronym written in capitals matches only in capitals; anything else ignores case
        caps = letters < 5 and all(w.isupper() for w in words)
        flags = re.UNICODE if caps else re.UNICODE | re.IGNORECASE
        for m in re.finditer(pat, text or "", flags):
            out.add((m.start(), m.end()))
    # drop spans inside a longer one
    spans = sorted(out, key=lambda s: (s[0], -s[1]))
    keep: List[Tuple[int, int]] = []
    for s in spans:
        if keep and s[0] < keep[-1][1]:
            continue
        keep.append(s)
    return keep




def candidate_forms_old(subject: str, orgs: Dict[str, Dict[str, Any]],
                    docs: Sequence[Dict[str, Any]],
                    names: Optional[Dict[str, Dict[str, Any]]] = None,
                    mentions_by_doc: Optional[Dict[str, Dict[str, int]]] = None,
                    subject_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """The other names the prompt offers, each `{form, kind, suggested, documents, entity_id?,
    entity_type?, why}`, pre-ticked (`suggested`) ones first.

      descriptor  an organization whose name is the subject's plus descriptor words (its folded
                  core starts with the subject's, on a word boundary), or the same brand with
                  another descriptor ("<Brand> Global" for "<Brand> Analytics"):
                    * only a spelling / a brand descriptor (Global, International)  -> suggested
                    * a legal name the documents define with a short form that is an initialism
                      of the subject ("<Name> Marine Systems Ltd ("NMS")")      -> suggested
                    * another legal entity of the brand (a subsidiary?), a region
                      ("<Name> USA"), a team, a word naming a parent (Holdings, Group)
                                                                          -> offered, not ticked
                  A continuation that is not descriptor words ("<Name> Ocean Carriers") is another
                  company that shares a word, and is not offered.
      acronym     an initialism of the subject (or of a suggested variant, or a defined short
                  form) written in capitals in titles (file names or title lines); suggested
                  from two titles
      title_only  a deal codename ("Project X") in titles, or a named node that appears in titles
                  and never in body text; never suggested — a person decides

    `orgs` = {entity_id: {name, forms: [...]}} (live organizations, forms include legal/short
    names); `names` = {entity_id: {name, type}} for every live node; `mentions_by_doc` = the
    linker's counts."""
    from canongraph.gazetteer import is_place
    score_docs = mentions_by_doc or {}
    subj_core = _core(subject)
    if not subj_core:
        return []
    subj_words = [w.casefold() for w in identity.split_legal(subject)[0]]
    brand = list(subj_words)
    while len(brand) > 1 and brand[-1] in _DESCRIPTORS:
        brand.pop()
    brand_core = "".join(brand)
    initials = "".join(w[0] for w in subj_words if w[:1].isalpha()).upper()
    regions = [title_text(d.get("source"), d.get("text") or "") for d in docs]
    out: Dict[str, Dict[str, Any]] = {}

    def put(form, kind, suggested, why, **extra):
        key = " ".join(form.casefold().split())
        if not key or key == " ".join(subject.casefold().split()):
            return
        if key in out:
            if suggested and not out[key]["suggested"]:
                out[key].update(suggested=True, why=why)
            return
        out[key] = {"form": form, "kind": kind, "suggested": bool(suggested), "why": why,
                    **extra}

    def titled(form: str) -> int:
        rx = re.compile(r"(?<![\w])" + re.escape(form) + r"(?![\w])")
        return sum(1 for r in regions if rx.search(r))

    acr: Set[str] = set(acronyms(subject))
    for eid, o in orgs.items():
        if eid == subject_id:
            continue
        name = o["name"]
        n_docs = sum(1 for d in docs if (score_docs.get(d["doc_id"]) or {}).get(eid))
        best = None
        for f in [name] + [x for x in (o.get("forms") or []) if x != name]:
            c = _core(f)
            if not c or c == subj_core:
                continue
            core_words, legal = identity.split_legal(f)
            words = [w.casefold() for w in core_words]
            ext = _extras(words, subj_core)
            if ext is None and len(brand_core) >= 5:
                e2 = _extras(words, brand_core)
                ext = e2 if (e2 and all(w in _DESCRIPTORS for w in e2)) else None
            shorter = (ext is None and subj_core.startswith(c) and len(c) >= 5
                       and words == subj_words[:len(words)] and len(words) < len(subj_words))
            if ext is None and not shorter:
                continue
            ext = ext or []
            if ext and is_place(" ".join(ext)) or any(is_place(w) for w in ext):
                verdict = (False, "a regional office or subsidiary — tick only if the documents "
                                  "mean the company itself")
            elif set(ext) & _PART:
                verdict = (False, "a team or division of the company")
            elif set(ext) & _PRODUCT:
                verdict = (False, "a product or platform named after the company")
            elif set(ext) & _OTHER_ENTITY:
                verdict = (False, "names another legal entity (a parent or an investor?) — tick "
                                  "only if it is the same company")
            elif ext and not all(w in _DESCRIPTORS or w in _BRAND for w in ext):
                continue                     # "<Name> Ocean Carriers": another company
            elif f != name and legal and re.fullmatch(r"[A-Z]{2,6}", name or "") \
                    and name.startswith(initials[:2]):
                verdict = (True, f"defined in the documents as the short name of {f}")
            elif legal and ext and not set(ext) <= _BRAND:
                verdict = (False, "another legal entity of the brand — its legal name, or a "
                                  "subsidiary?")
            elif shorter:
                verdict = (True, "a shorter form of the subject's name")
            else:
                verdict = (True, "the subject's name with a descriptor" if ext
                           else "another spelling of the subject's name")
            if best is None or (verdict[0] and not best[0]):
                best = verdict + (f,)
        if best is None:
            continue
        kind = "acronym" if re.fullmatch(r"[A-Z]{2,6}", name or "") else "descriptor"
        put(name, kind, best[0], best[1], entity_id=eid, entity_type=ORG, documents=n_docs)
        if best[0]:
            acr |= acronyms(name) | acronyms(best[2])
            if best[2] != name:
                # the defined legal name itself, when it is also a node of its own
                for eid2, o2 in orgs.items():
                    if eid2 not in (eid, subject_id) and \
                            " ".join(o2["name"].casefold().split()) == \
                            " ".join(best[2].casefold().split()):
                        put(o2["name"], "descriptor", True, f"the legal name behind {name}",
                            entity_id=eid2, entity_type=ORG,
                            documents=sum(1 for d in docs
                                          if (score_docs.get(d["doc_id"]) or {}).get(eid2)))
    # initialisms written in capitals in titles (two letters count only from two titles)
    for a in sorted(acr | {initials} if len(initials) >= 2 else acr):
        n = titled(a)
        if n == 0:
            continue
        ent = next(((eid, o) for eid, o in orgs.items()
                    if " ".join(o["name"].split()) == a), None)
        # two letters name the company in a title ("PS - Tech DD") but are ordinary capitals in
        # text often enough that only two titles earn a pre-tick
        put(a, "acronym", n >= 2, f"an acronym of the name, in {n} title(s)" + (
            " — two letters, so tick it only if it always means the company" if len(a) < 3
            else ""), documents=n, **({"entity_id": ent[0], "entity_type": ORG} if ent else {}))
    # deal codenames in titles
    code: Dict[str, int] = {}
    for r in regions:
        for m in _CODENAME.finditer(r):
            nm = " ".join(m.group(0).split())
            code[nm] = code.get(nm, 0) + 1
    for nm, n in sorted(code.items(), key=lambda kv: (-kv[1], kv[0])):
        ent = next(((eid, x) for eid, x in (names or {}).items()
                    if " ".join(str(x.get("name") or "").casefold().split()) == nm.casefold()),
                   None)
        put(nm, "title_only", False, f"a codename in {n} title(s) — often the project's name for "
            "the company; tick only if it means the company itself", documents=n,
            **({"entity_id": ent[0], "entity_type": ent[1].get("type")} if ent else {}))
    # named nodes that appear in titles and never in any body text
    folded_regions = "\n".join("".join(w.casefold() for w in _WORD.findall(r)) for r in regions)
    for eid, x in (names or {}).items():
        nm = str(x.get("name") or "")
        if eid == subject_id or not nm or x.get("type") not in (ORG, "project"):
            continue
        c = _core(nm)
        if not c or c.startswith(subj_core) or c not in folded_regions:
            continue                      # cheap pre-check: its letters appear in no title
        t_n = body = 0
        for d, region in zip(docs, regions):
            text = d.get("text") or ""
            if not form_spans_old(region, [nm]):
                if form_spans_old(text, [nm]):
                    body += 1
                continue
            t_n += 1
            tl = title_line(text)
            rest = [sp for sp in form_spans_old(text, [nm]) if not (tl and tl[0] <= sp[0] < tl[1])]
            if rest:
                body += 1
        if t_n >= 2 and body == 0:
            put(nm, "title_only", False, f"named only in titles ({t_n})", documents=t_n,
                entity_id=eid, entity_type=x.get("type"))
    order = {"descriptor": 0, "acronym": 1, "title_only": 2}
    return sorted(out.values(), key=lambda c: (not c["suggested"], order[c["kind"]],
                                                -(c.get("documents") or 0), c["form"].casefold()))



def ranked_old(docs, orgs, by_doc, n: int = 5) -> List[Dict[str, Any]]:
    """Organizations ranked the way `subject.infer` scores them (3 per titled document, 1 per
    mentioning document) — the alternatives the prompt offers under "Not this company?"."""
    score = {}
    for eid, forms in orgs.items():
        t = m = 0
        for d in docs:
            if _subj.names_in(_subj.title_region(d.get("source"), d.get("text") or ""), forms):
                t += 1
            if (by_doc.get(d["doc_id"]) or {}).get(eid):
                m += 1
        if t or m:
            score[eid] = (3 * t + m, t, m)
    top = sorted(score.items(), key=lambda kv: (-kv[1][0], kv[0]))[:n]
    return [{"entity_id": eid, "name": list(orgs[eid])[0], "score": sc[0],
             "titled_documents": sc[1], "mentioned_documents": sc[2]} for eid, sc in top]



def infer_old(docs: Sequence[Dict[str, Any]], orgs: Dict[str, Sequence[str]],
          mentions_by_doc: Optional[Dict[str, Dict[str, int]]] = None,
          family: Optional[Dict[str, List[str]]] = None) -> Optional[Dict[str, Any]]:
    """The memory subject, or None.

    `docs` = [{doc_id, source, text}]; `orgs` = {entity_id: [its names/forms, display name first]};
    `mentions_by_doc` = {doc_id: {entity_id: count}} (the linker's). An organization scores 3 per
    document whose TITLE REGION names it and 1 per document that mentions it at all. The subject is
    the top scorer when it is titled in at least two documents (or a third of them) and scores at
    least 1.5x the runner-up."""
    if not docs or not orgs:
        return None
    titled: Dict[str, int] = {}
    mentioned: Dict[str, int] = {}
    for d in docs:
        region = title_region(d.get("source"), d.get("text") or "")
        per = (mentions_by_doc or {}).get(d["doc_id"]) or {}
        for eid, forms in orgs.items():
            if names_in(region, forms):
                titled[eid] = titled.get(eid, 0) + 1
            if per.get(eid) or any(per.get(x) for x in (family or {}).get(eid, ())):
                mentioned[eid] = mentioned.get(eid, 0) + 1
    score = {eid: 3 * titled.get(eid, 0) + mentioned.get(eid, 0) for eid in orgs}
    ranked = sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))
    if not ranked or ranked[0][1] <= 0:
        return None
    top, s1 = ranked[0]
    s2 = ranked[1][1] if len(ranked) > 1 else 0
    need = max(2, (len(docs) + 2) // 3) if len(docs) >= 3 else 1
    if titled.get(top, 0) < min(need, 2) and titled.get(top, 0) < need:
        return None
    if s2 and s1 < 1.5 * s2:
        return None
    return {"entity_id": top, "name": list(orgs[top])[0], "forms": list(orgs[top]),
            "titled_documents": titled.get(top, 0), "mentioned_documents": mentioned.get(top, 0),
            "score": s1, "runner_up": s2}



def infer_by_title_old(docs: Sequence[Dict[str, Any]], orgs: Dict[str, Sequence[str]],
                   mentions_by_doc: Optional[Dict[str, Dict[str, int]]] = None
                   ) -> Optional[Dict[str, Any]]:
    """The organization the documents are TITLED with, for the one consumer that must not wait for
    `infer`'s mention margin (the tables' relations to the data room's company): the top by titled
    documents when at least three name it in their title region and no other is titled in more than
    a third as many. A common word that happens to be a node ("Maritime", 22 mentions) can sink
    `infer`'s 1.5x margin; it cannot title documents."""
    if not docs or not orgs:
        return None
    titled: Dict[str, int] = {}
    mentioned: Dict[str, int] = {}
    for d in docs:
        region = title_region(d.get("source"), d.get("text") or "")
        per = (mentions_by_doc or {}).get(d["doc_id"]) or {}
        for eid, forms in orgs.items():
            if names_in(region, forms):
                titled[eid] = titled.get(eid, 0) + 1
            if per.get(eid):
                mentioned[eid] = mentioned.get(eid, 0) + 1
    ranked = sorted(titled.items(), key=lambda kv: (-kv[1], -mentioned.get(kv[0], 0), kv[0]))
    if not ranked or ranked[0][1] < 3:
        return None
    top, t1 = ranked[0]
    t2 = ranked[1][1] if len(ranked) > 1 else 0
    if 3 * t2 > t1:
        return None
    return {"entity_id": top, "name": list(orgs[top])[0], "forms": list(orgs[top]),
            "titled_documents": t1, "mentioned_documents": mentioned.get(top, 0),
            "score": 3 * t1 + mentioned.get(top, 0), "runner_up": 0}


