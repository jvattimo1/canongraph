"""The release report: report.json (machine), report.md (read in a terminal / PR), report.html
(standalone page — screenshots, collapsible failure logs, the manual checklist with checkboxes).

Everything is written into one directory; screenshots and logs are referenced RELATIVELY so the
directory can be zipped and sent as-is."""
from __future__ import annotations

import html
import json
import os
from typing import Any, Dict, List

ICON = {"pass": "✅", "fail": "❌", "warn": "⚠️", "skip": "⏭️", "todo": "📝", "running": "…"}
WORD = {"pass": "PASS", "fail": "FAIL", "warn": "WARN", "skip": "SKIP", "todo": "TO DO",
        "running": "…"}

# What automation cannot reach: the native window and the OS around it. ~5 minutes.
MANUAL_CHECKLIST = [
    ("Install + launch", [
        "Copy the built CanonGraph.app to /Applications (or open the DMG) and launch it from Finder — "
        "not from a terminal — first launch shows the window within ~5 s, no Gatekeeper block "
        "(or the expected one for an unsigned build)",
        "The engine-status dot turns ready; Settings → Diagnostics shows the engine version you built",
    ]),
    ("Native file paths", [
        "Drag a PDF from Finder onto the window → it appears in Library and indexes",
        "Library → Add folder… opens the NATIVE folder picker; pick a small folder → it is watched",
        "macOS asks for Desktop/Documents/Downloads access the first time (TCC) with a clear reason, "
        "and denying it shows a readable 'no access' state instead of a spinner",
        "Drop a file into the CanonGraph Inbox folder in Finder → it is ingested within seconds",
        "Reveal in Finder on a document opens Finder with the file selected",
    ]),
    ("Local model", [
        "Settings → Models: start a model download → progress moves, can be cancelled, resumes; "
        "a finished model starts (status ready) and Ask writes a cited answer",
        "Quit while the model is running → no llama-server left behind (Activity Monitor)",
    ]),
    ("Distribution (DMG, updates, connect)", [
        "Open CanonGraph-<version>-arm64.dmg from Finder in LIGHT and in DARK mode: the background "
        "shows, the app sits on the left plate and Applications on the right, both labels are "
        "readable; drag the app onto Applications and launch it from /Applications",
        "Signed + notarized build only: download the DMG through a browser (so it is quarantined), "
        "open it on a Mac that has never run CanonGraph → no Gatekeeper warning beyond 'downloaded "
        "from the internet'",
        "UPDATE install + restart: build and launch version N from /Applications, serve a signed "
        "N+1 release in a staging releases repo (docs/RELEASING.md, 'Testing an update end to "
        "end'), launch with CG_UPDATE_FEED pointing at its https feed → the 'Update available' pill appears → Install and restart → the app "
        "comes back as N+1 (Settings → Diagnostics → Version) with the same memory",
        "Settings → Connections → Claude Desktop → Connect, restart Claude Desktop → ask it 'what "
        "do you know about …' → it answers from this memory while the app stays open",
        "Settings → Connections → Claude Code → Connect → the preview lists skills, hooks and the "
        "server → Install → a new `claude` session shows /canongraph-recall and the memory digest; "
        "Remove from Claude Code… removes them",
        "Move CanonGraph.app to another folder, relaunch it once → the connected clients still start",
    ]),
    ("Menu + lifecycle", [
        "App menu → About shows the right version; ⌘Q quits; the engine process is gone after quit",
        "Relaunch → the same memory opens, documents and facts are still there",
        "'Open in Claude Code / Codex' opens Terminal with the agent attached to this memory",
    ]),
]


def stage_status(checks: List[Dict[str, Any]], skipped: bool = False) -> str:
    if skipped:
        return "skip"
    st = {c["status"] for c in checks}
    if "fail" in st:
        return "fail"
    if "warn" in st:
        return "warn"
    if st and st <= {"skip"}:
        return "skip"
    return "pass"


def overall(stages: List[Dict[str, Any]]) -> str:
    st = {s["status"] for s in stages} - {"todo"}
    return "fail" if "fail" in st else ("warn" if "warn" in st else "pass")


def _fmt_s(s: float) -> str:
    s = int(round(s or 0))
    return f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


