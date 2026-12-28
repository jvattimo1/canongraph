<script lang="ts">
  // Context pack — a question or topic → the ENGINE's cited brief (POST /v1/context_pack), within a
  // token budget. The app shows what it kept, how much each fact is trusted, and what the budget cut.
  import { tick } from "svelte";
  import Icon from "./Icon.svelte";
  import TrustBadge from "./TrustBadge.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { contextPack, shell } from "../lib/api";
  import { plural } from "../lib/format";
  import { errorMessage } from "../lib/errors";
  import { scopeLabel } from "../lib/autopilot";
  import { hasTauri } from "../lib/transport";
  import { agentWorkingDirectory, launchFailureText, launchRefusal } from "../lib/handoff";
  import type { ContextPack } from "../lib/types";
  import { visibleContextPack } from "../lib/contextPack";

  const BUDGETS = [1000, 2000, 4000, 8000];
  let topic = $state("");
  let budget = $state(2000);
  let status = $state<"idle" | "building" | "ready" | "error">("idle");
  let md = $state("");
  let pack = $state<ContextPack | null>(null);
  let err = $state<string | null>(null);
  let copied = $state(false);
  let view = $state<"brief" | "markdown">("brief");
  let input: HTMLInputElement | undefined = $state();

  $effect(() => {
    if (ui.contextPackOpen) {
      topic = ui.contextPackSeed || topic;
      status = "idle";
      md = "";
      pack = null;
      view = "brief";
      void tick().then(() => input?.focus());
      if (ui.contextPackSeed) void build();
    }
  });

  async function build() {
    const t = topic.trim();
    if (!t) return;
    status = "building";
    err = null;
    try {
      const r = await contextPack(t, budget);
      const v = visibleContextPack(r);
      pack = v.pack;
      md = v.markdown;
      status = "ready";
    } catch (e) {
      status = "error";
      err = errorMessage(e);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(md);
      copied = true;
      setTimeout(() => (copied = false), 1600);
    } catch {
      ui.toast("warn", "Could not copy", "Select the text and copy it by hand.");
    }
  }

  const launchable = $derived(memory.agents.filter((a) => a.launchable && a.cli_path));
  async function handTo(agentId: string) {
    const a = memory.agents.find((x) => x.id === agentId);
    if (!a?.cli_path) return;
    try {
      await shell.launchAgent({ agent: a.id, program: a.cli_path, workingDirectory: agentWorkingDirectory(a) ?? "/", prompt: `Here is a cited context pack from my CanonGraph project. Use it as background for what I ask next; cite the [n] sources when you rely on them.\n\n${md}` });
      ui.toast("ok", `Opened ${a.name}`, "It starts with this pack as context.");
    } catch (e) {
      ui.toast("danger", `Could not open ${a.name}`, launchFailureText(launchRefusal(e), a.name));
    }
  }

  function close() {
    ui.contextPackOpen = false;
    ui.contextPackSeed = "";
  }
  function onKey(e: KeyboardEvent) {
    if (ui.contextPackOpen && e.key === "Escape") close();
  }
</script>

<svelte:window onkeydown={onKey} />

