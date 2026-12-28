"""TypeScript declarations for the `run_script` bindings, GENERATED from the read-verb registry.

Parameter names, optionality and types come from each Python function's own signature (type hints
and defaults); the summary, per-parameter notes and result type come from its `@read_tool` entry.
Nothing here is hand-maintained per verb, so the declarations cannot drift from the functions.
"""
from __future__ import annotations

import inspect
import typing
from typing import Any, Dict, List, Optional

from .registry import ReadTool, bindings

# Shapes shared by several results. Kept small: the description is paid for in every session.
PREAMBLE = """\
interface Cite { doc_id: string; locator?: string | null; page?: number | null }
interface Mention { id: string; name: string; type: string; trust?: string }
interface Passage extends Cite { text: string; source: string; chunk_id: string; score: number;
  cited: boolean; char_start: number | null; char_end: number | null;
  as_of: { label: string; display: string } | null; mentions: Mention[] }
interface Cell { cell: string; column: string; raw: string }
/** values follow Rows.columns (for op:"read" the first is _row, the sheet row) and also read by
 *  column name: row.values.monthly_fee. To add up a column use op:"aggregate". */
interface TableRow { values: any[] & Record<string, any>; citations: Cell[]; cells: string[] }
interface Rows { columns: string[]; rows: TableRow[]; row_count: number; truncated: boolean;
  sources: (Cite & { table: string; sheet?: string | null })[]; error?: string }
interface Err { error?: string; code?: string }"""


def _ts(tp: Any) -> str:
    """A Python annotation as a TypeScript type."""
    if tp is inspect.Parameter.empty or tp is Any:
        return "any"
    if isinstance(tp, str):
        return {"str": "string", "int": "number", "float": "number", "bool": "boolean"}.get(tp, "any")
    origin = typing.get_origin(tp)
    args = [a for a in typing.get_args(tp) if a is not type(None)]
    if origin is typing.Union:
        parts = sorted({_ts(a) for a in args})
        return " | ".join(parts) if parts else "any"
    if origin in (list, List, tuple, set):
        inner = _ts(args[0]) if args else "any"
        return f"{inner}[]" if " " not in inner else f"({inner})[]"
    if origin in (dict, Dict) or tp in (dict, Dict):
        return "Record<string, any>"
    return {str: "string", int: "number", float: "number", bool: "boolean"}.get(tp, "any")


def _jsdoc(lines: List[str], indent: str) -> str:
    if not lines:
        return ""
    if len(lines) == 1:
        return f"{indent}/** {lines[0]} */\n"
    body = "".join(f"{indent} * {ln}\n" for ln in lines)
    return f"{indent}/**\n{body}{indent} */\n"


def _wrap(text: str, width: int = 96) -> List[str]:
    out: List[str] = []
    for para in text.split("\n"):
        words, cur = para.split(), ""
        for w in words:
            if cur and len(cur) + 1 + len(w) > width:
                out.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}" if cur else w
        if cur:
            out.append(cur)
    return out


def _hints(fn) -> Dict[str, Any]:
    try:
        return typing.get_type_hints(fn)
    except Exception:  # noqa: BLE001 — fall back to raw annotations
        return getattr(fn, "__annotations__", {})


def method(t: ReadTool) -> str:
    hints = _hints(t.fn)
    fields = []
    for p in t.binding_params():
        optional = p.default is not inspect.Parameter.empty
        typ = _ts(hints.get(p.name, p.annotation))
        note = t.params.get(p.name)
        bits = [note] if note else []
        if optional and p.default is not None:
            dv = p.default
            dv = ("true" if dv else "false") if isinstance(dv, bool) else (
                f'"{dv}"' if isinstance(dv, str) else repr(dv))
            bits.append(f"default {dv}")
        comment = f" /* {'; '.join(bits)} */" if bits else ""
        fields.append(f"{p.name}{'?' if optional else ''}: {typ};{comment}")
    required = any(p.default is inspect.Parameter.empty for p in t.binding_params())
    arg = ("opts: { " + " ".join(fields) + " }") if fields else ""
    if fields and not required:
        arg = arg.replace("opts:", "opts?:", 1)
    doc = _jsdoc(_wrap(t.summary), "  ")
    return f"{doc}  {t.name}({arg}): Promise<{t.returns} & Err>;\n"


def generate() -> str:
    parts = [PREAMBLE, "", "declare const cg: {"]
    for name in sorted(bindings()):
        parts.append(method(bindings()[name]).rstrip("\n"))
    parts.append("};")
    parts.append("declare const TODAY: string; // 'YYYY-MM-DD' — Date.now() is frozen at the call's start")
    parts.append("declare const console: { log(...a: any[]): void; warn(...a: any[]): void };")
    return "\n".join(parts) + "\n"


# ── lean mode (cg74): a compact signature list in the tool description, the rest on demand ─────

def compact_line(t: ReadTool) -> str:
    """One line per binding: the registry's own `sig` when it has one, else its option names
    (`?` = optional). Types, defaults and result shapes are on demand (`help`, `read @api`)."""
    if t.sig:
        return t.sig
    names = [p.name + ("?" if p.default is not inspect.Parameter.empty else "")
             for p in t.binding_params()]
    return f"{t.name}({{{', '.join(names)}}})" if names else f"{t.name}()"


# Verbs that are rarely the right first move: listed by name only, their options on demand.
RARE = frozenset({"answer", "context_pack", "contradictions", "gaps", "get_call", "list_calls",
                  "provenance_query", "review_batch", "memory_status", "get_topology",
                  "observation_at", "list_documents"})


def compact() -> str:
    """The signature list `run_script`'s description carries."""
    b = bindings()
    common = [compact_line(b[n]) for n in sorted(b) if n not in RARE]
    rare = [n for n in sorted(b) if n in RARE]
    return "\n".join(common) + ("\n(options on demand via cg.help): " + ", ".join(rare)
                                if rare else "")


def _summary_line(t: ReadTool, width: int = 150) -> str:
    text = " ".join(t.summary.split())
    cut = text.find(". ")
    first = text if cut < 0 else text[:cut + 1]
    return first if len(first) <= width else first[:width - 1].rstrip() + "…"


def help_text(topic: Optional[str] = None) -> str:
    """`help()`: every binding, its signature and a one-line summary. `help(name)`: that binding's
    full TypeScript (options with types and defaults, result shape). `help('types')`: the shared
    result types. `help('all')`: the whole declaration file (what `read(doc="@api")` pages)."""
    b = bindings()
    key = (topic or "").strip()
    if not key:
        return "\n".join(f"{compact_line(b[n])}\n    {_summary_line(b[n])}" for n in sorted(b))
    low = key.lower()
    if low in ("types", "type"):
        return PREAMBLE
    if low in ("all", "api", "d.ts", "dts"):
        return generate()
    if key in b:
        return method(b[key]).rstrip("\n")
    near = [n for n in b if low in n]
    return (f'no binding "{key}".' + (f" Did you mean: {', '.join(near)}?" if near else "")
            + " help() lists them all.")
