"""Document families (cg36, Stage B "fix the source"): versions, copies and repeated exports of one
document.

  names    a file name read as (core title, version markers, period labels)
  detect   pure grouping: names, content overlap and workbook shapes → families, members ordered
  events   `family_override`: a person's "these are not versions" / "these are versions" and undo
  fold     the families in force, folded from the log (detection + overrides), cached
  service  the read surfaces (Library stacks, summary), the verbs, and the hooks the conflicts
           engine, the autonomy review, corroboration and ended relationships call

THE RULE. The latest member supplies the CURRENT facts. A value an older member states that the
latest contradicts is dated history ("changed over time", basis `newer_version`), not a conflict.
A fact both state corroborates, but the members are one SOURCE (they are copies), never two
independent ones. A relationship only older members state is shown as history "as of" the older
member, not as current.
"""
