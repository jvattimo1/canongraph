> **Engineering notes, not legal advice.** Nothing here has been reviewed by a lawyer.

# legal/ — licensing, notices and policies

CanonGraph is open source under the MIT licence ([../LICENSE](../LICENSE)). This folder holds the
notices and records behind that.

## The licence history

| | Before | Now |
|---|---|---|
| Licence | Apache License 2.0 (up to 2.1.0, PyPI 0.2.0 and 0.3.0) | MIT |
| Distribution | Public repository and PyPI, then a closed-source app for a short period | Public repository; signed, notarised DMG from the Releases; no PyPI |
| Account | None, then required | None |

### What does NOT change

* **Apache-2.0 grants already made stay in force.** Anyone who received CanonGraph under Apache-2.0
  keeps the perpetual, irrevocable licence it gave them for that code. The historical text is in
  [APACHE-2.0-HISTORICAL.txt](APACHE-2.0-HISTORICAL.txt).
* **External contributions** were made under Apache-2.0 and are credited in
  [../NOTICE](../NOTICE), [../CONTRIBUTORS.md](../CONTRIBUTORS.md) and the third-party notices:
  * **@samjatkinson1**: automated pruning (PR #5), display-name policy / name audit (PR #12),
    reusable component library (PR #13)
  * **@mistakeknot**: pluggable custom embedder injection (PR #1)

  Apache-2.0 permits including their work in an MIT-licensed project provided attribution is kept
  (§4). Copyright in those contributions stays with the contributors.
* **Trademark.** The MIT licence covers the code, not the name "CanonGraph" or its logos.

## Files

| File | What it is |
|---|---|
| [PRIVACY.md](PRIVACY.md) | The privacy statement (plain language, tied to the code) |
| [NETWORK_INVENTORY.md](NETWORK_INVENTORY.md) | Every outbound network connection the app makes (or will, once in-flight branches land), with file references |
| [components.yaml](components.yaml) | Curated manifest of models, binaries, runtime, fonts — licence, source, pinned revision/sha256, verified on the HF hub / GitHub |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) / [.txt](THIRD_PARTY_NOTICES.txt) | GENERATED — every third-party component with licence texts and NOTICE files. The .txt ships in `CanonGraph.app/Contents/Resources/` and is shown in Settings → About |
| [license-texts/](license-texts/) | Licence texts for curated components and canonical SPDX texts |
| [APACHE-2.0-HISTORICAL.txt](APACHE-2.0-HISTORICAL.txt) | The Apache-2.0 licence the project used before, and what it still covers |

## Tooling

```sh
# the audit (exit 1 on a blocking licence); use the build venv's python, which has the frozen deps
~/Library/Caches/CanonGraph/build/buildvenv/bin/python scripts/licenses/audit.py [--verify-remote] [--json out.json]
# regenerate the notices (after a dependency, model or Cargo/npm lock change)
~/Library/Caches/CanonGraph/build/buildvenv/bin/python scripts/licenses/notices.py
```

* `desktop/build.sh` regenerates the notices and copies the .txt into the bundle when
  `CG_BUNDLE_NOTICES=1` (default for Developer-ID / DMG builds).
* The release gate (`scripts/release_gate.py`) fails if the audit finds a blocking licence
  (preflight) or the bundle's notices are missing or stale (package stage).

## Open items

1. **MS MARCO reranker** (bundled): weights Apache-2.0, trained on a dataset with non-commercial
   research terms.
2. **GLiNER2 ONNX** is a modified Apache-2.0 work (our conversion): the §4(b) change statement is in
   the notices.
3. **MPL-2.0 components** (certifi, tqdm; Rust: cssparser, selectors, dtoa-short, option-ext):
   shipped unmodified; notices carry licence + source location.
4. **PyInstaller bootloader** (GPL-2.0+ with the bootloader exception): the exception covers it.
