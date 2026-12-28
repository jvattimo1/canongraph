# Contributors

CanonGraph is better because of the people who've contributed to it. Thank you. 🙏

If you've contributed and aren't listed (or want your name/link shown differently), open a PR
against this file — we'll fix it right away.

## Core

- **[@jvattimo1](https://github.com/jvattimo1)** — creator and maintainer.

## Community contributions

- **[@samjatkinson1](https://github.com/samjatkinson1)** — **automated pruning** (memory hygiene):
  reversible demote/promote markers and the gated, archive-first hard-tier purge, across the CLI,
  MCP, and REST surfaces. *(PR #5)*
- **[@samjatkinson1](https://github.com/samjatkinson1)** — **nice names**: nodes always display
  plain-language names — a shared display-name policy, advisory name-warnings on the write path,
  extractive session-document titles, and a `canongraph name-audit` for existing data. *(PR #12)*
- **[@samjatkinson1](https://github.com/samjatkinson1)** — **reusable component library**:
  componentize a codebase into capability/implementation nodes, a `get_document` read tool, and the
  `componentize` / `reuse` / `component-audit` skills plus a component-retrieval eval. *(PR #13)*
- **[@mistakeknot](https://github.com/mistakeknot)** — **pluggable custom embedder** injection via
  the `CG_EMBEDDER='pkg.module:attr'` spec, so a deployment can reuse its existing embedding
  infrastructure. *(PR #1)*

---

*A note on how contributions land:* to keep the published history clean and to strip private
working notes, releases are assembled via a squashed sync — so an individual contributor's commits
may not appear as separate commits on the public `main`. That's a packaging choice, **not** a
reflection of authorship. Contributors' work is credited here by name, and we add
`Co-authored-by:` trailers so GitHub attributes the contribution. Your work is seen and
appreciated.
