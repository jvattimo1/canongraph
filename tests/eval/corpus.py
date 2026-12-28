"""Fixture corpus for the CanonGraph retrieval + resolution eval (Fable #13).

Small, deterministic, and self-contained so it runs in CI in seconds against the
embedded backend (SQLite + Kùzu + model2vec). Three fixtures:

  * DOCUMENTS + SEARCH_QUERIES  -> search recall@5
  * VARIANT_PAIRS               -> resolve hit-rate
  * DUPLICATE_MENTIONS          -> duplicate / fragmentation rate
  * TTA_* (bottom of file)      -> the tokens-to-answer benchmark (tests/eval/tokens_to_answer.py)

The exact-term queries (codenames, ticket numbers, company + figures) are the ones
where pure-vector search is weak; they intentionally expose the gap that hybrid
retrieval (#12) will close. The typo / abbreviation / suffix variant pairs are the
ones today's exact-match-after-normalize `resolve` cannot map; they expose the gap
that real resolution (#10) will close. Do NOT tune the corpus to make weak retrieval
look good — the eval's value is measuring the real baseline.
"""

# --- Search relevance corpus -------------------------------------------------
# ~13 short documents on distinct topics. Each is < CHUNK_CHARS (1100) so it is a
# single chunk, keeping recall accounting clean. `source` is set to the doc_id at
# ingest time so `search` passages map back to their document.

DOCUMENTS = [
    ("doc_photosynthesis",
     "Photosynthesis is the process by which green plants and some other organisms "
     "convert light energy into chemical energy. Using sunlight, water, and carbon "
     "dioxide, chloroplasts produce glucose and release oxygen as a byproduct."),
    ("doc_espresso",
     "Espresso is a concentrated coffee brewed by forcing nearly boiling water under "
     "high pressure through finely ground coffee beans. A good shot has a thick crema "
     "on top and a strong, intense flavor pulled in about 25 to 30 seconds."),
    ("doc_glacier",
     "Glaciers are large, persistent bodies of ice that form where snow accumulates "
     "faster than it melts. As the climate warms, many glaciers are retreating, adding "
     "meltwater to the oceans and contributing to rising sea levels worldwide."),
    ("doc_marathon",
     "Training for a marathon usually spans four to five months. Runners gradually "
     "build weekly mileage, mix in long slow runs and speed work, and taper before "
     "race day to recover so they can cover the full 26.2 mile distance."),
    ("doc_bitcoin",
     "Bitcoin is a decentralized digital currency that runs on a public blockchain. "
     "Transactions are verified by a network of miners and recorded in blocks, letting "
     "people transfer value peer to peer without a central bank or intermediary."),
    ("doc_saturn",
     "Saturn is the sixth planet from the Sun and the second largest in the solar "
     "system. It is famous for its bright, wide ring system made mostly of ice "
     "particles and rocky debris, along with dozens of orbiting moons."),
    ("doc_quantum",
     "Quantum computing uses qubits, which can exist in superpositions of zero and one, "
     "to perform certain calculations far faster than classical computers. Entanglement "
     "and interference let quantum algorithms explore many states at once."),
    ("doc_violin",
     "The violin is a wooden string instrument played with a bow. It has four strings "
     "tuned in perfect fifths and produces sound when the bow draws across the strings, "
     "making it a mainstay of orchestras and chamber music."),
    ("doc_sourdough",
     "Sourdough bread is leavened with a naturally fermented starter of flour and water "
     "rather than commercial yeast. Wild bacteria and yeast give the loaf its tangy "
     "flavor, open crumb, and chewy, blistered crust."),
    ("doc_volcano",
     "A volcano is a rupture in the crust of a planet that lets hot magma, ash, and "
     "gases escape from a chamber below the surface. Eruptions can build mountains, "
     "create new land, and reshape the surrounding landscape over time."),
    # --- Exact-term documents (names, codenames, numbers) --------------------
    ("doc_project_bluefin",
     "Project Bluefin is our internal initiative to migrate the legacy billing platform "
     "onto the new event-sourced ledger. The Bluefin migration is owned by the payments "
     "team and is scheduled to complete in the fourth quarter."),
    ("doc_acme_earnings",
     "Acme Corporation reported third quarter revenue of 47.2 million dollars, up 18 "
     "percent year over year. Net revenue retention reached 121 percent and the company "
     "raised full year guidance on the strength of its enterprise segment."),
    ("doc_ticket_4471",
     "Incident ticket 4471 tracked the outage in the us-east-2 region on March 3rd. The "
     "root cause was a misconfigured load balancer health check; the fix was deployed "
     "within two hours and a postmortem was filed under change request CR-8890."),
]

# ~11 queries. Each maps to the single doc_id that should appear in the top-5.
# `exact` flags exact-term queries (names / codenames / numbers) that pure-vector
# search handles poorly — kept separate so the scorecard can report the split.
SEARCH_QUERIES = [
    # Semantic / paraphrase queries — vector search should do well.
    {"query": "how do plants turn sunlight into energy", "relevant": "doc_photosynthesis", "exact": False},
    {"query": "brewing a strong concentrated shot of coffee", "relevant": "doc_espresso", "exact": False},
    {"query": "melting ice sheets and rising sea levels", "relevant": "doc_glacier", "exact": False},
    {"query": "how to prepare for running a long distance race", "relevant": "doc_marathon", "exact": False},
    {"query": "peer to peer digital money on a blockchain", "relevant": "doc_bitcoin", "exact": False},
    {"query": "planet with a famous system of icy rings", "relevant": "doc_saturn", "exact": False},
    # Exact-term queries — codenames, ticket numbers, company + figures.
    {"query": "Project Bluefin", "relevant": "doc_project_bluefin", "exact": True},
    {"query": "ticket 4471", "relevant": "doc_ticket_4471", "exact": True},
    {"query": "Acme Corporation Q3 revenue", "relevant": "doc_acme_earnings", "exact": True},
    {"query": "CR-8890 change request", "relevant": "doc_ticket_4471", "exact": True},
    {"query": "us-east-2 outage postmortem", "relevant": "doc_ticket_4471", "exact": True},
]

