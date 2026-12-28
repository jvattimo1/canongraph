// cg380 — picture mode (?picture): the preview without its "Preview · mock engine" tag, for the pictures in the README.
// Only in the development preview: a built app has `import.meta.env.DEV` false, and the real app has Tauri.
import { hasTauri } from "./transport";

interface Where { dev: boolean; tauri: boolean; search: string }

export function pictureMode(w: Where = { dev: import.meta.env.DEV, tauri: hasTauri(), search: typeof location === "undefined" ? "" : location.search }): boolean {
  return w.dev && !w.tauri && new URLSearchParams(w.search).has("picture");
}
