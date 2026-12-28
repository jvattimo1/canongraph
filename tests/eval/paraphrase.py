"""Paraphrase retrieval: the questions a person actually asks, in words the document did not use.

WHY THIS EXISTS. The original search corpus (corpus.DOCUMENTS) saturated: 13 topically DISTINCT
documents, and hybrid retrieval scores 11/11 at recall@1 with ANY embedder, because FTS alone
finds "Saturn" in the Saturn document. It cannot tell a static embedding from a contextual encoder,
which is the decision Phase 3b has to make by measurement. This corpus is built to separate them:

  * DISTRACTORS SHARE VOCABULARY. Four contracts all talk about notice, terms and payment; three
    incident reports all talk about outages. Topic-level similarity is not enough — the passage
    that ANSWERS has to win.
  * QUERIES AVOID THE DOCUMENT'S WORDS. "who signed the SOW" against "Acme executed the statement
    of work" — the case model2vec scores at cosine 0.26. Keyword search gets little help, so the
    VECTOR side carries the result, and a better encoder shows up as a better number.
  * SOME ANSWERS NEED THE TITLE OR THE HEADING. Three agreements have a "Termination" clause that
    never names the counterparty; only the document title does. The handbook's leave policy never
    says "parental" in the body; only the heading does. These probes measure the
    "title > heading path" framing Projector adds to DOCUMENT embeddings (embed.document_context).

Scored two ways from one ingest: HYBRID (the real `search` — vector + FTS + RRF), and VECTOR-ONLY
(the embedder in isolation, via the graph's kNN), so a hybrid ceiling cannot hide the embedder's
own quality. A hit requires the top passage to come from the right document AND, where `keys` are
given, to CONTAIN the answer — the answer-bearing rule from recall_correctness.py.

Every document is synthetic. Do NOT tune it toward any one embedder: the queries were written
before any candidate was run against them.
"""
from typing import Dict, List

