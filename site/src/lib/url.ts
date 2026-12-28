/** A site-internal path, prefixed with the configured base ("/" or "/<repo>/"). */
export function u(path = ""): string {
  const base = import.meta.env.BASE_URL.replace(/\/$/, "");
  const p = path.replace(/^\//, "");
  return `${base}/${p}`;
}
