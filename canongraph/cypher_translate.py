"""Translate a legacy `cypher:` named query into the declarative form, in memory.

WHY. Kùzu was removed, and with it the only engine that ran `cypher:` queries on the embedded path.
The bundled topologies were rewritten by hand, but every memory a user already created carries its
OWN copy of `topology.yaml` — written before the change, full of `cypher:` queries. Refusing them
would silently break every named query in every existing memory. Rewriting the user's file would be
worse (it is theirs, and additive-only). So: translate at run time, for the subset of Cypher the
declarative form can express, and refuse clearly for anything else.

THE SUBSET — exactly what named queries have ever used:

    MATCH (a:Label {prop: $p})-[r:REL|REL2]->(b:Label)<-[:REL3]-(c:Label)
    [MATCH (a)-[:REL4]->(d:Label)]            # a second arm sharing an END of the first
    [WHERE a.prop = $p [AND b.prop = $q]]
    RETURN [DISTINCT] a.x AS x, type(r) AS t, count(b) AS n, id(a) AS id
    [ORDER BY x [DESC], ...]
    [LIMIT n]

Anything else (OPTIONAL MATCH, WITH, UNWIND, CASE, OR, inequalities, literals other than $params,
a second MATCH that does not share an endpoint) returns None, and the caller reports the query as
needing a manual rewrite. Never a guess: a translation that runs but means something different is
worse than a refusal.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_NODE = r"\(\s*(?P<var>[A-Za-z_]\w*)?\s*(?::\s*(?P<label>[A-Za-z_]\w*))?\s*(?:\{(?P<props>[^}]*)\})?\s*\)"
_REL = (r"(?P<lt><)?-\s*\[\s*(?P<rvar>[A-Za-z_]\w*)?\s*(?::\s*(?P<types>[A-Za-z_]\w*(?:\s*\|\s*:?"
        r"[A-Za-z_]\w*)*))?\s*(?:\*\s*(?P<lo>\d+)\s*\.\.\s*(?P<hi>\d+))?\s*\]\s*-(?P<gt>>)?")
_NODE_RE = re.compile(_NODE)
_REL_RE = re.compile(_REL)
_CLAUSE = re.compile(r"\b(OPTIONAL\s+MATCH|MATCH|WHERE|RETURN|ORDER\s+BY|LIMIT|WITH|UNWIND|UNION|"
                     r"CREATE|MERGE|DELETE|SET|REMOVE|CALL)\b", re.IGNORECASE)
_ALLOWED = {"MATCH", "WHERE", "RETURN", "ORDER BY", "LIMIT"}


def _maps(topology) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Label -> entity key, REL_TYPE -> relationship key, from the topology itself."""
    labels = {}
    for e in topology.entities:
        labels[e.label] = e.key
        labels[e.label.lower()] = e.key
    rels = {}
    for r in topology.relationships:
        rt = getattr(r, "rel_type", None) or r.key.upper()
        rels[rt] = r.key
        rels[rt.upper()] = r.key
    return labels, rels


