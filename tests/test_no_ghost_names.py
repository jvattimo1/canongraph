"""A name used through a module of this package that the module does not define.

Much of the engine wraps optional work in `except Exception`, so such a slip raises nothing: on 24
Dec 2026 it had left every AI session starting with "Overview of the project ''" (a function that
never existed) and the table mapper without the project's subject (an import from the wrong folder,
two months old). Read from the source, so a path no test runs is covered too."""
import ast
import os

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "canongraph")


def _defined(tree):
    out, star = set(), False
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.add(n.id)
        elif isinstance(n, ast.Global):
            out |= set(n.names)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                star |= a.name == "*"
                out.add((a.asname or a.name).split(".")[0])
    return out, star


def ghosts(sources):
    """[(module, line, name)] over `sources` {module: (source, is_package)}."""
    trees = {m: ast.parse(src) for m, (src, _p) in sources.items()}
    names = {m: _defined(t) for m, t in trees.items()}
    bad = set()

    def full(cur, level, mod):
        if not level:
            return mod
        base = cur.split(".") if sources[cur][1] else cur.split(".")[:-1]
        base = base[:len(base) - (level - 1)]
        return ".".join(base + ([mod] if mod else []))

    def known(mod, attr):
        got, star = names[mod]
        return star or attr in got or f"{mod}.{attr}" in names or attr.startswith("__")

    for m, tree in trees.items():
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                base = full(m, n.level, n.module)
                for a in n.names:
                    if base in names and a.name != "*" and not known(base, a.name):
                        bad.add((m, n.lineno, f"{base}.{a.name}"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            alias = {a.asname or a.name: f"{full(m, n.level, n.module)}.{a.name}"
                     for n in ast.walk(fn) if isinstance(n, ast.ImportFrom) for a in n.names}
            own = {x.id for x in ast.walk(fn) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
            own |= {a.arg for x in ast.walk(fn) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                    for a in x.args.args + x.args.kwonlyargs}
            for n in ast.walk(fn):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id not in own:
                    mod = alias.get(n.value.id)
                    if mod in names and not known(mod, n.attr):
                        bad.add((m, n.lineno, f"{mod}.{n.attr}"))
    return sorted(bad)


def test_the_check_sees_both_kinds_of_slip():
    src = {"p": ("", True), "p.a": ("def real(): pass\n", False),
           "p.b": ("def f():\n    from . import a as A, gone\n    A.real()\n    return A.unreal()\n", False)}
    assert ghosts(src) == [("p.b", 2, "p.gone"), ("p.b", 4, "p.a.unreal")]


def test_no_module_uses_a_name_another_module_does_not_have():
    src = {}
    for d, _dirs, files in os.walk(ROOT):
        for f in files:
            if f.endswith(".py"):
                path = os.path.join(d, f)
                mod = os.path.relpath(path, os.path.dirname(ROOT))[:-3].replace(os.sep, ".")
                pkg = mod.endswith(".__init__")
                with open(path, encoding="utf-8") as fh:
                    src[mod[:-9] if pkg else mod] = (fh.read(), pkg)
    assert ghosts(src) == []