# --- Resolve name-variant corpus ---------------------------------------------
# Canonical company entities are ingested first (entity_type "company",
# resolution_keys = [name], normalized as lowercase + collapsed whitespace).
# Then each variant is looked up via `resolve`; a HIT means it maps to the
# canonical entity's id. Today only case/whitespace variants can hit — typos,
# abbreviations, and Inc/Corp/Corporation suffix differences MISS.

CANONICAL_COMPANIES = [
    "Acme Corporation",
    "Globex Inc",
    "Initech",
    "Umbrella Corp",
    "Stark Industries",
    "Wayne Enterprises",
    "Cyberdyne Systems",
    "Soylent Corp",
    "Tyrell Corporation",
    "Nakatomi Trading",
]

# (variant, canonical). `kind` documents why we expect it to hit or miss today.
VARIANT_PAIRS = [
    # case / whitespace — normalize handles these -> HIT today.
    {"variant": "acme corporation", "canonical": "Acme Corporation", "kind": "case"},
    {"variant": "  Globex   Inc ", "canonical": "Globex Inc", "kind": "whitespace"},
    {"variant": "STARK INDUSTRIES", "canonical": "Stark Industries", "kind": "case"},
    # typos — normalize does NOT correct -> MISS today.
    {"variant": "Acme Corporaton", "canonical": "Acme Corporation", "kind": "typo"},
    {"variant": "Initek", "canonical": "Initech", "kind": "typo"},
    {"variant": "Cyberdyne Sytems", "canonical": "Cyberdyne Systems", "kind": "typo"},
    # abbreviation / legal-suffix differences -> MISS today.
    {"variant": "Globex Incorporated", "canonical": "Globex Inc", "kind": "suffix"},
    {"variant": "Umbrella Corporation", "canonical": "Umbrella Corp", "kind": "suffix"},
    {"variant": "Wayne Enterprises Inc", "canonical": "Wayne Enterprises", "kind": "suffix"},
    {"variant": "Tyrell Corp", "canonical": "Tyrell Corporation", "kind": "suffix"},
]

# --- Duplicate / fragmentation scenario --------------------------------------
# Ingest company mentions where the SAME logical entity appears under variant
# spellings. Naive exact-match-after-normalize resolution mints a separate entity
# per distinct normalized key, fragmenting N logical entities into >N stored ones.
#
# Each inner list is one logical company's set of mentions. Case/whitespace-only
# variants collapse to one stored entity; typo/suffix variants fragment into new
# ones. LOGICAL_ENTITIES is the ground-truth count of distinct real companies.
DUPLICATE_MENTIONS = [
    # 1 logical -> collapses to 2 stored (case dup collapses; "Ind" fragments).
    ["Vandelay Industries", "vandelay industries", "Vandelay Ind"],
    # 1 logical -> 3 stored (all three normalize differently).
    ["Pied Piper", "Pied Piper Inc", "Pied Piper Incorporated"],
    # 1 logical -> 1 stored (all normalize to the same key).
    ["Hooli", "HOOLI", "  Hooli  "],
]
LOGICAL_ENTITIES = len(DUPLICATE_MENTIONS)  # 3 distinct real companies


# --- Component-library corpus (components P5) --------------------------------
# Capability CARDS across three synthetic projects — the searchable surface of the component
# library. One capability (Hybrid document search) has TWO implementations (aspen + basecamp),
# and two pairs are deliberately CONFUSABLE (next-best-action vs churn scoring; Genie connection
# vs Salesforce sync) so the metric measures discrimination, not just recall on distinct topics.
# Each card is a single chunk (< 1100 chars). Do NOT tune cards to flatter retrieval.

