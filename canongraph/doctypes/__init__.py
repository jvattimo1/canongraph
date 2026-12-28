"""Document typing (cg36, Stage B "fix the source"): what kind of document is this, and how should
it be read for the graph?

  classify   deterministic type from the file name, the opening text and the table shapes
  profiles   the extraction route per type (search-only, tables first, a narrower set of kinds …)
  events     `document_typed`: a person's correction (or revert), and the optional model fallback
  fold       the type in force per document, folded from the log (correction > model > classifier)
  service    the read annotations (Library rows), the distribution, the correction verb

Deterministic and replayable: the classifier reads only what the log holds; the model fallback,
when used, is recorded as an event and never called on replay.
"""
