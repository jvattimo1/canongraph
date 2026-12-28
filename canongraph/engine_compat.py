"""The engine's compatibility level — how the desktop app tells ANOTHER canongraph engine on this
Mac apart from its own without running it.

Claude Code's plugin starts whatever `canongraph` its PATH resolves to. That can be an old
`uv tool install` from weeks ago, writing into the same memory files as the app. The package
VERSION does not tell the two apart (both said 2.1.0 while the app gained conflicts, accounts and
the 2.4 graph work), and neither does the log SCHEMA_VERSION (a feature can add event types or
change projections without a migration). So this integer exists: the app's Rust shell reads this
file's TEXT from the other engine's installed package (it never imports or executes it) and
compares it with the value baked into the app at build time
(desktop/src-tauri/build.rs → src/plugin_check.rs). An engine whose package has no such file
predates the marker and counts as level 0.

BUMP IT whenever an engine WITHOUT your change would misread, or write something wrong into, a
memory an engine WITH it has opened — new event types or payload fields replay depends on, a
projection an older engine would rebuild without, a new gate, a schema migration. Leave it alone
for pure additions an older engine can safely ignore.

Keep the assignment a plain integer literal on its own line: it is parsed as text.
"""

# 1 — the first marked level: the graph work, conflicts and the accounts gate. Any engine
#     without this file is older than all of them.
COMPAT_LEVEL = 1