COMPONENT_CARDS = [
    ("component-card--hybrid-document-search--aspen",
     "CAPABILITY CARD: Hybrid document search — Aspen implementation\n"
     "WHAT IT DOES: Serves search over ingested documents by fusing a vector kNN ranking with "
     "a keyword BM25 ranking using reciprocal rank fusion, so paraphrases and exact codenames "
     "both retrieve well.\n"
     "INTERFACE: search(query, top_k) -> ranked passages; FastAPI route /search.\n"
     "DEPENDENCIES: model2vec embeddings, SQLite FTS5.\n"
     "GOTCHAS: rank-fusion tie-breaking must be deterministic or results flap between runs."),
    ("component-card--hybrid-document-search--basecamp",
     "CAPABILITY CARD: Hybrid document search — Basecamp implementation\n"
     "WHAT IT DOES: Fuses dense vector retrieval with lexical keyword matching for project "
     "documents; the TypeScript port of the same rank-fusion search idea.\n"
     "INTERFACE: searchDocs(query, k) in lib/search.ts; Next.js API route.\n"
     "DEPENDENCIES: pgvector, Postgres tsvector.\n"
     "GOTCHAS: tsvector stemming differs from the embedder's tokenization; normalize first."),
    ("component-card--next-best-action-on-churn--basecamp",
     "CAPABILITY CARD: Next-best-action on churn — Basecamp implementation\n"
     "WHAT IT DOES: Recommends the next best action a rep should take for an account showing "
     "churn or whitespace signals — pairing each risk driver with a playbook intervention and "
     "ranking interventions by expected retention lift.\n"
     "INTERFACE: nextBestAction(accountId) -> ranked actions with reasons.\n"
     "DEPENDENCIES: churn signal feed, playbook table.\n"
     "GOTCHAS: actions must be suppressed after a rep dismisses them twice."),
    ("component-card--churn-scoring-model--cedar",
     "CAPABILITY CARD: Churn scoring model — Cedar implementation\n"
     "WHAT IT DOES: Scores each customer's likelihood to churn from usage decay, support "
     "ticket sentiment, and billing events; outputs a calibrated 0-1 risk score nightly. "
     "Scoring only — it recommends no actions.\n"
     "INTERFACE: score_customers() batch job -> churn_scores table.\n"
     "DEPENDENCIES: feature store, scikit-learn.\n"
     "GOTCHAS: recalibrate quarterly; drift makes the score optimistic."),
    ("component-card--databricks-genie-connection--aspen",
     "CAPABILITY CARD: Databricks Genie connection — Aspen implementation\n"
     "WHAT IT DOES: Wires the app to a Databricks Genie space: authenticates, opens a "
     "conversation, posts natural-language questions, and polls for the SQL-backed answer.\n"
     "INTERFACE: GenieClient.ask(question) -> answer rows; token via env.\n"
     "DEPENDENCIES: Databricks workspace token, Genie space id.\n"
     "GOTCHAS: poll with backoff — Genie answers arrive asynchronously."),
    ("component-card--salesforce-sync--cedar",
     "CAPABILITY CARD: Salesforce sync — Cedar implementation\n"
     "WHAT IT DOES: Two-way syncs accounts and opportunities between the app database and "
     "Salesforce, with field-level conflict resolution and an idempotent upsert loop.\n"
     "INTERFACE: sync_accounts() / sync_opportunities() cron jobs.\n"
     "DEPENDENCIES: simple-salesforce, external id fields.\n"
     "GOTCHAS: Salesforce API limits — batch and respect Retry-After."),
    ("component-card--session-export-pipeline--cedar",
     "CAPABILITY CARD: Session export pipeline — Cedar implementation\n"
     "WHAT IT DOES: Exports user sessions to Parquet on a schedule, partitions by day, and "
     "publishes a manifest so downstream analytics can consume increments.\n"
     "INTERFACE: export_sessions(since) CLI + nightly job.\n"
     "DEPENDENCIES: pyarrow, object storage bucket.\n"
     "GOTCHAS: late-arriving events need a two-day repair window."),
    ("component-card--magic-link-auth--basecamp",
     "CAPABILITY CARD: Magic-link auth — Basecamp implementation\n"
     "WHAT IT DOES: Passwordless login: emails a single-use signed link, verifies it, and "
     "establishes the session; includes token expiry and replay protection.\n"
     "INTERFACE: requestLink(email), verifyToken(token) -> session.\n"
     "DEPENDENCIES: signed-token secret, email sender.\n"
     "GOTCHAS: corporate mail scanners consume single-use links — allow one re-request."),
]

# Pull-in-shaped queries. `relevant` is the card doc_id; `exact` marks queries whose surface
# terms (project or product names) should let lexical matching contribute.
COMPONENT_QUERIES = [
    {"query": "the search functionality I built on the aspen project",
     "relevant": "component-card--hybrid-document-search--aspen", "exact": True},
    {"query": "hybrid search in basecamp",
     "relevant": "component-card--hybrid-document-search--basecamp", "exact": True},
    {"query": "pull in the databricks genie connection pattern",
     "relevant": "component-card--databricks-genie-connection--aspen", "exact": True},
    {"query": "sync accounts with salesforce",
     "relevant": "component-card--salesforce-sync--cedar", "exact": True},
    {"query": "next best action recommendations for at-risk accounts",
     "relevant": "component-card--next-best-action-on-churn--basecamp", "exact": False},
    {"query": "predict which customers are likely to churn",
     "relevant": "component-card--churn-scoring-model--cedar", "exact": False},
    {"query": "passwordless email login links",
     "relevant": "component-card--magic-link-auth--basecamp", "exact": False},
    {"query": "scheduled export of sessions to parquet files",
     "relevant": "component-card--session-export-pipeline--cedar", "exact": False},
]

# --- Capability resolve variants (default topology: capability keyed [name]) -------------
# The forms a user actually types when asking to pull a capability in. Shorthand variants are
# where exact-match-after-normalize misses and the near-match candidates must carry the hit.
CANONICAL_CAPABILITIES = [
    "Hybrid document search",
    "Next-best-action on churn",
    "Databricks Genie connection",
    "Session export pipeline",
    "Magic-link auth",
]

CAPABILITY_VARIANTS = [
    {"variant": "hybrid document search", "canonical": "Hybrid document search", "kind": "case"},
    {"variant": "Hybrid search", "canonical": "Hybrid document search", "kind": "shorthand"},
    {"variant": "next best action on churn", "canonical": "Next-best-action on churn",
     "kind": "punctuation"},
    {"variant": "Genie connection", "canonical": "Databricks Genie connection",
     "kind": "shorthand"},
    {"variant": "Databricks Genie connector", "canonical": "Databricks Genie connection",
     "kind": "suffix"},
    {"variant": "session export", "canonical": "Session export pipeline", "kind": "shorthand"},
    {"variant": "magic link authentication", "canonical": "Magic-link auth", "kind": "suffix"},
]


