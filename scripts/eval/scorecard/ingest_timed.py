"""Import files into an eval memory and report how long search and extraction took. Runs against
whatever `canongraph` is first on PYTHONPATH.   python ingest_timed.py PROFILE TOPOLOGY FILE [FILE...]"""
import json
import os
import sys
import time

home = os.path.realpath(os.environ["CANONGRAPH_HOME"])
if home.startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
    raise SystemExit("CANONGRAPH_HOME must be an eval copy")
from canongraph import llm, profile as P  # noqa: E402
import canongraph.server as S  # noqa: E402
import pypdfium2 as pdfium  # noqa: E402

name, topo, files = sys.argv[1], sys.argv[2], sys.argv[3:]
llm.clear_endpoint()
P.create_profile(name, topology_src=topo)
P.set_active_profile(name)
S._reset_backend()
pages = sum(len(pdfium.PdfDocument(f)) for f in files if f.endswith(".pdf"))
t0 = time.monotonic()
failed = 0
for f in files:
    try:
        S.ingest_file(f)
    except Exception:  # noqa: BLE001
        failed += 1
searchable = time.monotonic() - t0
S.wait_for_extraction(7200)
total = time.monotonic() - t0
print(json.dumps({"files": len(files), "pages": pages, "failed": failed,
                  "searchable_s": round(searchable, 1), "extracted_s": round(total, 1)}))
