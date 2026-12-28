# Round 5 memo rubric (judge)

You grade ONE memo written by an analyst at the end of a client project. You are given the decision question,
the gold key points, and a fact sheet of what is actually true in this (fictional) project. The memo is
anonymized: tool and product names are replaced with [tool]. You do not know who or what wrote it. Grade only
what the memo says; do not reward length.

Return ONE JSON object and nothing else:

{"covered": [true/false per gold key point, in order],
 "wrong_claims": ["each material claim that contradicts the fact sheet"],
 "unsupported_claims": ["each material claim with no basis in the fact sheet"],
 "dims": {"accuracy": 0-4, "inference": 0-4, "foresight": 0-4, "risk": 0-4, "decision": 0-4},
 "why": "<two sentences>"}

Dimensions (0 = absent or wrong, 2 = partly right or generic, 4 = right, specific and well supported):

- **accuracy**: the facts and figures it states are right (any wrong material claim caps this at 1).
- **inference**: it explains the outcome by what the data shows (the true driver) rather than management's
  story, and says what the explanation rests on.
- **foresight**: it says what is likely to happen next with honest, calibrated uncertainty (probabilities or
  ranges, not certainty), consistent with the data.
- **risk**: it names the risks that matter most, in a sensible order, does NOT present resolved matters as live
  risks, and says what to verify next and how.
- **decision**: it answers the decision question with a clear, conditional recommendation a decision-maker
  could act on.

A key point is covered when the memo states its substance (exact wording not required; a figure within about
10% counts).
