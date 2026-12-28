"""Grade the FINAL session of an episode with the frozen Round 3 grader, plus the two Round 4 rules:

* `no_cite` questions (the answer lives only in an earlier session's conversation, no document states it)
  are graded on the answer alone: citations_valid is vacuously true and cited_correct == correct.
* the abstain bookkeeping the per-group metrics need (`abstained`, `false_abstain`).
"""
from __future__ import annotations

from typing import Any, Dict

import common  # noqa: F401
import grade as GR            # noqa: E402
import episodes as EP         # noqa: E402


def grade_episode(ep: Dict[str, Any], final_text: str, index) -> Dict[str, Any]:
    q = EP.question_view(ep)
    g = GR.grade(q, final_text or "", index)
    g["group"] = ep["group"]
    if q.get("no_cite") and q["answer_type"] != "abstain":
        g["citations_valid"] = True
        g["cited_correct"] = bool(g.get("correct"))
        g["needs_cite"] = False
    else:
        g["needs_cite"] = q["answer_type"] != "abstain"
    g["false_abstain"] = bool(g.get("abstained")) and q["answer_type"] != "abstain" and not g.get("correct")
    return g
