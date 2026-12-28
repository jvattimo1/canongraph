"""What is left of the curator (cg34): the shared pieces other passes use.

The background RUN (a scheduled headless agent working a review queue), its REST routes
(`/api/v1/curator*`) and its prompt were removed with the review screens (nothing waits for a
person any more, cg83). What stays is used by Reading, the linking pass, prose events, call
summaries, the table mapper, conflicts, health and the MCP credentials:

  queues   which pending item is a doubt and which is a question for the person
  store    machine-local settings, run records, the budget meter (curator.sqlite) — the linking
           pass still records its runs and spend here; `enabled` still switches the linking pass
           and the table mapper on
  tokens   a short-lived, MCP-only, writer-role, memory-pinned credential
  agents   is Claude Code / Codex installed and signed in; the argv of a headless one-shot call

Everything an agent decides goes through `review_decide` (autonomy/agent_review.py): recorded as
the agent's, undoable, audited. The graph-health report is canongraph/health.py.
"""
