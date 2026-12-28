"""A seeded, deterministic FICTIONAL project for the "how things connect" measurement.

Every name here is invented (tree and plant names for companies, systems and sites; made-up
people). `build(dest, size, seed, variant_rate)` writes the documents under `dest` and returns the
TRUTH object every gold answer is computed from. Nothing here calls the engine.

Entities     vendors, contracts, systems, people (system owners), sites
Truth links  contract-names-vendor, contract-covers-system, system-owned-by-person,
             system-at-site, contract-renews-on-date
Documents    one prose contract per contract (names its vendor, the systems it covers, the renewal
             date, with filler); a contract register workbook (id, vendor, renewal date, value);
             a system inventory workbook (system, owner, site); a few meeting notes that mention
             several systems and vendors together (no contract claim); distractors that share the
             vocabulary (contract, renewal, vendor, ledger, portal ...) and hold no link.

Name variants. A fraction `variant_rate` of the MENTIONS of an entity use a variant of its
canonical name: a legal suffix dropped or added, an abbreviation, a hyphenated or joined form,
"Last, First". The decision is made once per (document or workbook row, entity), so a document
writes an entity one way throughout. `truth["mentions"]` records every mention that is a variant.
"""
from __future__ import annotations

import datetime as dt
import os
import random
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_SIZE = 60
DEFAULT_SEED = 20261220
DEFAULT_VARIANT_RATE = 0.3
# e2: NAME DISTRACTORS (off by default): other things whose names a careless join would fold into
# a real vendor, person or system. Truth says each is DIFFERENT from the one it resembles.
_RIVAL_NOUN = {"Holdings": "Holdgates", "Systems": "Systematics", "Partners": "Patterners",
               "Works": "Wicks", "Labs": "Labels", "Logistics": "Logisoft", "Networks": "Netwalks",
               "Software": "Softwear"}          # the vendor's abbreviation ("Hldgs") fits both nouns

_TREES = ["Larch", "Alder", "Sorrel", "Birch", "Rowan", "Hazel", "Aspen", "Cedar", "Elm", "Willow",
          "Juniper", "Hawthorn", "Linden", "Maple", "Poplar", "Yew", "Spruce", "Hickory", "Beech",
          "Chestnut", "Walnut", "Sycamore", "Magnolia", "Cypress", "Tamarack", "Basswood", "Locust",
          "Dogwood", "Hornbeam", "Mulberry", "Pecan", "Catalpa", "Sassafras", "Buckeye", "Osier"]
_VENDOR_NOUNS = {"Holdings": "Hldgs", "Systems": "Sys", "Partners": "Ptnrs", "Works": "Wks",
                 "Labs": "Lab", "Logistics": "Logis", "Networks": "Ntwks", "Software": "Sftwr"}
_SUFFIXES = ["Ltd", "LLC", "GmbH", "Inc"]
_PLANTS = ["Fern", "Moss", "Clover", "Thistle", "Bracken", "Heather", "Sedge", "Yarrow", "Tansy",
           "Basil", "Sage", "Mint", "Fennel", "Dill", "Lupin", "Bryony", "Teasel", "Vetch", "Orache",
           "Samphire", "Burdock", "Comfrey", "Mallow", "Rampion", "Sorrel", "Borage", "Chicory",
           "Hyssop", "Lovage", "Tarragon"]
_SYSTEM_NOUNS = ["Ledger", "Portal", "Gateway", "Scheduler", "Vault", "Router", "Billing", "Tracker",
                 "Archive", "Monitor"]
_FIRST = ["Maren", "Odell", "Pia", "Tomas", "Wren", "Ines", "Casper", "Dara", "Hollis", "Nell",
          "Isak", "Lenka", "Barto", "Sunniva", "Corin", "Elowen", "Fabian", "Gwen", "Joren", "Mirela"]
_LAST = ["Quill", "Thornbury", "Vasko", "Ferreira", "Lindqvist", "Okafor", "Brandt", "Castellan",
         "Delacroix", "Evenson", "Fairweather", "Grimaldi", "Halloran", "Ivanek", "Jardine",
         "Kowalczyk", "Lamont", "Mortensen", "Nakamura", "Oyelaran"]
