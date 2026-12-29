# Contributing to CanonGraph

> CanonGraph is open source under the MIT licence (see [LICENSE](LICENSE)). Contributions are
> welcome; by contributing you agree your work is released under the same licence.

New to the code? Start with the [developer guide](docs/DEVELOPER-GUIDE.md).

This guide covers local setup, the testing conventions the project relies on, and how to propose
changes. Agents: read [AGENTS.md](AGENTS.md) first. CanonGraph ships only as a free
desktop app (DMG); there is no PyPI package and no end-user `pip` or `uv tool` install.

## Development setup

```bash
git clone <this repository's URL>
cd canongraph
python3.13 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,onnx,pdf,docs,calls]"
```

You need a Mac with Apple silicon to run everything: the app, its sandbox and the audio and
text-reading tools are macOS only.

Python 3.13 is what CI tests and the app ships; `requires-python = ">=3.12,<3.14"` in
`pyproject.toml` is the supported range. The store is SQLite only, so the suite needs no external
services.

### Dependency locks

The shipped engine is built from the **hashed** `requirements-engine.lock`; CI installs
`requirements-lock.txt` (the same versions plus the `dev` extra, constrained by the engine lock).
Both are generated, never edited by hand. After changing dependencies in `pyproject.toml` or a
`requirements-*.in` file, run:

```bash
scripts/refresh_locks.sh        # keeps current versions; UPGRADE=1 or UPGRADE_PKG=name to upgrade
```

and commit the result. Do not run `uv pip compile` yourself: the script holds the exact options
(Python 3.13, universal, hashes) and the constraint between the two locks. Details and the release
gate's dependency audit: [docs/RELEASING.md](docs/RELEASING.md).

## Running the tests

```bash
pytest -q                       # the whole suite ; no external services
make release-gate-quick         # the gate's fast subset; the full gate is `make release-gate`
```

Run the files that cover your change while working. Desktop: `cd desktop/app && npm ci && npm test`;
Rust shell: `cd desktop/src-tauri && cargo test --locked`.

## Testing conventions

- **Conformance first.** The `LogStore` and `GraphStore` protocols each have a conformance suite (`tests/test_logstore_conformance.py`, `tests/test_graphstore_conformance.py`).
  New behavior on a store belongs in the conformance suite, not in a one-off test.
- Prefer a failing test first, then the implementation that makes it pass.

## Proposing changes

1. Branch off `main`.
2. Keep changes focused; one logical change per PR.
3. Make sure the tests you touched are green. CI runs the whole suite on macOS, split over ten machines.
4. Open a pull request describing what changed and why, with a test plan.
5. Sign off your commits (`git commit -s`) — see below.
6. For anything larger than a fix, open an issue first, so nobody builds something that will not be merged.

### Who can do what

- **Anyone** can open an issue, or a pull request from a fork.
- **The maintainer** (@jvattimo1) reviews every pull request, decides, merges, and makes the releases.
- **Write access** is by invitation, to people with several merged changes; `main` stays protected for them too.

### What happens to a pull request

1. For someone outside the project, the maintainer starts the checks by hand after reading the change. This keeps
   unknown code from running on its own.
2. Three checks must pass: the engine tests, the desktop app's tests, and the sign-off on every commit. GitHub's
   security scan must find no new serious problem.
3. The maintainer reviews it. New commits after an approval need a new review, and open review comments must be settled.
4. It is merged as one commit, and its branch is deleted.

Nobody pushes to `main` directly, the maintainer included. While there is one maintainer, they may merge their own
pull request without a second person's approval. Only the maintainer can create a release tag (`v*`).

A pull request is merged when the checks pass and the maintainer has approved it. Releases are built and signed on
the maintainer's Mac: no signing key or notarisation password is stored on GitHub.

## Sign-off (DCO)

Contributions are accepted under the [Developer Certificate of Origin](https://developercertificate.org/)
and released under the MIT licence. Sign off your commits (`git commit -s`) so provenance stays
explicit. Earlier contributions were made under Apache-2.0 and remain so; they are credited in
CONTRIBUTORS.md and the third-party notices. `git commit -s` appends:

```
Signed-off-by: Your Name <you@example.com>
```

## Configuration

Engine settings are environment variables with the `CG_` prefix (`.env.example` lists the common
ones); nothing needs configuring to run.

## Code style

Match the surrounding code: focused modules, clear interfaces, comments that explain *why* over
*what*. The engine is domain-blind: domain specifics live in topology YAML, never in engine code.
Never put real data (client, deal or project names, document text, personal names, e-mail
addresses, home-folder paths) in code, tests, docs or commit messages; invent examples.
