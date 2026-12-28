// Settings has five sections (cg307: AI, Project, Calls, Appearance, Advanced). The ten older addresses
// (ui.go("settings", "models") and so on) are still used by other screens, the tutorial and saved links:
// each lands on the section that now holds that content, with the right closed group opened and the
// place scrolled into view.
export type Section = "ai" | "project" | "calls" | "appearance" | "advanced";
export type Target = {
  section: Section;
  /** the closed group (`<details>`) to open */
  open?: string;
  /** the element id to scroll into view */
  scroll?: string;
};

export const ADDRESSES: Record<string, Target> = {
  ai: { section: "ai" },
  project: { section: "project" },
  calls: { section: "calls" },
  appearance: { section: "appearance" },
  advanced: { section: "advanced" },
  // the ten old ones
  memories: { section: "project" },
  sources: { section: "project", scroll: "set-sources" },
  models: { section: "advanced", open: "models", scroll: "set-models" },
  connections: { section: "ai", scroll: "set-ai-apps" },
  account: { section: "advanced", open: "account", scroll: "set-account" },
  diagnostics: { section: "advanced", open: "health", scroll: "set-health" },
  about: { section: "advanced", open: "about", scroll: "set-about" },
  // finer places inside the new sections
  summaries: { section: "calls", scroll: "summaries" },
  limits: { section: "ai", open: "limits", scroll: "set-limits" },
};

export function settingsTarget(param: string | null | undefined): Target {
  return ADDRESSES[param ?? ""] ?? ADDRESSES.ai;
}