# =============================================================================
# Tokens-to-answer benchmark fixture (W1-2)
# =============================================================================
# Consumed by tests/eval/tokens_to_answer.py. The workspace this benchmark measures is a
# realistic MIXED memory, not a bag of same-sized snippets, because the mix is what decides
# the answer:
#
#   * 13 SHORT topic documents  (DOCUMENTS, reused)        -- one chunk each
#   *  8 capability CARDS       (COMPONENT_CARDS, reused)  -- one chunk each
#   *  4 LONG documents         (TTA_LONG_DOCUMENTS)       -- runbook / ADR / session
#                                                             transcript / incident review;
#                                                             several chunks each
#   *  4 short project NOTES    (TTA_NOTE_DOCUMENTS)       -- carry the people/project/org facts
#   *  a small GRAPH            (TTA_GRAPH_EVENTS)         -- the same facts as entities + edges
#
# HONESTY RULES for this fixture (the benchmark is worthless if it is tuned):
#   1. Every question's answer is derivable from the DOCUMENT TEXT alone. The graph never holds
#      a fact the documents do not, so the naive "just read the files" arms are never rigged to
#      fail — they only ever pay more.
#   2. Long documents are here because real captured memory (session transcripts, runbooks,
#      reviews) IS long, not to inflate the baseline. Short-document questions are kept in the
#      set precisely so the cases where retrieval does NOT help still show up in the numbers.
#   3. Do not edit an answer key or a document to make an arm look better. Re-measure instead.

# --- Long documents (multi-chunk; each answer lives in ONE section) ----------------------
TTA_LONG_DOCUMENTS = [
    ("doc_runbook_ledger_cutover",
     "RUNBOOK: Bluefin ledger cutover\n\n"
     "SCOPE. This runbook covers the production cutover of the legacy billing platform onto the "
     "event-sourced ledger. It is owned by the payments on-call rotation and must be rehearsed in "
     "staging before every attempt.\n\n"
     "PRECONDITIONS. The staging rehearsal must have completed within the last seven days. All "
     "ledger shards must report a replication lag under two seconds. Finance must have signed off "
     "on the reconciliation report from the previous close. Do not begin a cutover on a Friday or "
     "during a month-end close.\n\n"
     "FREEZE WINDOW. Writes to the legacy billing tables are frozen for a maximum of 45 minutes. "
     "The freeze is applied by flipping the billing_writes feature flag to off in the control "
     "plane; it is not a database-level lock, so long-running batch jobs must be drained first. If "
     "the freeze exceeds 45 minutes, abort and roll back rather than extending it — downstream "
     "invoicing retries give up after an hour.\n\n"
     "STEPS. 1) Drain the batch queue and confirm zero in-flight invoice jobs. 2) Flip "
     "billing_writes to off. 3) Snapshot the legacy tables; the snapshot label is printed by the "
     "tool and must be recorded in the incident channel. 4) Run the projector backfill until the "
     "watermark matches the last legacy event id. 5) Verify the reconciliation totals match to the "
     "cent. 6) Flip ledger_reads to on. 7) Flip billing_writes back on, now pointed at the "
     "ledger.\n\n"
     "ROLLBACK. If reconciliation does not match, or the freeze window is about to expire, roll "
     "back with ledgerctl rollback --to snapshot-7. That restores the legacy tables from the "
     "labelled snapshot and repoints reads. Rollback is safe to run more than once and takes about "
     "four minutes.\n\n"
     "AFTERCARE. Watch the invoice error rate for two hours. File a cutover report even on "
     "success; finance uses it for the audit trail."),
    ("doc_adr_event_log",
     "ADR 014: choosing the storage substrate for the event log\n\n"
     "STATUS. Accepted.\n\n"
     "CONTEXT. The Bluefin ledger is event-sourced: the append-only event log is the source of "
     "truth and every other table is a rebuildable projection. We needed a storage substrate that "
     "guarantees ordered durable appends, supports point-in-time replay, and can be operated by a "
     "team of four without a dedicated infrastructure engineer.\n\n"
     "OPTIONS CONSIDERED. (a) Apache Kafka with log compaction. (b) An append-only Postgres table "
     "partitioned by month. (c) An object-store log of immutable segment files with a manifest.\n\n"
     "DECISION. We chose an append-only Postgres table partitioned by month. Ordering comes from a "
     "monotonic event_id sequence; replay reads partitions in event_id order.\n\n"
     "RATIONALE. Kafka was rejected because of operational cost: it would have added a second "
     "stateful system, its own upgrade cadence, and a broker on-call burden a four-person team "
     "cannot absorb. The object-store option was rejected because point-in-time replay needed a "
     "bespoke index we would have had to build and maintain ourselves. Postgres partitioning gives "
     "ordered appends, cheap retention drops, and backup tooling we already run.\n\n"
     "CONSEQUENCES. Write throughput is capped at roughly twelve thousand events per second on the "
     "current instance class, about forty times the observed peak. Partition maintenance runs "
     "monthly and must not be skipped. If throughput ever becomes the binding constraint, revisit "
     "option (a); nothing in the projector assumes Postgres beyond the ordering guarantee."),
    ("doc_session_aspen_onboarding",
     "SESSION TRANSCRIPT — Project Aspen onboarding walkthrough\n\n"
     "[Tom Okafor] Welcome aboard. I will walk you through how Aspen is put together, and then we "
     "will get your local environment up.\n\n"
     "[New engineer] Sounds good. Where does the data come from?\n\n"
     "[Tom Okafor] Two places. Product events land in the warehouse hourly, and the CRM export "
     "lands nightly. The warehouse is the system of record for anything analytical; the CRM is "
     "authoritative for account ownership only.\n\n"
     "[New engineer] And the staging environment?\n\n"
     "[Tom Okafor] Staging runs against a seeded subset. The staging seed dataset is refreshed "
     "every 14 days from a scrubbed production snapshot, so if you see stale accounts that is why. "
     "Do not file a bug for it.\n\n"
     "[New engineer] What about the search layer?\n\n"
     "[Tom Okafor] Aspen search fuses a vector ranking with a keyword ranking. The thing that "
     "bites people is tie-breaking: if two candidates land on the same fused score you must break "
     "the tie deterministically, or results flap between runs and your tests go flaky.\n\n"
     "[New engineer] Any conventions before I open a pull request?\n\n"
     "[Tom Okafor] Three. Every migration gets a rollback path, no exceptions. Feature flags "
     "default to off and are deleted within two releases of full rollout. And we do not add heavy "
     "dependencies to the default install path — if it needs a GPU or pulls in a deep learning "
     "framework, it goes behind an optional extra.\n\n"
     "[New engineer] How do I get paged?\n\n"
     "[Tom Okafor] You do not, for the first month. I am the site reliability engineer on call for "
     "Project Aspen; shadow me for four weeks, then you join the rotation. Escalation goes to the "
     "platform team after fifteen minutes with no acknowledgement.\n\n"
     "[New engineer] Last one — where do I find the architecture decisions?\n\n"
     "[Tom Okafor] The ADR directory in the repo, numbered. Read 014 first, it explains why the "
     "ledger is event-sourced. Everything else builds on it."),
    ("doc_incident_review_march",
     "INCIDENT REVIEW — 3 March, us-east-2 billing outage\n\n"
     "SUMMARY. Between 09:14 and 11:02 UTC the billing API returned elevated 5xx errors in "
     "us-east-2. Invoice generation was delayed for roughly two hours; no invoices were lost or "
     "duplicated.\n\n"
     "TIMELINE. 09:14 a routine deploy shipped a health-check path change to the load balancer "
     "configuration. 09:19 the load balancer began failing health checks against otherwise healthy "
     "billing pods and pulled them out of rotation. 09:31 the first customer report arrived. 09:40 "
     "on-call acknowledged and opened the incident channel. 10:05 the change was identified by "
     "diffing the deploy against the previous configuration. 10:22 the configuration was reverted. "
     "11:02 error rates returned to baseline and the incident was closed.\n\n"
     "IMPACT. Roughly nine thousand invoice generations were delayed. Error budget burn for the "
     "quarter was 38 percent from this incident alone, which puts the service into a change-freeze "
     "posture until the next quarter begins.\n\n"
     "ROOT CAUSE. The health-check path was changed in the load balancer configuration without a "
     "corresponding change in the application. Staging did not catch it because staging uses a "
     "different load balancer class that tolerates a missing path.\n\n"
     "WHAT WENT WELL. The revert was clean and the incident channel had a clear single owner.\n\n"
     "WHAT DID NOT. Detection took seventeen minutes and came from a customer rather than from "
     "monitoring. There was no synthetic probe on the billing health-check path.\n\n"
     "ACTIONS. Add a synthetic probe on the health-check path. Make staging use the same load "
     "balancer class as production. Ownership of the billing health-check monitors moved to the "
     "platform team, effective immediately."),
]

