// cg149 — the New project form: pure helpers (what the form sends and how it reads the answer).
// The engine owns the rules (canongraph/profile.py clean_about, server.apply_project_details); this
// only keeps what is typed in the shape the create route takes and caps it the same way, so the page
// never sends more than the engine would keep.

export const ABOUT_MAX = 200;
export const MAX_COMPANIES = 8;
export const MAX_ALSO = 8;
export interface CompanyRow {
  name: string;
  also: string; // comma-separated, as typed
}

export interface NewProjectForm {
  name: string;
  about: string;
  companies: CompanyRow[];
  links: string[];
  /** 1..12, or null = work it out from the documents. */
  fiscalStart: number | null;
}

export interface CreateBody {
  name: string;
  about?: string;
  companies?: { name: string; also_called: string[] }[];
  links?: string[];
  fiscal_year_start?: number;
}

export const emptyForm = (): NewProjectForm => ({
  name: "", about: "", companies: [{ name: "", also: "" }], links: [], fiscalStart: null,
});

/** One line, no control characters, capped (the engine does the same again). */
export function cleanLine(s: string, cap = ABOUT_MAX): string {
  // eslint-disable-next-line no-control-regex
  return s.replace(/[\u0000-\u001f\u007f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069]+/g, " ").replace(/\s+/g, " ").trim().slice(0, cap).trimEnd();
}

export function parseAlso(s: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of s.split(",")) {
    const v = cleanLine(part, 120);
    if (v && !seen.has(v.toLowerCase())) {
      seen.add(v.toLowerCase());
      out.push(v);
    }
    if (out.length >= MAX_ALSO) break;
  }
  return out;
}

/** The name check the form shows before asking the engine (the engine re-checks). */
export function nameProblem(name: string): string | null {
  return name.trim() ? null : "Name the project first.";
}

export function buildCreateBody(f: NewProjectForm): CreateBody {
  const body: CreateBody = { name: f.name.trim() };
  const about = cleanLine(f.about);
  if (about) body.about = about;
  const companies = f.companies
    .map((c) => ({ name: cleanLine(c.name, 120), also_called: parseAlso(c.also) }))
    .filter((c) => c.name)
    .slice(0, MAX_COMPANIES);
  if (companies.length) body.companies = companies;
  if (f.links.length) body.links = [...f.links];
  if (f.fiscalStart != null) body.fiscal_year_start = f.fiscalStart;
  return body;
}

export interface CreateWarning { field: string; message: string }

/** Plain sentences for what did not land (the project itself was created). */
export function warningLines(res: unknown): string[] {
  const w = (res as { warnings?: CreateWarning[] } | null)?.warnings;
  return Array.isArray(w) ? w.map((x) => String(x?.message ?? "")).filter(Boolean) : [];
}

/** Whether the form carries anything beyond a name (a plain create goes the old, one-field way). */
export function hasDetails(b: CreateBody): boolean {
  return !!(b.about || b.companies || b.links || b.fiscal_year_start != null);
}