def write_all(out_dir: str, meta: Dict[str, Any], stages: List[Dict[str, Any]]) -> Dict[str, str]:
    data = {"meta": meta, "verdict": overall([s for s in stages if s["status"] != "skip"] or stages),
            "stages": stages, "manual_checklist": MANUAL_CHECKLIST}
    with open(os.path.join(out_dir, "report.json"), "w") as fh:
        json.dump(data, fh, indent=1, default=str)
    md = render_md(data, out_dir)
    with open(os.path.join(out_dir, "report.md"), "w") as fh:
        fh.write(md)
    with open(os.path.join(out_dir, "report.html"), "w") as fh:
        fh.write(render_html(data, out_dir))
    return {k: os.path.join(out_dir, f"report.{k}") for k in ("md", "html", "json")}


def _screens(out_dir: str) -> Dict[str, List[str]]:
    root = os.path.join(out_dir, "screenshots")
    groups: Dict[str, List[str]] = {}
    if os.path.isdir(root):
        for g in sorted(os.listdir(root)):
            d = os.path.join(root, g)
            if os.path.isdir(d):
                groups[g] = [f"screenshots/{g}/{f}" for f in sorted(os.listdir(d)) if f.endswith(".png")]
    return groups


def render_md(data: Dict[str, Any], out_dir: str) -> str:
    m, stages = data["meta"], data["stages"]
    L = [f"# CanonGraph release gate — {WORD[data['verdict']]} {ICON[data['verdict']]}", "",
         f"- **When:** {m['started']} → {m.get('finished', '…')} ({_fmt_s(m.get('seconds', 0))})",
         f"- **Tree:** `{m['branch']}` @ `{m['head']}`{' (dirty)' if m.get('dirty') else ''}",
         f"- **Mode:** {m['mode']} · engine under test: {m.get('engine') or 'n/a'}",
         f"- **Command:** `{m['command']}`", "",
         "| # | Stage | Result | Time | Checks |", "|---|---|---|---|---|"]
    for s in stages:
        n = {k: sum(c["status"] == k for c in s["checks"]) for k in ("pass", "fail", "warn", "skip")}
        summ = " · ".join(f"{v} {k}" for k, v in n.items() if v) or (s.get("reason") or "")
        L.append(f"| {s['num']} | {s['title']} | {ICON[s['status']]} {WORD[s['status']]} | "
                 f"{_fmt_s(s['seconds'])} | {summ} |")
    fails = [(s, c) for s in stages for c in s["checks"] if c["status"] == "fail"]
    warns = [(s, c) for s in stages for c in s["checks"] if c["status"] == "warn"]
    if fails:
        L += ["", "## Failures", ""]
        for s, c in fails:
            L.append(f"- **{s['title']} — {c['name']}**: {_one(c.get('detail'))}")
    if warns:
        L += ["", "## Warnings", ""]
        for s, c in warns:
            L.append(f"- **{s['title']} — {c['name']}**: {_one(c.get('detail'))}")
    L += ["", "## Stages", ""]
    for s in stages:
        L.append(f"### {s['num']} · {s['title']} — {ICON[s['status']]} {WORD[s['status']]} "
                 f"({_fmt_s(s['seconds'])})")
        if s.get("reason"):
            L.append(f"_{s['reason']}_")
        L.append("")
        for c in s["checks"]:
            t = f" ({c['seconds']}s)" if c.get("seconds") else ""
            L.append(f"- {ICON[c['status']]} {c['name']}{t}" + (f" — {_one(c['detail'])}" if c.get("detail") else ""))
        for c in s["checks"]:
            if c["status"] == "fail" and c.get("tail"):
                L += ["", f"<details><summary>log tail — {c['name']} (`{c.get('log', '')}`)</summary>",
                      "", "```", c["tail"], "```", "</details>"]
        if s.get("logs"):
            L.append("")
            L.append("Logs: " + ", ".join(f"[`{os.path.basename(p)}`]({p})" for p in s["logs"]))
        L.append("")
    shots = _screens(out_dir)
    if shots:
        L += ["## Screenshots", ""]
        for g, fs in shots.items():
            L.append(f"**{g}** ({len(fs)}): " + ", ".join(f"[{os.path.basename(f)}]({f})" for f in fs))
            L.append("")
    L += ["## Manual checklist (≈5 min — what automation cannot reach)", ""]
    for sec, items in MANUAL_CHECKLIST:
        L.append(f"**{sec}**")
        L += [f"- [ ] {i}" for i in items]
        L.append("")
    return "\n".join(L) + "\n"


