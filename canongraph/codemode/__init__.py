"""Code Mode (cg54): run a short JavaScript program against the memory's read API, in a sandbox.

* `registry` — the ONE table of read verbs: MCP registration (lean / full), script bindings and the
  generated TypeScript declarations all come from it.
* `dts` — the `.d.ts` text embedded in `run_script`'s description.
* `sandbox` — the parent side: a killable QuickJS worker process, the binding dispatch loop, limits.
* `worker` — the child side (QuickJS; nothing but JSON text crosses the boundary).
* `citations` — compact citations harvested from every binding result.

Design: .superpowers/sdd/codemode-design.md (local note) and docs in the module docstrings.
"""
