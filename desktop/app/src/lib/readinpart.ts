// cg165b — a file the engine closed as "read in part" (cg165's give-up ladder: a very large file
// that kept stopping the background reader). The engine's documents list carries
// `extraction.read_in_part {read, of}`; these PURE helpers turn it into plain words for the
// Documents row and the file's details, and the action the person can take ("Read it again").

export interface ReadInPart {
  read: number;
  of: number;
}

type Ext = { state?: string; reason?: string | null; read_in_part?: ReadInPart | null } | null | undefined;

/** The `{read, of}` of a file read in part, else null. */
export function readInPart(ext: Ext): ReadInPart | null {
  if (!ext || ext.state !== "done" || !ext.read_in_part) return null;
  const read = Math.max(0, Math.floor(Number(ext.read_in_part.read) || 0));
  const of = Math.max(0, Math.floor(Number(ext.read_in_part.of) || 0));
  return { read, of };
}

/** The short label beside the file's name. */
export function readInPartShort(ext: Ext): string {
  const p = readInPart(ext);
  if (!p) return "";
  if (!p.of || !p.read) return "read in part: searchable only";
  return `read in part: ${p.read} of ${p.of} sections`;
}

/** The full note (details, and the label's tooltip), with what the person can do. */
export function readInPartNote(ext: Ext): string {
  const p = readInPart(ext);
  if (!p) return "";
  const what = p.of && p.read
    ? `CanonGraph read ${p.read} of ${p.of} sections of this file.`
    : "CanonGraph could not read this file for facts and links.";
  return `${what} It is very large and stopped the background reader more than once, so CanonGraph kept what it could. ` +
    "The whole file is still searchable. Read it again to try the rest; sections already read are not read twice.";
}
