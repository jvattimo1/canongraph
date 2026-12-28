import { describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import {
  activitySentence, failureGroups, homeFromInboxRoot, inbox, reasonText, sourceBadge, tildify, unwatchedCount, watch,
  watchHealth, watchPill, watchStatusLine, watchSummary,
  type DocumentSource, type WatchView,
} from "../src/lib/watch";

const HOME = "/Users/alex";

function view(state: WatchView["status"]["state"], extra: Partial<WatchView["status"]> = {}): WatchView {
  return {
    id: "w1", path: `${HOME}/Projects/X`, memory: "work", kind: "folder", paused: state === "paused", added_at_ms: 0,
    max_files: 1000, max_file_mb: 200, over_cap_ok: false,
    status: { state, detail: null, tracked: 3, missing: 0, waiting_download: 0, pending: 0, found: 3, too_large: [], last_activity_ms: null, ...extra },
  };
}

describe("watch presentation", () => {
  it("derives home from the Inbox root and tildifies only real prefixes", () => {
    expect(homeFromInboxRoot(`${HOME}/CanonGraph Inbox`)).toBe(HOME);
    expect(homeFromInboxRoot(null)).toBeNull();
    expect(tildify(`${HOME}/Projects/X`, HOME)).toBe("~/Projects/X");
    expect(tildify(HOME, HOME)).toBe("~");
    // A sibling that merely shares the prefix string is NOT under home.
    expect(tildify("/Users/alexa/x", HOME)).toBe("/Users/alexa/x");
    expect(tildify("/tmp/x", null)).toBe("/tmp/x");
  });

  it("badges a watched document with its folder, and a vanished one as missing — never hides it", () => {
    const src: DocumentSource = { doc_id: "a.pdf", path: `${HOME}/Projects/X/q3/a.pdf`, root: `${HOME}/Projects/X`, state: "present", sha256: null, watch_id: "w1", updated_at: 0 };
    expect(sourceBadge(src, HOME)).toMatchObject({ text: "watched from ~/Projects/X", tone: "info" });
    const gone = sourceBadge({ ...src, state: "missing" }, HOME)!;
    expect(gone.text).toBe("source missing");
    expect(gone.tone).toBe("warn");
    expect(gone.title).toContain("facts are kept");
    expect(sourceBadge(undefined, HOME)).toBeNull();
    // No root recorded (older row): the file's own folder.
    expect(sourceBadge({ ...src, root: null }, HOME)!.text).toBe("watched from ~/Projects/X/q3");
  });

  it("maps every watch state to a pill, and pending work to 'adding'", () => {
    expect(watchPill(view("watching"))).toEqual({ text: "watching", tone: "ok" });
    expect(watchPill(view("watching", { pending: 4 }))).toEqual({ text: "adding 4", tone: "info" });
    expect(watchPill(view("over_cap")).tone).toBe("warn");
    expect(watchPill(view("no_access")).text).toBe("no access");
    expect(watchPill(view("missing_root")).text).toBe("folder missing");
    expect(watchPill(view("paused")).tone).toBe("off");
    expect(watchPill(view("error")).tone).toBe("warn");
  });

  it("summarises a folder and explains skips in words", () => {
    expect(watchSummary(view("watching", { tracked: 1 }))).toBe("1 document");
    expect(watchSummary(view("watching", { tracked: 12, missing: 1, waiting_download: 2, too_large: ["x"] })))
      .toBe("12 documents · 1 missing · 2 in the cloud only · 1 too large");
    expect(reasonText("ocr_unavailable")).toContain("OCR");
    expect(reasonText("some_new_reason")).toBe("some new reason");
    const a = { at_ms: 0, watch_id: "w1", memory: "work", path: `${HOME}/Projects/X/a.pdf` };
    expect(activitySentence({ ...a, kind: "ingested" })).toBe("a.pdf — added to work");
    expect(activitySentence({ ...a, kind: "missing" })).toBe("a.pdf — file gone; document kept");
    expect(activitySentence({ ...a, kind: "skipped", reason: "too_large" })).toBe("a.pdf — skipped: too large");
    expect(activitySentence({ ...a, kind: "moved" })).toContain("same document");
  });
});

describe("watch commands", () => {
  function capture(): { calls: [string, Record<string, unknown> | undefined][] } {
    const calls: [string, Record<string, unknown> | undefined][] = [];
    const t: Transport = {
      kind: "mock",
      invoke: async <T>(cmd: string, args?: Record<string, unknown>) => {
        calls.push([cmd, args]);
        return undefined as T;
      },
      listen: () => {},
      onDragDrop: () => {},
    };
    setTransport(t);
    return { calls };
  }

  it("sends the argument names Tauri expects (camelCase for snake_case Rust params)", async () => {
    const { calls } = capture();
    await watch.add("/Users/alex/P", "work");
    await watch.setLimits("w1", { overCapOk: true });
    await watch.setLimits("w1", { maxFileMb: 1000 });
    await watch.reveal({ memory: "work" });
    await inbox.setup(true, ["work", "home"]);
    await inbox.path("work");
    expect(calls).toEqual([
      ["cg_watch_add", { path: "/Users/alex/P", memory: "work" }],
      ["cg_watch_set_limits", { id: "w1", overCapOk: true }],
      ["cg_watch_set_limits", { id: "w1", maxFileMb: 1000 }],
      ["cg_watch_reveal", { memory: "work" }],
      ["cg_inbox_setup", { accept: true, memories: ["work", "home"] }],
      ["cg_inbox_path", { memory: "work" }],
    ]);
  });
});


// cg33f: is the folder ACTUALLY being watched — and if not, why, and what fixes it.
describe("watch health", () => {
  const NOW = Date.UTC(2026, 9, 7, 12, 0, 0);

  it("calls a live, idle folder 'watching' and a busy one 'adding N' — no warning either way", () => {
    const ok = watchHealth(view("watching", { live: true }));
    expect(ok).toMatchObject({ watching: true, tone: "ok", badge: "watching", why: null, fix: null, action: null });
    expect(watchHealth(view("watching", { live: true, pending: 3 }))).toMatchObject({ watching: true, tone: "info", badge: "adding 3", why: null });
    // older engines/shells without `live` are not flagged
    expect(watchHealth(view("watching")).tone).toBe("ok");
    expect(watchHealth(view("scanning")).watching).toBe(true);
  });

  it("flags every state in which changes are NOT reaching the project, with a why and a fix", () => {
    // DELIBERATE-BREAK (applied, failed, restored): returning `watching: true` for "paused" in
    // watchHealth — a paused folder reads as watched and the per-state assertion fails.
    const states = ["paused", "over_cap", "no_access", "missing_root", "error"] as const;
    for (const st of states) {
      const h = watchHealth(view(st, { found: 2417 }));
      expect(h.watching, st).toBe(false);
      expect(h.why, st).toMatch(/\S/);
      expect(h.fix, st).toMatch(/\S/);
      expect(h.tone === "warn" || h.tone === "off", st).toBe(true);
    }
    expect(watchHealth(view("paused"))).toMatchObject({ badge: "paused", action: "resume" });
    expect(watchHealth(view("over_cap", { found: 2417 })).why).toContain("2,417");
    expect(watchHealth(view("over_cap")).action).toBe("add_all");
    expect(watchHealth(view("no_access")).fix).toContain("Privacy & Security");
    expect(watchHealth(view("missing_root")).badge).toBe("folder missing");
    const gone = watchHealth(view("error", { detail: "the project “work” no longer exists" }));
    expect(gone.why).toContain("no longer exists");
    expect(gone.action).toBeNull();
    expect(watchHealth(view("error")).action).toBe("resume");
    expect(unwatchedCount([view("watching"), ...states.map((s) => view(s))])).toBe(5);
  });

  it("warns when the live stream is gone even though the periodic check still runs", () => {
    // DELIBERATE-BREAK (applied, failed, restored): dropping the `live === false` branch — a
    // folder whose FSEvents stream died reads "watching" with no warning.
    const h = watchHealth(view("watching", { live: false }));
    expect(h).toMatchObject({ watching: true, tone: "warn", badge: "not live", action: "resume" });
    expect(h.why).toContain("5 minutes");
  });

  it("puts documents, pending, failures and the last scan on one line", () => {
    const v = view("watching", { tracked: 12, pending: 3, failed: 2, last_scan_ms: NOW - 4 * 60e3 });
    expect(watchStatusLine(v, NOW)).toBe("12 documents · 3 pending · 2 not added · last scan 4m ago");
    expect(watchStatusLine(view("watching", { tracked: 1 }), NOW)).toBe("1 document · not scanned yet");
    expect(watchStatusLine(view("watching", { last_scan_ms: NOW - 5e3 }), NOW)).toContain("last scan just now");
    // pending is only "pending" while watching (a paused folder is not adding anything)
    expect(watchStatusLine(view("paused", { pending: 4 }), NOW)).not.toContain("pending");
  });

  it("groups failures by reason, in words, and the counts always add up", () => {
    const failures = [
      { path: `${HOME}/Projects/X/a.pptx`, reason: "damaged" },
      { path: `${HOME}/Projects/X/b.pptx`, reason: "damaged" },
      { path: `${HOME}/Projects/X/scan.pdf`, reason: "no_text" },
      { path: `${HOME}/Projects/X/locked.docx`, reason: "permission_denied" },
    ];
    const g = failureGroups(view("watching", { failed: 4, failures }));
    expect(g.map((x) => [x.reason, x.count])).toEqual([["damaged", 2], ["permission_denied", 1], ["no_text", 1]]);
    expect(g[0].text).toBe("the file is damaged");
    expect(g[0].files).toEqual(["a.pptx", "b.pptx"]);
    // the status lists the first 50 only: the rest is one "more" group
    const many = failureGroups(view("watching", { failed: 60, failures }));
    expect(many.reduce((n, x) => n + x.count, 0)).toBe(60);
    expect(many.at(-1)).toMatchObject({ reason: "more", count: 56 });
    expect(failureGroups(view("watching"))).toEqual([]);
    expect(reasonText("engine_failed")).toBe("the engine kept failing on it");
  });
});
