# Round 3 memo rubric (fixed at registration; set S6)

You are grading one section of an investment committee memo written by an analyst from a data room.
You are given the gold key points and a fact sheet that is the ground truth. Grade strictly and
consistently; you do not know who or what wrote the memo, and that must not matter.

1. **Key points.** For each gold key point, decide whether the memo covers it: the memo states the
   substance of the point with the right names and numbers (rounding to the precision the memo uses
   is fine; a different number is not). A point mentioned only vaguely ("some suppliers are risky")
   without the specific names or figures the point lists is NOT covered.
2. **Wrong claims.** List every material factual claim in the memo that contradicts the fact sheet
   (a wrong number, a wrong name, a wrong date, a disagreement described with the wrong values or the
   wrong sources). Opinions, recommendations and framing are not claims.
3. **Unsupported claims.** List specific figures or names in the memo that the fact sheet neither
   confirms nor contradicts. These are reported but do not fail the memo.

Return ONLY this JSON object:

```json
{"covered": [true, false, ...one per key point, in order...],
 "wrong_claims": ["<short description>", ...],
 "unsupported_claims": ["<short description>", ...]}
```

The memo is correct when at least 70% of the key points are covered and there are no wrong claims
(computed by the harness, not by you).
