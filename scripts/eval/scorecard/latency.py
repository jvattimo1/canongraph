"""Agent-facing response time: every planted lookup in a memory, three passes, cold first call kept
apart.   python latency.py PROFILE GOLD.json"""
import json
import statistics as st
import sys
import time

from canongraph import profile as P, slim
import canongraph.server as S

P.set_active_profile(sys.argv[1])
S._reset_backend()
gold = json.load(open(sys.argv[2], encoding="utf-8"))
qs = sorted({f"{gold['short']} {c['label']} {c['period_label']}" for c in gold["cells"]})[:40]
t = time.perf_counter()
slim.search(qs[0])
cold = time.perf_counter() - t
ms = []
for _ in range(3):
    for q in qs:
        t = time.perf_counter()
        slim.search(q)
        ms.append((time.perf_counter() - t) * 1000)
ms.sort()
print(json.dumps({"cold_ms": round(cold * 1000), "p50_ms": round(st.median(ms), 1),
                  "p95_ms": round(ms[int(len(ms) * .95)], 1), "n": len(ms)}))
