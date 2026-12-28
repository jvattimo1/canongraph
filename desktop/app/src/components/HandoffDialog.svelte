<script lang="ts">
  import { untrack } from "svelte";
  // "Build the graph from this document": hand it to a coding agent that proposes facts over MCP.
  // A launch button exists only for an agent that is BOTH wired and launchable; every other agent
  // is inert text naming its specific fix.
  import Icon from "./Icon.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { agentBlockedReason, agentChipLabel, desktopAgentState, HANDOFF_MODES, isDesktopAgent } from "../lib/handoff";
  import { ui } from "../lib/stores/ui.svelte";
  import { docDisplayName } from "../lib/format";
  import { hasTauri } from "../lib/transport";

  const h = $derived(library.handoff);
  const doc = $derived(h?.docId ? library.docs.find((d) => d.doc_id === h.docId) : null);
  const corpus = $derived(h?.mode === "design_corpus");

  $effect(() => {
    const open = !!h;
    // untracked: an "error" status must not re-trigger its own reload in a loop (2.3 error sweep)
    untrack(() => {
      if (open) void library.loadConnect();
      if (open && (memory.agentsStatus === "idle" || memory.agentsStatus === "error")) void memory.loadAgents();
    });
  });

  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape" && h) library.closeHandoff();
  }
  let copied = $state(false);
  async function copy() {
    if (!h?.prompt) return;
    try {
      await navigator.clipboard.writeText(h.prompt);
      copied = true;
      setTimeout(() => (copied = false), 1600);
    } catch {
      copied = false;
    }
  }
</script>

<svelte:window onkeydown={onKey} />

