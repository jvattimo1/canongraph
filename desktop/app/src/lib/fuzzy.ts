// Tiny fuzzy matcher for the ⌘K palette: contiguous substring beats word-prefix beats subsequence.
export function fuzzyScore(query: string, text: string): number {
  const q = query.trim().toLowerCase();
  const t = text.toLowerCase();
  if (!q) return 1;
  const i = t.indexOf(q);
  if (i === 0) return 100 - t.length * 0.01;
  if (i > 0) return (/\W/.test(t[i - 1]) ? 80 : 60) - i * 0.1;
  let ti = 0;
  let gaps = 0;
  for (const ch of q) {
    const j = t.indexOf(ch, ti);
    if (j < 0) return 0;
    gaps += j - ti;
    ti = j + 1;
  }
  return Math.max(1, 40 - gaps);
}