# --- Short project notes (the people/project/org facts, in prose) -----------------------
TTA_NOTE_DOCUMENTS = [
    ("note_bluefin_kickoff",
     "Project Bluefin kickoff notes. Dana Reyes is the tech lead and owns the migration plan. "
     "Marcus Villalobos joined as the data engineer responsible for the ledger schema. First "
     "milestone is a staging rehearsal of the cutover."),
    ("note_ridgeline_portfolio",
     "Ridgeline Analytics portfolio review. Ridgeline Analytics owns Project Bluefin and Project "
     "Aspen. Project Cedar sits with Northwind Labs and is not in this review."),
    ("note_bluefin_review",
     "Architecture review write-up. Priya Raghavan, a staff engineer at Northwind Labs, ran the "
     "external review of Project Bluefin and signed off on the event-sourced design."),
    ("note_cedar_status",
     "Project Cedar status. Cedar is paused this quarter pending a budget decision by Northwind "
     "Labs. No engineers are currently assigned."),
]

# Document -> graph entity links (MENTIONS edges). These are what let the retrieval arm walk
# from a retrieved passage into the graph, exactly as ingest-time links do in real use.
TTA_DOCUMENT_LINKS = {
    "note_bluefin_kickoff": [
        {"entity_type": "project", "entity_key": "Project Bluefin"},
        {"entity_type": "person", "entity_key": "Dana Reyes"},
        {"entity_type": "person", "entity_key": "Marcus Villalobos"}],
    "note_ridgeline_portfolio": [
        {"entity_type": "organization", "entity_key": "Ridgeline Analytics"},
        {"entity_type": "organization", "entity_key": "Northwind Labs"},
        {"entity_type": "project", "entity_key": "Project Bluefin"},
        {"entity_type": "project", "entity_key": "Project Aspen"},
        {"entity_type": "project", "entity_key": "Project Cedar"}],
    "note_bluefin_review": [
        {"entity_type": "person", "entity_key": "Priya Raghavan"},
        {"entity_type": "organization", "entity_key": "Northwind Labs"},
        {"entity_type": "project", "entity_key": "Project Bluefin"}],
    "note_cedar_status": [
        {"entity_type": "project", "entity_key": "Project Cedar"},
        {"entity_type": "organization", "entity_key": "Northwind Labs"}],
    "doc_runbook_ledger_cutover": [
        {"entity_type": "project", "entity_key": "Project Bluefin"}],
    "doc_adr_event_log": [
        {"entity_type": "project", "entity_key": "Project Bluefin"},
        {"entity_type": "topic", "entity_key": "Event sourcing"}],
    "doc_session_aspen_onboarding": [
        {"entity_type": "project", "entity_key": "Project Aspen"},
        {"entity_type": "person", "entity_key": "Tom Okafor"}],
    "doc_incident_review_march": [
        {"entity_type": "project", "entity_key": "Project Bluefin"}],
}