_SITE_NOUNS = {"Yard": "Yd.", "Depot": "Dpt.", "Hall": "Hl.", "Park": "Pk.", "Hub": "Hb."}

_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December"]

_FILLER = [
    "The Supplier shall perform the services with reasonable skill and care and in accordance with "
    "good industry practice.",
    "Fees are invoiced quarterly in advance and are payable within thirty days of the invoice date.",
    "Either party may terminate for material breach that is not remedied within thirty days of "
    "written notice.",
    "Each party shall keep the other's confidential information secret and use it only to perform "
    "this agreement.",
    "Liability under this agreement is limited to the fees paid in the twelve months before the "
    "event giving rise to the claim.",
    "Service levels are measured monthly; credits accrue where availability falls below the agreed "
    "level for two consecutive months.",
    "Notices must be in writing and are deemed received two business days after posting.",
    "Neither party may assign its rights under this agreement without the prior written consent of "
    "the other, not to be unreasonably withheld.",
    "Changes to the schedule of services are agreed through the change control procedure and "
    "recorded in writing.",
    "The Customer will give the Supplier reasonable access to the premises and personnel needed to "
    "perform the services.",
    "This agreement is governed by the laws of the jurisdiction named on the cover page.",
    "Data protection obligations are set out in the processing annex, which forms part of this "
    "agreement.",
]

_DISTRACTOR_TOPICS = [
    ("Renewal checklist", "Before any contract renewal the owner confirms the vendor invoice "
     "history, reviews the service credits, and asks whether the ledger of open issues is clear. "
     "A portal for renewal approvals is used by the finance team. Renewal decisions are logged in "
     "the register. The vendor review happens once a quarter and a contract owner signs it off."),
    ("Vendor onboarding policy", "A new vendor is registered after a due diligence review. The "
     "vendor supplies a certificate of insurance and a signed code of conduct. The gateway team "
     "issues access only after the contract is signed. Each system the vendor will touch is "
     "listed in the onboarding form."),
    ("Site access rules", "Visitors to any site sign in at reception and wear a badge. A depot or "
     "yard visit needs forty-eight hours notice. The monitor on the front desk shows the visitor "
     "list. Contractors attend a safety induction before they enter a hall or a park area."),
    ("Systems handbook", "Every system has an owner, a backup owner and a runbook. A scheduler "
     "job that fails twice pages the owner. The router configuration is reviewed yearly. The "
     "archive policy keeps records for seven years. Billing runs on the first working day."),
    ("Procurement calendar", "Renewal notices go out ninety days ahead. Contract values over the "
     "threshold need a second approval. The tracker for open purchase requests is reviewed "
     "weekly. A vault of signed copies is kept by the legal team."),
    ("Training note", "New joiners learn how to read a contract schedule, how to find a renewal "
     "date and how to raise a vendor query. The portal guide and the ledger guide are on the "
     "intranet. Ask your manager who owns a system before you change it."),
]


# -- names ----------------------------------------------------------------------------------

def _pick_unique(rng: random.Random, pool: List[str], n: int) -> List[str]:
    out = list(pool)
    rng.shuffle(out)
    while len(out) < n:                                   # more entities than names: second round
        out += [f"{x} {y}" for x, y in zip(out, rng.sample(pool, len(pool)))][: n - len(out)]
    return out[:n]


def _vendors(rng: random.Random, n: int) -> List[Dict[str, Any]]:
    trees = _pick_unique(rng, _TREES, n)
    nouns = list(_VENDOR_NOUNS)
    out = []
    for i in range(n):
        noun = nouns[rng.randrange(len(nouns))]
        base = f"{trees[i]} {noun}"
        suffix = _SUFFIXES[rng.randrange(len(_SUFFIXES))]
        with_suffix = rng.random() < 0.5                  # canonical carries the suffix or not
        canon = f"{base} {suffix}" if with_suffix else base
        alt = base if with_suffix else f"{base} {suffix}"
        abbr = f"{trees[i]} {_VENDOR_NOUNS[noun]}"
        out.append({"id": f"V{i + 1:02d}", "name": canon,
                    "variants": [("suffix", alt), ("abbreviation", abbr)]})
    return out


