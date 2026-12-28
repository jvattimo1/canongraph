"""Generation-time guard against accidental overlap with real data (honesty rule 5).

The coordinator keeps a private list of terms (names, firms, codenames, phrases) that occur in real
client material. It is NEVER copied into the repo: the generator reads it from the path in the
environment variable DEALFLOW_DENYLIST (plus an optional allow-list in DEALFLOW_DENY_ALLOW) and
uses it only to FILTER invented names and to REJECT rendered documents. Matching follows
`grep -F -i -w`: a term hits when it occurs case-insensitively with no letter, digit or underscore
directly before or after it.

Without the file the guard is inactive (`Deny.empty()`); the frozen world JSON is the canonical
world, so a reader without the file can still load and score the corpus.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Dict, Iterable, List, Optional, Set

_W = r"[A-Za-z0-9_]"
_TOK = re.compile(r"[a-z0-9_]+")


class Deny:
    def __init__(self, terms: Iterable[str], allow: Iterable[str] = (), digest: Optional[str] = None):
        self.allow: Set[str] = {a.strip().casefold() for a in allow if a.strip()}
        self.index: Dict[str, List[re.Pattern]] = {}
        self.n = 0
        for t in terms:
            t = t.strip()
            if not t:
                continue
            toks = _TOK.findall(t.casefold())
            if not toks:
                continue
            pat = re.compile(r"(?<!" + _W + ")" + re.escape(t) + r"(?!" + _W + ")", re.I)
            self.index.setdefault(toks[0], []).append(pat)
            self.n += 1
        self.digest = digest

    @classmethod
    def empty(cls) -> "Deny":
        return cls([])

    @classmethod
    def from_env(cls) -> "Deny":
        p = os.environ.get("DEALFLOW_DENYLIST")
        if not p or not os.path.exists(p):
            return cls.empty()
        raw = open(p, encoding="utf-8", errors="ignore").read()
        allow: List[str] = []
        ap = os.environ.get("DEALFLOW_DENY_ALLOW")
        if ap and os.path.exists(ap):
            allow = open(ap, encoding="utf-8", errors="ignore").read().splitlines()
        return cls(raw.splitlines(), allow, hashlib.sha256(raw.encode()).hexdigest()[:16])

    @property
    def active(self) -> bool:
        return self.n > 0

    def hits(self, text: str) -> List[str]:
        """Terms of the list that occur in `text` (as matched), minus allowed ones."""
        if not self.n or not text:
            return []
        toks = set(_TOK.findall(text.casefold()))
        out = set()
        for tok in toks:
            for pat in self.index.get(tok, ()):
                for m in pat.finditer(text):
                    if m.group(0).casefold() not in self.allow:
                        out.add(m.group(0))
        return sorted(out)

    def clean(self, text: str) -> bool:
        return not self.hits(text)
