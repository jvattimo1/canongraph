<script lang="ts">
  // First run: a new user with an empty project and nothing else. Two lines of what this is and a big
  // place to drop documents (or try the sample). That is the whole first screen. The other choices —
  // the Inbox folder, the local model — are the same ones as in Settings, kept one
  // click away under "Other choices" and never preselected (cg115): nothing downloads, nothing is
  // set up and nothing is sent anywhere until the person says so.
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import mark from "../assets/canongraph-mark.png";
  import { memory } from "../lib/stores/memory.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { modelsStore as M } from "../lib/stores/models.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { hasTauri } from "../lib/transport";
  import { errorMessage } from "../lib/errors";
  import { gb, pct } from "../lib/modelsView";
  import { inbox as inboxApi, watch as watchApi } from "../lib/watch";
  import SampleProject from "./SampleProject.svelte";

  interface Props {
    ondismiss: () => void;
  }
  let { ondismiss }: Props = $props();

  // New projects always start from the universal default; it adapts to the documents.
  const DEFAULT_TEMPLATE = "universal";

  // the universal core's own types, straight from the template
  const coreTypes = $derived((memory.templates.find((t) => t.name === DEFAULT_TEMPLATE)?.types ?? ["person", "organization", "place", "product", "project", "event", "document", "decision", "task", "metric", "topic"]).slice(0, 12));

  // ---- the Inbox folder (Track B2) ----
  let inboxState = $state<"unknown" | "unasked" | "accepted" | "declined">("unknown");
  let inboxPath = $state<string>("~/CanonGraph Inbox");
  let inboxBusy = $state(false);
  const hasInbox = $derived(inboxState !== "unknown" && inboxState !== "declined");
  const inboxOn = $derived(inboxState === "accepted");
  $effect(() => {
    untrack(() => {
      void inboxApi.status().then((v) => {
        inboxState = v.state;
        if (v.root) inboxPath = v.root.replace(/^\/Users\/[^/]+/, "~");
      }).catch(() => (inboxState = "unknown"));
    });
  });
  async function setupInbox() {
    inboxBusy = true;
    try {
      const v = await inboxApi.setup(true, [memory.active ?? "default"]);
      inboxState = v.state;
      const p = await inboxApi.path(memory.active ?? "default").catch(() => null);
      if (p?.path) inboxPath = p.path.replace(/^\/Users\/[^/]+/, "~");
    } catch (e) {
      ui.toast("danger", "Could not set up the Inbox", errorMessage(e));
    } finally {
      inboxBusy = false;
    }
  }
  async function revealInbox() {
    try {
      await watchApi.reveal({ memory: memory.active ?? "default" });
    } catch {
      /* Finder is best-effort */
    }
  }

  $effect(() => {
    untrack(() => {
      if (!memory.templates.length) void memory.loadTemplates();
      if (!M.list) void M.loadAll();
    });
  });

  // ---- the local model offer ----
  const rec = $derived(M.list?.models.find((m) => m.id === M.list?.recommended_id) ?? null);
  const installed = $derived(M.list?.models.find((m) => m.state === "installed" && m.purpose === "conductor" && m.tier !== "overnight") ?? null);
  const prog = $derived(rec ? M.progress[rec.id] : undefined);
  const running = $derived(M.llm?.status === "ready" || M.llm?.status === "starting");
</script>