def _one(s: Any, n: int = 700) -> str:
    s = str(s or "").strip()
    first = s.split("\nTraceback", 1)[0].replace("\n", " ⏎ ")
    return first[:n] + ("…" if len(first) > n else "")


CSS = """
:root{--bg:#f7f7f5;--fg:#1d1d1b;--mut:#6b6b66;--card:#fff;--line:#e4e3de;--pass:#1f7a3f;
--fail:#b3261e;--warn:#9a6700;--skip:#6b6b66;--code:#f0efea}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#161615;--fg:#ecebe6;
--mut:#9d9c96;--card:#1f1f1d;--line:#34332f;--pass:#5bbf7f;--fail:#f2867c;--warn:#e0b04a;
--skip:#9d9c96;--code:#262623;color-scheme:dark}}
:root[data-theme=dark]{--bg:#161615;--fg:#ecebe6;--mut:#9d9c96;--card:#1f1f1d;--line:#34332f;
--pass:#5bbf7f;--fail:#f2867c;--warn:#e0b04a;--skip:#9d9c96;--code:#262623;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.5 -apple-system,BlinkMacSystemFont,"Inter","Segoe UI",sans-serif;padding:0 16px}
main{max-width:1100px;margin:0 auto;padding-block:32px 64px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 12px}
.meta{color:var(--mut);font-size:13px}.meta code{font-size:12px}
.verdict{display:inline-block;font-weight:700;padding:2px 10px;border-radius:999px;margin-left:8px;
font-size:14px;vertical-align:middle;color:#fff}
.v-pass{background:var(--pass)}.v-fail{background:var(--fail)}.v-warn{background:var(--warn)}
.v-skip{background:var(--skip)}
table{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line);
border-radius:10px;overflow:hidden}th,td{text-align:left;padding:8px 12px;border-bottom:1px solid var(--line);
vertical-align:top}th{font-size:12px;color:var(--mut);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
.tw{overflow-x:auto}.s-pass{color:var(--pass)}.s-fail{color:var(--fail)}.s-warn{color:var(--warn)}
.s-skip{color:var(--skip)}.st{font-weight:700;white-space:nowrap}
.stage{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:12px 0;padding:4px 16px 12px}
.stage>summary{cursor:pointer;padding:10px 0;font-weight:600;list-style:none}
.stage>summary::-webkit-details-marker{display:none}
.check{display:flex;gap:10px;padding:5px 0;border-top:1px dashed var(--line)}
.check .n{font-weight:500}.check .d{color:var(--mut);white-space:pre-wrap;word-break:break-word;font-size:13px}
.check .t{margin-left:auto;color:var(--mut);font-size:12px;white-space:nowrap}
pre{background:var(--code);padding:10px;border-radius:8px;overflow-x:auto;font-size:12px;max-height:420px}
details.tail>summary{cursor:pointer;color:var(--fail);font-size:13px}
.shots{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}
.shots a{display:block;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden;
color:var(--mut);text-decoration:none;font-size:11px}.shots img{display:block;width:100%;aspect-ratio:16/10;
object-fit:cover;object-position:top}.shots span{display:block;padding:4px 8px}
a{color:inherit}.s-todo{color:var(--warn)}
.skipped{color:var(--mut);font-size:13px;margin:8px 0}
.manual label{display:flex;gap:8px;padding:4px 0}.manual h3{font-size:14px;margin:14px 0 4px}
.logs a{color:var(--mut);font-size:12px;margin-right:10px}
"""


