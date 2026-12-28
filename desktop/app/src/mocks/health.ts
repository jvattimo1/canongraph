// cg35: the health monitor's snapshot for the preview (canongraph/health.py's shape).
import type { HealthSignal, HealthSnapshot } from "../lib/health";

const OK: HealthSignal[] = [
  { key: "database", level: "ok", title: "Database size is normal", detail: "212 MB for 9 MB of text" },
  { key: "import_failures", level: "ok", title: "No import problems", detail: "" },
  { key: "retry_loop", level: "ok", title: "No file is failing repeatedly", detail: "" },
  { key: "import_queue", level: "ok", title: "Imports are keeping up", detail: "Nothing waiting" },
  { key: "stalled", level: "ok", title: "Workers are making progress", detail: "" },
  { key: "backlog", level: "ok", title: "Extraction is keeping up", detail: "Nothing waiting" },
  { key: "sources", level: "ok", title: "Watched folders are reachable", detail: "No watched folders" },
  { key: "memory", level: "ok", title: "Memory use is normal", detail: "1.4 GB in total" },
  { key: "saturation", level: "ok", title: "The engine is answering", detail: "" },
  { key: "models", level: "ok", title: "Models are available", detail: "" },
];

const BAD: Record<string, HealthSignal> = {
  database: { key: "database", level: "warn", title: "The database is larger than expected", detail: "3.9 GB for 18 MB of text (216x).", fix: "compact_database" },
  import_failures: { key: "import_failures", level: "warn", title: "31 files could not be added", detail: "Reasons: damaged (22), encrypted (6), file_busy (3)", fix: "retry_failed" },
  stalled: { key: "stalled", level: "alert", title: "A worker looks stuck", detail: "One document has been in progress for 48 min and nothing has been written since. Restarting the worker resumes from where it was.", fix: "restart_worker" },
};

export function mockHealth(unhealthy: boolean): HealthSnapshot {
  const signals = OK.map((s) => (unhealthy && BAD[s.key]) || s);
  const problems = signals.filter((s) => s.level !== "ok");
  const status = problems.some((p) => p.level === "alert") ? "alert" : problems.length ? "warn" : "ok";
  return { status, checked_at: new Date().toISOString(), took_ms: 4, signals, problems };
}
