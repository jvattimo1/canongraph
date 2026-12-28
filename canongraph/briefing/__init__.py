"""cg161 — the Briefing: the screen a project opens on (docs: the approved design, 30 Nov 2026).

  marker.py  a person's actions, stored with the project as `briefing_action` events: the
             caught-up marker and its undo, Later, client-question clicks
  build.py   the saved view's raw material from existing projections only (imports, the conflicts
             index that already exists, import progress), and `present`: the sections the page
             reads, applied at read time over the marker, Later and settled state
  view.py    the saved view: built in the background (never on a request, never while holding the
             store lock), single flight, at most every few minutes while the inputs move
  rest.py    GET /v1/briefing and the four POSTs
"""