{#if ui.contextPackOpen}
  <div class="scrim" role="presentation" onclick={close}></div>
  <div class="cp" role="dialog" aria-modal="true" aria-labelledby="cp-title">
    <header>
      <span class="ic"><Icon name="package" size={16} /></span>
      <div class="ht">
        <h2 id="cp-title">Context pack</h2>
        <span class="faint">A cited brief to paste into any AI, a doc or a message — every line traces to a source.</span>
      </div>
      <button type="button" class="btn btn--ghost btn--icon btn--sm" aria-label="Close" onclick={close}><Icon name="x" size={14} /></button>
    </header>
    <form class="q" onsubmit={(e) => { e.preventDefault(); void build(); }}>
      <Icon name="search" size={14} />
      <input bind:this={input} bind:value={topic} placeholder="A question or topic — e.g. “Northwind's key risks and who owns them”" aria-label="Topic" />
      <select class="bsel mono" bind:value={budget} aria-label="Token budget" title="How long the pack may be — the engine drops the least useful sources and facts first">
        {#each BUDGETS as b (b)}<option value={b}>{b / 1000}k tokens</option>{/each}
      </select>
      <button type="submit" class="btn btn--primary btn--sm" disabled={!topic.trim() || status === "building"}>{#if status === "building"}<span class="spinner"></span>{/if} Build</button>
    </form>
    <div class="body">
      {#if status === "idle"}
        <p class="empty faint">The pack gathers the passages that answer it, the written answer if the local model is on, any table result, and the key facts about the people, companies and things they name.</p>
      {:else if status === "building"}
        <div class="sk">{#each Array(10) as _, i (i)}<span class="skeleton" style="height:12px;width:{94 - (i % 4) * 11}%"></span>{/each}</div>
      {:else if status === "error"}
        <p class="err"><Icon name="alert" size={14} /> {err}</p>
      {:else if pack}
        <div class="tabs2" role="tablist">
          <button type="button" role="tab" aria-selected={view === "brief"} class:on={view === "brief"} onclick={() => (view = "brief")}>Brief</button>
          <button type="button" role="tab" aria-selected={view === "markdown"} class:on={view === "markdown"} onclick={() => (view = "markdown")}>Markdown</button>
        </div>
        {#if view === "markdown"}
          <pre class="md mono selectable">{md}</pre>
        {:else}
          <div class="brief2">
            {#if pack.answer_reason && !pack.answer}<p class="faint small ar">No written answer — {pack.answer_reason}. The facts and sources below are the pack.</p>{/if}
            {#if pack.facts.length}
              <div class="label sh">Key facts</div>
              <ul class="facts">
                {#each pack.facts as f (f.id)}
                  <li>
                    <div class="fh"><b>{f.name}</b><span class="faint ft">{f.type}</span><TrustBadge trust={f.trust} /><span class="refs mono">{f.sources.map((n) => `[${n}]`).join("")}</span></div>
                    {#each f.properties as pr (pr.key)}
                      <div class="fp"><span class="mono k">{pr.key}</span><span>{String(pr.value)}</span>{#if pr.time_scope}<span class="faint">{scopeLabel(pr.time_scope)}</span>{/if}{#if pr.trust}<TrustBadge trust={pr.trust} compact />{/if}{#if pr.contested}<span class="chip tiny chip--warn">contested</span>{/if}</div>
                    {/each}
                  </li>
                {/each}
              </ul>
            {/if}
            <div class="label sh">Sources</div>
            <ol class="srcs">
              {#each pack.sources as src (src.n)}
                <li>
                  <span class="n mono">[{src.n}]</span>
                  <div><div class="sd">{src.document}{src.page ? ` · p. ${src.page}` : ""}{src.heading ? ` · ${src.heading.split(" > ").pop()}` : ""}</div><p class="st">{src.text}{src.truncated ? "…" : ""}</p></div>
                </li>
              {/each}
            </ol>
          </div>
        {/if}
      {/if}
    </div>
    {#if status === "ready" && pack}
      {#if pack.cut.length}
        {@const cs = pack.cut.filter((c) => c.startsWith("source")).length}
        {@const cf = pack.cut.filter((c) => c.startsWith("fact ")).map((c) => c.slice(5))}
        <div class="cut">
          <Icon name="info" size={13} />
                    <span>To fit {pack.budget_tokens.toLocaleString()} tokens the pack left out {[cs ? plural(cs, "source") : "", cf.length ? `${cf.length === 1 ? "the facts about" : `${cf.length} facts —`} ${cf.slice(0, 4).join(", ")}${cf.length > 4 ? ` +${cf.length - 4}` : ""}` : ""].filter(Boolean).join(" and ")}.</span>
          {#if budget < 8000}<button type="button" class="linkbtn" onclick={() => { budget = BUDGETS.find((b) => b > budget) ?? 8000; void build(); }}>Allow more</button>{/if}
        </div>
      {/if}
      <footer>
        <span class="faint small">{plural(pack.sources.length, "source")} · {plural(pack.facts.length, "fact")} · {pack.tokens.toLocaleString()} of {pack.budget_tokens.toLocaleString()} tokens</span>
        {#if hasTauri()}
          {#each launchable as a (a.id)}<button type="button" class="btn btn--sm btn--ghost" onclick={() => void handTo(a.id)}><Icon name="terminal" size={13} /> Open in {a.name}</button>{/each}
        {/if}
        <button type="button" class="btn btn--sm btn--primary" disabled={!md} onclick={() => void copy()}><Icon name={copied ? "check" : "copy"} size={13} /> {copied ? "Copied" : "Copy Markdown"}</button>
      </footer>
    {/if}
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    background: var(--bg-scrim);
    z-index: 80;
  }
  .cp {
    position: fixed;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: min(860px, calc(100vw - 96px));
    height: min(760px, calc(100vh - 96px));
    z-index: 81;
    display: grid;
    grid-template-rows: auto auto minmax(0, 1fr) auto auto;
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    border-radius: calc(16px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    overflow: hidden;
    animation: pop-in-center var(--dur-4) var(--ease-spring) both;
  }
  header {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 14px 16px;
  }
  .ic {
    width: 32px;
    height: 32px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    background: var(--accent-soft);
    color: var(--accent);
  }
  .ht {
    display: grid;
    gap: 2px;
    flex: 1;
    font-size: var(--fs-12);
  }
  h2 {
    margin: 0;
    font-size: var(--fs-15);
    font-weight: 600;
  }
  .q {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 0 16px 12px;
    padding: 6px 6px 6px 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line-strong);
    background: var(--bg-2);
    color: var(--text-2);
  }
  .q:focus-within {
    border-color: var(--accent-ring);
    box-shadow: var(--glow-focus);
  }
  .q input {
    flex: 1;
    border: 0;
    background: none;
    outline: none;
    color: var(--text-0);
    font: inherit;
    font-size: var(--fs-13);
  }
  .body {
    min-height: 0;
    overflow: auto;
    border-top: 1px solid var(--line);
    background: var(--bg-0);
  }
  .empty {
    padding: 28px 24px;
    font-size: var(--fs-13);
    line-height: 1.6;
    max-width: 560px;
  }
  .sk {
    display: grid;
    gap: 10px;
    padding: 20px 24px;
  }
  .err {
    padding: 20px 24px;
    color: var(--danger);
    display: flex;
    gap: 8px;
  }
  .md {
    margin: 0;
    padding: 18px 22px;
    font-size: 12px;
    line-height: 1.65;
    color: var(--text-1);
    white-space: pre-wrap;
    word-break: break-word;
  }
  .bsel {
    height: 26px;
    border-radius: calc(7px * var(--radius-scale));
    border: 1px solid var(--line-strong);
    background: var(--bg-1);
    color: var(--text-1);
    font-size: var(--fs-11);
    padding: 0 6px;
  }
  .tabs2 {
    position: sticky;
    top: 0;
    display: flex;
    gap: 2px;
    padding: 10px 20px 8px;
    background: var(--bg-0);
    border-bottom: 1px solid var(--line);
    z-index: 1;
  }
  .tabs2 button {
    height: 24px;
    padding: 0 10px;
    border-radius: calc(6px * var(--radius-scale));
    border: 0;
    background: none;
    color: var(--text-2);
    font: inherit;
    font-size: var(--fs-12);
    cursor: pointer;
  }
  .tabs2 button.on {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .brief2 {
    padding: 14px 22px 20px;
    display: grid;
    gap: 10px;
  }
  .ar {
    margin: 0;
  }
  .sh {
    margin-top: 4px;
  }
  .facts,
  .srcs {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  .facts li {
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    display: grid;
    gap: 4px;
  }
  .fh {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: var(--fs-13);
  }
  .ft {
    font-size: var(--fs-11);
  }
  .refs {
    margin-left: auto;
    font-size: var(--fs-11);
    color: var(--evidence);
  }
  .fp {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .fp .k {
    color: var(--text-2);
    font-size: var(--fs-11);
    min-width: 70px;
  }
  .srcs li {
    display: grid;
    grid-template-columns: 30px 1fr;
    gap: 6px;
  }
  .srcs .n {
    color: var(--evidence);
    font-size: var(--fs-11);
    padding-top: 1px;
  }
  .sd {
    font-size: var(--fs-12);
    color: var(--text-0);
    font-weight: 500;
  }
  .st {
    margin: 2px 0 0;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .cut {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 16px;
    border-top: 1px solid var(--line);
    background: var(--warn-soft);
    color: var(--warn);
    font-size: var(--fs-12);
  }
  .cut span {
    color: var(--text-1);
    flex: 1;
  }
  .linkbtn {
    border: 0;
    background: none;
    color: var(--accent);
    font: inherit;
    cursor: pointer;
    white-space: nowrap;
  }
  footer {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 16px;
    border-top: 1px solid var(--line);
  }
  footer .small {
    margin-right: auto;
    font-size: var(--fs-12);
  }
</style>