# --- The graph (same facts as the notes/transcript, as entities + edges) -----------------
# Entity types and relationship keys come from canongraph/default_topology.yaml.
TTA_ENTITIES = [
    ("person", "Dana Reyes", {"name": "Dana Reyes", "role": "tech lead"}),
    ("person", "Marcus Villalobos", {"name": "Marcus Villalobos", "role": "data engineer"}),
    ("person", "Priya Raghavan", {"name": "Priya Raghavan", "role": "staff engineer"}),
    ("person", "Tom Okafor", {"name": "Tom Okafor", "role": "site reliability engineer"}),
    ("project", "Project Bluefin", {"name": "Project Bluefin", "status": "in flight"}),
    ("project", "Project Aspen", {"name": "Project Aspen", "status": "shipped"}),
    ("project", "Project Cedar", {"name": "Project Cedar", "status": "paused"}),
    ("organization", "Ridgeline Analytics", {"name": "Ridgeline Analytics", "kind": "company"}),
    ("organization", "Northwind Labs", {"name": "Northwind Labs", "kind": "company"}),
    ("topic", "Event sourcing", {"name": "Event sourcing"}),
]

TTA_RELATIONSHIPS = [
    ("works_on", "person", "Dana Reyes", "project", "Project Bluefin"),
    ("works_on", "person", "Marcus Villalobos", "project", "Project Bluefin"),
    ("works_on", "person", "Priya Raghavan", "project", "Project Bluefin"),
    ("works_on", "person", "Tom Okafor", "project", "Project Aspen"),
    ("owned_by", "project", "Project Bluefin", "organization", "Ridgeline Analytics"),
    ("owned_by", "project", "Project Aspen", "organization", "Ridgeline Analytics"),
    ("owned_by", "project", "Project Cedar", "organization", "Northwind Labs"),
    ("member_of", "person", "Dana Reyes", "organization", "Ridgeline Analytics"),
    ("member_of", "person", "Marcus Villalobos", "organization", "Ridgeline Analytics"),
    ("member_of", "person", "Priya Raghavan", "organization", "Northwind Labs"),
    ("member_of", "person", "Tom Okafor", "organization", "Ridgeline Analytics"),
    ("about", "project", "Project Bluefin", "topic", "Event sourcing"),
]


def tta_documents():
    """The benchmark workspace as an ordered list of ``(doc_id, text, links)``.

    Order is fixed (short topic docs, capability cards, long docs, notes) so the naive arms —
    which read documents in corpus order on a tie — are deterministic."""
    out = []
    for doc_id, text in list(DOCUMENTS) + list(COMPONENT_CARDS) + \
            list(TTA_LONG_DOCUMENTS) + list(TTA_NOTE_DOCUMENTS):
        out.append((doc_id, text, TTA_DOCUMENT_LINKS.get(doc_id, [])))
    return out


def tta_graph_events():
    """Entity events first, then relationship events (endpoints must exist when edges land)."""
    events = [{"kind": "entity", "entity_type": etype, "entity_key": key,
               "payload": {"properties": props}}
              for etype, key, props in TTA_ENTITIES]
    events += [{"kind": "relationship",
                "payload": {"rel_key": rel_key, "from_type": ft, "from_key": fk,
                            "to_type": tt, "to_key": tk}}
               for rel_key, ft, fk, tt, tk in TTA_RELATIONSHIPS]
    return events