<div class="welcome">
  <div class="wrap">
    <header class="hello">
      <img src={mark} alt="" width="40" height="40" />
      <div>
        <h1>Welcome to CanonGraph</h1>
        <p>Drop in your documents and they become a project you can ask — every answer quotes the exact passage it came from.</p>
        <p class="faint">The people, companies and facts in them grow into a graph you can explore and correct. Everything stays on this Mac.</p>
      </div>
    </header>

    <div class="grid">
      <section class="drop" class:hot={importer.dragging} aria-label="Add documents">
        <div class="orb"><Icon name="upload" size={28} stroke={1.8} /></div>
        <h2>Drop anything here</h2>
        <p>Files or a whole folder — PDFs (scanned ones too), Word, slides, spreadsheets and CSVs, notes and transcripts. Nothing is uploaded; CanonGraph keeps its own copy on this Mac and leaves your files where they are.</p>
        {#if hasTauri()}
          <button type="button" class="btn btn--primary btn--lg" onclick={() => importer.chooseFiles()} disabled={importer.choosing}>
            <Icon name="file" size={15} /> {importer.choosing ? "Choosing…" : "Choose files…"}
          </button>
        {:else}
          <span class="hint mono">drag files onto this window</span>
        {/if}
        <span class="into">Into <b>{memory.active}</b></span>
        <SampleProject />
      </section>
    </div>

    <details class="more" data-testid="welcome-more">
      <summary>Other choices — an Inbox folder, written answers</summary>
      <p class="moresub">All optional. Each one is also in Settings, so nothing is lost by leaving them for later.</p>
      <div class="side">
        <section class="shape" aria-label="What it looks for">
          <div class="step"><span class="ic ic--ok"><Icon name="check" size={13} stroke={2.2} /></span><b>Ready for anything</b></div>
          <p class="sub">It starts with the kinds of thing every project has, and adds more on its own when your documents call for them — software, research, projects and finance, legal, product or personal.</p>
          <div class="core">
            {#each coreTypes as t, ki (t + "#" + ki)}<span class="ct">{t.replace(/_/g, " ")}</span>{/each}
          </div>
        </section>

        {#if hasInbox}
          <section class="inbox" aria-label="Inbox folder">
            <span class="ic ic--acc"><Icon name="inbox" size={15} /></span>
            <div class="it">
              <b>{inboxOn ? "Your Inbox folder is on" : "An Inbox folder, if you like"}</b>
              {#if inboxOn}
                <span>Anything saved or dropped into <span class="mono">{inboxPath}</span> is read into <b>{memory.active}</b>.</span>
              {:else}
                <span>A folder in your home — drop into it from Finder, or save straight from Mail and your browser. CanonGraph reads what lands there.</span>
              {/if}
            </div>
            {#if inboxOn}
              <button type="button" class="btn btn--sm btn--ghost" onclick={() => void revealInbox()}>Show in Finder</button>
            {:else}
              <button type="button" class="btn btn--sm" disabled={inboxBusy} onclick={() => void setupInbox()}>{inboxBusy ? "Setting up…" : "Set up"}</button>
            {/if}
          </section>
        {/if}
      </div>

    <section class="llm" aria-label="Local model">
      <div class="llm-icon"><Icon name="brain" size={18} /></div>
      <div class="llm-t">
        <b>{#if running}The local model is on — written answers are ready{:else}Turn on the local model for written answers{#if rec?.size_bytes}{" "}({gb(rec.size_bytes)}){/if}{/if}</b>
        <span>
          {#if running}Answers will be written for you, each sentence cited to a passage.
          {:else if prog}Downloading {rec?.display_name} — {Math.round(pct(prog.received, prog.total) * 100)}%
          {:else if installed}{installed.display_name} is downloaded. Turning it on uses about {gb((installed.size_bytes ?? 0) + (installed.runtime_overhead_bytes ?? 0))} of memory while it runs.
          {:else if M.list?.recommendation?.why}{M.list.recommendation.why} It runs on this Mac — no account, nothing sent anywhere; search and citations work without it.
          {:else}An open model that runs on this Mac — no account, nothing sent anywhere. Search and citations work without it.{/if}
        </span>
        {#if prog}<div class="bar"><span style:width="{pct(prog.received, prog.total) * 100}%"></span></div>{/if}
      </div>
      {#if running}
        <span class="chip chip--ok">on</span>
      {:else if installed}
        <button type="button" class="btn btn--sm" disabled={M.llmBusy} onclick={() => M.setRunning(true, installed.id)}>{M.llmBusy ? "Starting…" : "Turn on"}</button>
      {:else if rec && !prog}
        <button type="button" class="btn btn--sm" onclick={() => M.download(rec.id)}>Download</button>
      {/if}
      <button type="button" class="btn btn--ghost btn--sm" onclick={() => ui.go("settings", "models")}>Details</button>
    </section>
    </details>

    <footer class="foot">
      <button type="button" class="btn btn--ghost btn--sm" onclick={ondismiss}>Skip — I'll explore first</button>
    </footer>
  </div>
</div>

<style>
  .welcome {
    position: absolute;
    inset: 0;
    overflow: auto;
    background:
      radial-gradient(ellipse 60% 50% at 70% 0%, var(--accent-softer), transparent 70%),
      var(--bg-0);
  }
  .wrap {
    max-width: 1080px;
    margin: 0 auto;
    padding: 56px 40px 40px;
    animation: fade-up var(--dur-3) var(--ease);
  }
  .hello {
    display: flex;
    gap: 18px;
    align-items: flex-start;
  }
  .hello img {
    filter: drop-shadow(0 0 14px var(--accent-glow));
    margin-top: 4px;
  }
  h1 {
    font-size: var(--fs-32);
    font-weight: 600;
    letter-spacing: -0.025em;
    line-height: 1.15;
  }
  .hello p {
    margin-top: 8px;
    font-size: var(--fs-15);
    color: var(--text-1);
    max-width: 680px;
    line-height: 1.55;
  }
  .hello p.faint {
    margin-top: 4px;
    font-size: var(--fs-13);
    color: var(--text-2);
  }
  .grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
    margin-top: 36px;
  }
  .more {
    margin-top: 20px;
  }
  .more > summary {
    cursor: pointer;
    width: fit-content;
    margin: 0 auto;
    padding: 4px 8px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .more > summary:hover {
    color: var(--text-0);
  }
  .moresub {
    margin: 8px 0 14px;
    text-align: center;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .more .side {
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  }
  .drop {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    gap: 10px;
    min-height: 360px;
    padding: 32px;
    border-radius: calc(16px * var(--radius-scale));
    border: 1.5px dashed var(--accent-ring);
    background: linear-gradient(180deg, var(--accent-softer), transparent 80%);
    transition:
      background var(--dur-2) var(--ease),
      border-color var(--dur-2) var(--ease);
  }
  .drop.hot {
    background: var(--accent-soft);
    border-color: var(--accent);
  }
  .orb {
    width: 72px;
    height: 72px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    color: var(--accent);
    background: var(--accent-soft);
    box-shadow: var(--glow-focus);
    margin-bottom: 8px;
  }
  .drop h2 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.015em;
  }
  .drop p {
    max-width: 380px;
    color: var(--text-1);
    line-height: 1.55;
  }
  .drop .btn {
    margin-top: 10px;
  }
  .hint {
    margin-top: 10px;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .into {
    margin-top: 6px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .into b {
    color: var(--text-1);
    font-weight: 550;
  }
  .side {
    display: grid;
    gap: 16px;
    align-content: start;
  }
  .ic {
    width: 26px;
    height: 26px;
    border-radius: calc(8px * var(--radius-scale));
    display: grid;
    place-items: center;
    flex: none;
  }
  .ic--ok {
    background: var(--ok-soft);
    color: var(--ok);
  }
  .ic--acc {
    width: 32px;
    height: 32px;
    border-radius: calc(9px * var(--radius-scale));
    background: var(--accent-soft);
    color: var(--accent);
  }
  .core {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin: 12px 0 14px;
  }
  .ct {
    height: 22px;
    padding: 0 9px;
    border-radius: var(--r-chip);
    display: inline-flex;
    align-items: center;
    font-size: var(--fs-12);
    color: var(--text-1);
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .inbox {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 16px 18px;
    border-radius: calc(16px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .it {
    display: grid;
    gap: 3px;
    flex: 1;
    min-width: 0;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .it b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .shape {
    padding: 22px;
    border-radius: calc(16px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .step {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .sub {
    margin-top: 6px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .llm {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-top: 16px;
    padding: 16px 18px;
    border-radius: calc(14px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .llm-icon {
    width: 38px;
    height: 38px;
    flex: none;
    border-radius: calc(10px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--info);
    background: var(--info-soft);
  }
  .llm-t {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .llm-t b {
    color: var(--text-0);
    font-size: var(--fs-13);
    font-weight: 550;
  }
  .bar {
    margin-top: 6px;
    height: 4px;
    border-radius: var(--r-chip);
    background: var(--bg-3);
    overflow: hidden;
  }
  .bar span {
    display: block;
    height: 100%;
    background: var(--accent);
    transition: width 200ms linear;
  }
  .foot {
    display: flex;
    justify-content: center;
    margin-top: 20px;
  }
</style>