# (doc_id, title/source, text). Title is what `ingest_document(source=...)` records and what the
# Projector frames document embeddings with.
DOCUMENTS = [
    # --- four agreements: shared vocabulary; the counterparty is often ONLY in the title -------
    ("globex_supply", "Globex supply agreement",
     "Termination. Either party may end this agreement for convenience by giving ninety days "
     "written notice. Invoices are payable net 45 from receipt. The initial term runs three "
     "years and renews annually unless cancelled."),
    ("initech_msa", "Initech master services agreement",
     "Termination. Either party may end this agreement for convenience by giving thirty days "
     "written notice. Invoices are payable net 30 from receipt. Liability is capped at the fees "
     "paid in the prior twelve months."),
    ("umbrella_lease", "Umbrella office lease",
     "Termination. The tenant may exit early after month eighteen with sixty days written notice "
     "and a penalty equal to two months of base rent. Rent escalates three percent each year."),
    ("acme_sow", "Acme statement of work 7",
     "Acme executed this statement of work on 3 March, countersigned by Priya Raghavan for the "
     "vendor. Deliverables are a data-migration plan and two sprint increments, billed on a "
     "time-and-materials basis against a not-to-exceed amount of 180,000 dollars."),
    # --- three incident reports ----------------------------------------------------------------
    ("inc_dns", "Incident report: resolver outage",
     "Customers could not reach the dashboard for forty minutes because an expired certificate "
     "on the internal name resolver caused lookups to fail. Rotation had been automated but the "
     "renewal job silently lacked permission to write the new key."),
    ("inc_db", "Incident report: primary database",
     "Writes stalled for twelve minutes when the primary database ran out of disk. A runaway "
     "audit table grew by 400 gigabytes overnight; the retention job that should prune it had "
     "been disabled during a migration and never re-enabled."),
    ("inc_deploy", "Incident report: bad release",
     "A release that removed a column before the application stopped reading it caused checkout "
     "errors for eighteen minutes. The rollout was reverted; the fix is a two-phase migration "
     "rule enforced in code review."),
    # --- people / org facts --------------------------------------------------------------------
    ("hire_dana", "Hiring note: Dana Reyes",
     "Dana Reyes joins from Stripe as a staff engineer and will lead the ledger team starting in "
     "October. She previously built reconciliation tooling for card settlements."),
    ("depart_tom", "Team update: Tom Okafor",
     "Tom Okafor is leaving at the end of the quarter to start a company. His on-call rotation "
     "for the payments service passes to Lena Park."),
    ("board_q3", "Board meeting minutes Q3",
     "The board approved the fiscal plan, declined the proposed acquisition of a logistics "
     "startup on valuation grounds, and asked management to return with a hiring freeze option."),
    # --- policies / how-tos (vocabulary shared across them) ------------------------------------
    ("expense_policy", "Expense policy",
     "Meals while travelling are reimbursed up to 75 dollars per day. Economy class is required "
     "for flights under six hours. Receipts must be submitted within thirty days."),
    ("security_policy", "Security policy",
     "Laptops must use full-disk encryption and lock after five minutes idle. Production "
     "credentials are issued for eight hours and require a hardware key to obtain."),
    ("oncall_policy", "On-call policy",
     "Engineers on the pager must acknowledge within fifteen minutes and are compensated with a "
     "flat weekly stipend plus a day off after any overnight page."),
    ("remote_policy", "Remote work policy",
     "Staff may work from another country for up to four weeks a year with manager approval; "
     "longer stays need tax review because they can create a permanent establishment."),
    # --- finance -------------------------------------------------------------------------------
    ("fin_q2", "Q2 financial summary",
     "Revenue grew 22 percent to 31 million dollars while gross margin slipped two points on "
     "higher hosting costs. Cash on hand covers about twenty-six months of burn."),
    ("fin_pricing", "Pricing change memo",
     "From January the per-seat price rises from 20 to 24 dollars for new customers; existing "
     "customers keep their rate until renewal. Discounts above 15 percent need CFO approval."),
    # --- technical decisions -------------------------------------------------------------------
    ("adr_queue", "ADR 12: message queue",
     "We chose a Postgres-backed job table over a dedicated broker. Volume is under two hundred "
     "jobs per second and one fewer system to operate outweighs the throughput ceiling."),
    ("adr_search", "ADR 19: search engine",
     "Full-text search moves from the database to a dedicated engine because relevance tuning "
     "and typo tolerance were impossible to deliver inside SQL."),
    ("adr_auth", "ADR 23: authentication",
     "Sessions become short-lived signed tokens with a server-side revocation list, replacing "
     "sticky server sessions that broke whenever a node was drained."),
    # --- unrelated general-knowledge distractors -----------------------------------------------
    ("gen_coffee", "Brewing notes",
     "A pour-over wants water just off the boil and a medium-fine grind; a bloom of thirty "
     "seconds lets trapped gas escape before the main pour."),
    ("gen_garden", "Garden notes",
     "Tomatoes need at least six hours of direct sun and deep, infrequent watering; pinching "
     "side shoots directs energy into fruit."),
    ("gen_running", "Training notes",
     "Most weekly mileage should be easy enough to hold a conversation; one session of hard "
     "intervals is enough for recreational runners."),
]

# Markdown files ingested through ingest_file, so their chunks carry a heading_path. The leave
# section's BODY never says "parental" or "baby"; only its heading does.
MARKDOWN_FILES = [
    ("handbook", "Employee handbook.md",
     "# Employee handbook\n\n"
     "## Time off\n\n"
     "### Parental leave\n\n"
     "Eligible staff receive sixteen weeks at full pay, which may be taken in up to three blocks "
     "within the first year. A phased return of reduced hours for four weeks is available on "
     "request.\n\n"
     "### Sick leave\n\n"
     "There is no fixed cap. After five consecutive days a note from a clinician is requested so "
     "that longer support can be arranged.\n\n"
     "## Equipment\n\n"
     "### Home office\n\n"
     "A one-time allowance of 600 dollars covers a desk, chair or monitor. Items remain the "
     "property of the employee.\n"),
    ("runbook", "Payments runbook.md",
     "# Payments runbook\n\n"
     "## Failover\n\n"
     "Promote the replica in the secondary region, then flip the write endpoint in the service "
     "registry. Expect about ninety seconds of rejected writes while connections drain.\n\n"
     "## Refund backlog\n\n"
     "If the queue exceeds ten thousand items, pause the nightly reconciliation so the workers "
     "are free, then resume it once the depth is under one thousand.\n"),
]

