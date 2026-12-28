#!/usr/bin/env bash
# CanonGraph PRE-COMPACT CAPTURE NUDGE (Fable P3) — PreCompact hook shim.
#
# The single highest-leverage MOMENT for structured, in-session capture is right before context
# compacts: the model still holds full context and is about to lose the fine-grained detail (the
# compaction summary is lossy by design). This hook fires on PreCompact and injects a standing
# instruction, via `additionalContext`, to capture any durable-but-uncaptured facts through the
# canongraph capture skill (writing through the session's OWN running MCP server, in-process,
# lock-holding, projects immediately) before that detail is gone.
#
# Deliberately NOT a `canongraph digest` reprise (that's the SessionStart hook's job) — this is a
# small, single-purpose nudge, so it never opens the graph or shells out to `canongraph` at all.
#
# NON-INTRUSIVE by design: PreCompact is non-blocking, and this script ALWAYS exits 0 — it must
# never delay or wedge a compaction.
set -u

python3 - <<'EOF'
import json

context = (
    "Context is about to compact -- capture any durable, uncaptured facts from this session "
    "into memory now (canongraph capture skill), before they're lost."
)
print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": "PreCompact",
        "additionalContext": context,
    }
}))
EOF

exit 0
