"""Tables that stay tables (CanonGraph 2.1, Track B1).

A spreadsheet, a CSV or a clean PDF table is not prose. Flattening it to `a | b | c` lines made a
question like "total ARR by segment" answerable only by a model doing arithmetic on text — the one
thing a model must never be trusted to do. So a table now travels as ITSELF:

  extract.py   the extractor side: a `RawTable` per detected table (header, rows, and where every
               cell sits — sheet/page, source row + column, character span in the document text)
  model.py     RawTable -> the `table_extracted` event payload: typed columns, typed rows,
               per-cell provenance. Pure and deterministic, so replay never re-parses a file.
  project.py   the event -> SQLite: one `xt_<name>` table per table, compact cell provenance, and the
               `table_catalog`, all in the memory's log DB; rebuilt from the log on replay and
               purged with the document on redaction.
  sql.py       the SAFE query path: SELECT-only over xt_* tables, enforced by SQLite's own
               authorizer on a read-only connection, bounded in rows and VM steps, with per-row
               cell citations recovered by lineage.
  nlq.py       question -> SQL, deterministically (the local model may help, never compute).
  graph.py     each table as a `dataset` node linked to the entities its cells name.
"""
