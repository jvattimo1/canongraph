"""Document dates (CG 2.6): one authoritative "as of" date per document.

  parse      date expressions -> a month interval + precision (day/month/quarter/half/year)
  meta       file metadata (PDF info dictionary, Office core properties) read from the bytes
  resolve    the deterministic resolution rules (which source wins, and why)
  events     the `document_dated` event kind (resolver output at ingest; a person's correction)
  fiscal     the memory's fiscal-year start (a person's `fiscal_year_set`, else inferred from what
             documents state, else January) — how "FY26" / "Q3 FY26" are read (cg27)
  fold       the date in force per document, folded from the log (legacy documents: computed)
  staleness  "older — may be out of date": far behind the newest documents about the same things
  rank       search/Ask recency as a TIE-BREAK among comparably relevant passages
  service    the read-surface annotations (documents, passages, facts, answers) + REST helpers

Everything here is deterministic over text and metadata the log already holds: no model, no
clock (a document is never dated against "today", and staleness is relative to the memory's own
newest documents, not to the calendar).
"""
