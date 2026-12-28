"""Run the P1 prose-event pass on a memory COPY.
usage: events_run.py <home> <profile> <out.json> [--items N] [--minutes M] [--usd X] [--dry] [--only a,b] [--limit N]
       [--model m] [--verify-model m] [--kinds email,meeting_notes,ic_memo,teaser] [--dump-prompts DIR] [--no-write]"""
import argparse, json, os, sys, time, uuid
REPO = os.environ.get("REPO", os.path.expanduser("~/context-graph-poc/.worktrees/cg42-p1"))
sys.path.insert(0, REPO + "/scripts/eval"); sys.path.insert(0, REPO)
ap = argparse.ArgumentParser()
ap.add_argument("home"); ap.add_argument("profile"); ap.add_argument("out")
ap.add_argument("--items", type=int, default=2000); ap.add_argument("--minutes", type=float, default=240)
ap.add_argument("--usd", type=float, default=60); ap.add_argument("--dry", action="store_true")
ap.add_argument("--only"); ap.add_argument("--limit", type=int)
ap.add_argument("--model"); ap.add_argument("--verify-model")
ap.add_argument("--kinds", default="email,meeting_notes,ic_memo")
ap.add_argument("--dump-prompts"); ap.add_argument("--no-write", action="store_true")
a = ap.parse_args()
os.environ.setdefault("CG_SPINE_ASYNC", "off")
import graph_quality as GQ
S = GQ._bind_home(a.home, a.profile)
from canongraph import prose_events as PE, linking
caller = linking.claude_caller
if a.dump_prompts:
    os.makedirs(a.dump_prompts, exist_ok=True)
    def caller(prompt, model, _c=linking.claude_caller):
        t, u = _c(prompt, model)
        with open(os.path.join(a.dump_prompts, f"{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}.txt"), "w") as fh:
            fh.write(prompt + "\n\n=== ANSWER (" + str(model) + ") ===\n" + t)
        return t, u
only = a.only.split(",") if a.only else None
if a.limit and not only:
    st = S._store()
    docs = PE.prose_docs(st, a.kinds.split(","))
    only = [d["doc_id"] for d in docs[:a.limit]]
out = PE.run(S, max_items=a.items, max_minutes=a.minutes, max_usd=a.usd, caller=caller, verifier=caller,
             model=a.model, verify_model=a.verify_model, kinds=a.kinds.split(","), only=only,
             dry_run=a.dry, check_consent=False, write=not a.no_write)
json.dump(out, open(a.out, "w"), indent=1, default=str)
print(json.dumps(out, default=str)[:3000])
