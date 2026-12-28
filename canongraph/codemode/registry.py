"""The ONE registry of CanonGraph's read verbs (cg54 Code Mode).

Every read verb in `canongraph/server.py` is declared once with `@read_tool(...)`. From that one
entry come:

* the MCP registration — `full` mode registers every read verb with its full docstring; `lean`
  mode registers only the `direct` ones, with the compact `summary` as their description;
* the `run_script` bindings — `cg.<name>({...})` calls the SAME Python function with the same
  arguments (minus the hidden ones, `profile` above all: a script reads only the active memory);
* the TypeScript declarations embedded in `run_script`'s description (`dts.py`), whose parameter
  types are read from the function's own signature, so they cannot drift from it.

No parallel implementations: a binding is a dict lookup to the function the MCP tool runs.
"""
from __future__ import annotations

import inspect
import os
import typing
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

# Parameters a script may never pass. `profile` would let a script read another memory.
HIDDEN_PARAMS = ("profile",)


@dataclass
class ReadTool:
    name: str
    fn: Callable
    summary: str                       # compact description: JSDoc + the lean MCP description
    returns: str = "any"               # TypeScript type of the result (names from dts.PREAMBLE)
    direct: bool = False               # registered as its own MCP tool in lean mode
    binding: bool = True               # callable from run_script as cg.<name>()
    params: Dict[str, str] = field(default_factory=dict)   # short per-parameter notes for JSDoc
    post: Optional[Callable[[Dict], Dict]] = None           # filter applied to the binding's result
    result_keys: Tuple[str, ...] = ()  # top-level keys a successful result always carries (parity)
    direct_note: str = ""              # appended to the lean MCP description only (not the JSDoc)
    sig: str = ""                      # the compact signature line run_script's description carries

    def direct_description(self) -> str:
        return f"{self.summary} {self.direct_note}".strip()

    def binding_params(self) -> List[inspect.Parameter]:
        sig = inspect.signature(self.fn)
        return [p for p in sig.parameters.values()
                if p.name not in HIDDEN_PARAMS
                and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)]

    def call(self, args: Dict[str, Any]) -> Any:
        """Run the verb for a script: only declared, non-hidden parameters are accepted, each of
        the type its annotation declares (the MCP layer validates a direct call the same way)."""
        allowed = {p.name: p for p in self.binding_params()}
        unknown = sorted(set(args) - set(allowed))
        if unknown:
            raise ValueError(f"cg.{self.name}: unknown option(s) {unknown}; allowed: "
                             f"{sorted(allowed)}")
        missing = [n for n, p in allowed.items()
                   if p.default is inspect.Parameter.empty and n not in args]
        if missing:
            raise ValueError(f"cg.{self.name}: missing required option(s) {missing}")
        hints = _hints(self.fn)
        for n, v in args.items():
            if not _accepts(hints.get(n, Any), v):
                raise TypeError(f"cg.{self.name}: option {n!r} has the wrong type "
                                f"({type(v).__name__})")
        out = self.fn(**args)
        if self.post is not None and isinstance(out, dict):
            out = self.post(out)
        return out


def _hints(fn) -> Dict[str, Any]:
    try:
        return typing.get_type_hints(fn)
    except Exception:  # noqa: BLE001
        return {}


def _accepts(tp: Any, v: Any) -> bool:
    """Does JSON value `v` fit annotation `tp`? Lists are checked item by item, dicts shallowly; bool is not int."""
    if tp is Any or tp is inspect.Parameter.empty:
        return True
    origin = typing.get_origin(tp)
    if origin is typing.Union:
        return any(_accepts(a, v) for a in typing.get_args(tp))
    if tp is type(None):
        return v is None
    if tp is str:
        return isinstance(v, str)
    if tp is bool:
        return isinstance(v, bool)
    if tp in (int, float):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if origin in (list, List) or tp in (list, List):
        args = typing.get_args(tp)
        return isinstance(v, list) and (not args or all(_accepts(args[0], x) for x in v))
    if origin in (dict, Dict) or tp in (dict, Dict):
        return isinstance(v, dict)
    return True


REGISTRY: Dict[str, ReadTool] = {}


def read_tool(summary: str, returns: str = "any", direct: bool = False, binding: bool = True,
              params: Optional[Dict[str, str]] = None, post: Optional[Callable] = None,
              result_keys: Tuple[str, ...] = (), direct_note: str = "", name: Optional[str] = None,
              sig: str = ""):
    """Declare a read verb. MCP registration happens later (`server._register_read_tools`).
    `name` overrides the function's name (a verb called `help` must not shadow the builtin);
    `sig` is the verb's one-line entry in the compact signature list (dts.compact)."""
    def deco(fn):
        nm = name or fn.__name__
        REGISTRY[nm] = ReadTool(nm, fn, summary.strip(), returns, direct,
                                binding, dict(params or {}), post, tuple(result_keys),
                                direct_note.strip(), sig.strip())
        return fn
    return deco


# cg74 (Code Mode 2): the read verbs it added. CG_CODEMODE_LEGACY=1 hides them (bindings and tools)
# so an A/B arm can run the pre-cg74 surface on this code (with CG_CODEMODE_TYPES=full for the old
# description); a product install never sets it.
CODEMODE2_VERBS = ("figures", "sql", "grep", "recipes", "recipe", "help", "read",
                   "panels", "panel")


# cg111: bindings that are NOT also an MCP tool in lean/full mode (slim mode's own `read` tool is
# the same implementation; a second tool of that name would be a different surface). cg199:
# `overview` is reached as manage(action="overview") on slim and cg.overview in run_script, never as
# a tool of its own (the owner wants fewer tools).
BINDING_ONLY = ("read", "overview")


def legacy() -> bool:
    return os.getenv("CG_CODEMODE_LEGACY") == "1"


def bindings() -> Dict[str, ReadTool]:
    hide = CODEMODE2_VERBS if legacy() else ()
    return {n: t for n, t in REGISTRY.items() if t.binding and n not in hide}


MODES = ("slim", "lean", "full")
DEFAULT_MODE = "slim"


def surface_mode() -> str:
    """CG_MCP_TOOLS = slim (default, cg60: ~6 tools, capped payloads) | lean (cg54: run_script +
    the direct read verbs + every write tool) | full (every read verb). Anything else is the
    default."""
    v = (os.getenv("CG_MCP_TOOLS") or DEFAULT_MODE).strip().lower()
    return v if v in MODES else DEFAULT_MODE
