// cg48 — what a drop can carry, read tolerantly.
//
// Tauri hands the webview file PATHS for ordinary Finder drags. Other sources do not:
//   * a browser's download bubble, some cloud-folder views and Mail give `file://` URLs
//     (percent-encoded: "My%20Folder"), sometimes as a `text/uri-list` blob;
//   * an Outlook attachment or a cloud placeholder that is not on disk yet is a PROMISE — no path
//     exists at all. Those arrive as an empty drop (the app then asks the browser layer for the
//     bytes and stages them, see importer.svelte.ts `stageFiles`).
// Everything here is PURE so it is tested without a webview.

/** `file:///Users/a/My%20Folder/x.pdf` -> `/Users/a/My Folder/x.pdf`; null when it is not a local
 * file URL we can open (another scheme, a network host, a NUL, a macOS file-reference URL). */
export function fileUrlToPath(raw: string): string | null {
  const s = String(raw ?? "").trim();
  if (!/^file:\/\//i.test(s)) return null;
  const rest = s.slice("file://".length);
  const slash = rest.indexOf("/");
  if (slash < 0) return null;
  const host = rest.slice(0, slash).toLowerCase();
  if (host !== "" && host !== "localhost") return null;
  let path = rest.slice(slash).replace(/[?#].*$/, "");
  try {
    path = decodeURIComponent(path);
  } catch {
    return null;
  }
  if (path.includes("\0") || path.startsWith("/.file/")) return null;
  return path.startsWith("/") && path.length > 1 ? path : null;
}

/** One string out of a drop -> zero or more absolute paths (a URL list can hold several). */
function fromString(s: string): string[] {
  const out: string[] = [];
  for (const line of s.split(/\r?\n/)) {
    const t = line.trim();
    if (!t || t.startsWith("#")) continue;
    if (/^file:\/\//i.test(t)) {
      const p = fileUrlToPath(t);
      if (p) out.push(p);
    } else if (t.startsWith("/") && !t.startsWith("//")) {
      out.push(t);
    }
  }
  return out;
}

const LIST_KEYS = ["paths", "path", "files", "items", "urls", "uris", "url", "uri", "text/uri-list", "public.file-url"];

function fromValue(v: unknown, depth = 0): string[] {
  if (depth > 3 || v == null) return [];
  if (typeof v === "string") return fromString(v);
  if (Array.isArray(v)) return v.flatMap((x) => fromValue(x, depth + 1));
  if (typeof v === "object") {
    const o = v as Record<string, unknown>;
    return ["path", "url", "uri"].flatMap((k) => (k in o ? fromValue(o[k], depth + 1) : []));
  }
  return [];
}

/** Every absolute local path a drop payload names, in order, without duplicates. */
export function parseDropPaths(payload: unknown): string[] {
  let found: string[] = [];
  if (typeof payload === "string" || Array.isArray(payload)) found = fromValue(payload);
  else if (payload && typeof payload === "object") {
    for (const key of LIST_KEYS) {
      const got = fromValue((payload as Record<string, unknown>)[key]);
      if (got.length) {
        found = got;
        break;
      }
    }
  }
  return [...new Set(found)];
}

/** The names of the files an HTML5 drop carries (the browser layer sees promised files even when
 * Tauri's native drop did not). Nameless entries are dropped. */
export function droppedFileNames(files: ArrayLike<{ name: string; size?: number }>): string[] {
  return Array.from(files)
    .map((f) => f.name)
    .filter((n) => !!n);
}
