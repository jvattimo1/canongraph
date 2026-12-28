"""canongraph: generic, headless, config-driven context graph."""
import os as _os

# ⚠️ NO THIRD-PARTY TELEMETRY. onnxruntime 1.29 (macOS wheels) ships Microsoft's 1DS telemetry
# client: on first use it opens an offline event store
# (~/Library/Application Support/Microsoft/DeveloperTools/.onnxruntime/onnxruntime.db) and a worker
# thread that uploads to mobile.events.data.microsoft.com. That breaks the local-first promise
# ("the only network egress is a model download the user starts"), and it crashed the release
# gate: the uploader's HTTP response arrived on its own thread during interpreter shutdown and
# locked an already-destroyed mutex (SIGABRT, "recursive_mutex lock failed", measured 1 in 8
# runs of scripts/autonomy_eval.py). `onnxruntime.disable_telemetry_events()` after import is too
# late — the store is already open (measured) — so the switch is the environment variable, set
# here, before any module of this package can import onnxruntime. Forced, not defaulted: this is a
# product guarantee, not a preference. (tests/test_no_telemetry.py)
_os.environ["ORT_DISABLE_TELEMETRY"] = "1"
