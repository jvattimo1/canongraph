"""cg68 — the templates library: how the person works (decks, memos, models, house style), kept
beside — never inside — their memories.

    store       the per-user store under the CanonGraph home (files + index.json, metadata)
    structure   deterministic structure reading per format (no model): layouts, headings, cells
    fill        the deterministic fill engine: template + fill spec -> a real output file
    outputs     the `output_built` event: what was built, from which template, with which sources,
                and the stale-output check ("deck X is stale: its sources changed")
    service     the actions behind `manage(action="template_*")`, the CLI and `read(@template:)`
    samples     three fictional sample templates (deck, memo, summary model)
"""
