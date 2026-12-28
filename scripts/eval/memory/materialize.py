#!/usr/bin/env python3
"""cg241 - bring a project made by an older `make_project.py --shape real` up to date: materialize the
observation events into the `observation` table (the generator now does it itself).

    python scripts/eval/memory/materialize.py --home DIR
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    a = ap.parse_args()
    import profile_open as po
    po._env(a.home)
    from canongraph import server as S, profile as P
    P.set_active_profile("synth")
    st = S._store()
    t0 = time.time()
    with st.write_lock():
        st.apply_incremental()
    print("observation rows:", st.query("SELECT COUNT(*) n FROM observation")[0]["n"],
          f"{time.time() - t0:.0f}s")
