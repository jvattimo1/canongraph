// Markdown from site/content/, rendered at build time.
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { Marked } from "marked";

// resolved from the working directory: `astro build` runs in site/ (bundling moves this module)
const CONTENT = (name) => join(process.cwd(), "content", name);

export function readContent(name) {
  const p = CONTENT(name);
  return existsSync(p) ? readFileSync(p, "utf8") : null;
}

// repeated until none is left: taking one tag out can join the pieces of another
const stripTags = (s) => {
  let out = s, before;
  do {
    before = out;
    out = out.replace(/<[^>]+>/g, "");
  } while (out !== before);
  return out;
};

export const slug = (s) =>
  stripTags(String(s).toLowerCase())
    .replace(/&[a-z]+;/g, "")
    .replace(/[^\p{L}\p{N}\s_-]/gu, "")
    .trim()
    .replace(/\s+/g, "-")
    .slice(0, 80);

/**
 * A Marked instance for documents that were written for a source repo: links to files in that repo
 * (relative paths) do not exist on the site: they become links into the repository when `repo` is given
 * (`from` = the folder the document lives in), otherwise plain text. Raw HTML is escaped.
 */
function makeMarked({ repo = "", from = "" } = {}) {
  const m = new Marked({ gfm: true });
  m.use({
    renderer: {
      heading({ tokens, depth }) {
        const text = this.parser.parseInline(tokens);
        return `<h${depth} id="${slug(text)}">${text}</h${depth}>\n`;
      },
      link({ href, title, tokens }) {
        const text = this.parser.parseInline(tokens);
        if (!/^(https?:|mailto:|#)/i.test(href)) {
          if (!repo) return text;
          href = new URL(href, new URL(from, repo)).href;
        }
        const ext = /^https?:/i.test(href) ? ' rel="noopener"' : "";
        return `<a href="${href}"${title ? ` title="${title}"` : ""}${ext}>${text}</a>`;
      },
      html({ text }) {
        return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
      },
    },
  });
  return m;
}

export function render(md, opts) {
  return makeMarked(opts).parse(md);
}

/**
 * The changelog, shaped for users: each release keeps its user-facing summary sections (headings
 * that start with "CanonGraph") open, and folds the engineering record into a <details>.
 */
export function changelog() {
  let src = readContent("CHANGELOG.md");
  if (!src) return [];
  // reference-link definitions point at the source repository, which is not public
  src = src.replace(/^\[[^\]]+\]:\s*\S+.*$/gm, "");
  const releases = [];
  const parts = src.split(/^## /m).slice(1);
  for (const part of parts) {
    const nl = part.indexOf("\n");
    const head = part.slice(0, nl).trim();
    const body = part.slice(nl + 1);
    const m = head.match(/^\[?([^\]\s]+)\]?\s*[-—–]\s*(.+)$/);
    const version = m ? m[1] : head.replace(/^\[|\]$/g, "");
    const date = m ? m[2].trim() : "";
    const sections = body.split(/^### /m);
    const intro = sections.shift() || "";
    const summary = [];
    const record = [];
    for (const s of sections) (/^(CanonGraph\b|What CanonGraph does|Good to know)/.test(s) ? summary : record).push(`### ${s}`);
    releases.push({
      version,
      date,
      id: `v${slug(version)}`,
      // the intro of the top release is a note to the maintainers; users only get the summaries
      summaryHtml: render(summary.join("\n")),
      recordHtml: render((summary.length ? "" : intro) + record.join("\n")),
      recordCount: record.length,
    });
  }
  return releases;
}
