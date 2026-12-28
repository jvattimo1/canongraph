"""The document layer in the graph's spine (Graph 2.0 A6): a node for every document, with what the
memory already knows about it, and the few edges that make it a node worth having.

  period    the period a document COVERS (a pure reading of its date, its title and its name)
  fold      the layer itself — nodes, `supersedes` and `covers` edges, series — DERIVED from the
            document dates (docdates), types (doctypes), families (families), the mention table and
            the observation / table-record tables; cached per store on what it reads
  service   the reads (a document's dossier block, the register filters, the graph view's edges)
  rank      the search hook: the latest family member and the document whose period matches the
            question's period come first among passages the ranker judged equally relevant

NO NEW EVENT AND NO NEW EXTRACTION. Everything is a pure function of the log and its projections,
so a full replay and an incremental apply agree, a person's correction (a document's date, type, or
a family split / join) moves the node at once, and redacting a document removes it.

  nodes     one per CURRENT document: type, as-of date, period covered, family id + version rank,
            series id + position, pages / sheets, how much it cites
  supersedes   newer family member -> the older version it replaces (versions only; copies are one
               document, not a replacement)
  covers       document -> the subject / business unit / product it is ABOUT (title, subject
               anchor, figures, or a dominant share of its passages)
  cites        observations and table records already name their document: exposed as counts on
               the node and per-subject on request, never stored twice

`CG_DOCLAYER=off` removes the layer (every read returns nothing, the search hook does nothing).
"""
