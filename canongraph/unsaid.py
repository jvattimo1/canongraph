"""24 Dec - the words of a question that stand in NO document, said as a fact on the search reply.

Search always returns its best passages, so a question the documents cannot answer used to look like one they
can. A score cut-off would be a guess; this is not one: `not in the text of any document read: "dividend"` is looked up in the keyword
index of the passages and of the table rows (the same word stems), so it is true whatever the ranking did. It
also tells an AI app which of its words to change ("lorry" where the documents write "truck").
"""
from __future__ import annotations

import re
from typing import List

MAX_WORDS = 24            # words of a question looked up
MAX_SHOWN = 4

# words that ask, join or count and carry no subject: their absence says nothing
_PLAIN = frozenset("""
a about above across after again against all allow allowed almost along already also although always am among an and another any anyone
anything are aren around as ask asked at away be became because been before being below best better between big biggest both bring but by came can
cannot come compare could current currently did didn different do does doesn doing don done down during each either else end enough especially
etc even ever every everyone everything example exactly explain far few find first for found from full further gave get give given go goes going
gone good got had happen happened happening happens has have haven having he hello help her here hers high him his how however if in including
instead into is isn it its itself just keep kept kind know known large largest last later latest least less let like likely list look
looking lot made main make makes making many may maybe me mean means mention mentioned mentions might more most much must my near need needed needs never new newest
next no nobody none nor not nothing now of off often on once one only or other others our ours out over own particular per
perhaps please possible put quite rather really recent recently regarding related right said same saw say saying says see seem seems seen sent several she should show showed shown
shows side since small smallest so some someone something soon sort still such sum summarise summarize summary sure take taken takes tell than that the their
them then there these they thing things think this those though through thus till to today together told too took total toward tried try trying two type under
until up upon us use used uses using various very via want wanted wants was wasn way ways we well went were weren what whatever when where whether
which while who whole decide decides decided company companies represent represents edit edited whom whose why will with within without won word words work would wouldn write written wrong yes yet you your yours
""".split())
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")


_CODE = re.compile(r"(?i)(?!(?:fy|q|h|cy|usd|eur|gbp)\d)[a-z]{2,}\d{2,}[a-z]?$")
_FY = re.compile(r"(?i)fy(?:20)?(\d\d)$")
# forms the index's own endings do not bring together
_FORMS = [{"buy", "buys", "buying", "bought", "buyer"}, {"sell", "sells", "selling", "sold", "seller"}, {"pay", "pays", "paying", "paid", "payment"}, {"child", "children"},
          {"man", "men"}, {"woman", "women"}, {"person", "people", "persons"}, {"leave", "leaves", "leaving", "left"}, {"lose", "loses", "losing", "lost", "loss"},
          {"win", "wins", "winning", "won"}, {"hold", "holds", "holding", "held"}, {"spend", "spends", "spending", "spent"}, {"build", "builds", "building", "built"},
          {"grow", "grows", "growing", "grew", "grown", "growth"}, {"lead", "leads", "leading", "led", "leader"}, {"choose", "chooses", "chose", "chosen", "choice"},
          {"send", "sends", "sending", "sent"}, {"bring", "brings", "bringing", "brought"}, {"teach", "teaches", "taught"}, {"write", "writes", "writing", "wrote", "written"},
          {"rise", "rises", "rising", "rose", "risen"}, {"fall", "falls", "falling", "fell", "fallen"}, {"lend", "lends", "lent", "lending", "loan"},
          {"begin", "begins", "beginning", "began", "begun"}, {"drive", "drives", "driving", "drove", "driven", "driver"}, {"meet", "meets", "meeting", "met"},
          {"decide", "decides", "decision"}, {"run", "runs", "running", "ran"}, {"break", "breaks", "breaking", "broke", "broken"}, {"gray", "grey"},
          {"criterion", "criteria"}, {"speak", "speaks", "speaking", "spoke", "spoken", "speaker"}, {"strike", "strikes", "striking", "struck"},
          {"freeze", "freezes", "freezing", "froze", "frozen"}, {"steal", "steals", "stole", "stolen", "stealing", "theft"}, {"foot", "feet"},
          {"index", "indexes", "indices"}, {"matrix", "matrices"}, {"fly", "flies", "flew", "flown", "flying", "flight"}, {"catch", "catches", "caught"},
          {"seek", "seeks", "sought", "seeking"}, {"fight", "fights", "fought"}, {"throw", "throws", "threw", "thrown"}, {"feed", "feeds", "fed", "feeding"},
          {"sink", "sinks", "sank", "sunk"}, {"draw", "draws", "drew", "drawn", "drawing"}, {"shrink", "shrinks", "shrank", "shrunk"}, {"lend", "lender"},
          {"tyre", "tyres", "tire", "tires"}, {"cheque", "cheques", "check"}, {"half", "halves"}, {"shelf", "shelves"}, {"crisis", "crises"}, {"renew", "renews", "renewal"}, {"analyse", "analyze", "analysis", "analyses", "analytics"}]
