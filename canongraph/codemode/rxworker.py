"""The child side of `cg.grep` (cg74 fix C1): user regular expressions are matched HERE, never in
the server process.

Python's `re` holds the GIL for a whole match and has no timeout, so one catastrophic pattern
(`(a*){20}b` on a 1,000-character line) freezes every thread of the process that runs it. This
process is the one that freezes instead: the parent (`grep._Matcher`) gives every batch a hard
wall-clock deadline and SIGKILLs this process when it passes. Two backstops hold even when the
parent cannot act (it died, or its pipe is gone): `signal.alarm` is armed around every batch with
NO Python handler, so the kernel's default action terminates the process mid-match; and
RLIMIT_CPU caps the process's whole life.

Protocol (JSON lines on stdin / stdout; nothing else):
    -> {"pattern", "flags": int, "collect": bool, "lines": [str], "alarm_s": int}
    <- {"ok": true, "hits": [[line_index, [value, ...]], ...]}      (values only when collect)
    <- {"ok": false, "error": "..."}
No file, network or memory access: it sees a pattern and the lines it is sent.
"""
from __future__ import annotations

import json
import re
import signal
import sys

CPU_LIFETIME_S = 900          # the process's whole life; the parent recycles it long before


def _limit_cpu() -> None:
    try:
        import resource
        _soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
        soft = CPU_LIFETIME_S if hard == resource.RLIM_INFINITY else min(CPU_LIFETIME_S, hard)
        resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))
    except Exception:  # noqa: BLE001 - a backstop; the parent's kill is the real bound
        pass


def _match(rx, lines, collect):
    out = []
    for i, line in enumerate(lines):
        if not isinstance(line, str) or not line:
            continue
        if collect:
            vals = []
            for m in rx.finditer(line):
                v = m.group(1) if rx.groups and m.group(1) is not None else m.group(0)
                vals.append(v)
            if vals:
                out.append([i, vals])
        elif rx.search(line):
            out.append([i, []])
    return out


def main() -> int:
    _limit_cpu()
    # no Python handler: SIGALRM's default action kills the process even inside a C-level match
    # (Windows has no alarm: there the parent's kill is the only bound)
    alarm = getattr(signal, "alarm", lambda _s: 0)
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
    cache = {}
    out = sys.stdout
    for raw in sys.stdin:
        try:
            msg = json.loads(raw)
            key = (msg["pattern"], int(msg.get("flags", 0)))
            rx = cache.get(key)
            if rx is None:
                rx = re.compile(key[0], key[1])
                if len(cache) > 32:
                    cache.clear()
                cache[key] = rx
            alarm(max(1, int(msg.get("alarm_s", 5))))
            try:
                hits = _match(rx, msg.get("lines") or [], bool(msg.get("collect")))
            finally:
                alarm(0)
            reply = {"ok": True, "hits": hits}
        except Exception as exc:  # noqa: BLE001 - reported to the parent, which decides
            reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]}
        out.write(json.dumps(reply, separators=(",", ":")) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