# --- Questions ---------------------------------------------------------------------------
# `answer_keys` is the GROUNDING an answering model would need: every string must appear in the
# assembled context for that context to count as CORRECT. Keys are the whole chain, not just the
# final value — "Ridgeline Analytics" alone does not prove the context grounds "the org that owns
# the project Dana Reyes works on", so the chain's intermediate hops are keys too. Matching is
# case-insensitive over whitespace-collapsed text.
#
# `kind`:
#   short-doc  -- the answer sits in one single-chunk document (retrieval has little to win)
#   long-doc   -- the answer sits in one section of a multi-chunk document
#   multi-hop  -- the answer needs facts from more than one place, or a graph edge
TTA_QUESTIONS = [
    # --- short-doc -----------------------------------------------------------------------
    {"id": "espresso_shot_time", "kind": "short-doc",
     "question": "how long should a good espresso shot be pulled for",
     "answer_keys": ["espresso", "25 to 30 seconds"]},
    {"id": "acme_q3_revenue", "kind": "short-doc",
     "question": "what was Acme Corporation third quarter revenue",
     "answer_keys": ["Acme Corporation", "47.2 million"]},
    {"id": "change_request_cr8890", "kind": "short-doc",
     "question": "which change request was the us-east-2 outage postmortem filed under",
     "answer_keys": ["us-east-2", "CR-8890"]},
    {"id": "bluefin_owning_team", "kind": "short-doc",
     "question": "which team owns the Project Bluefin billing migration",
     "answer_keys": ["Bluefin", "payments team"]},
    {"id": "saturn_ring_material", "kind": "short-doc",
     "question": "what is Saturn's ring system made of",
     "answer_keys": ["Saturn", "ice particles", "rocky debris"]},
    {"id": "aspen_search_dependencies", "kind": "short-doc",
     "question": "what does the aspen hybrid document search implementation depend on",
     "answer_keys": ["Hybrid document search", "model2vec", "FTS5"]},
    {"id": "genie_polling", "kind": "short-doc",
     "question": "how should the databricks genie client wait for an answer",
     "answer_keys": ["Genie", "poll with backoff"]},
    {"id": "magic_link_gotcha", "kind": "short-doc",
     "question": "what breaks single-use magic login links for corporate users",
     "answer_keys": ["magic-link", "mail scanners"]},
    # --- long-doc ------------------------------------------------------------------------
    {"id": "cutover_freeze_window", "kind": "long-doc",
     "question": "how long may billing writes stay frozen during the ledger cutover",
     "answer_keys": ["freeze", "45 minutes"]},
    {"id": "cutover_rollback_command", "kind": "long-doc",
     "question": "what command rolls the ledger cutover back",
     "answer_keys": ["ledgerctl rollback --to snapshot-7"]},
    {"id": "adr_kafka_rejected", "kind": "long-doc",
     "question": "why was kafka rejected as the storage substrate for the event log",
     "answer_keys": ["Kafka", "operational cost"]},
    {"id": "adr_write_throughput", "kind": "long-doc",
     "question": "what write throughput ceiling does the event log design have",
     "answer_keys": ["twelve thousand events per second"]},
    {"id": "staging_seed_refresh", "kind": "long-doc",
     "question": "how often is the aspen staging seed dataset refreshed",
     "answer_keys": ["staging seed dataset", "14 days"]},
    {"id": "error_budget_burn", "kind": "long-doc",
     "question": "how much of the quarterly error budget did the march billing outage burn",
     "answer_keys": ["error budget", "38 percent"]},
    {"id": "healthcheck_monitor_owner", "kind": "long-doc",
     "question": "which team owns the billing health-check monitors after the march outage",
     "answer_keys": ["health-check monitors", "platform team"]},
    # --- multi-hop / graph ---------------------------------------------------------------
    {"id": "bluefin_team", "kind": "multi-hop",
     "question": "who works on Project Bluefin",
     "answer_keys": ["Project Bluefin", "Dana Reyes", "Marcus Villalobos", "Priya Raghavan"]},
    {"id": "dana_project_owner", "kind": "multi-hop",
     "question": "which organization owns the project Dana Reyes works on",
     "answer_keys": ["Dana Reyes", "Project Bluefin", "Ridgeline Analytics"]},
    {"id": "ridgeline_projects", "kind": "multi-hop",
     "question": "which projects does Ridgeline Analytics own",
     "answer_keys": ["Ridgeline Analytics", "Project Bluefin", "Project Aspen"]},
    {"id": "aspen_oncall", "kind": "multi-hop",
     "question": "who is the site reliability engineer on call for Project Aspen",
     "answer_keys": ["Project Aspen", "Tom Okafor"]},
    {"id": "priya_employer", "kind": "multi-hop",
     "question": "which organization is Priya Raghavan a member of",
     "answer_keys": ["Priya Raghavan", "Northwind Labs"]},
    {"id": "cedar_owner", "kind": "multi-hop",
     "question": "which organization owns Project Cedar",
     "answer_keys": ["Project Cedar", "Northwind Labs"]},
]


# --- Personal-name resolution (W4-14 part A; default topology, person opted into the fold) ----
# The "Last, First" duplicate class every CSV/CRM export produces. `reorder` variants are the
# ones the OPT-IN personal-name fold folds to the SAME identity key; the case/whitespace ones
# were already exact. Names span several scripts/shapes so the fold isn't tuned to ASCII.

CANONICAL_PEOPLE = [
    "John Smith",
    "Maria Garcia",
    "Priya Raghunathan",
    "Chen Wei",
    "Aisha Okonkwo",
    "Jean-Luc Moreau",
    "Sean O'Brien",
]

PERSON_VARIANTS = [
    {"variant": "Smith, John", "canonical": "John Smith", "kind": "reorder"},
    {"variant": "Garcia, Maria", "canonical": "Maria Garcia", "kind": "reorder"},
    {"variant": "Raghunathan, Priya", "canonical": "Priya Raghunathan", "kind": "reorder"},
    {"variant": "Wei, Chen", "canonical": "Chen Wei", "kind": "reorder"},
    {"variant": "Okonkwo,Aisha", "canonical": "Aisha Okonkwo", "kind": "reorder"},
    {"variant": "  Moreau ,  Jean-Luc ", "canonical": "Jean-Luc Moreau", "kind": "reorder"},
    {"variant": "O'BRIEN, SEAN", "canonical": "Sean O'Brien", "kind": "reorder"},
    {"variant": "john smith", "canonical": "John Smith", "kind": "case"},
]

# Organization names that CONTAIN a comma and must NEVER be reordered — the false-positive class
# that makes the fold opt-in per entity type. Ingested as `organization` (which does NOT opt in);
# each must stay its own entity, and its reversed spelling must resolve to nothing.
COMMA_ORGANIZATIONS = [
    "Acme, Inc.",
    "Smith, Jones & Co",
    "Hooli, LLC",
    "Vandelay, Industries and Partners",
]


# --- Confident-reuse decision set (the _RESOLVE_CONFIDENT_MIN gate) ---------------------------
# `resolve` returns is_new_suggested=False when the top near-match scores >= the confidence
# threshold — i.e. "reuse this existing entity rather than minting a new one". That decision has
# an ASYMMETRIC cost: a WRONG confident reuse points a fact at the wrong real-world thing, while
# a missed one merely leaves a duplicate that `merge` can still fold. So the metric is PRECISION
# of the confident suggestions, measured over queries that should reuse (POSITIVES: the variant
# pairs above) and queries that are genuinely new but LOOK similar (NEGATIVES, below).
#
# Each negative is a real, distinct entity whose name shares tokens/prefixes with a canonical.
CONFIDENT_REUSE_NEGATIVES = [
    {"query": "Vandelay Industries", "pool": "organization"},
    {"query": "Globex Systems", "pool": "organization"},
    {"query": "Initech Labs", "pool": "organization"},
    {"query": "Stark Ventures", "pool": "organization"},
    {"query": "Acme Holdings", "pool": "organization"},
    {"query": "Session import pipeline", "pool": "capability"},
    {"query": "Magic-link email sender", "pool": "capability"},
    {"query": "Jon Smith-Jones", "pool": "person"},
    {"query": "Wei Chen Lin", "pool": "person"},
    {"query": "Marion Garcia-Lopez", "pool": "person"},
]