{#if h}
  <div class="scrim" role="presentation" onclick={() => library.closeHandoff()}></div>
  <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="handoff-title">
    <header>
      <div>
        <div class="label">{corpus ? "Schema" : "Extraction"}</div>
        <h2 id="handoff-title">{corpus ? "Propose a schema from my documents" : "Build the graph from this document"}</h2>
        {#if doc}<div class="doc mono truncate">{docDisplayName(doc)}</div>{/if}
      </div>
      <button type="button" class="btn btn--ghost btn--sm btn--icon" onclick={() => library.closeHandoff()} aria-label="Close"><Icon name="x" size={14} /></button>
    </header>

    <div class="body">
      <p class="why">
        {#if corpus}
          An agent reads <b>every</b> document in this project and proposes the kinds of thing it should track and how they
          relate. Types can be added forever and never removed — so start smaller than feels complete.
        {:else}
          This document is already indexed — you can ask about it right now. Turning its text into items and
          relationships is a separate judgement: an AI app reads it through its CanonGraph connection and adds facts, and
          everything it adds shows up in Activity, where it can be undone.
        {/if}
      </p>

      {#if !corpus}
        <div class="modes" role="radiogroup" aria-label="Mode">
          {#each HANDOFF_MODES as m (m.id)}
            <button type="button" role="radio" aria-checked={h.mode === m.id} class="mode" class:on={h.mode === m.id} disabled={h.status === "launching"} onclick={() => library.setHandoffMode(m.id)}>
              <span class="radio"></span>
              <span><b>{m.label}</b><span class="note">{m.note}</span></span>
            </button>
          {/each}
        </div>
        {#if h.autoMode === "design" && h.mode === "design"}
          <p class="hint">This project has documents but no items yet — its shape has never been tested against real material, which is why designing comes first.</p>
        {/if}
      {/if}

      {#if h.mode === "design" || corpus}
        <label class="field">
          <span class="label">What is this project for? <span class="opt">one sentence</span></span>
          <input class="input" value={h.purpose} oninput={(e) => library.setPurpose((e.target as HTMLInputElement).value)} placeholder="technology diligence on a parking-infrastructure company" />
        </label>
      {/if}

      <div class="label agents-label">Agents on this Mac</div>
      {#if memory.agentsStatus === "loading" || memory.agentsStatus === "idle"}
        <div class="skeleton" style="height:52px"></div>
      {:else if memory.agentsStatus === "error"}
        <p class="err">Could not check which agents are set up — {memory.agentsError}</p>
      {:else if !memory.agents.length}
        <p class="muted">CanonGraph could not find any coding agent on this Mac.</p>
      {:else}
        <ul class="agents">
          {#each memory.agents as a (a.id)}
            {@const desktop = isDesktopAgent(a.id) ? desktopAgentState(a, library.connectRows) : null}
            {@const blocked = desktop ? (desktop.kind === "ready" ? null : desktop.text) : agentBlockedReason(a)}
            <li class="agent" class:ready={!blocked}>
              <div class="a-main">
                <div class="a-name">{a.name}</div>
                <div class="a-detail">{blocked ?? (desktop ? desktop.text : "Installed and connected. Opens in a new Terminal window already holding the prompt.")}</div>
              </div>
              {#if desktop}
                {#if desktop.kind === "ready"}
                  <button type="button" class="btn btn--primary btn--sm" data-testid="open-desktop-{a.id}" disabled={h.status === "launching" || !hasTauri()} title={hasTauri() ? "" : "Only the desktop app can open other apps"} onclick={() => library.openDesktop(a)}>
                    {#if h.status === "launching"}<span class="spinner"></span>{/if} Open in {a.name}
                  </button>
                {:else if desktop.kind === "needs_repair" || desktop.kind === "not_connected"}
                  <button type="button" class="btn btn--sm" data-testid="connect-link-{a.id}" onclick={() => { library.closeHandoff(); ui.go("settings", "connections"); }}>Open connect card</button>
                {:else}
                  <span class="chip">{desktop.chip}</span>
                {/if}
              {:else if blocked}
                <span class="chip">{agentChipLabel(a)}</span>
              {:else}
                <button type="button" class="btn btn--primary btn--sm" disabled={h.status === "launching" || !hasTauri()} title={hasTauri() ? "" : "Only the desktop app can start programs"} onclick={() => library.launch(a)}>
                  {#if h.status === "launching"}<span class="spinner"></span>{/if} Send to {a.name}
                </button>
              {/if}
            </li>
          {/each}
        </ul>
        <button type="button" class="btn btn--ghost btn--sm recheck" onclick={() => memory.loadAgents()}><Icon name="refresh" size={12} /> Re-check</button>
      {/if}

      {#if h.status === "launched"}
        <div class="banner ok">
          <Icon name="check" size={15} />
          <div>
            {#if h.notice}
              <b>{h.notice}</b>
            {:else}
              <b>{h.launched} is reading {corpus ? "your documents" : "this document"}</b>
              <div>Whatever it adds shows up in Activity, where it can be undone.</div>
            {/if}
            {#if h.recordError}<div class="faint">CanonGraph could not record that it asked — {h.recordError}. The agent is running regardless.</div>{/if}
          </div>
        </div>
      {/if}
      {#if h.error}
        <div class="banner danger"><Icon name="alert" size={15} /><div><b>That handoff did not go through</b><div>{h.error}</div></div></div>
      {/if}

      <div class="prompt-head">
        <button type="button" class="btn btn--sm" onclick={() => library.showPrompt()} disabled={h.promptStatus === "loading"}>
          {#if h.promptStatus === "loading"}<span class="spinner"></span>{:else}<Icon name="terminal" size={13} />{/if}
          {h.prompt && h.promptFor === h.mode ? "Refresh prompt" : "Show the prompt"}
        </button>
        {#if h.prompt && h.promptFor === h.mode}
          <button type="button" class="btn btn--ghost btn--sm" onclick={copy}><Icon name={copied ? "check" : "copy"} size={13} />{copied ? "Copied" : "Copy"}</button>
        {/if}
      </div>
      {#if h.prompt && h.promptFor === h.mode}
        <p class="hint">Paste this into any agent that has CanonGraph connected — it is the same instruction the buttons hand over.</p>
        <pre class="prompt mono">{h.prompt}</pre>
      {/if}
    </div>
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    background: var(--bg-scrim);
    z-index: 85;
  }
  .dialog {
    position: fixed;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: min(620px, calc(100vw - 48px));
    max-height: calc(100vh - 80px);
    display: flex;
    flex-direction: column;
    z-index: 86;
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    border-radius: calc(14px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    animation: fade-up var(--dur-3) var(--ease);
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    padding: 20px 16px 14px 22px;
    border-bottom: 1px solid var(--line);
  }
  h2 {
    font-size: var(--fs-18);
    font-weight: 600;
    margin-top: 4px;
    letter-spacing: -0.01em;
  }
  .doc {
    margin-top: 4px;
    font-size: var(--fs-12);
    color: var(--text-2);
    max-width: 480px;
  }
  .body {
    padding: 18px 22px 22px;
    overflow: auto;
  }
  .why {
    color: var(--text-1);
    line-height: 1.6;
  }
  .why b {
    color: var(--text-0);
    font-weight: 600;
  }
  .modes {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    margin-top: 16px;
  }
  .mode {
    display: flex;
    gap: 10px;
    padding: 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line-strong);
    background: var(--bg-2);
    text-align: left;
    align-items: flex-start;
  }
  .mode.on {
    border-color: var(--accent-ring);
    background: var(--accent-softer);
  }
  .mode b {
    display: block;
    font-weight: 600;
  }
  .note {
    display: block;
    margin-top: 2px;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .radio {
    width: 14px;
    height: 14px;
    border-radius: 50%;
    border: 1.5px solid var(--text-2);
    margin-top: 2px;
    flex: none;
  }
  .mode.on .radio {
    border: 4px solid var(--accent);
  }
  .hint {
    margin-top: 10px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .field {
    display: grid;
    gap: 6px;
    margin-top: 16px;
  }
  .opt {
    text-transform: none;
    letter-spacing: 0;
    color: var(--text-3);
  }
  .agents-label {
    margin: 20px 0 8px;
  }
  .agents {
    display: grid;
    gap: 6px;
  }
  .agent {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 12px 14px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .agent.ready {
    border-color: var(--line-strong);
  }
  .a-main {
    flex: 1;
    min-width: 0;
  }
  .a-name {
    font-weight: 600;
  }
  .a-detail {
    font-size: var(--fs-12);
    color: var(--text-1);
    margin-top: 2px;
    line-height: 1.5;
  }
  .recheck {
    margin-top: 6px;
  }
  .err {
    color: var(--danger);
  }
  .banner {
    display: flex;
    gap: 10px;
    margin-top: 14px;
    padding: 12px 14px;
    border-radius: calc(10px * var(--radius-scale));
    font-size: var(--fs-12);
    line-height: 1.5;
  }
  .banner b {
    font-size: var(--fs-13);
    color: var(--text-0);
  }
  .banner.ok {
    color: var(--ok);
    background: var(--ok-soft);
  }
  .banner.ok div div {
    color: var(--text-1);
  }
  .banner.danger {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .banner.danger div div {
    color: var(--text-1);
  }
  .prompt-head {
    display: flex;
    gap: 6px;
    margin-top: 18px;
  }
  .prompt {
    margin: 8px 0 0;
    padding: 12px 14px;
    max-height: 220px;
    overflow: auto;
    white-space: pre-wrap;
    font-size: var(--fs-12);
    line-height: 1.6;
    color: var(--text-1);
    background: var(--bg-0);
    border: 1px solid var(--line);
    border-radius: calc(8px * var(--radius-scale));
  }
</style>
