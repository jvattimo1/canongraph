"""Named queries as DATA, not code — the declarative form topology `queries:` are written in.

WHY THIS EXISTS. Named queries used to be Cypher strings. That tied every topology to a graph
engine and made "is this query read-only?" a
regex question (`topology.check_read_shape`), which is the wrong shape for a safety property: a
guard that inspects a string in a language we do not parse can only ever be conservative, never
correct. Kùzu is archived upstream and the embedded backend now answers graph reads straight from
the relational projection in `log.sqlite`, so the queries had to be re-expressed anyway.

A query is now a small PATTERN plus a projection:

    - id: deals_in_sector
      params: [sector]
      match:
        - {node: d, type: deal}
        - {rel: targets}                       # dir: out (default) | in | both; rel may be a list
        - {node: c, type: company}
        - {rel: in_sector}
        - {node: s, type: sector, where: {name: $sector}}
      return: {deal: d.codename, company: c.name}
      order_by: [company]

`match` is a CHAIN: node, rel, node, rel, node ... A rel step may carry `hops: "1..3"` for a
bounded variable-length hop (compiled to a recursive CTE, capped at `_MAX_HOPS`). Return
expressions are `var.prop`, `id(var)` (the entity id), `type(relvar)` (the relationship's
rel_type, e.g. `LEADS`, as Cypher's `type(r)` returned), `count(var)` and `count(distinct var)`.

SAFETY IS STRUCTURAL, NOT HEURISTIC. Nothing the topology author writes is ever interpolated into
SQL: every identifier is validated against the topology (types, rel keys, declared properties) and
every value — including each JSON property path — is a bound parameter. There is no syntax in the
DSL that can express a write, so "read-only" is true by construction rather than by inspection, and
every result is BOUNDED (`limit`, hard-capped at `MAX_ROWS`).

Legacy `cypher:` queries are refused on the embedded backend with a message naming this form.

Known, deliberate differences from Cypher: no path-level relationship uniqueness on a multi-hop
step (a bounded `hops` range cannot loop forever, but a path may revisit an edge); equality and
`in` are the only predicates; one linear chain per query (every query the bundled topologies ship
fits one — a two-MATCH star is a chain read from one arm to the other).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_HOPS = re.compile(r"^\s*(\d+)\s*\.\.\s*(\d+)\s*$")
_PROP_EXPR = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)$")
_FUNC_EXPR = re.compile(
    r"^(id|type|count)\(\s*(distinct\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\)$", re.IGNORECASE)

# A variable-length hop is a recursive CTE over the whole relationship table; the cap keeps its
# cost linear in the edge count with a small constant rather than letting a topology author write
# an unbounded reachability query that the read-only `query` tool would then run on every call.
_MAX_HOPS = 4
# Hard ceiling on rows a named query can return, whatever `limit` says. The `query` tool pages on
# top of this (default 50 / max 500), so the ceiling only has to stop a pathological query from
# materializing an unbounded result in memory.
MAX_ROWS = 5000
_DIRS = ("out", "in", "both")


class QuerySpecError(ValueError):
    """A declarative query that does not fit the DSL or does not fit the topology."""


@dataclass
class _Node:
    var: str
    type: str
    where: Dict[str, Any] = field(default_factory=dict)


@dataclass
class _Rel:
    var: Optional[str]
    keys: List[str]
    dir: str = "out"
    min_hops: int = 1
    max_hops: int = 1
    where: Dict[str, Any] = field(default_factory=dict)

    @property
    def variable_length(self) -> bool:
        return not (self.min_hops == 1 and self.max_hops == 1)


@dataclass
class ParsedQuery:
    nodes: List[_Node]
    rels: List[_Rel]
    returns: List[Tuple[str, str, str, Optional[str], bool]]  # (alias, kind, var, prop, distinct)
    order_by: List[Tuple[str, bool]]                          # (alias, descending)
    distinct: bool
    limit: int
    params: List[str]


def _param_name(value) -> Optional[str]:
    if isinstance(value, str) and value.startswith("$"):
        name = value[1:]
        if not _IDENT.match(name):
            raise QuerySpecError(f"invalid parameter reference {value!r}")
        return name
    return None


_OPS = ("in", "ne", "is_null")


def _parse_where(where, what: str) -> Dict[str, Any]:
    """`{prop: value}` equality, plus three operators: `{prop: {in: [...]}}`, `{prop: {ne: v}}`,
    `{prop: {is_null: true|false}}`; and `{any: [{...}, {...}]}` — an OR of single conditions on
    the same node (Cypher's `a.x IS NULL OR a.y IS NULL`). All conditions are ANDed otherwise."""
    if where in (None, {}):
        return {}
    if not isinstance(where, dict):
        raise QuerySpecError(f"{what}: `where` must be a mapping of property -> value")
    out = {}
    for prop, val in where.items():
        if prop == "any" and isinstance(val, list):
            if not val:
                raise QuerySpecError(f"{what}: `any` needs at least one condition")
            out["any"] = [_parse_where(c, f"{what} any[{i}]") for i, c in enumerate(val)]
            for c in out["any"]:
                if "any" in c:
                    raise QuerySpecError(f"{what}: `any` cannot nest")
            continue
        if not isinstance(prop, str) or not _IDENT.match(prop):
            raise QuerySpecError(f"{what}: invalid property name {prop!r} in `where`")
        if isinstance(val, dict):
            if len(val) != 1 or next(iter(val)) not in _OPS:
                raise QuerySpecError(f"{what}: operators are one of {list(_OPS)}, e.g. {{ne: $x}}")
            op, inner = next(iter(val.items()))
            if op == "in" and _param_name(inner) is None and not isinstance(inner, list):
                raise QuerySpecError(f"{what}: `in` takes a $param or a literal list")
            if op == "is_null" and not isinstance(inner, bool):
                raise QuerySpecError(f"{what}: `is_null` takes true or false")
            if op == "ne":
                _param_name(inner)
        elif isinstance(val, (list, tuple)):
            raise QuerySpecError(f"{what}: use `{{in: [...]}}` to match any of a list")
        else:
            _param_name(val)   # validates a $param reference; literals pass through
        out[prop] = val
    return out


def _where_props(where) -> List[str]:
    """Every property a parsed `where` touches, including inside `any`."""
    props = [p for p in where if p != "any"]
    for c in where.get("any") or []:
        props += _where_props(c)
    return props


def parse(spec: Dict[str, Any], topology) -> ParsedQuery:
    """Validate one declarative query against `topology` and return its parsed form.

    Raises QuerySpecError with a human-readable reason. Called at topology load (so a bad query
    is a load-time issue, never a runtime surprise) and again at compile time."""
    match = spec.get("match")
    if not isinstance(match, list) or not match:
        raise QuerySpecError("`match` must be a non-empty list of node/rel steps")
    if len(match) % 2 == 0:
        raise QuerySpecError("`match` must alternate node, rel, node … and start/end on a node")
    ents = {e.key: e for e in topology.entities}
    rels = {r.key: r for r in topology.relationships}
    nodes: List[_Node] = []
    steps: List[_Rel] = []
    seen_vars: Dict[str, str] = {}
    for i, step in enumerate(match):
        if not isinstance(step, dict):
            raise QuerySpecError(f"match step {i} must be a mapping")
        if i % 2 == 0:
            var, etype = step.get("node"), step.get("type")
            if set(step) - {"node", "type", "where"}:
                raise QuerySpecError(f"match step {i}: unknown keys {sorted(set(step) - {'node', 'type', 'where'})}")
            if not isinstance(var, str) or not _IDENT.match(var):
                raise QuerySpecError(f"match step {i}: `node` must be a variable name")
            if var in seen_vars:
                raise QuerySpecError(f"variable {var!r} is bound twice (one chain, each var once)")
            if etype not in ents:
                raise QuerySpecError(f"match step {i}: unknown entity type {etype!r}")
            where = _parse_where(step.get("where"), f"node {var}")
            for prop in _where_props(where):
                _check_entity_prop(ents[etype], prop, f"node {var}")
            seen_vars[var] = "node"
            nodes.append(_Node(var, etype, where))
        else:
            if set(step) - {"rel", "as", "dir", "hops", "where"}:
                raise QuerySpecError(f"match step {i}: unknown keys {sorted(set(step) - {'rel', 'as', 'dir', 'hops', 'where'})}")
            keys = step.get("rel")
            keys = [keys] if isinstance(keys, str) else keys
            if not isinstance(keys, list) or not keys or any(k not in rels for k in keys):
                raise QuerySpecError(f"match step {i}: `rel` must name declared relationship key(s), got {step.get('rel')!r}")
            direction = step.get("dir", "out")
            if direction not in _DIRS:
                raise QuerySpecError(f"match step {i}: `dir` must be one of {_DIRS}")
            lo = hi = 1
            if step.get("hops") is not None:
                m = _HOPS.match(str(step["hops"]))
                if not m:
                    raise QuerySpecError(f"match step {i}: `hops` must look like '1..2'")
                lo, hi = int(m.group(1)), int(m.group(2))
                if not (1 <= lo <= hi <= _MAX_HOPS):
                    raise QuerySpecError(f"match step {i}: hops must satisfy 1 <= min <= max <= {_MAX_HOPS}")
            var = step.get("as")
            if var is not None:
                if not isinstance(var, str) or not _IDENT.match(var) or var in seen_vars:
                    raise QuerySpecError(f"match step {i}: invalid or duplicate rel variable {var!r}")
                seen_vars[var] = "rel"
            rwhere = _parse_where(step.get("where"), f"rel step {i}")
            if (lo, hi) != (1, 1) and (var is not None or rwhere):
                raise QuerySpecError(f"match step {i}: a multi-hop rel cannot be bound or filtered")
            for prop in _where_props(rwhere):
                for k in keys:
                    if prop not in rels[k].properties:
                        raise QuerySpecError(f"rel step {i}: {prop!r} is not a declared property of {k!r}")
            steps.append(_Rel(var, list(keys), direction, lo, hi, rwhere))
    # Endpoint types must agree with every named relationship's declared direction — the thing
    # that would otherwise silently return nothing forever.
    for idx, r in enumerate(steps):
        a, b = nodes[idx].type, nodes[idx + 1].type
        for k in r.keys:
            rd = rels[k]
            fits = {"out": (rd.from_, rd.to) == (a, b), "in": (rd.from_, rd.to) == (b, a),
                    "both": {rd.from_, rd.to} == {a, b}}[r.dir]
            if r.variable_length:
                # A multi-hop step walks ONE homogeneous edge type (person -reports_to-> person
                # -reports_to-> person); a chain whose intermediate hops change type is a sequence
                # of explicit steps instead.
                fits = rd.from_ == rd.to == a == b
            if not fits:
                raise QuerySpecError(
                    f"relationship {k!r} is declared {rd.from_}->{rd.to}; it cannot connect "
                    f"{a} {'->' if r.dir == 'out' else '<-' if r.dir == 'in' else '-'} {b}")
    ret = spec.get("return")
    if not isinstance(ret, dict) or not ret:
        raise QuerySpecError("`return` must be a non-empty mapping of alias -> expression")
    node_types = {n.var: n.type for n in nodes}
    rel_by_var = {r.var: r for r in steps if r.var}
    returns = []
    for alias, expr in ret.items():
        if not isinstance(alias, str) or not _IDENT.match(alias):
            raise QuerySpecError(f"invalid return alias {alias!r}")
        expr = str(expr).strip()
        m = _PROP_EXPR.match(expr)
        f = _FUNC_EXPR.match(expr)
        if m:
            var, prop = m.group(1), m.group(2)
            if var in node_types:
                _check_entity_prop(ents[node_types[var]], prop, f"return {alias}")
                returns.append((alias, "node_prop", var, prop, False))
            elif var in rel_by_var:
                for k in rel_by_var[var].keys:
                    if prop not in rels[k].properties:
                        raise QuerySpecError(f"return {alias}: {prop!r} is not a declared property of {k!r}")
                returns.append((alias, "rel_prop", var, prop, False))
            else:
                raise QuerySpecError(f"return {alias}: unknown variable {var!r}")
        elif f:
            fn, distinct, var = f.group(1).lower(), bool(f.group(2)), f.group(3)
            if fn == "id":
                if var not in node_types:
                    raise QuerySpecError(f"return {alias}: id() takes a node variable")
                returns.append((alias, "node_id", var, None, False))
            elif fn == "type":
                if var not in rel_by_var:
                    raise QuerySpecError(f"return {alias}: type() takes a bound rel variable (`as:`)")
                returns.append((alias, "rel_type", var, None, False))
            else:
                if var not in node_types:
                    raise QuerySpecError(f"return {alias}: count() takes a node variable")
                returns.append((alias, "count", var, None, distinct))
        else:
            raise QuerySpecError(
                f"return {alias}: unsupported expression {expr!r} (use var.prop, id(v), type(r), count(v))")
    aliases = [r[0] for r in returns]
    order = []
    for item in spec.get("order_by") or []:
        s = str(item).strip()
        desc = False
        if s.startswith("-"):
            s, desc = s[1:].strip(), True
        parts = s.split()
        if len(parts) == 2 and parts[1].lower() in ("asc", "desc"):
            s, desc = parts[0], parts[1].lower() == "desc"
        if s not in aliases:
            raise QuerySpecError(f"order_by {item!r} must name a return alias")
        order.append((s, desc))
    limit = spec.get("limit", MAX_ROWS)
    if not isinstance(limit, int) or limit < 1:
        raise QuerySpecError("`limit` must be a positive integer")
    params = list(spec.get("params") or [])
    used = set()
    for n in nodes:
        used |= _where_params(n.where)
    for r in steps:
        used |= _where_params(r.where)
    undeclared = used - set(params)
    if undeclared:
        raise QuerySpecError(f"parameters {sorted(undeclared)} are used but not declared in `params`")
    return ParsedQuery(nodes, steps, returns, order, bool(spec.get("distinct")),
                       min(limit, MAX_ROWS), params)


def _where_params(where) -> set:
    out = set()
    for k, v in where.items():
        if k == "any":
            for c in v:
                out |= _where_params(c)
            continue
        v = next(iter(v.values())) if isinstance(v, dict) else v
        name = _param_name(v) if isinstance(v, str) else None
        if name:
            out.add(name)
    return out


def _check_entity_prop(edef, prop, what):
    if prop not in edef.properties and prop not in edef.resolution_keys:
        raise QuerySpecError(f"{what}: {prop!r} is not a declared property of {edef.key!r}")


def _bind(value, params: Dict[str, Any]):
    name = _param_name(value)
    if name is None:
        return value
    if name not in params:
        raise ValueError(f"missing query parameter {name!r}")
    return params[name]


# ── SQL (embedded) ────────────────────────────────────────────────────────────────────────────

def compile_sql(pq: ParsedQuery, topology, params: Optional[Dict[str, Any]] = None
                ) -> Tuple[str, List[Any]]:
    """Compile to ONE parameterized SELECT over the log store's `entity`/`relationship` tables.

    Table/column names below are fixed strings; aliases are validated identifiers; every
    topology-derived value (types, rel keys, JSON property paths) and every caller value is a
    bound `?` parameter. So nothing a topology author or caller supplies is spliced into SQL."""
    params = params or {}
    ptypes = {e.key: dict(e.property_types) for e in topology.entities}
    rtypes = {r.key: dict(r.property_types) for r in topology.relationships}
    ctes: List[str] = []
    with_args: List[Any] = []      # binds inside the WITH clause
    from_args: List[Any] = []      # binds inside FROM-list subqueries
    froms: List[str] = []
    conds: List[str] = []
    args: List[Any] = []
    rel_alias: Dict[str, str] = {}
    rel_keys_of: Dict[str, List[str]] = {}

    def node_sql(i):
        return f"n{i}"   # fixed alias shape — never derived from a topology name

    for i, n in enumerate(pq.nodes):
        froms.append(f"entity AS {node_sql(i)}")
        conds.append(f"{node_sql(i)}.entity_type = ?")
        args.append(n.type)
        _where_block(n.where, lambda prop, i=i, n=n: _json_col(node_sql(i),
                     ptypes[n.type].get(prop)), params, conds, args)
    for i, r in enumerate(pq.rels):
        a, b = node_sql(i), node_sql(i + 1)
        keys_marks = ",".join("?" for _ in r.keys)
        if not r.variable_length:
            ra = f"r{i}"
            froms.append(f"relationship AS {ra}")
            conds.append(f"{ra}.rel_key IN ({keys_marks})")
            args.extend(r.keys)
            if r.dir == "out":
                conds.append(f"{ra}.from_entity_id = {a}.entity_id AND {ra}.to_entity_id = {b}.entity_id")
            elif r.dir == "in":
                conds.append(f"{ra}.from_entity_id = {b}.entity_id AND {ra}.to_entity_id = {a}.entity_id")
            else:
                conds.append(f"(({ra}.from_entity_id = {a}.entity_id AND {ra}.to_entity_id = {b}.entity_id) OR "
                             f"({ra}.from_entity_id = {b}.entity_id AND {ra}.to_entity_id = {a}.entity_id))")
            if r.var:
                rel_alias[r.var] = ra
                rel_keys_of[r.var] = r.keys
            _where_block(r.where, lambda prop, ra=ra, r=r: _json_col(
                ra, _rel_type_for(r.keys, rtypes, prop)), params, conds, args)
        else:
            # Bounded reachability: one recursive CTE per variable-length step. UNION (not UNION
            # ALL) de-duplicates (src, dst, depth), and `depth < max` is the termination proof —
            # a cycle can only be walked `max` times.
            cte = f"reach{i}"
            if r.dir == "both":
                base = (f"SELECT from_entity_id AS src, to_entity_id AS dst, 1 AS depth FROM relationship "
                        f"WHERE rel_key IN ({keys_marks}) UNION "
                        f"SELECT to_entity_id, from_entity_id, 1 FROM relationship WHERE rel_key IN ({keys_marks})")
                step = (f"SELECT {cte}.src, CASE WHEN rr.from_entity_id = {cte}.dst THEN rr.to_entity_id "
                        f"ELSE rr.from_entity_id END, {cte}.depth + 1 FROM {cte} JOIN relationship AS rr "
                        f"ON (rr.from_entity_id = {cte}.dst OR rr.to_entity_id = {cte}.dst) "
                        f"WHERE rr.rel_key IN ({keys_marks}) AND {cte}.depth < ?")
                with_args.extend(r.keys + r.keys + r.keys + [r.max_hops])
            else:
                base = (f"SELECT from_entity_id AS src, to_entity_id AS dst, 1 AS depth FROM relationship "
                        f"WHERE rel_key IN ({keys_marks})")
                step = (f"SELECT {cte}.src, rr.to_entity_id, {cte}.depth + 1 FROM {cte} "
                        f"JOIN relationship AS rr ON rr.from_entity_id = {cte}.dst "
                        f"WHERE rr.rel_key IN ({keys_marks}) AND {cte}.depth < ?")
                with_args.extend(r.keys + r.keys + [r.max_hops])
            ctes.append(f"{cte}(src, dst, depth) AS ({base} UNION {step})")
            pa = f"p{i}"
            froms.append(f"(SELECT DISTINCT src, dst FROM {cte} WHERE depth >= ?) AS {pa}")
            from_args.append(r.min_hops)
            src, dst = (a, b) if r.dir != "in" else (b, a)
            conds.append(f"{pa}.src = {src}.entity_id AND {pa}.dst = {dst}.entity_id")
    select_cols: List[str] = []
    select_args: List[Any] = []
    group_cols: List[str] = []
    has_agg = any(k == "count" for _a, k, *_ in pq.returns)
    node_index = {n.var: i for i, n in enumerate(pq.nodes)}
    for alias, kind, var, prop, distinct in pq.returns:
        if kind == "node_prop":
            expr = f"json_extract({node_sql(node_index[var])}.properties, ?)"
            select_args.append(f"$.{prop}")
        elif kind == "rel_prop":
            expr = f"json_extract({rel_alias[var]}.properties, ?)"
            select_args.append(f"$.{prop}")
        elif kind == "node_id":
            expr = f"{node_sql(node_index[var])}.entity_id"
        elif kind == "rel_type":
            # rel_key -> rel_type (e.g. `leads` -> `LEADS`), what Cypher's type(r) returns.
            cases = " ".join("WHEN ? THEN ?" for _ in rel_keys_of[var])
            expr = f"CASE {rel_alias[var]}.rel_key {cases} END"
            for k in rel_keys_of[var]:
                select_args.extend([k, topology.relationship(k).rel_type])
        else:
            inner = f"{node_sql(node_index[var])}.entity_id"
            expr = f"COUNT({'DISTINCT ' if distinct else ''}{inner})"
        select_cols.append(f'{expr} AS "{alias}"')
        if has_agg and kind != "count":
            group_cols.append(f'"{alias}"')
    sql = ""
    if ctes:
        sql += "WITH RECURSIVE " + ", ".join(ctes) + " "
    sql += "SELECT " + ("DISTINCT " if pq.distinct else "") + ", ".join(select_cols)
    sql += " FROM " + ", ".join(froms)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    if group_cols:
        sql += " GROUP BY " + ", ".join(group_cols)
    if pq.order_by:
        # NULLs LAST on ascending, matching Cypher (SQLite's own default is NULLs first).
        sql += " ORDER BY " + ", ".join(
            f'("{a}" IS NULL) {"DESC" if d else "ASC"}, "{a}" {"DESC" if d else "ASC"}'
            for a, d in pq.order_by)
    sql += " LIMIT ?"
    # `?` binds positionally in TEXTUAL order: WITH clause, SELECT list, FROM-list subqueries,
    # WHERE, LIMIT. (GROUP BY / ORDER BY carry no parameters.)
    return sql, with_args + select_args + from_args + args + [pq.limit]


def _json_col(alias: str, declared_type: Optional[str]) -> Tuple[str, Optional[str]]:
    return alias, declared_type


def _rel_type_for(keys, rtypes, prop):
    for k in keys:
        t = rtypes.get(k, {}).get(prop)
        if t:
            return t
    return None


def _where_block(where, col_for, params, conds, args):
    """AND every condition in `where`; an `any` list becomes one parenthesised OR."""
    for prop, val in where.items():
        if prop == "any":
            sub_conds, sub_args = [], []
            for c in val:
                cc, ca = [], []
                _where_block(c, col_for, params, cc, ca)
                sub_conds.append(" AND ".join(cc) if cc else "1")
                sub_args.extend(ca)
            conds.append("(" + " OR ".join(sub_conds) + ")")
            args.extend(sub_args)
            continue
        _where_sql(col_for(prop), val, params, conds, args, prop)


def _where_sql(col, val, params, conds, args, prop):
    """Equality / membership / inequality / null-test on one JSON property. A STRING-typed (the
    default) property is compared as TEXT on both sides: the Kùzu projection stored every untyped
    property as `str(value)`, so `{name: $x}` matched regardless of whether the event carried 2024
    or "2024" — keep that, or a named query that used to answer would silently return nothing."""
    alias, declared = col
    expr = f"json_extract({alias}.properties, ?)"
    path = f"$.{prop}"
    as_text = declared in (None, "STRING")
    lhs = f"CAST({expr} AS TEXT)" if as_text else expr
    if isinstance(val, dict) and "is_null" in val:
        conds.append(f"{expr} IS {'' if val['is_null'] else 'NOT '}NULL")
        args.append(path)
        return
    if isinstance(val, dict) and "ne" in val:
        bound = _bind(val["ne"], params)
        # Cypher semantics: `x <> v` is NULL (so excluded) when x is missing.
        conds.append(f"{lhs} <> " + ("CAST(? AS TEXT)" if as_text else "?"))
        args.extend([path, _sqlable(bound)])
        return
    if isinstance(val, dict):
        items = _bind(val["in"], params)
        if not isinstance(items, (list, tuple)):
            raise ValueError(f"parameter for `{prop} in` must be a list")
        if not items:
            conds.append("0")
            return
        marks = ",".join(("CAST(? AS TEXT)" if as_text else "?") for _ in items)
        conds.append(f"{lhs} IN ({marks})")
        args.append(path)
        args.extend(_sqlable(v) for v in items)
        return
    bound = _bind(val, params)
    conds.append(f"{lhs} = " + ("CAST(? AS TEXT)" if as_text else "?"))
    args.extend([path, _sqlable(bound)])

def _sqlable(v):
    if isinstance(v, (bool, int, float, str)) or v is None:
        return v
    return str(v)


def coerce_row(pq: ParsedQuery, topology, row: Dict[str, Any]) -> Dict[str, Any]:
    """Give a returned property the Python type its declaration promises, exactly as the Kùzu
    projection did at write time (DOUBLE -> float, INT64 -> int, BOOL -> bool, everything else a
    STRING -> str). Without this a DOUBLE `value` stored as "215.0" in an event would come back as
    a string."""
    ptypes = {e.key: dict(e.property_types) for e in topology.entities}
    rtypes = {r.key: dict(r.property_types) for r in topology.relationships}
    node_type = {n.var: n.type for n in pq.nodes}
    rel_keys = {r.var: r.keys for r in pq.rels if r.var}
    out = dict(row)
    for alias, kind, var, prop, _d in pq.returns:
        v = out.get(alias)
        if v is None:
            continue
        if kind == "node_prop":
            out[alias] = coerce_value(ptypes[node_type[var]].get(prop), v)
        elif kind == "rel_prop":
            out[alias] = coerce_value(_rel_type_for(rel_keys[var], rtypes, prop), v)
    return out


def coerce_value(type_name: Optional[str], value):
    """Best-effort coercion to a declared column type. Never raises: a read must not fail
    because one stored value does not parse — it is returned as stored instead."""
    try:
        if type_name == "DOUBLE":
            return float(value)
        if type_name == "INT64":
            return int(value)
        if type_name == "BOOL":
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes")
            return bool(value)
    except (TypeError, ValueError):
        return value
    return value if isinstance(value, str) else str(value)


def query_spec(qdef) -> Optional[Dict[str, Any]]:
    """The declarative spec of a topology QueryDef, or None when it is a legacy `cypher:` query."""
    match = getattr(qdef, "match", None)
    if not match:
        return None
    return {"match": match, "return": getattr(qdef, "return_", None),
            "order_by": getattr(qdef, "order_by", None) or [],
            "distinct": bool(getattr(qdef, "distinct", False)),
            "limit": getattr(qdef, "limit", None) or MAX_ROWS,
            "params": list(getattr(qdef, "params", []) or [])}