def _systems(rng: random.Random, n: int) -> List[Dict[str, Any]]:
    plants = _pick_unique(rng, _PLANTS, n)
    out, seen = [], set()
    for i in range(n):
        noun = _SYSTEM_NOUNS[rng.randrange(len(_SYSTEM_NOUNS))]
        canon = f"{plants[i]} {noun}"
        while canon in seen:
            noun = _SYSTEM_NOUNS[rng.randrange(len(_SYSTEM_NOUNS))]
            canon = f"{plants[i]} {noun}"
        seen.add(canon)
        out.append({"id": f"S{i + 1:02d}", "name": canon,
                    "variants": [("hyphen", f"{plants[i]}-{noun}"),
                                 ("joined", f"{plants[i]}{noun}"),
                                 ("abbreviation", f"{plants[i]} {noun[:3]}.")]})
    return out


def _people(rng: random.Random, n: int) -> List[Dict[str, Any]]:
    pairs = [(f, l) for f in _FIRST for l in _LAST]
    rng.shuffle(pairs)
    out = []
    for i in range(n):
        f, l = pairs[i]
        out.append({"id": f"P{i + 1:02d}", "name": f"{f} {l}",
                    "variants": [("last_first", f"{l}, {f}"), ("initial", f"{f[0]}. {l}")]})
    return out


def _sites(rng: random.Random, n: int) -> List[Dict[str, Any]]:
    trees = _pick_unique(rng, _TREES, n + 8)[8:]          # not the first names the vendors took
    nouns = list(_SITE_NOUNS)
    out = []
    for i in range(n):
        noun = nouns[i % len(nouns)]
        out.append({"id": f"L{i + 1:02d}", "name": f"{trees[i]} {noun}",
                    "variants": [("abbreviation", f"{trees[i]} {_SITE_NOUNS[noun]}")]})
    return out


# -- the world ------------------------------------------------------------------------------