_SPELL = [("ise", "ize"), ("isation", "ization"), ("ising", "izing"), ("ised", "ized"), ("our", "or"), ("ence", "ense"), ("tre", "ter"), ("ogue", "og"),
          ("programme", "program"), ("lled", "led"), ("lling", "ling")]


def forms_of(word: str) -> List[str]:
    """`word` and the other ways a document may write it: "email" / "e-mail", "licence" / "license", "FY19" / "2019"."""
    low = word.casefold()
    out = [word]
    m = _FY.fullmatch(low)
    if m:
        yy = m.group(1)
        return [word, f"FY{yy}", f"FY20{yy}", f"FY {yy}", f"FY 20{yy}", f"20{yy}", f"20{int(yy) - 1:02d} {yy}", f"{int(yy) - 1:02d} {yy}"]
    if _CODE.match(low):                                       # HM4417, HM-4417, HM 4417
        return [word, re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", low)]
    for group in _FORMS:
        if low in group:
            out += sorted(group - {low})
    for a, b in _SPELL:
        for x, y in ((a, b), (b, a)):
            if x in low[2:]:
                out.append(low[:2] + low[2:].replace(x, y))
    if low.isalpha() and len(low) >= 5:
        out += [f"{low[:i]} {low[i:]}" for i in range(1, len(low))][:14]          # "e mail" is how "e-mail" is indexed
    return list(dict.fromkeys(out))


def words_of(question: str) -> List[str]:
    """The words of a question worth looking up, as typed, each once: three letters or more, or with a digit."""
    out, seen = [], set()
    for m in _WORD.finditer(str(question or "")):
        w = re.sub(r"['’](?:s|t|re|ve|ll|d|m)$", "", m.group(0))
        low = w.casefold()
        if low in seen or low in _PLAIN or len(low) < 3:
            continue
        if any(c.isdigit() for c in low) and not (_CODE.match(low) or _FY.fullmatch(low)):
            continue                               # a figure is written in many ways: 1250000, 1,250,000, 1.25M
        seen.add(low)
        out.append(w)
    return out[:MAX_WORDS]


def missing(store, question: str) -> List[str]:
    """Those of them that no passage, title or table row of the project holds. [] when that cannot be told: an
    index still being made, a store with no keyword index, nothing imported."""
    words = words_of(question)
    if not words:
        return []
    from .tabular import rowindex
    if store.fts_gen() != 2:                       # the older index holds no titles: a word of a file name would be missed
        return []
    table = "chunk_fts2"

    def absent(run, name: str, left: List[str]) -> List[str]:
        return [w for w in left if not run(f"SELECT 1 FROM {name} WHERE {name} MATCH ? LIMIT 1", (
            " OR ".join('"' + x.replace("’", "'") + '"' for x in forms_of(w)),))]
    if not store.query(f"SELECT 1 FROM {table} LIMIT 1", ()):
        return []
    left = absent(store.query, table, words)
    if left:                                       # "cyber security" where the documents write "Cybersecurity"
        every = [m.group(0) for m in _WORD.finditer(str(question or ""))]
        pairs = {w: [a + b for a, b in zip(every, every[1:]) if w in (a, b)] for w in left}
        joined = {x for xs in pairs.values() for x in xs}
        gone = set(absent(store.query, table, sorted(joined)))
        left = [w for w in left if all(x in gone for x in pairs[w])]
    if not left:
        return []
    forms = {w: forms_of(w) for w in left}
    got = rowindex.words_absent(store, [x for xs in forms.values() for x in xs])
    if got is None:
        return []
    return [w for w in left if set(forms[w]) <= set(got)]


def line(store, question: str) -> str:
    gone = missing(store, question)
    if not gone:
        return ""
    more = f" and {len(gone) - MAX_SHOWN} more" if len(gone) > MAX_SHOWN else ""
    return ("not in the text of any document read: " + ", ".join(f'"{w}"' for w in gone[:MAX_SHOWN]) + more
            + ". The documents may not cover it, or use other words: check before answering from the results below.")