# --- Relationship probes (Phase 3a: the graph arm) ---------------------------------------
# Questions answerable ONLY by following a graph edge. Each question names entity A; the answer
# sits in a passage about A's NEIGHBOUR B that never names A, and every such passage has a
# structurally identical DISTRACTOR about a sibling of B (another organization, another project).
# So the text arms cannot tell which sibling the question means — "headquartered" matches both
# headquarters notes equally — and only the edge (Project Aspen -owned_by-> Ridgeline Analytics)
# picks the right one. These documents carry NO `links`: the graph arm must find their entities by
# linking the chunk text itself, exactly as it must for an uploaded file.
#
# Seeded ON TOP OF the tokens-to-answer corpus and graph (tta_documents / tta_graph_events), whose
# edges they rely on. Kept out of TTA_* on purpose so the tokens-to-answer benchmark and its
# ratchets are untouched by this addition.
REL_DOCUMENTS = [
    ("rel_ridgeline_hq",
     "Ridgeline Analytics is headquartered in Denver, Colorado, in a converted rail depot near "
     "Union Station. The office hosts about ninety staff across analytics and platform roles."),
    ("rel_northwind_hq",
     "Northwind Labs is headquartered in Oslo, Norway, in a renovated harbour warehouse near "
     "Aker Brygge. The office hosts about sixty staff across research and platform roles."),
    ("rel_ridgeline_founding",
     "Ridgeline Analytics was founded in 2015 by Omar Haddad, a former logistics analyst, with "
     "seed money from two regional banks."),
    ("rel_northwind_founding",
     "Northwind Labs was founded in 2011 by Ingrid Solberg, a former university researcher, with "
     "a grant from a national research council."),
    ("rel_aspen_stack",
     "Project Aspen engineering notes: the codebase is written in Go and deployed as a single "
     "static binary. Its release train ships every two weeks under the codename Juniper."),
    ("rel_bluefin_stack",
     "Project Bluefin engineering notes: the codebase is written in Rust and deployed as a set of "
     "small services. Its release train ships every month under the codename Sunfish."),
    ("rel_cedar_stack",
     "Project Cedar engineering notes: the codebase is written in Kotlin and deployed on the "
     "shared JVM cluster. Its release train ships every quarter under the codename Larch."),
]

# (question, answer keys). Every key appears in exactly ONE document: the neighbour's.
REL_PROBES = [
    {"q": "where is the organization that owns Project Aspen headquartered", "keys": ["Denver"]},
    {"q": "where is the organization that owns Project Cedar headquartered", "keys": ["Oslo"]},
    {"q": "who founded the organization Priya Raghavan is a member of",
     "keys": ["Ingrid Solberg"]},
    {"q": "who founded the organization Tom Okafor is a member of", "keys": ["Omar Haddad"]},
    {"q": "what language is the codebase of the project Tom Okafor works on written in",
     "keys": ["written in Go"]},
    {"q": "what language is the codebase of the project Marcus Villalobos works on written in",
     "keys": ["written in Rust"]},
    {"q": "what is the release codename of the project Northwind Labs owns", "keys": ["Larch"]},
]


# --- Table questions (CG 2.1 Track B1) -----------------------------------------
# Numeric / aggregate questions answered from tables that STAY tables (canongraph/tabular):
# the answer is computed by SQLite over the extracted table, never by a model, and every result
# row cites its cells. Files are written to disk and ingested through `ingest_file`, the path a
# dropped spreadsheet takes. `expect` is the first result row's values (numbers compared with a
# tolerance); `cites` is a raw cell value that must appear among that row's citations.

TABLE_CSV = ("revenue.csv",
             "Customer,Segment,Region,ARR\n"
             "Meridian Freight,Enterprise,EMEA,\"$1,450,000\"\n"
             "Tidewater Logistics,Enterprise,NA,\"$1,120,000\"\n"
             "Northgate Distribution,Mid-market,NA,\"$640,000\"\n"
             "Cortland Freight,Mid-market,EMEA,\"$410,000\"\n"
             "Bluewater Imports,SMB,EMEA,\"$95,000\"\n"
             "Keel & Co,SMB,NA,\"$72,000\"\n")

# (sheet, header, rows) for one workbook, `metrics.xlsx`.
TABLE_XLSX = ("metrics.xlsx", [
    ("Churn", ["Month", "Churn %", "New logos", "Lost logos"],
     [("2026-01", 1.8, 4, 1), ("2026-02", 2.6, 3, 2), ("2026-03", 4.1, 5, 4),
      ("2026-04", 2.2, 6, 2), ("2026-05", 1.5, 4, 1), ("2026-06", 3.3, 2, 3)]),
])

TABLE_QUESTIONS = [
    {"q": "total ARR by segment", "expect": ["Enterprise", 2570000], "cites": "$1,450,000"},
    {"q": "which month had the highest churn", "expect": ["2026-03", 4.1], "cites": "4.1"},
    {"q": "which month had the lowest churn", "expect": ["2026-05", 1.5], "cites": "1.5"},
    {"q": "average ARR for Enterprise", "expect": [1285000], "cites": "$1,120,000"},
    {"q": "how many customers are in EMEA", "expect": [3], "cites": "EMEA"},
    {"q": "total new logos", "expect": [24], "cites": "6"},
    {"q": "total ARR by region", "expect": ["EMEA", 1955000], "cites": "$410,000"},
]