def _counts(size: int) -> Dict[str, int]:
    contracts = max(8, size // 2)
    return {"contracts": contracts, "meetings": max(2, size // 10),
            "distractors": max(2, size - contracts - max(2, size // 10) - 2),
            "vendors": max(6, contracts // 2), "systems": max(10, (contracts * 3) // 5),
            "people": max(5, size // 7), "sites": max(4, size // 12)}


def _date_of(rng: random.Random) -> dt.date:
    return dt.date(2027, 1, 1) + dt.timedelta(days=rng.randrange(0, 730))


def _quarter(d: dt.date) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def world(size: int = DEFAULT_SIZE, seed: int = DEFAULT_SEED) -> Dict[str, Any]:
    """Entities and links only (no text, no variants): the part every document is written from."""
    rng = random.Random(seed)
    c = _counts(size)
    vendors = _vendors(rng, c["vendors"])
    systems = _systems(rng, c["systems"])
    people = _people(rng, c["people"])
    sites = _sites(rng, c["sites"])
    for s in systems:
        s["owner"] = people[rng.randrange(len(people))]["id"]
        s["site"] = sites[rng.randrange(len(sites))]["id"]
    contracts = []
    for i in range(c["contracts"]):
        k = rng.choice([1, 1, 2, 2, 3])
        covered = sorted(rng.sample([s["id"] for s in systems], k))
        # the first contracts take the vendors in turn so every vendor has one
        vendor = vendors[i % len(vendors)]["id"] if i < len(vendors) else \
            vendors[rng.randrange(len(vendors))]["id"]
        d = _date_of(rng)
        contracts.append({"id": f"CT-{101 + i:04d}", "vendor": vendor, "covers": covered,
                          "renews": d.isoformat(), "quarter": _quarter(d),
                          "value": 5000 * rng.randrange(4, 80)})
    return {"counts": c, "vendors": vendors, "systems": systems, "people": people,
            "sites": sites, "contracts": contracts}


# e2 round 2: the independent review's wrong-join pairs (where, kind, a, b): each a and b are two
# DIFFERENT things. digits: two sites; joined_spaced: a person (owner) and a firm (vendor);
# possessive: two firms; last_first_onto_a_firm: a person (owner) and a firm (vendor).
_REVIEW_PAIRS = [("digits", "Tower 1-2", "Tower 12"), ("digits", "Block 3-4", "Block 34"),
                 ("person_vs_firm_spacing", "Ash Ford", "Ashford"),
                 ("person_vs_firm_spacing", "Wick Holm", "Wickholm"),
                 ("possessive", "Quince's", "Quince"), ("possessive", "Medlar's", "Medlar"),
                 ("last_first_onto_a_firm", "Thorn, Ivo", "Ivo-Thorn"),
                 ("last_first_onto_a_firm", "Holt, Brin", "Brin-Holt")]
_TERM_PAIRS = [("Sorbus Trading", "Sorbus"), ("Tilia Supply", "Tilia")]
# e2 round 3: the second review's five pairs that round 2 still joined
_REVIEW2 = [
    ("defined_elsewhere", [("Vetch Holdings Ltd", "text"), ("Vetch", "vendor")],
     [("supply-vetch.md", "The agreement is with Vetch Holdings Ltd (\u201cVetch\u201d). Vetch delivers "
                          "the parts.")]),
    ("short_term_inside_longer_name", [("Pell Analytics Limited", "text"), ("Pell Birch", "owner")],
     [("supply-pell.md", "The agreement is with Pell Analytics Limited (\u201cPell\u201d). Pell supports "
                         "the ledger."), ("memo-pell.md", "Pell Birch signed the memo on Tuesday.")]),
    ("statement_firm_vs_person_cell", [("Brook Advisory Ltd", "text"), ("Brook", "owner")],
     [("advice-brook.md", "Advice is given by Brook Advisory Ltd (\u201cBrook\u201d).")]),
    ("trailing_stop_vs_acronym", [("Tarn Led.", "vendor"), ("Tarn LED", "vendor")], []),
    ("compatibility_superscript", [("Block 5\u00b2", "site"), ("Block 52", "site")], []),
]
# e2 round 4: the third review's bridges - a third form compatible with two forms that are not
# compatible with each other (kind, [(name, place, [names it must NOT be joined with])])
_REVIEW3 = [
    ("all_capitals_bridge", [("Rush Led", "vendor", ["Rush LED", "RUSH LED"]),
                             ("Rush LED", "vendor", ["Rush Led", "RUSH LED"]),
                             ("RUSH LED", "vendor", ["Rush Led", "Rush LED"])]),
    ("all_capitals_hyphen_bridge", [("Reed Led", "vendor", ["Reed LED", "REED-LED"]),
                                    ("Reed LED", "vendor", ["Reed Led", "REED-LED"]),
                                    ("REED-LED", "vendor", ["Reed Led", "Reed LED"])]),
    ("hyphen_chain_bridge", [("Sedge Led", "vendor", ["SEDGE-LED", "Sedge-LED", "Sedge LED"]),
                             ("SEDGE-LED", "vendor", ["Sedge Led", "Sedge-LED", "Sedge LED"]),
                             ("Sedge-LED", "vendor", ["Sedge Led", "SEDGE-LED"]),
                             ("Sedge LED", "vendor", ["Sedge Led", "SEDGE-LED"])]),
    ("last_first_bridge", [("Kerr, Bo", "owner", ["Kerr, BO", "KERR, BO"]),
                           ("Bo Kerr", "owner", ["Kerr, BO", "KERR, BO"]),
                           ("KERR, BO", "owner", ["Kerr, Bo", "Bo Kerr", "Kerr, BO"]),
                           ("Kerr, BO", "owner", ["Kerr, Bo", "Bo Kerr", "KERR, BO"])]),
]


def rivals(w: Dict[str, Any], seed: int) -> List[Dict[str, Any]]:
    """The name distractors for world `w`: each a different thing whose name resembles a real one.

    per vendor (the first quarter, at least 2):  parent   "Larch"              (the brand alone)
                                                 legal    "Larch Holdings Inc" (another legal form)
                                                 sibling  "Larch Works"        (same first word)
                                                 abbrev   "Larch Holdgates"    ("Larch Hldgs" fits it too)
    per person (the first quarter, at least 2):  surname  "Wren Quill"         (shares the surname)
    per system (the first quarter, at least 2):  first    "Fern Portal"        (shares the first word)
    """
    rng = random.Random(seed + 7)
    taken = {_k(f) for k in ("vendors", "systems", "people", "sites") for e in w[k]
             for f in [e["name"]] + [t for _x, t in e["variants"]]}
    out: List[Dict[str, Any]] = []
    world = set(taken)

    def add(kind, rule, name, real, exact=False):
        # exact (round 4): letter case tells two rivals apart; still never a real thing's form
        key = ("=" + " ".join(name.split())) if exact else _k(name)
        if key in taken or (exact and _k(name) in world):
            return
        taken.add(key)
        out.append({"id": f"R{len(out) + 1:02d}", "kind": kind, "distractor": rule, "name": name,
                    "like": real})
    nv = max(2, len(w["vendors"]) // 4)
    for v in w["vendors"][:nv]:
        words = v["name"].split()
        has_suffix = words[-1] in _SUFFIXES
        base = " ".join(words[:-1]) if has_suffix else v["name"]
        tree, noun = base.split()[0], base.split()[1]
        mine = words[-1] if has_suffix else next(t for k, t in v["variants"] if k == "suffix").split()[-1]
        other = [s for s in _SUFFIXES if s != mine]
        add("vendor", "parent", tree, v["id"])
        add("vendor", "legal_form", f"{base} {other[rng.randrange(len(other))]}", v["id"])
        nouns = [n for n in _VENDOR_NOUNS if n != noun]
        add("vendor", "sibling", f"{tree} {nouns[rng.randrange(len(nouns))]}", v["id"])
        add("vendor", "abbreviation_claim", f"{tree} {_RIVAL_NOUN[noun]}", v["id"])
    for p in w["people"][:max(2, len(w["people"]) // 4)]:
        first, last = p["name"].split()
        firsts = [f for f in _FIRST if f[0] != first[0]]
        add("person", "shared_surname", f"{firsts[rng.randrange(len(firsts))]} {last}", p["id"])
    for s in w["systems"][:max(2, len(w["systems"]) // 4)]:
        plant, noun = s["name"].split()
        nouns = [n for n in _SYSTEM_NOUNS if n != noun]
        add("system", "shared_first_word", f"{plant} {nouns[rng.randrange(len(nouns))]}", s["id"])
    # e2 round 2: the review's wrong-join pairs, each two DIFFERENT things (like_names: the other)
    for kind, a, b in _REVIEW_PAIRS:
        n0 = len(out)
        add("pair", kind, a, None)
        add("pair", kind, b, None)
        if len(out) == n0 + 2:
            out[-2]["like_names"], out[-1]["like_names"] = [b], [a]
        else:
            del out[n0:]
    for base, term in _TERM_PAIRS:                       # one term defined for two legal forms
        n0 = len(out)
        for name in (f"{base} Ltd", f"{base} Inc", term):
            add("pair", "term_two_legal_forms", name, None)
        if len(out) == n0 + 3:
            out[-3]["like_names"] = [f"{base} Inc"]
            out[-2]["like_names"] = [f"{base} Ltd"]
            out[-1]["like_names"] = [f"{base} Ltd", f"{base} Inc"]
            out[-1]["term_of"] = [f"{base} Ltd", f"{base} Inc"]
        else:
            del out[n0:]
    # e2 round 3: the second review's still-joined pairs (kind, [(name, place)], docs); place is
    # vendor / owner / site / text (named only in the documents written for it)
    for kind, names, texts in _REVIEW2:
        n0 = len(out)
        for name, _place in names:
            add("pair", kind, name, None)
        if len(out) == n0 + len(names):
            for i, (name, place) in enumerate(names):
                out[n0 + i]["place"] = place
                out[n0 + i]["like_names"] = [x for x, _p in names if x != name]
            out[n0]["texts"] = texts
        else:
            del out[n0:]
    for kind, names in _REVIEW3:
        n0 = len(out)
        for name, _place, _apart in names:
            add("pair", kind, name, None, exact=True)
        if len(out) == n0 + len(names):
            for i, (name, place, apart) in enumerate(names):
                out[n0 + i]["place"] = place
                out[n0 + i]["like_names"] = list(apart)
            # the forms each may join (they are one thing): one truth id for the plain measure
            ids = {r["name"]: r["id"] for r in out[n0:]}
            for r in out[n0:]:
                together = sorted(x for x, _p, _a in names if x != r["name"] and x not in r["like_names"])
                if together:
                    r["same_id"] = min([r["id"]] + [ids[x] for x in together])
        else:
            del out[n0:]
    return out


def _pair_places(rv: List[Dict[str, Any]], where: str) -> List[str]:
    """Where the review's pair rivals are written: vendor (register), owner / site (inventory)."""
    out = []
    for r in rv:
        if r["kind"] != "pair" or r["distractor"] == "term_two_legal_forms":
            continue
        k, n = r["distractor"], r["name"]
        if r.get("place"):
            place = r["place"]
        elif k == "digits":
            place = "site"
        elif k in ("person_vs_firm_spacing", "last_first_onto_a_firm"):
            place = "owner" if (" " in n and "-" not in n and n[0].isupper() and
                                (k == "person_vs_firm_spacing" and len(n.split()) == 2 or "," in n)) \
                else "vendor"
        else:
            place = "vendor"
        if place == where:
            out.append(n)
    return out


def _k(s: str) -> str:
    return " ".join(s.split()).casefold()


class _Writer:
    """Chooses, once per (doc, entity), whether the document writes the entity's variant."""

    def __init__(self, rng: random.Random, rate: float, ents: Dict[str, Dict[str, Any]],
                 mentions: List[Dict[str, Any]]):
        self.rng, self.rate, self.ents, self.mentions = rng, rate, ents, mentions
        self.choice: Dict[Tuple[str, str], str] = {}

    def form(self, doc: str, eid: str, where: str = "prose") -> str:
        key = (doc, eid)
        if key not in self.choice:
            e = self.ents[eid]
            if e["variants"] and self.rng.random() < self.rate:
                kind, text = e["variants"][self.rng.randrange(len(e["variants"]))]
            else:
                kind, text = None, e["name"]
            self.choice[key] = kind
            self.mentions.append({"doc": doc, "entity": eid, "where": where, "kind": kind,
                                  "text": text})
        e = self.ents[eid]
        kind = self.choice[key]
        return e["name"] if kind is None else next(t for k, t in e["variants"] if k == kind)


def _fmt_date(d: dt.date, style: int) -> str:
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}" if style == 0 else \
        f"{_MONTHS[d.month - 1]} {d.day}, {d.year}"


def _filler(rng: random.Random, n: int) -> str:
    return " ".join(rng.sample(_FILLER, n))


def build(dest: str, size: int = DEFAULT_SIZE, seed: int = DEFAULT_SEED,
          variant_rate: float = DEFAULT_VARIANT_RATE, distractors: bool = False) -> Dict[str, Any]:
    """Write the documents under `dest` (created) and return the truth object. `distractors` (e2)
    adds the name distractors of `rivals` AFTER everything else: the other documents and their
    text are the same with it on or off."""
    os.makedirs(dest, exist_ok=True)
    w = world(size, seed)
    rng = random.Random(seed + 1)
    rv = rivals(w, seed) if distractors else []
    rsys = [r for r in rv if r["kind"] == "system"]
    rppl = [r for r in rv if r["kind"] == "person"]
    rcon = [{"id": f"CT-{9001 + i:04d}", "vendor": r["name"], "rival": r["id"],
             "covers": [rsys[i % len(rsys)]["name"]] if rsys else [],
             "value": 5000 * (4 + (i * 7) % 70)}
            for i, r in enumerate(x for x in rv if x["kind"] == "vendor")]
    ents = {e["id"]: e for k in ("vendors", "systems", "people", "sites") for e in w[k]}
    mentions: List[Dict[str, Any]] = []
    wr = _Writer(rng, variant_rate, ents, mentions)
    docs: List[Dict[str, Any]] = []                       # {file, kind, about}

    # one prose document per contract
    for ct in w["contracts"]:
        fname = f"contract-{ct['id']}.md"
        v = ct["vendor"]
        vname = lambda: wr.form(fname, v)                 # noqa: E731
        d = dt.date.fromisoformat(ct["renews"])
        sysnames = [wr.form(fname, s) for s in ct["covers"]]
        lines = [f"# Services Agreement {ct['id']}", "",
                 f"This agreement is made between the Customer and {vname()} "
                 f"(the Supplier) for the provision of managed services.", "",
                 "## 1. General terms", _filler(rng, 3), "",
                 "## 2. Scope of services",
                 "The services described in Schedule 1 cover the following: "
                 + "; ".join(sysnames) + ".", "",
                 "## 3. Fees and payment", _filler(rng, 2), "",
                 "## 4. Term and renewal",
                 f"The term renews on {_fmt_date(d, rng.randrange(2))} unless either party gives "
                 f"notice of non-renewal.", _filler(rng, 2), "",
                 "## 5. Liability and confidentiality", _filler(rng, 3), "",
                 "## 6. Signatures",
                 f"Signed for the Supplier by an authorised officer of {vname()}.", ""]
        with open(os.path.join(dest, fname), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        docs.append({"file": fname, "kind": "contract", "about": ct["id"]})

    # the contract register workbook
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Contracts"
    ws.append(["Contract ID", "Vendor", "Renewal date", "Annual value"])
    reg = "contract-register.xlsx"
    for ct in w["contracts"]:
        key_doc = f"{reg}#{ct['id']}"                     # one decision per row
        ws.append([ct["id"], wr.form(key_doc, ct["vendor"], "register"),
                   dt.date.fromisoformat(ct["renews"]), ct["value"]])
    for ct in rcon:                                        # e2 distractors: no renewal date
        ws.append([ct["id"], ct["vendor"], None, ct["value"]])
    for i, name in enumerate(_pair_places(rv, "vendor")):   # e2 round 2: the review's firms
        ws.append([f"CT-{9501 + i:04d}", name, None, 1000 * (i + 1)])
    for r in range(2, ws.max_row + 1):
        ws.cell(row=r, column=3).number_format = "yyyy-mm-dd"
    wb.save(os.path.join(dest, reg))
    docs.append({"file": reg, "kind": "register", "about": None})

    # the system inventory workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Systems"
    ws.append(["System", "Owner", "Site"])
    inv = "system-inventory.xlsx"
    for s in w["systems"]:
        key_doc = f"{inv}#{s['id']}"
        ws.append([wr.form(key_doc, s["id"], "inventory"),
                   wr.form(key_doc, s["owner"], "inventory"),
                   wr.form(key_doc, s["site"], "inventory")])
    for i, r in enumerate(rsys):                           # e2 distractors: no site
        ws.append([r["name"], rppl[i % len(rppl)]["name"] if rppl else None, None])
    owners, sites = _pair_places(rv, "owner"), _pair_places(rv, "site")
    for i in range(max(len(owners), len(sites))):          # e2 round 2: the review's people, sites
        # round 4: a row with one cell is not read as part of the table: an owner with no rival
        # site of its own is given a neutral one
        ws.append([None, owners[i] if i < len(owners) else None,
                   sites[i] if i < len(sites) else ("Quay Annex" if i < len(owners) else None)])
    wb.save(os.path.join(dest, inv))
    docs.append({"file": inv, "kind": "inventory", "about": None})

    # meeting notes: several systems and vendors together, no contract claim
    for m in range(w["counts"]["meetings"]):
        fname = f"meeting-notes-{m + 1:02d}.txt"
        sys_ids = [s["id"] for s in rng.sample(w["systems"], 3)]
        ven_ids = [v["id"] for v in rng.sample(w["vendors"], 2)]
        ppl = rng.sample(w["people"], 1)[0]["id"]
        text = (f"Operations meeting {m + 1}\n\n"
                f"Attendees included {wr.form(fname, ppl)} and two others.\n"
                f"Discussed capacity on {wr.form(fname, sys_ids[0])}, "
                f"{wr.form(fname, sys_ids[1])} and {wr.form(fname, sys_ids[2])}.\n"
                f"{wr.form(fname, ven_ids[0])} raised a question about delivery dates; "
                f"{wr.form(fname, ven_ids[1])} has not replied yet.\n"
                f"Action: review the open items next week. {_filler(rng, 1)}\n")
        with open(os.path.join(dest, fname), "w", encoding="utf-8") as fh:
            fh.write(text)
        docs.append({"file": fname, "kind": "meeting", "about": None})

    # distractors: shared vocabulary, no entity named
    for i in range(w["counts"]["distractors"]):
        title, body = _DISTRACTOR_TOPICS[i % len(_DISTRACTOR_TOPICS)]
        fname = f"note-{i + 1:03d}.txt"
        with open(os.path.join(dest, fname), "w", encoding="utf-8") as fh:
            fh.write(f"{title} ({i + 1})\n\n{body}\n\n{_filler(rng, 2)}\n")
        docs.append({"file": fname, "kind": "distractor", "about": None})

    # e2 distractors: one contract per distractor vendor, naming it exactly, covering a distractor
    # system (never a real one, so no real answer changes), with no renewal date
    for ct in rcon:
        fname = f"contract-{ct['id']}.md"
        cover = "; ".join(ct["covers"]) or "general advisory services"
        text = "\n".join([f"# Services Agreement {ct['id']}", "",
                          f"This agreement is made between the Customer and {ct['vendor']} "
                          f"(the Supplier) for the provision of managed services.", "",
                          "## 2. Scope of services",
                          f"The services described in Schedule 1 cover the following: {cover}.", "",
                          "## 6. Signatures",
                          f"Signed for the Supplier by an authorised officer of {ct['vendor']}.", ""])
        with open(os.path.join(dest, fname), "w", encoding="utf-8") as fh:
            fh.write(text)
        docs.append({"file": fname, "kind": "distractor_contract", "about": ct["id"]})
    # e2 round 2: one term two contracts define for two DIFFERENT legal forms of one name
    for r in [x for x in rv if x.get("term_of")]:
        for j, full in enumerate(r["term_of"]):
            fname = f"supply-{r['name'].casefold()}-{j + 1}.md"
            text = "\n".join([f"# Supply Agreement {j + 1}", "",
                              f"The agreement is with {full} (\u201c{r['name']}\u201d). "
                              f"{r['name']} delivers the parts.", ""])
            with open(os.path.join(dest, fname), "w", encoding="utf-8") as fh:
                fh.write(text)
            docs.append({"file": fname, "kind": "distractor_term", "about": r["id"]})
    for r in [x for x in rv if x.get("texts")]:          # e2 round 3: the review's documents
        for fname, body in r["texts"]:
            with open(os.path.join(dest, fname), "w", encoding="utf-8") as fh:
                fh.write(f"# Note\n\n{body}\n")
            docs.append({"file": fname, "kind": "distractor_term", "about": r["id"]})

    truth = dict(w)
    truth.update({"rivals": rv, "rival_contracts": rcon, "distractors": bool(distractors)})
    truth.update({"docs": docs, "mentions": mentions, "size": size, "seed": seed,
                  "variant_rate": variant_rate,
                  "contract_file": {c["id"]: f"contract-{c['id']}.md" for c in w["contracts"]},
                  "register_file": reg, "inventory_file": inv})
    return truth