def render_html(data: Dict[str, Any], out_dir: str) -> str:
    e = html.escape
    m, stages = data["meta"], data["stages"]
    v = data["verdict"]
    H = [f"<title>CanonGraph release gate</title><style>{CSS}</style><main>",
         f"<h1>CanonGraph release gate <span class='verdict v-{v}'>{WORD[v]}</span></h1>",
         f"<div class='meta'>{e(m['started'])} → {e(str(m.get('finished', '…')))} · "
         f"{_fmt_s(m.get('seconds', 0))} · <code>{e(m['branch'])}</code> @ <code>{e(m['head'])}</code>"
         f"{' (dirty)' if m.get('dirty') else ''} · {e(m['mode'])}<br>engine under test: "
         f"<code>{e(str(m.get('engine') or 'n/a'))}</code><br><code>{e(m['command'])}</code></div>",
         "<h2>Stages</h2><div class='tw'><table><tr><th>#</th><th>Stage</th><th>Result</th>"
         "<th>Time</th><th>Checks</th></tr>"]
    for s in stages:
        n = {k: sum(c["status"] == k for c in s["checks"]) for k in ("pass", "fail", "warn", "skip")}
        summ = " · ".join(f"{val} {k}" for k, val in n.items() if val) or e(s.get("reason") or "")
        H.append(f"<tr><td>{s['num']}</td><td><a href='#st{s['num']}'>{e(s['title'])}</a></td>"
                 f"<td class='st s-{s['status']}'>{WORD[s['status']]}</td><td>{_fmt_s(s['seconds'])}</td>"
                 f"<td>{summ}</td></tr>")
    H.append("</table></div>")
    fails = [(s, c) for s in stages for c in s["checks"] if c["status"] == "fail"]
    if fails:
        H.append("<h2>Failures</h2><ul>")
        for s, c in fails:
            H.append(f"<li><b>{e(s['title'])} — {e(c['name'])}</b>: {e(_one(c.get('detail')))}</li>")
        H.append("</ul>")
    H.append("<h2>Details</h2>")
    idle = [s for s in stages if not s["checks"]]
    if idle:
        H.append("<div class='skipped'>No checks ran: " + " · ".join(
            f"<span id='st{s['num']}'>{s['num']} {e(s['title'])} ({e(s.get('reason') or WORD[s['status']])})</span>"
            for s in idle) + "</div>")
    for s in stages:
        if not s["checks"]:
            continue
        opened = " open" if s["status"] in ("fail", "warn") else ""
        H.append(f"<details class='stage' id='st{s['num']}'{opened}><summary>{s['num']} · {e(s['title'])} — "
                 f"<span class='s-{s['status']}'>{WORD[s['status']]}</span> "
                 f"<span class='meta'>({_fmt_s(s['seconds'])})</span></summary>")
        if s.get("reason"):
            H.append(f"<div class='meta'>{e(s['reason'])}</div>")
        for c in s["checks"]:
            t = f"{c['seconds']}s" if c.get("seconds") else ""
            H.append(f"<div class='check'><span class='st s-{c['status']}'>{WORD[c['status']]}</span>"
                     f"<div><div class='n'>{e(c['name'])}</div>"
                     + (f"<div class='d'>{e(str(c.get('detail'))[:3000])}</div>" if c.get("detail") else "")
                     + (f"<details class='tail'><summary>log tail ({e(c.get('log', ''))})</summary>"
                        f"<pre>{e(c['tail'])}</pre></details>" if c.get("tail") else "")
                     + f"</div><span class='t'>{t}</span></div>")
        if s.get("logs"):
            H.append("<div class='logs'>logs: " + "".join(
                f"<a href='{e(p)}'>{e(os.path.basename(p))}</a>" for p in s["logs"]) + "</div>")
        H.append("</details>")
    shots = _screens(out_dir)
    if shots:
        H.append("<h2>Screenshots</h2>")
        for g, fs in shots.items():
            H.append(f"<h3>{e(g)} <span class='meta'>({len(fs)})</span></h3><div class='shots'>")
            for f in fs:
                H.append(f"<a href='{e(f)}'><img loading='lazy' src='{e(f)}' alt=''>"
                         f"<span>{e(os.path.basename(f))}</span></a>")
            H.append("</div>")
    H.append("<h2>Manual checklist <span class='meta'>≈5 minutes — what automation cannot reach"
             "</span></h2><div class='manual'>")
    for sec, items in MANUAL_CHECKLIST:
        H.append(f"<h3>{e(sec)}</h3>")
        H += [f"<label><input type='checkbox'> <span>{e(i)}</span></label>" for i in items]
    H.append("</div></main>")
    return "\n".join(H)