def _props(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """`name: $name, kind: $k` -> {name: '$name', kind: '$k'}; None if anything is not a $param."""
    out: Dict[str, Any] = {}
    if not text or not text.strip():
        return out
    for part in text.split(","):
        m = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*:\s*\$([A-Za-z_]\w*)\s*", part)
        if not m:
            return None
        out[m.group(1)] = "$" + m.group(2)
    return out


def _chain(text: str, labels, rels, known: Dict[str, Dict]) -> Optional[List[Dict[str, Any]]]:
    """One MATCH pattern -> a list of alternating node/rel steps."""
    steps: List[Dict[str, Any]] = []
    pos, text = 0, text.strip()
    expect_node = True
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
            continue
        if expect_node:
            m = _NODE_RE.match(text, pos)
            if not m:
                return None
            var, label = m.group("var"), m.group("label")
            where = _props(m.group("props"))
            if where is None or not var:
                return None
            if label is None:
                if var not in known:
                    return None
                node = {"node": var, "type": known[var]["type"]}
            else:
                key = labels.get(label) or labels.get(label.lower())
                if key is None:
                    return None
                node = {"node": var, "type": key}
            if where:
                node["where"] = where
            steps.append(node)
        else:
            m = _REL_RE.match(text, pos)
            if not m:
                return None
            if m.group("lt") and m.group("gt"):
                return None
            types = [t.strip().lstrip(":") for t in (m.group("types") or "").split("|") if t.strip()]
            if not types:
                return None
            keys = []
            for t in types:
                k = rels.get(t) or rels.get(t.upper())
                if k is None:
                    return None
                keys.append(k)
            rel: Dict[str, Any] = {"rel": keys[0] if len(keys) == 1 else keys}
            if m.group("lt"):
                rel["dir"] = "in"
            elif not m.group("gt"):
                rel["dir"] = "both"
            if m.group("rvar"):
                rel["as"] = m.group("rvar")
            if m.group("lo"):
                rel["hops"] = f"{m.group('lo')}..{m.group('hi')}"
            steps.append(rel)
        pos = m.end()
        expect_node = not expect_node
    return steps if steps and not expect_node else None


def _reverse(chain: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for step in reversed(chain):
        if "rel" in step:
            step = dict(step)
            d = step.get("dir", "out")
            if d == "out":
                step["dir"] = "in"
            elif d == "in":
                step.pop("dir")
        out.append(step)
    return out


def _join(a: List[Dict], b: List[Dict]) -> Optional[List[Dict]]:
    """Join two chains that share an endpoint variable into one linear chain."""
    def ends(c):
        return c[0]["node"], c[-1]["node"]

    def merged(x, y):  # x ends where y starts
        node = dict(x[-1])
        for k, v in y[0].items():
            if k == "where":
                node.setdefault("where", {}).update(v)
        return x[:-1] + [node] + y[1:]

    a0, a1 = ends(a)
    b0, b1 = ends(b)
    if a1 == b0:
        return merged(a, b)
    if a0 == b0:
        return merged(_reverse(a), b)
    if a1 == b1:
        return merged(a, _reverse(b))
    if a0 == b1:
        return merged(b, a)
    return None


_VALUE = r"(\$[A-Za-z_]\w*|'[^']*'|\"[^\"]*\"|-?\d+(?:\.\d+)?|true|false)"


def _literal(tok: str):
    if tok.startswith("$"):
        return tok
    if tok[0] in "'\"":
        return tok[1:-1]
    if tok in ("true", "false"):
        return tok == "true"
    return float(tok) if "." in tok else int(tok)


def _cond(text: str):
    """`a.p = v` | `a.p <> v` | `a.p IS [NOT] NULL` -> (var, prop, where-value) or None."""
    m = re.fullmatch(r"\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s+IS\s+(NOT\s+)?NULL\s*", text,
                     re.IGNORECASE)
    if m:
        return m.group(1), m.group(2), {"is_null": not m.group(3)}
    m = re.fullmatch(r"\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*(=|<>)\s*" + _VALUE + r"\s*", text)
    if m:
        val = _literal(m.group(4))
        return m.group(1), m.group(2), (val if m.group(3) == "=" else {"ne": val})
    return None


def translate(cypher: str, topology) -> Optional[Dict[str, Any]]:
    """The declarative spec equivalent to `cypher`, or None when it is outside the subset."""
    if not cypher or not cypher.strip():
        return None
    text = re.sub(r"//[^\n]*", "", cypher).strip().rstrip(";")
    parts = [(m.group(1), m.start(), m.end()) for m in _CLAUSE.finditer(text)]
    if not parts or parts[0][1] != 0:
        return None
    clauses: List[Tuple[str, str]] = []
    for i, (kw, _s, e) in enumerate(parts):
        end = parts[i + 1][1] if i + 1 < len(parts) else len(text)
        kw = re.sub(r"\s+", " ", kw.upper())
        if kw not in _ALLOWED:
            return None
        clauses.append((kw, text[e:end].strip()))

    labels, rels = _maps(topology)
    chain: Optional[List[Dict]] = None
    wheres: List[str] = []
    ret = None
    order: List[str] = []
    limit = None
    for kw, body in clauses:
        if kw == "MATCH":
            known = {s["node"]: s for s in (chain or []) if "node" in s}
            c = _chain(body, labels, rels, known)
            if c is None:
                return None
            chain = c if chain is None else _join(chain, c)
            if chain is None:
                return None
        elif kw == "WHERE":
            wheres.append(body)
        elif kw == "RETURN":
            ret = body
        elif kw == "ORDER BY":
            for item in body.split(","):
                m = re.fullmatch(r"\s*([A-Za-z_]\w*)(?:\s+(ASC|DESC))?\s*", item, re.IGNORECASE)
                if not m:
                    return None
                order.append(m.group(1) + (" desc" if (m.group(2) or "").upper() == "DESC" else ""))
        elif kw == "LIMIT":
            if not re.fullmatch(r"\d+", body):
                return None
            limit = int(body)
    if chain is None or ret is None:
        return None

    nodes = {s["node"]: s for s in chain if "node" in s}
    for w in wheres:
        for conj in re.split(r"\s+AND\s+", w, flags=re.IGNORECASE):
            alts = re.split(r"\s+OR\s+", conj.strip().strip("()"), flags=re.IGNORECASE)
            parsed = [_cond(a) for a in alts]
            if any(c is None for c in parsed):
                return None
            var = parsed[0][0]
            if var not in nodes or any(c[0] != var for c in parsed):
                return None          # an OR across different nodes is outside the subset
            where = nodes[var].setdefault("where", {})
            if len(parsed) == 1:
                if parsed[0][1] in where:
                    return None
                where[parsed[0][1]] = parsed[0][2]
            else:
                if "any" in where:
                    return None
                where["any"] = [{prop: val} for _v, prop, val in parsed]

    distinct = False
    ret = ret.strip()
    if re.match(r"DISTINCT\b", ret, re.IGNORECASE):
        distinct, ret = True, ret[8:].strip()
    returns: Dict[str, str] = {}
    for item in re.split(r",(?![^(]*\))", ret):
        m = re.fullmatch(r"\s*(.+?)\s+AS\s+([A-Za-z_]\w*)\s*", item, re.IGNORECASE | re.DOTALL)
        if not m:
            return None
        returns[m.group(2)] = re.sub(r"\s+", " ", m.group(1).strip())

    params = sorted({v[1:] for s in chain for v in (s.get("where") or {}).values()
                     if isinstance(v, str) and v.startswith("$")})
    spec: Dict[str, Any] = {"match": chain, "return": returns, "order_by": order,
                            "distinct": distinct, "params": params}
    if limit is not None:
        spec["limit"] = limit
    # Final authority: the declarative parser. If it rejects the translation, so do we.
    from . import query_dsl
    try:
        query_dsl.parse(spec, topology)
    except query_dsl.QuerySpecError:
        return None
    return spec
