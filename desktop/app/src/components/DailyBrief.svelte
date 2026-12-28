<script lang="ts">
  // "Since you were last here" — a pull, not a push: it sits on Ask's home, says at most a handful
  // of things (what's new, what disagrees, what's missing), and goes away when dismissed until
  // something new happens.
  import Icon from "./Icon.svelte";
  import { autopilotStore as AP } from "../lib/stores/autopilot.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { passLabel } from "../lib/autopilot";
  import { insightsStore as IN } from "../lib/stores/insights.svelte";
  import { untrack } from "svelte";
  import { gapSentence } from "../lib/format";
  import { conflictsShown } from "../lib/features";
  import { docDisplayName } from "../lib/format";

  const KEY = "cg.brief.dismissed";
  function read(): Record<string, number> {
    try {
      return JSON.parse(localStorage.getItem(KEY) || "{}");
    } catch {
      return {};
    }
  }
  let dismissed = $state<Record<string, number>>(read());

  // since the last dismissal; before any, the last day
  const mark = $derived(dismissed[memory.active ?? ""]);
  const dayAgo = Date.now() - 86400000;
  const fresh = $derived(
    AP.items.filter((i) => i.source === "engine" && i.kind !== "spotcheck" && i.kind !== "undo" &&
      (mark != null ? (i.entry?.last_event_id ?? 0) > mark : !!i.at && new Date(i.at).getTime() > dayAgo)),
  );
  const docName = (id: string) => {
    const d = library.docs.find((x) => x.doc_id === id);
    return d ? docDisplayName(d) : id;
  };
  const recentSource = $derived.by(() => {
    const f = fresh.find((x) => x.docId || (x.entry && passLabel(x.entry.group_id)));
    return f ? (f.docId ? docName(f.docId) : passLabel(f.entry!.group_id)) : "";
  });
  const added = $derived(fresh.filter((i) => i.kind === "extract" || i.kind === "sweep").reduce((n, i) => n + Number(i.entry?.counts?.auto_accepted ?? 0), 0));
  $effect(() => {
    untrack(() => void IN.load());
  });
  const unread = $derived(library.docs.filter((d) => d.extraction?.state === "failed" || d.extraction?.state === "skipped"));
  // values that differ across documents are Conflicts: not mentioned while it is off
  const disputes = $derived(conflictsShown() ? IN.disputes : []);
  const lines = $derived.by(() => {
    const out: { icon: string; tone: string; text: string; go: () => void; cta: string }[] = [];
    if (added) out.push({ icon: "sparkle", tone: "accent", text: `${added} fact${added === 1 ? "" : "s"} added on their own${recentSource ? ` — most recently from ${recentSource}` : ""}`, go: () => ui.go("activity"), cta: "Activity" });
    for (const f of fresh.filter((i) => i.kind === "policy").slice(0, 1)) out.push({ icon: "shield", tone: "ok", text: f.title, go: () => ui.go("activity"), cta: "See why" });
    const cd = disputes;
    if (cd.length) {
      const c = cd[0];
      out.push({ icon: "split", tone: "danger", text: `${cd.length === 1 ? `${c.name ?? "An entity"}'s ${c.property} differs across documents` : `${cd.length} values differ across documents — e.g. ${c.name ?? "an entity"}'s ${c.property}`}`, go: () => (c.name ? openEntity(c.name) : ui.go("conflicts")), cta: c.name ? "Look" : "Conflicts" });
    }
    if (IN.gaps.length) {
      const g = IN.gaps[0];
      out.push({ icon: "search", tone: "warn", text: gapSentence(IN.gapsTotal, g), go: () => openEntity(g.name ?? g.entity_id), cta: "Look" });
    }
    if (unread.length) out.push({ icon: "file", tone: "warn", text: `${unread.length} document${unread.length === 1 ? " wasn't" : "s weren't"} read for facts — ${docName(unread[0].doc_id)}${unread.length > 1 ? " and more" : ""}`, go: () => ui.go("library"), cta: "Library" });
    return out.slice(0, 5);
  });
  // after a dismissal only NEW activity brings it back; open disputes alone do not re-nag
  const visible = $derived(AP.supported !== false && lines.length > 0 && (mark == null || fresh.length > 0 || disputes.length > 0));

  function openEntity(nameOrId: string) {
    const n = graph.nodes.find((x) => x.id === nameOrId || x.label.toLowerCase() === nameOrId.toLowerCase());
    if (n) {
      ui.go("graph");
      graph.select(n.id);
    } else ui.go("graph");
  }

  function dismiss() {
    dismissed = { ...dismissed, [memory.active ?? ""]: AP.head ?? 0 };
    try {
      localStorage.setItem(KEY, JSON.stringify(dismissed));
    } catch {
      /* preference only */
    }
    AP.markSeen();
  }
</script>

{#if visible}
  <section class="brief" aria-label="Since you were last here">
    <header>
      <Icon name="sunrise" size={15} />
      <h2>Since you were last here</h2>
      <button type="button" class="btn btn--ghost btn--sm dismiss" onclick={dismiss}>Dismiss</button>
    </header>
    <ul>
      {#each lines as l, i (i)}
        <li>
          <span class="bi bi--{l.tone}"><Icon name={l.icon} size={12} /></span>
          <span class="bt">{l.text}</span>
          <button type="button" class="go" onclick={l.go}>{l.cta} <Icon name="arrow-right" size={11} /></button>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<style>
  .brief {
    width: 100%;
    margin: 0 0 22px;
    padding: 14px 16px 10px;
    border-radius: calc(14px * var(--radius-scale));
    border: 1px solid var(--line-strong);
    background: linear-gradient(170deg, var(--accent-softer), transparent 60%), var(--bg-1);
    text-align: left;
    animation: fade-up var(--dur-3) var(--ease);
  }
  header {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--accent);
  }
  h2 {
    margin: 0;
    font-size: var(--fs-13);
    font-weight: 600;
    color: var(--text-0);
  }
  .dismiss {
    margin-left: auto;
  }
  ul {
    list-style: none;
    margin: 8px 0 0;
    padding: 0;
  }
  li {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 0;
    border-top: 1px solid var(--line);
    font-size: var(--fs-13);
  }
  li:first-child {
    border-top: 0;
  }
  .bi {
    width: 22px;
    height: 22px;
    border-radius: calc(7px * var(--radius-scale));
    display: grid;
    place-items: center;
    flex: none;
  }
  .bi--accent {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .bi--ok {
    background: var(--ok-soft);
    color: var(--ok);
  }
  .bi--danger {
    background: var(--danger-soft);
    color: var(--danger);
  }
  .bi--info {
    background: var(--info-soft);
    color: var(--info);
  }
  .bi--warn {
    background: var(--warn-soft);
    color: var(--warn);
  }
  .bt {
    flex: 1;
    min-width: 0;
    color: var(--text-1);
    line-height: 1.45;
  }
  .go {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border: 0;
    background: none;
    color: var(--text-2);
    font: inherit;
    font-size: var(--fs-12);
    cursor: pointer;
    white-space: nowrap;
  }
  .go:hover {
    color: var(--accent);
  }
</style>
