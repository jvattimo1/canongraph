"""cg249: moved to `sampleroom/fake_claude.py` (the app's sample project uses the same room). This file only keeps the
old way of loading it (`import fake_claude` with this folder on the path) working: it IS that module."""
import os
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
from sampleroom import fake_claude as _m  # noqa: E402

globals().update({k: v for k, v in vars(_m).items() if not k.startswith("__")})
