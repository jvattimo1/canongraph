"""The release gate's stage implementations (driven by scripts/release_gate.py).

Every module here is also runnable on its own (`python scripts/gate/<stage>.py --help`) and
writes its checks to a JSON result file the orchestrator folds into the report. `common` is
standard-library only, so the engine-facing stages are CLIENTS of whatever engine they are
pointed at (the frozen binary or the source tree) and never import the engine they test.
"""
