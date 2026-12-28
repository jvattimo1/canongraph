// A search passage that came from a spreadsheet or CSV is a run of rows the engine flattened to text:
//
//   customer | segment | arr_usd
//   customer: Meridian Freight | segment: Enterprise | arr_usd: 1240000
//
// PURE: turn that back into a header + rows so the card can show a small table instead of pipes.

export interface ChunkTable {
  columns: string[];
  rows: string[][];
  /** the passage continued past what fitted in the chunk (a partial last row was dropped) */
  partial: boolean;
}

const SEP = /\s+\|\s+/;

export function parseTableChunk(text: string): ChunkTable | null {
  const lines = String(text ?? "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  if (lines.length < 2) return null;
  let columns: string[] | null = null;
  const rows: string[][] = [];
  let partial = false;
  for (const line of lines) {
    const cells = line.split(SEP);
    const kv = cells.map((c) => /^([^:|]{1,60}):\s?(.*)$/.exec(c));
    if (kv.every(Boolean) && cells.length >= 2) {
      const keys = kv.map((m) => m![1].trim());
      if (!columns) columns = keys;
      if (keys.join("\u0000") !== columns.join("\u0000")) {
        // a different sheet's rows, or a truncated row: stop at what is consistent
        partial = true;
        continue;
      }
      rows.push(kv.map((m) => m![2].trim()));
    } else if (!columns && cells.length >= 2 && !rows.length) {
      columns = cells.map((c) => c.trim());
    } else {
      partial = true;
    }
  }
  if (!columns || columns.length < 2 || rows.length < 1) return null;
  return { columns, rows, partial };
}