# `relevant` is the doc_id whose passage must rank first; `keys` (optional) must ALL appear in that
# passage (case-insensitive) — so a hit is a passage that answers, not merely the right file.
QUERIES: List[Dict] = [
    {"q": "who signed the SOW", "relevant": "acme_sow", "keys": ["Priya Raghavan"]},
    {"q": "how much warning do we need to give to walk away from the Globex deal",
     "relevant": "globex_supply", "keys": ["ninety days"]},
    {"q": "notice period to cancel our contract with Initech", "relevant": "initech_msa",
     "keys": ["thirty days"]},
    {"q": "can we get out of the Umbrella office early", "relevant": "umbrella_lease",
     "keys": ["month eighteen"]},
    {"q": "what is the maximum we can be billed for the Acme migration work",
     "relevant": "acme_sow", "keys": ["180,000"]},
    {"q": "why did the site go down when a TLS cert lapsed", "relevant": "inc_dns"},
    {"q": "storage filled up and inserts hung", "relevant": "inc_db"},
    {"q": "dropping a field too early broke purchases", "relevant": "inc_deploy"},
    {"q": "who is the new hire running the ledger group", "relevant": "hire_dana",
     "keys": ["Dana Reyes"]},
    {"q": "who takes over Tom's pager duty", "relevant": "depart_tom", "keys": ["Lena Park"]},
    {"q": "did the directors approve buying the logistics company", "relevant": "board_q3"},
    {"q": "daily food allowance on business trips", "relevant": "expense_policy",
     "keys": ["75 dollars"]},
    {"q": "can I fly business class", "relevant": "expense_policy"},
    {"q": "what do I need to access prod", "relevant": "security_policy",
     "keys": ["hardware key"]},
    {"q": "how fast must I respond when paged", "relevant": "oncall_policy",
     "keys": ["fifteen minutes"]},
    {"q": "can I work abroad for a month", "relevant": "remote_policy", "keys": ["four weeks"]},
    {"q": "how long is our runway", "relevant": "fin_q2", "keys": ["twenty-six months"]},
    {"q": "are seat prices going up for current clients", "relevant": "fin_pricing"},
    {"q": "who has to sign off on a big discount", "relevant": "fin_pricing", "keys": ["CFO"]},
    {"q": "why didn't we adopt Kafka or RabbitMQ", "relevant": "adr_queue"},
    {"q": "why did we stop doing full text search in SQL", "relevant": "adr_search"},
    {"q": "why were sticky sessions replaced", "relevant": "adr_auth"},
    {"q": "how many weeks off do new parents get", "relevant": "handbook",
     "keys": ["sixteen weeks"]},
    {"q": "do I need a doctor's note when I'm ill", "relevant": "handbook", "keys": ["clinician"]},
    {"q": "budget for buying a desk for working from home", "relevant": "handbook",
     "keys": ["600 dollars"]},
    {"q": "how do we switch payments to the other region", "relevant": "runbook",
     "keys": ["Promote the replica"]},
    {"q": "what to do when refunds pile up", "relevant": "runbook", "keys": ["ten thousand"]},
    {"q": "how long should coffee grounds rest before the main pour", "relevant": "gen_coffee"},
]


def _hit(passage: Dict, q: Dict) -> bool:
    if not passage or passage.get("source_doc") != q["relevant"]:
        return False
    low = (passage.get("text") or "").lower()
    return all(k.lower() in low for k in q.get("keys", []))


def score(search_fn, vector_fn, source_to_doc: Dict[str, str], k: int = 5) -> Dict:
    """`search_fn(q, top_k)` is the real `search`; `vector_fn(q, k)` the embedder-only kNN rows.
    Returns hybrid and vector-only recall@1/@k plus per-query ranks."""
    out = {"total": len(QUERIES), "per_query": []}
    tallies = {"hybrid@1": 0, f"hybrid@{k}": 0, "vector@1": 0, f"vector@{k}": 0}
    for q in QUERIES:
        ranks = {}
        for mode, rows in (("hybrid", (search_fn(q["q"], top_k=k) or {}).get("passages") or []),
                           ("vector", vector_fn(q["q"], k) or [])):
            norm = [{"source_doc": source_to_doc.get(r.get("source") or "", r.get("source")),
                     "text": r.get("text")} for r in rows]
            rank = next((i + 1 for i, p in enumerate(norm) if _hit(p, q)), None)
            ranks[mode] = rank
            tallies[f"{mode}@1"] += int(rank == 1)
            tallies[f"{mode}@{k}"] += int(rank is not None)
        out["per_query"].append({"query": q["q"], "relevant": q["relevant"], **ranks})
    n = len(QUERIES)
    out.update({m: v / n for m, v in tallies.items()})
    return out
