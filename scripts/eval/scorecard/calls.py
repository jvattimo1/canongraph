"""Call accuracy on fictional calls spoken by macOS `say`: word error rate, correct speaker, and
correct figures and names. Synthetic speech is clean, so read this as a ceiling and a regression
check, not as accuracy on a real meeting.   python calls.py OUT_DIR"""
import json
import os
import re
import sys
import wave

import numpy as np

sys.path.insert(0, os.environ["CG_SCORECARD_TESTS"])
import _call_audio as A  # noqa: E402

CALLS = {
    "pricing": ([("A", "Thanks for joining. Harbor Foods closed the year with revenue of forty eight million dollars."),
                 ("B", "Meridian Capital has it at forty six million. Can Dana Kline confirm which number is right?"),
                 ("A", "Dana will send the bridge on Friday. Adjusted EBITDA was six point one million dollars."),
                 ("B", "Understood. Net revenue retention was ninety nine percent, and we expect pricing to land in March."),
                 ("A", "Correct. Priya Rao owns the pricing plan and will confirm the churn by Tuesday.")],
                ["harbor foods", "forty eight million", "forty six million", "meridian capital", "dana kline",
                 "six point one million", "ninety nine percent", "priya rao"]),
    "systems": ([("B", "Let's cover systems. How many customers are on the Northwind platform today?"),
                 ("A", "Two thousand one hundred customers, and the migration finishes in September."),
                 ("B", "What does the contract with Tarnwick Logistics cost each year?"),
                 ("A", "Four hundred thousand dollars a year, with a thirty day notice period."),
                 ("B", "Thank you. Marcus Webb will review the renewal next week.")],
                ["northwind", "two thousand one hundred", "september", "tarnwick logistics",
                 "four hundred thousand", "thirty day", "marcus webb"]),
}
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))


def norm(s):
    s = s.lower().replace(",", "").replace("-", " ").replace("%", " percent ")
    return re.sub(r"[^a-z0-9. ]+", " ", s).replace(". ", " ").strip(" .")


def said(n):
    """A small number in words, so "48" and "forty eight" compare equal."""
    if n < 20:
        return ONES[n]
    if n < 100:
        t = next(k for k, v in TENS.items() if v == n - n % 10)
        return t if n % 10 == 0 else f"{t} {ONES[n % 10]}"
    if n < 1000:
        return f"{ONES[n // 100]} hundred" + (f" {said(n % 100)}" if n % 100 else "")
    return f"{said(n // 1000)} thousand" + (f" {said(n % 1000)}" if n % 1000 else "")


def worded(s):
    s = norm(s)
    s = re.sub(r"(\d+)\.(\d)\b", lambda m: f"{said(int(m[1]))} point {said(int(m[2]))}", s)
    s = re.sub(r"\b\d{1,6}\b", lambda m: said(int(m[0])), s)
    return re.sub(r"\s+", " ", s).strip()


def wer(ref, hyp):
    a, b = ref.split(), hyp.split()
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1] / max(1, len(a))


def main():
    from canongraph.calls import transcribe
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    res, tw, te, kn, kh, sn, sh, secs, audio = {}, 0, 0.0, 0, 0, 0, 0, 0.0, 0.0
    for name, (script, keys) in CALLS.items():
        path, _s, timeline = A.build(out, name, script)
        tr, stats = transcribe.transcribe_file(path, name)
        segs = tr.segments
        ref = worded(" ".join(t for _w, t in script))
        hyp = worded(" ".join(s.text for s in segs))
        e = wer(ref, hyp)
        words = len(ref.split())
        tw, te = tw + words, te + e * words
        found = [k for k in keys if worded(k) in hyp]
        kn, kh = kn + len(keys), kh + len(found)
        # best mapping of detected speakers to the two true voices, by speech time
        votes = {}
        for s in segs:
            mid = (s.start_s + s.end_s) / 2
            who = next((w for w, a, b in timeline if a <= mid <= b), None)
            votes.setdefault(s.speaker, {}).setdefault(who, 0.0)
            votes[s.speaker][who] += s.end_s - s.start_s
        total = sum(sum(v.values()) for v in votes.values()) or 1.0
        right = sum(max(v.values()) for v in votes.values())
        sn, sh = sn + 1, sh + right / total
        secs, audio = secs + stats.get("seconds", 0), audio + stats.get("audio_s", 0)
        res[name] = {"wer": round(e, 3), "keys": f"{len(found)}/{len(keys)}", "speakers": len(votes), "missed": sorted(set(keys) - set(found)), "heard": hyp}
    print(json.dumps({"word_error_rate": round(te / max(1, tw), 3), "key_terms_right": kh, "key_terms": kn,
                      "speaker_time_right": round(sh / max(1, sn), 3), "x_realtime": round(audio / max(secs, .01), 1), "calls": res}))


main()
