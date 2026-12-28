// Evidence quotes are cut from documents that are often markdown. Shown raw, the context around a
// cited span leaks the syntax: "…Boston and Lisbon. ## Leadership", "**ARR**", "| Q2 | 38.4 |",
// "- item". One helper for every evidence surface (dossier, Ask
// citation cards): the context stops where the next block (heading, list item, table row, quote)
// begins, the syntax is stripped, whitespace collapses — and the cited span's offsets are re-based,
// so the highlight still lands on exactly the same words.

/** a line that starts a new markdown block */
const BLOCK_LINE = /^[ \t]*(#{1,6}[ \t]|[-*+][ \t]|\d+[.)][ \t]|>|\|)/;
/** a heading marker inside flattened text (chunk text whose newlines were collapsed) */
const INLINE_HEADING = /(^|\s)#{1,6}\s/g;

export interface Tidy {
  text: string;
  start: number;
  end: number;
}

/** PURE. Trim `text` around the span [start, end) at markdown block boundaries, strip markdown
 * syntax, collapse whitespace; the span's offsets are re-based onto the result. */
export function tidyQuote(text: string, start: number, end: number): Tidy {
  start = Math.max(0, Math.min(start, text.length));
  end = Math.max(start, Math.min(end, text.length));
  const hasSpan = end > start;

  // 1. after the span: stop at the first line that begins a new block, or an inline heading
  let cutB = text.length;
  if (hasSpan) {
    const after = text.slice(end);
    let nl = after.indexOf("\n");
    while (nl >= 0) {
      const lineEnd = after.indexOf("\n", nl + 1);
      const line = after.slice(nl + 1, lineEnd < 0 ? undefined : lineEnd);
      if (BLOCK_LINE.test(line)) {
        cutB = end + nl;
        break;
      }
      nl = lineEnd;
    }
    INLINE_HEADING.lastIndex = 0;
    const m = INLINE_HEADING.exec(after);
    if (m) cutB = Math.min(cutB, end + m.index);
  }

  // 2. before the span: keep only what follows the last block-starting line (a heading line is a
  // title, not context — dropped whole), or the last inline heading marker
  let cutA = 0;
  if (hasSpan) {
    const spanLine = text.lastIndexOf("\n", start - 1) + 1;
    let p = spanLine - 1; // the newline ending the previous line
    while (p > 0) {
      const ls = text.lastIndexOf("\n", p - 1) + 1;
      const line = text.slice(ls, p);
      if (BLOCK_LINE.test(line)) {
        cutA = p + 1;
        break;
      }
      p = ls - 1;
    }
    const before = text.slice(cutA, start);
    INLINE_HEADING.lastIndex = 0;
    let last = -1;
    for (let m = INLINE_HEADING.exec(before); m; m = INLINE_HEADING.exec(before)) last = m.index + m[1].length;
    if (last > 0) cutA += last; // start at the heading marker itself (its hashes are stripped below)
  } else {
    // no span (a whole passage): a leading heading line is the section title — drop it when a body follows
    const m = /^[ \t]*#{1,6}[ \t][^\n]*\n+(?=\S)/.exec(text);
    if (m) cutA = m[0].length;
  }

  const m = strip(text, cutA, cutB);
  const ns = hasSpan ? m.at(start) : 0;
  const ne = hasSpan ? Math.max(ns, m.at(end)) : 0;
  return { text: m.text, start: ns, end: ne };
}

/** Strip markdown syntax from text[cutA, cutB) and collapse whitespace; `at(orig)` maps an original
 * offset to the tidied text. */
function strip(text: string, cutA: number, cutB: number): { text: string; at: (orig: number) => number } {
  let s = text.slice(cutA, cutB);
  let map = Array.from({ length: s.length }, (_, i) => i + cutA);
  const drop = (re: RegExp, group = 0) => {
    const del = new Uint8Array(s.length);
    re.lastIndex = 0;
    for (let m = re.exec(s); m; m = re.exec(s)) {
      if (!m[0].length) {
        re.lastIndex++;
        continue;
      }
      const off = group ? m.index + m[0].indexOf(m[group]) : m.index;
      const len = group ? m[group].length : m[0].length;
      for (let i = off; i < off + len; i++) del[i] = 1;
    }
    let out = "";
    const nmap: number[] = [];
    for (let i = 0; i < s.length; i++)
      if (!del[i]) {
        out += s[i];
        nmap.push(map[i]);
      }
    s = out;
    map = nmap;
  };
  drop(/\*\*|__|`/g); // bold / code markers
  drop(/(?:^|\n)[ \t]*(#{1,6}[ \t]+|[-*+][ \t]+|\d+[.)][ \t]+|>[ \t]?)/g, 1); // line-start markers
  drop(/(?:^|\s)(#{1,6})(?=\s)/g, 1); // inline heading hashes
  drop(/:?-{3,}:?/g); // table separator dashes
  s = s.replace(/\|/g, " "); // table cell pipes read as spaces (same length — map unchanged)
  let out = "";
  const nmap: number[] = [];
  for (let i = 0; i < s.length; i++) {
    const ws = /\s/.test(s[i]);
    if (ws && (out.length === 0 || out.endsWith(" "))) continue;
    out += ws ? " " : s[i];
    nmap.push(map[i]);
  }
  while (out.endsWith(" ")) {
    out = out.slice(0, -1);
    nmap.pop();
  }
  const at = (orig: number) => {
    for (let i = 0; i < nmap.length; i++) if (nmap[i] >= orig) return i;
    return out.length;
  };
  return { text: out, at };
}

/** PURE. A whole passage with highlight spans (e.g. matched terms), tidied; spans re-based. */
export function tidySpans(text: string, spans: { start: number; end: number }[] | null | undefined): { text: string; spans: { start: number; end: number }[] } {
  const lead = /^[ \t]*#{1,6}[ \t][^\n]*\n+(?=\S)/.exec(text);
  const m = strip(text, lead ? lead[0].length : 0, text.length);
  return { text: m.text, spans: (spans ?? []).map((sp) => ({ start: m.at(sp.start), end: m.at(sp.end) })).filter((sp) => sp.end > sp.start) };
}

/** PURE. A whole passage, tidied (no span to keep). */
export function tidyText(text: string): string {
  return tidyQuote(text, 0, 0).text;
}

/** Evidence window with paragraph context around the span. */
export function contextWindow(start: number, end: number, pad = 280): { offset: number; maxChars: number } {
  const offset = Math.max(0, start - pad);
  return { offset, maxChars: end - offset + pad };
}

/** Trim a context window to sentence boundaries — the sentence holding the span plus one on each
 * side — so the quote reads as a paragraph, not a cut-off slice. Offsets are re-based. */
export function trimContext(text: string, spanStart: number, spanEnd: number): { text: string; start: number; end: number } {
  const isEnd = (ch: string | undefined) => ch === "." || ch === "!" || ch === "?" || ch === "\n";
  const boundaryBefore = (pos: number): number => {
    for (let i = pos - 1; i > 0; i--) {
      if (text[i - 1] === "\n") return i;
      if (isEnd(text[i - 1]) && /\s/.test(text[i] ?? "")) return i;
    }
    return 0;
  };
  const boundaryAfter = (pos: number): number => {
    for (let i = pos; i < text.length; i++) if (isEnd(text[i])) return i + 1;
    return text.length;
  };
  let a = boundaryBefore(spanStart);
  if (a > 0) {
    const prev = boundaryBefore(a - 1);
    // one sentence of lead-in — but never a markdown heading line, which reads as noise in a quote
    if (!/^\s*#/.test(text.slice(prev, a))) a = prev;
  }
  if (/^\s*#{1,6}\s/.test(text.slice(a, spanStart))) {
    const nl = text.indexOf("\n", a);
    if (nl >= 0 && nl < spanStart) a = nl + 1;
  }
  let b = boundaryAfter(spanEnd);
  if (b < text.length) b = boundaryAfter(b + 1);
  const raw = text.slice(a, b);
  const lead = raw.length - raw.trimStart().length;
  const out = raw.trim();
  const start = Math.max(0, spanStart - a - lead);
  const end = Math.min(out.length, Math.max(start, spanEnd - a - lead));
  // markdown: stop at the next block, strip the syntax (offsets re-based)
  return tidyQuote(out, start, end);
}
