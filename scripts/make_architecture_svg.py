"""Draw the README's architecture diagram: docs/images/architecture-{light,dark}.svg.

Run `python scripts/make_architecture_svg.py` after changing the words. The layers match the website's
"Look inside" (site/src/lib/layers.ts)."""
from pathlib import Path

ROWS = [  # top to bottom: layer, what it does, colour, boxes
    ("6  Your AI apps", "where you ask", "#64748b", ["Claude", "Codex", "Cursor", "Warp"]),
    ("5  Recall", "finds the best passages", "#0891b2", ["Search by word,|meaning and links", "Best passages|ranked first", "Counts and sums|run as code"]),
    ("4  Graph", "shows what connects", "#4d9a48", ["People and|companies", "Products, projects|and contracts", "Documents, dates|and versions"]),
    ("3  Memory", "one folder per project", "#c08a1e", ["Word|index", "Meaning|index", "Data|tables", "History of|changes"]),
    ("2  Unpacking", "keeps every place", "#8468d8", ["Passages with|page or slide", "Tables, down|to the cell", "Transcripts with|speaker and minute"]),
    ("1  Your files and calls", "never changed", "#3b82c4", ["Files and|watched folders", "Calls you|record or add", "Other tools, via|your AI app"]),
]
THEMES = {"light": dict(row="#f6f8fa", line="#d0d7de", box="#ffffff", text="#1f2328", dim="#59636e"),
          "dark": dict(row="#151b23", line="#3d444d", box="#0d1117", text="#f0f6fc", dim="#9198a1")}
W, H, GAP, X, RW = 1080, 92, 16, 64, 952


def draw(c: dict) -> str:
    total = len(ROWS) * (H + GAP) - GAP
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {total + 52}" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">',
           "<title>CanonGraph in six layers. Files go up from the bottom; questions go down from the AI apps and passages come back up; saved notes go to memory.</title>",
           f'<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{c["dim"]}"/></marker></defs>']
    y_of = {}
    for i, (name, sub, color, boxes) in enumerate(ROWS):
        y = i * (H + GAP); y_of[name[0]] = y
        out.append(f'<rect x="{X}" y="{y + .5}" width="{RW}" height="{H - 1}" rx="12" fill="{c["row"]}" stroke="{c["line"]}"/>')
        out.append(f'<rect x="{X + 14}" y="{y + 20}" width="5" height="{H - 40}" rx="2.5" fill="{color}"/>')
        out.append(f'<text x="{X + 34}" y="{y + 43}" font-size="20" font-weight="600" fill="{c["text"]}">{name}</text>')
        out.append(f'<text x="{X + 34}" y="{y + 66}" font-size="15" fill="{c["dim"]}">{sub}</text>')
        left, room = X + 236, RW - 236 - 16
        bw = (room - 12 * (len(boxes) - 1)) / len(boxes)
        for k, label in enumerate(boxes):
            bx, lines = left + k * (bw + 12), label.split("|")
            out.append(f'<rect x="{bx:.1f}" y="{y + 14}" width="{bw:.1f}" height="{H - 28}" rx="9" fill="{c["box"]}" stroke="{color}" stroke-opacity=".65"/>')
            for n, t in enumerate(lines):
                out.append(f'<text x="{bx + bw / 2:.1f}" y="{y + H / 2 + 5.5 + (n - (len(lines) - 1) / 2) * 21:.1f}" font-size="16" text-anchor="middle" fill="{c["text"]}">{t}</text>')
    line = f'fill="none" stroke="{c["dim"]}" stroke-width="2"'
    mid = lambda k: y_of[k] + H / 2
    side = lambda x, y, t, turn: f'<text transform="translate({x} {y}) rotate({turn})" font-size="15" text-anchor="middle" fill="{c["dim"]}">{t}</text>'
    out += [f'<path d="M{X} {mid("1")}H40V{mid("4")}H{X - 4}" {line} marker-end="url(#a)"/>', side(28, (mid("1") + mid("4")) / 2, "a new file goes up", -90),
            f'<path d="M{X + RW + 4} {mid("6")}H{W - 40}V{mid("3")}H{X + RW + 4}" {line} marker-start="url(#a)" marker-end="url(#a)"/>',
            side(W - 28, (mid("6") + mid("3")) / 2, "questions go down, passages come up", 90),
            f'<text x="{W / 2}" y="{total + 36}" font-size="16" text-anchor="middle" fill="{c["dim"]}">Notes and decisions you save go back into Memory, ready for the next session in any app.</text>', "</svg>"]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    here = Path(__file__).resolve().parent.parent / "docs" / "images"
    for theme, colours in THEMES.items():
        (here / f"architecture-{theme}.svg").write_text(draw(colours))
