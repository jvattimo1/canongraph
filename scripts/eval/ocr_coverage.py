"""Image-only coverage after a build: how many files were OCR'd, how many still produced no text,
and why. COUNTS ONLY — no file names.

  python ocr_coverage.py <memory-home> [--build-meta '<json from the BUILD line>']

OCR'd = documents whose extraction_meta.ocr read at least one page (status ok). "No text" and its
reasons come from the build's `not_added` tally (reason_code -> count), when given.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sqlite3
import sys


def coverage(home: str, build_meta: dict | None = None) -> dict:
    cand = glob.glob(os.path.join(home, "**", "log.sqlite"), recursive=True)
    out = {"documents": 0, "ocr_files": 0, "ocr_pages": 0, "ocr_garbled_replaced_pages": 0,
           "ocr_attempted_unavailable": 0, "ocr_attempted_failed": 0,
           "no_text_files": 0, "no_text_reasons": {}}
    if cand:
        conn = sqlite3.connect(f"file:{cand[0]}?mode=ro", uri=True)
        for (raw,) in conn.execute("SELECT extraction_meta FROM document"):
            out["documents"] += 1
            try:
                meta = json.loads(raw) if isinstance(raw, str) else (raw or {})
            except ValueError:
                continue
            o = (meta or {}).get("ocr") or {}
            if o.get("status") == "ok" and (o.get("pages_ocr") or 0) > 0:
                out["ocr_files"] += 1
                out["ocr_pages"] += int(o.get("pages_ocr") or 0)
            elif o.get("status") == "unavailable":
                out["ocr_attempted_unavailable"] += 1
            elif o.get("status") == "failed":
                out["ocr_attempted_failed"] += 1
            out["ocr_garbled_replaced_pages"] += int(o.get("garbled_replaced") or 0)
    na = (build_meta or {}).get("not_added") or {}
    out["no_text_reasons"] = dict(sorted(na.items()))
    out["no_text_files"] = sum(na.values())
    return out


def render(c: dict) -> str:
    lines = [f"documents {c['documents']} · OCR'd files {c['ocr_files']} ({c['ocr_pages']} pages)"
             f" · garbled text layers replaced by OCR on {c['ocr_garbled_replaced_pages']} pages",
             f"files with no text: {c['no_text_files']}"]
    for k, v in c["no_text_reasons"].items():
        lines.append(f"  {k}: {v}")
    if c["ocr_attempted_unavailable"] or c["ocr_attempted_failed"]:
        lines.append(f"documents where OCR was unavailable {c['ocr_attempted_unavailable']}, "
                     f"failed {c['ocr_attempted_failed']}")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("home")
    ap.add_argument("--build-meta", default="")
    a = ap.parse_args()
    meta = None
    if a.build_meta:
        try:
            meta = json.loads(a.build_meta)
        except ValueError:
            pass
    print(render(coverage(a.home, meta)))
