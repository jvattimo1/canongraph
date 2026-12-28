"""Round 4 raw-folder baseline (arm A0, and the messy pair A0m / B2m).

A0   Claude on the ORIGINAL files, as a user would point it at a folder: no `_text/` mirror, no hint that one
     exists, the stock tools (Bash, Read, Grep, Glob, Write, Edit) and whatever the machine already has. We do
     not install anything; `environment()` records exactly what is present so the result can be read against it.
A0m / B2m  the same two arms on the MESSY copy of the rooms (`RUN/corpora_messy`, `RUN/homes_messy`).

The messy copy is generated deterministically from the clean rooms (same file names, same paths, same
modification times, same pages / sheets / facts), so gold and the citation checker (which always read the CLEAN
rooms) are unchanged. Three kinds of noise, each of which a real data room has:

  scanned    "07 Technology Due Diligence Report.pdf" becomes an image-only PDF (no text layer; pdftotext
             returns nothing; the page text is only pixels, slightly rotated, with speckle)
  figures    "01 Confidential Information Memorandum.pdf" keeps its prose as text but its figures (the
             `$..k ARR` customer lines and the financial-summary table) are drawn as images, as a slide deck
             exported to PDF does with a pasted chart / table. (The rooms hold no .pptx; adding one would add a
             document and change gold, so the deck case is a deck exported to PDF.)
  workbook   "03 Supplier and Contract Register.xlsx" gets a merged title, merged group-banner cells above the
             header (in the blank row 3, so no data row moves) and a hidden sheet of lookup lists

    python scripts/eval/round4/rawfolder.py messy --run RUN        # RUN/corpora_messy + RUN/messy_meta.json
    python scripts/eval/round4/rawfolder.py probe --run RUN        # exposure probe: A0 workspaces hold no mirror
    python scripts/eval/round4/rawfolder.py env                    # what the A0 agent's Bash will find
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import zlib
from typing import Any, Dict, List, Optional, Tuple

import common  # noqa: F401
import mirror as MI            # noqa: E402

HERE, REPO = common.HERE, common.REPO
SEED = 20261028
SCAN_FILE = "07 Technology Due Diligence Report.pdf"
FIGURES_FILE = "01 Confidential Information Memorandum.pdf"
WORKBOOK_FILE = "03 Supplier and Contract Register.xlsx"
MESSY_FILES = (SCAN_FILE, FIGURES_FILE, WORKBOOK_FILE)
MIRROR_HINTS = ("_text", "mirror")                  # nothing an A0 workspace or prompt may contain
FONTS = ("/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Supplemental/Courier New.ttf",
         "/System/Library/Fonts/Courier.ttc", "/Library/Fonts/Arial Unicode.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")

# ── environment: what a stock Claude Code Bash will find ────────────────────────────────────────

MODULES = ("pypdf", "PyPDF2", "pdfplumber", "fitz", "openpyxl", "xlrd", "pandas", "numpy", "docx", "pptx", "PIL",
           "lxml", "pytesseract", "reportlab", "yaml")
TOOLS = ("python3", "python", "pdftotext", "pdftoppm", "pdfimages", "tesseract", "libreoffice", "soffice",
         "pandoc", "qpdf", "mutool", "textutil", "unzip", "xlsx2csv", "ocrmypdf", "antiword", "catdoc", "jq")

_PROBE = ("import importlib, json, sys\nout = {'executable': sys.executable, 'version': sys.version.split()[0], 'modules': {}}\n"
          "for m in %r:\n    try:\n        mod = importlib.import_module(m)\n        out['modules'][m] = str(getattr(mod, '__version__', 'yes'))\n"
          "    except Exception:\n        out['modules'][m] = None\nprint(json.dumps(out))\n") % (list(MODULES),)


def environment(env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """What the A0 agent's shell resolves, measured through the same PATH the claude process inherits
    (the harness's own environment unless `env` is given). Nothing is installed or hidden."""
    e = dict(os.environ if env is None else env)
    path = e.get("PATH", "")
    tools = {t: shutil.which(t, path=path) for t in TOOLS}
    py: Dict[str, Any] = {}
    exe = tools.get("python3")
    if exe:
        try:
            r = subprocess.run([exe, "-c", _PROBE], capture_output=True, text=True, timeout=60, env=e)
            py = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception as exc:  # noqa: BLE001 - a broken python is itself the finding
            py = {"error": f"{type(exc).__name__}"}
    present = sorted(m for m, v in (py.get("modules") or {}).items() if v)
    return {"path_python3": exe, "python": py, "python_libs_present": present,
            "python_libs_absent": sorted(set(MODULES) - set(present)),
            "tools": {t: p for t, p in tools.items() if p}, "tools_absent": sorted(t for t, p in tools.items() if not p),
            "claude_read_note": "the Read tool shows PDFs and images visually (scans are readable); .xlsx/.docx/.pptx are "
                                "binary to Read and need a library, unzip or a script"}


# ── PDF writer: text lines + gray images, deterministic ────────────────────────────────────────

PW, PH, LEAD, TOP, LEFT = 612, 842, 13, 790, 50


def _esc(s: str) -> str:
    s = s.encode("cp1252", "replace").decode("cp1252")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _font(size: int):
    from PIL import ImageFont
    for p in FONTS:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size), os.path.basename(p)
            except OSError:
                continue
    return ImageFont.load_default(size), "PIL-default"


def _text_image(lines: List[str], width_px: int, size: int, rng: Optional[random.Random] = None, noisy: bool = False):
    """Gray image of monospaced lines; `noisy` adds a tiny rotation and speckle (a scan)."""
    from PIL import Image, ImageDraw
    font, _ = _font(size)
    lead = int(size * 1.3)
    img = Image.new("L", (width_px, max(lead, lead * len(lines)) + 2 * (lead // 2)), 255)
    d = ImageDraw.Draw(img)
    for i, ln in enumerate(lines):
        d.text((lead // 2, lead // 2 + i * lead), ln, fill=18, font=font)
    if noisy and rng is not None:
        img = img.rotate(rng.uniform(-0.45, 0.45), resample=Image.BICUBIC, fillcolor=255)
        px = img.load()
        for _ in range(width_px):
            x, y = rng.randrange(img.width), rng.randrange(img.height)
            px[x, y] = rng.choice((90, 140, 190))
    return img


def _pdf_pages(pages: List[List[Tuple]]) -> bytes:
    """pages: per page a list of ("t", y, text) or ("i", x, y, w_pt, h_pt, gray_image). Deterministic bytes."""
    objs: List[bytes] = []                      # object n+1 = objs[n]; 1 catalog, 2 pages, 3 font
    kids: List[str] = []
    next_id = 4
    body: List[bytes] = []
    for els in pages:
        xobjs, ops = [], []
        img_objs: List[bytes] = []
        for el in els:
            if el[0] == "t":
                ops.append(f"BT /F1 10 Tf 1 0 0 1 {LEFT} {el[1]} Tm ({_esc(el[2])}) Tj ET")
            else:
                _, x, y, w, h, im = el
                raw = zlib.compress(im.tobytes(), 9)
                name = f"Im{len(xobjs)}"
                oid = next_id + 2 + len(img_objs)           # reserved after page + content objects
                xobjs.append((name, oid))
                ops.append(f"q {w:.2f} 0 0 {h:.2f} {x:.2f} {y:.2f} cm /{name} Do Q")
                img_objs.append((f"<< /Type /XObject /Subtype /Image /Width {im.width} /Height {im.height} "
                                 f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode "
                                 f"/Length {len(raw)} >>\nstream\n").encode() + raw + b"\nendstream")
        stream = "\n".join(ops).encode("cp1252", "replace")
        res_x = "/XObject << " + " ".join(f"/{n} {o} 0 R" for n, o in xobjs) + " >>" if xobjs else ""
        page_id = next_id
        body.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PW} {PH}] /Resources << /Font << /F1 3 0 R >> "
                     f"{res_x} >> /Contents {page_id + 1} 0 R >>").encode())
        body.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        body += img_objs
        kids.append(f"{page_id} 0 R")
        next_id += 2 + len(img_objs)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"] + body
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for n, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{n} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def page_lines(path: str) -> List[List[str]]:
    """The clean PDF's pages, as lines (the same pdftotext the text mirror uses)."""
    return [t.splitlines() for _, t in MI._pdf(path)]


def scan_pdf(src: str, dst: str, seed: int = SEED) -> Dict[str, Any]:
    """Every page of `src` becomes one full-page image (no text layer)."""
    rng = random.Random(f"{seed}-{os.path.basename(src)}")
    pages = []
    for lines in page_lines(src):
        img = _text_image([ln.rstrip() for ln in lines], 1275, 22, rng, noisy=True)
        h_pt = min(PH - 40, img.height * 72 / 150)
        w_pt = img.width * 72 / 150
        img = img.resize((img.width, int(h_pt * 150 / 72)))
        pages.append([("i", 20, PH - 20 - h_pt, w_pt, h_pt, img)])
    with open(dst, "wb") as f:
        f.write(_pdf_pages(pages))
    return {"pages": len(pages)}


_MONEY = re.compile(r"\$\s?[\d,]+k?\b")
_ROW = re.compile(r"^[A-Za-z][^:|]*?\s+-?[\d,]+(?:\.\d+)?%?(?:\s+-?[\d,]+(?:\.\d+)?%?)+\s*$")


def is_figure_line(ln: str) -> bool:
    s = ln.strip()
    return bool(s) and (bool(_MONEY.search(s)) or bool(_ROW.match(s)) or bool(re.match(r"^Metric\s+FY", s)))


def figures_pdf(src: str, dst: str) -> Dict[str, Any]:
    """Prose stays text; runs of figure lines are drawn as one image each, at the position they occupied."""
    pages, n_img, n_lines = [], 0, 0
    for lines in page_lines(src):
        els: List[Tuple] = []
        i = 0
        while i < len(lines):
            y = TOP - i * LEAD
            if is_figure_line(lines[i]):
                j = i
                while j < len(lines) and (is_figure_line(lines[j]) or not lines[j].strip()) and \
                        any(is_figure_line(x) for x in lines[j:j + 2]):
                    j += 1
                block = lines[i:j]
                while block and not block[-1].strip():
                    block.pop()
                j = i + len(block)
                img = _text_image([b.rstrip() for b in block], 1100, 22)
                h_pt = len(block) * LEAD
                els.append(("i", LEFT - 6, y - h_pt + 9, 540, h_pt, img.resize((1100, int(h_pt * 1100 / 540)))))
                n_img, n_lines = n_img + 1, n_lines + len(block)
                i = j
            else:
                if lines[i].strip():
                    els.append(("t", y, lines[i]))
                i += 1
        pages.append(els)
    if not n_img:
        raise RuntimeError(f"no figure lines found in {src}")
    with open(dst, "wb") as f:
        f.write(_pdf_pages(pages))
    return {"pages": len(pages), "figure_images": n_img, "figure_lines": n_lines}


def _fix_zip_times(path: str) -> None:
    """openpyxl stamps each zip member with the current time; pin it (and the modified stamp) so the file is byte-reproducible."""
    import zipfile
    with zipfile.ZipFile(path) as z:
        items = [(i.filename, z.read(i.filename)) for i in z.infolist()]
    items = [(n, re.sub(rb"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>2026-01-01T00:00:00Z", d) if n == "docProps/core.xml" else d)
             for n, d in items]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in items:
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o600 << 16
            z.writestr(zi, data)


def messy_workbook(src: str, dst: str) -> Dict[str, Any]:
    import openpyxl
    from openpyxl.styles import Alignment, Font
    wb = openpyxl.load_workbook(src)
    ws = wb.worksheets[0]
    width = ws.max_column
    hdr = next((r for r in range(1, 8) if ws.cell(r, 1).value and ws.cell(r, 2).value), None)
    if hdr is None or hdr < 3 or any(c.value not in (None, "") for c in ws[hdr - 1]):
        raise RuntimeError("register layout changed: no blank row above the header")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
    ws.cell(1, 1).font = Font(bold=True, size=14)
    ws.cell(1, 1).alignment = Alignment(horizontal="center")
    groups = [(1, 3, "Counterparty"), (4, 5, "Term"), (6, 6, "Commercials"), (7, width, "Contract terms")]
    for a, b, text in groups:
        ws.cell(hdr - 1, a).value = text
        ws.cell(hdr - 1, a).alignment = Alignment(horizontal="center")
        ws.cell(hdr - 1, a).font = Font(bold=True)
        if b > a:
            ws.merge_cells(start_row=hdr - 1, start_column=a, end_row=hdr - 1, end_column=b)
    lists = wb.create_sheet("Lists")
    cats = sorted({str(ws.cell(r, 3).value) for r in range(hdr + 1, ws.max_row + 1) if ws.cell(r, 3).value})
    lists.append(["Category list (used by the dropdown)"])
    for c in cats:
        lists.append([c])
    lists.append([])
    lists.append(["Yes / No list"])
    lists.append(["Yes"])
    lists.append(["No"])
    lists.sheet_state = "hidden"
    wb.properties.created = dt.datetime(2026, 1, 1)
    wb.properties.modified = dt.datetime(2026, 1, 1)
    wb.save(dst)
    _fix_zip_times(dst)
    return {"merged": [str(r) for r in ws.merged_cells.ranges], "hidden_sheet": "Lists", "header_row": hdr}


def make_messy(run: str, seed: int = SEED) -> Dict[str, Any]:
    """RUN/corpora -> RUN/corpora_messy (+ RUN/messy_meta.json). Same names, paths and mtimes; only MESSY_FILES
    change. No mirror is written into the messy rooms."""
    common.refuse_owner(run)
    out: Dict[str, Any] = {"seed": seed, "font": _font(22)[1], "files": {}}
    for deal in common.DEALS:
        src_root = os.path.join(run, "corpora", deal)
        dst_root = os.path.join(run, "corpora_messy", deal)
        if not os.path.isdir(src_root):
            continue
        shutil.rmtree(dst_root, ignore_errors=True)
        for rel in MI.corpus_files(src_root):
            s, d = os.path.join(src_root, rel), os.path.join(dst_root, rel)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            base = os.path.basename(rel)
            if base == SCAN_FILE:
                info = scan_pdf(s, d, seed)
            elif base == FIGURES_FILE:
                info = figures_pdf(s, d)
            elif base == WORKBOOK_FILE:
                info = messy_workbook(s, d)
            else:
                shutil.copy2(s, d)
                continue
            st = os.stat(s)
            os.utime(d, (st.st_atime, st.st_mtime))             # the received date survives
            info["sha256"] = common.sha256_path(d)
            out["files"][f"{deal}/{rel}"] = info
    if len(out["files"]) != len(MESSY_FILES) * len([d for d in common.DEALS if os.path.isdir(os.path.join(run, "corpora", d))]):
        raise RuntimeError(f"messy files missing: {sorted(out['files'])}")
    with open(os.path.join(run, "messy_meta.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    return out


# ── exposure probe ──────────────────────────────────────────────────────────────────────────────

def exposure(cwd: str, system_prompt: str, allowed: Optional[List[str]] = None) -> List[str]:
    """Problems that would let an A0 agent see a text mirror (empty = clean). `allowed`: the relative paths the
    harness put in the deal folder (anything else under it, outside ./notes, is unexpected)."""
    bad: List[str] = []
    for dp, dns, fns in os.walk(cwd):
        for n in dns + fns:
            if any(h in n.lower() for h in MIRROR_HINTS):
                bad.append(f"mirror-like name {os.path.relpath(os.path.join(dp, n), cwd)}")
    low = system_prompt.lower()
    bad += [f"prompt mentions {h!r}" for h in MIRROR_HINTS if h in low]
    if allowed is not None:
        have = set()
        for dp, dns, fns in os.walk(cwd):
            if os.path.relpath(dp, cwd).split(os.sep)[0] == "notes":
                continue
            for fn in fns:
                have.add(os.path.relpath(os.path.join(dp, fn), cwd))
        extra = sorted(have - set(allowed))
        if extra:
            bad.append(f"unexpected files {extra[:3]}")
    return bad


def probe(run: str) -> Dict[str, Any]:
    """Build every episode's A0 (and A0m) workspace (no model), check it holds only the originals."""
    import episodes as EP
    import prompts_a0 as PA
    import arms4 as AR
    import workspace as WS
    res: Dict[str, Any] = {"checked": 0, "problems": {}}
    for arm in ("A0", "A0m"):
        spec = AR.ARMS4[arm]
        if spec["variant"] == "messy" and not os.path.isdir(os.path.join(run, "corpora_messy")):
            continue
        for ep in EP.load():
            scratch = os.path.join(run, "scratch")
            ws = WS.Workspace(run, ep, spec["kind"], scratch, arm_spec=spec)
            try:
                allowed = [os.path.join(ep["deal"], r) for r in ws.files]
                ws.apply_pre(next((s["pre"] for s in ep["sessions"] if s.get("pre")), []))
                allowed = [os.path.join(ep["deal"], r) for r in ws.files]
                p = exposure(ws.cwd, PA.system_prompt(ep["deal"]), allowed)
                if p:
                    res["problems"][f"{arm}/{ep['id']}"] = p
                res["checked"] += 1
            finally:
                ws.close()
    return res


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["messy", "probe", "env"])
    ap.add_argument("--run")
    a = ap.parse_args(argv)
    if a.cmd == "env":
        print(json.dumps(environment(), indent=1))
        return
    if not a.run:
        raise SystemExit("--run required")
    print(json.dumps(make_messy(a.run) if a.cmd == "messy" else probe(a.run), indent=1))


if __name__ == "__main__":
    main()
