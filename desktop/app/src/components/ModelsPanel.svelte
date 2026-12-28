<script lang="ts">
  // Settings → AI. Three truths, kept apart:
  //   * what the ENGINE is running (GET /api/v1/models/status),
  //   * which local-model files are on this Mac (Rust catalog + downloads),
  //   * whether the local model is running (the supervised llama-server).
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import TierPanel from "./TierPanel.svelte";
  import { modelsStore as M } from "../lib/stores/models.svelte";
  import { eta, gb, llmPill, pct, rowPhase, speed } from "../lib/modelsView";
  import type { ModelView } from "../lib/models";
  import type { MigrateStatus } from "../lib/types";
  import { api } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { memory } from "../lib/stores/memory.svelte";

  // untrack: loadAll READS the state it writes, so a tracked effect would re-run forever
  // (it did — against the e2e shim, whose instant replies turned it into a hot loop).
  $effect(() => {
    untrack(() => void M.loadAll());
  });

  const pill = $derived(llmPill(M.llm));
  const running = $derived(M.llm?.status === "ready" || M.llm?.status === "starting");
  const installed = $derived((M.list?.models ?? []).filter((m) => m.state === "installed"));
  // Overnight (experimental, Colibri) models live in TierPanel's Experimental disclosure.
  const catalog = $derived((M.list?.models ?? []).filter((m) => m.purpose === "conductor" && m.tier !== "overnight"));
  const locals = $derived((M.list?.models ?? []).filter((m) => m.purpose !== "conductor"));
  let logOpen = $state(false);

  // ---- "upgrade search model": re-embed a memory still on the small static embedder --------------
  let mig = $state<MigrateStatus>({ state: "idle" });
  let migTimer: ReturnType<typeof setTimeout> | null = null;
  const upgradable = $derived(!!M.engine && (M.engine.embedder.name === "model2vec" || (M.engine.embedder.identity as Record<string, unknown> | null)?.provider === "model2vec"));

  $effect(() => {
    untrack(() => void api.migrateStatus().then((s) => { mig = s; if (s.state === "running") pollMig(); }).catch(() => {}));
  });

  function pollMig() {
    if (migTimer) clearTimeout(migTimer);
    migTimer = setTimeout(async () => {
      try {
        mig = await api.migrateStatus();
      } catch {
        return;
      }
      if (mig.state === "running") pollMig();
      else void M.loadEngine();
    }, 600);
  }

  async function startMigration() {
    try {
      mig = await api.migrateEmbeddings();
      pollMig();
    } catch (e) {
      mig = { state: "failed", error: errorMessage(e) };
    }
  }
  let confirmDelete = $state<string | null>(null);

  function toggle() {
    if (M.llmBusy) return;
    void M.setRunning(!running);
  }

  function engineRows() {
    const e = M.engine;
    if (!e) return [];
    return [
      {
        key: "embedder",
        name: "Search model",
        role: "Turns passages into numbers so search can find them by meaning.",
        ok: e.embedder.loaded,
        model: e.embedder.model ?? e.embedder.name,
        backend: ((e.embedder.identity?.backend ?? e.embedder.identity?.provider ?? e.embedder.name) as string | undefined) ?? null,
        extra: e.embedder.cached === false ? "not cached — the first search downloads it" : e.embedder.revision ? `rev ${String(e.embedder.revision).slice(0, 8)}` : null,
        error: e.embedder.error ?? null,
        idle: "loads on the first search",
      },
      {
        key: "reranker",
        name: "Ranking model",
        role: "Re-orders results by relevance to the question.",
        ok: e.reranker.loaded,
        model: e.reranker.model,
        backend: e.reranker.backend,
        extra: e.reranker.onnx_failed ? "ONNX failed — fell back" : e.reranker.forced_backend ? `forced: ${e.reranker.forced_backend}` : null,
        error: e.reranker.error ?? null,
        idle: "loads on the first reranked search",
      },
      {
        key: "extractor",
        name: "Extractor",
        role: "Spots items and relationships in imported documents.",
        ok: e.extractor.loaded,
        off: !e.extractor.enabled,
        model: e.extractor.model,
        backend: e.extractor.backend,
        extra: e.extractor.requested_backend && e.extractor.requested_backend !== e.extractor.backend ? `requested ${e.extractor.requested_backend}` : null,
        error: e.extractor.error ?? e.extractor.last_error ?? e.extractor.last_extract_error ?? null,
        idle: "loads on the next import",
      },
    ];
  }

  function statusIcon(p: string) {
    return p === "ready" ? "check" : p === "starting" ? "refresh" : p === "stopped" ? "power" : "alert";
  }

  function modelSize(m: ModelView) {
    return gb(m.size_bytes);
  }
  let { bare = false }: { bare?: boolean } = $props();   // bare: Advanced shows it under its own heading
</script>

<div class="models">
  {#if !bare}<h1>Models</h1>{/if}
  <p class="lead">Everything runs on this Mac. Nothing you import, and nothing you ask, leaves it.</p>

  <!-- ── engine models ─────────────────────────────────────────────────────────────── -->
  <h2>In the engine</h2>
  {#if M.engineError && !M.engine}
    <p class="err">Could not read the engine's model status — {M.engineError}</p>
  {:else if !M.engine}
    <div class="grid3">{#each [0, 1, 2] as i (i)}<span class="skeleton" style="height:132px"></span>{/each}</div>
  {:else}
    <div class="grid3">
      {#each engineRows() as r (r.key)}
        <article class="ecard">
          <header>
            <span class="sdot" class:ok={r.ok} class:warn={!!r.error}></span>
            <b>{r.name}</b>
            {#if r.backend}<span class="chip tiny mono">{r.backend}</span>{/if}
          </header>
          <p class="role">{r.role}</p>
          <div class="mid mono truncate" title={r.model}>{r.model}</div>
          <div class="state">
            {#if r.error}<span class="bad">{r.error}</span>
            {:else if r.off}<span class="faint">switched off in this engine</span>
            {:else if r.ok}<span class="loaded">loaded</span>{#if r.extra}<span class="faint">{" · "}{r.extra}</span>{/if}
            {:else}<span class="faint">{r.idle}</span>{/if}
          </div>
        </article>
      {/each}
    </div>
  {/if}

  {#if upgradable || mig.state === "running" || mig.state === "done"}
    <section class="upgrade" class:done={mig.state === "done"}>
      <div class="up-icon"><Icon name={mig.state === "done" ? "check" : "search"} size={15} /></div>
      <div class="up-t">
        {#if mig.state === "running"}
          <b>Upgrading search in {memory.active}…</b>
          <span>Re-reading {mig.total ? `${mig.done ?? 0} of ${mig.total}` : "…"} passages. Search keeps working on the old index until the switch-over.</span>
          <div class="up-bar"><span style:width="{mig.total ? ((mig.done ?? 0) / mig.total) * 100 : 4}%"></span></div>
        {:else if mig.state === "done"}
          <b>Search upgraded</b>
          <span>{mig.profile ?? memory.active} now uses {mig.to ?? "the full search model"}.</span>
        {:else if mig.state === "failed"}
          <b>The upgrade stopped</b>
          <span class="bad">{mig.error}</span>
        {:else}
          <b>Upgrade search model</b>
          <span>{memory.active} searches with a small built-in model ({M.engine?.embedder.model}). Redoing it with the full model finds paraphrases far better; it takes about a second per 50 passages and runs in the background.</span>
        {/if}
      </div>
      {#if mig.state !== "running" && mig.state !== "done"}
        <button type="button" class="btn btn--primary btn--sm" onclick={startMigration}>{mig.state === "failed" ? "Try again" : "Upgrade"}</button>
      {/if}
    </section>
  {/if}

  <!-- ── the local model ───────────────────────────────────────────────────────────── -->
  <h2>Local model <span class="sub">on-device assistant</span></h2>
  <section class="llm" class:on={running}>
    <div class="llm-head">
      <div class="llm-icon tone-{pill.tone}"><Icon name={statusIcon(M.llm?.status ?? "stopped")} size={16} /></div>
      <div class="llm-text">
        <div class="llm-title">
          {#if M.llm?.status === "ready"}Running{:else if M.llm?.status === "starting"}{M.llm.restarts ? "Restarting" : "Starting"}{:else if M.llm?.status === "refused"}Not started{:else if M.llm?.status === "failed"}Stopped after errors{:else}Off{/if}
          {#if M.llm?.model_id && (running || M.llm.status === "failed")}<span class="mono faint small">{M.llm.model_id}</span>{/if}
        </div>
        <!-- the backend's own sentence (RAM refusal, backoff, crash) — shown verbatim -->
        <div class="llm-detail" class:warn={M.llm?.status === "refused" || M.llm?.status === "failed"}>{M.llmError ?? M.llm?.detail ?? "Checking…"}</div>
        {#if M.llm?.status === "starting" && M.llm.restarts}<div class="backoff mono">attempt {M.llm.restarts} · backing off</div>{/if}
      </div>
      <label class="toggle" title={installed.length ? "" : "Download a model first"}>
        <input type="checkbox" checked={running} disabled={M.llmBusy || (!running && !installed.length)} onchange={toggle} aria-label="Run the local model" />
        <span class="switch"></span>
        <span class="tlabel">{M.llmBusy ? (running ? "Stopping…" : "Starting…") : running ? "On" : "Off"}</span>
      </label>
    </div>
    <div class="llm-meta">
      {#if M.list?.memory}<span><Icon name="cpu" size={12} /> {gb(M.list.memory.total_bytes)} memory · {gb(M.list.memory.available_bytes)} free now</span>{/if}
      {#if M.engine?.llm}
        <span>
          <Icon name="link" size={12} />
          {#if M.engine.llm.configured}engine connected{M.engine.llm.reachable === false ? " · unreachable" : ""} · {M.engine.llm.calls} calls{M.engine.llm.failures ? ` · ${M.engine.llm.failures} failed` : ""}
          {:else}engine not connected to a local model{/if}
        </span>
      {/if}
      {#if M.llm?.log?.length}
        <button type="button" class="logbtn" onclick={() => (logOpen = !logOpen)}><Icon name="terminal" size={12} /> {logOpen ? "Hide" : "Show"} output</button>
      {/if}
    </div>
    {#if logOpen && M.llm?.log?.length}
      <pre class="log mono">{M.llm.log.join("\n")}</pre>
    {/if}
  </section>

  <!-- Track C: this Mac, the recommended tier and why, the scheduling state, Experimental. -->
  <TierPanel />

  <div class="cat-head">
    <h3>Available models</h3>
    {#if M.list?.memory && M.list.recommended_id}
      <span class="faint small">Recommended for this Mac ({gb(M.list.memory.total_bytes)}): {M.list.models.find((m) => m.id === M.list?.recommended_id)?.display_name}</span>
    {/if}
  </div>
  {#if M.listStatus === "error"}
    <p class="err">{M.listError}</p>
  {:else if !M.list}
    <span class="skeleton" style="height:110px;display:block"></span>
  {:else}
    <div class="catalog">
      {#each [...catalog, ...locals] as m (m.id)}
        {@const p = M.progress[m.id]}
        {@const phase = rowPhase(m, p)}
        {@const got = p ? p.received : m.partial_bytes}
        {@const total = p?.total || m.size_bytes || 0}
        <article class="mcard" class:rec={m.recommended} class:live={M.llm?.model_id === m.id && running}>
          <div class="mtop">
            <div class="mname">
              <b>{m.display_name ?? m.id}</b>
              {#if m.recommended}<span class="chip chip--accent tiny">recommended</span>{/if}
              {#if m.state === "installed" && m.verified === true}<span class="chip chip--ok tiny"><Icon name="check" size={10} stroke={2.4} /> verified</span>{/if}
              {#if m.state === "installed" && m.verified === false}<span class="chip chip--warn tiny" title="Not one of the pinned catalog files — its contents were not checked against a known checksum">unverified</span>{/if}
              {#if M.llm?.model_id === m.id && running}<span class="chip chip--info tiny">in use</span>{/if}
            </div>
            <div class="mspec mono">
              {[m.params, m.quant, m.license, modelSize(m), m.context ? `${m.context.toLocaleString()} ctx` : null].filter(Boolean).join("  ·  ")}
            </div>
          </div>
          {#if m.fits === false}
            <p class="fitwarn"><Icon name="alert" size={12} /> Needs about {gb((m.size_bytes ?? 0) + (m.runtime_overhead_bytes ?? 0))} with its runtime — more than this Mac has.</p>
          {:else if m.base_model}
            <p class="mnote">Based on {m.base_model}. Pinned to commit <span class="mono">{m.commit?.slice(0, 10)}</span>; the file is checked against its published fingerprint before use.</p>
          {/if}

          {#if phase === "downloading" || phase === "verifying"}
            <div class="prog" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct(got, total) * 100)}>
              <div class="bar" class:verifying={phase === "verifying"}><span style:width="{pct(got, total) * 100}%"></span></div>
              <div class="pline mono">
                {#if phase === "verifying"}
                  <span>Checking the file…</span>
                {:else}
                  <span>{gb(got)} of {gb(total)} · {Math.round(pct(got, total) * 100)}%</span>
                  <span>{speed(M.speeds[m.id])}</span>
                  <span>{eta(got, total, M.speeds[m.id] ?? 0)} left</span>
                {/if}
                {#if phase === "downloading"}<button type="button" class="btn btn--ghost btn--sm" onclick={() => M.cancel(m.id)}>Cancel</button>{/if}
              </div>
            </div>
          {:else}
            <div class="mactions">
              {#if m.state === "installed"}
                {#if !(M.llm?.model_id === m.id && running)}
                  <button type="button" class="btn btn--sm" disabled={M.llmBusy} onclick={() => M.setRunning(true, m.id)}><Icon name="power" size={12} /> Use this model</button>
                {/if}
                {#if confirmDelete === m.id}
                  <span class="small">Delete {modelSize(m)} from disk?</span>
                  <button type="button" class="btn btn--danger btn--sm" onclick={() => { confirmDelete = null; void M.remove(m.id); }}>Delete</button>
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => (confirmDelete = null)}>Keep</button>
                {:else if !(M.llm?.model_id === m.id && running)}
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => (confirmDelete = m.id)}><Icon name="trash" size={12} /> Delete</button>
                {:else}
                  <span class="small faint">Running — stop it to delete.</span>
                {/if}
                <span class="path mono truncate" title={m.path ?? ""}>{m.path ?? ""}</span>
              {:else if m.state === "partial"}
                <button type="button" class="btn btn--primary btn--sm" onclick={() => M.download(m.id)}><Icon name="upload" size={12} /> Resume download</button>
                <span class="small faint">{gb(m.partial_bytes)} of {modelSize(m)} already here ({Math.round(pct(m.partial_bytes, m.size_bytes ?? 0) * 100)}%)</span>
                <button type="button" class="btn btn--ghost btn--sm" onclick={() => M.remove(m.id)}>Discard</button>
              {:else}
                <button type="button" class="btn btn--primary btn--sm" disabled={m.fits === false} onclick={() => M.download(m.id)}><Icon name="upload" size={12} /> Download {modelSize(m)}</button>
              {/if}
            </div>
          {/if}
          {#if M.rowError[m.id]}<p class="err small">{M.rowError[m.id]}</p>{/if}
        </article>
      {/each}
    </div>
  {/if}

  <!-- ── use a local file ─────────────────────────────────────────────────────────── -->
  <div class="import">
    <div class="imp-head">
      <Icon name="file" size={15} />
      <div>
        <b>Use a model file you already have</b>
        <p>A model file that matches a catalog checksum is installed as that model, verified. Anything else can be used only if you accept it unverified.</p>
      </div>
      <button type="button" class="btn btn--sm" disabled={M.importFlow?.phase === "importing" || M.importFlow?.phase === "choosing"} onclick={() => M.chooseFile()}>Choose a file…</button>
    </div>
    {#if M.importFlow}
      {@const f = M.importFlow}
      {@const ip = M.progress["import"]}
      <div class="imp-body">
        {#if f.path}<div class="mono small truncate">{f.path}</div>{/if}
        {#if f.phase === "importing"}
          <div class="bar" class:verifying={ip?.state === "verifying"}><span style:width="{pct(ip?.received ?? 0, ip?.total ?? 1) * 100}%"></span></div>
          <div class="pline mono"><span>{ip?.state === "verifying" ? "Checking the file…" : `Copying · ${gb(ip?.received ?? 0)} of ${gb(ip?.total ?? 0)}`}</span></div>
        {:else if f.phase === "consent"}
          <div class="consent">
            <p class="warnline"><Icon name="alert" size={13} /> {f.message}</p>
            <label class="check">
              <input type="checkbox" checked={f.consent} onchange={(e) => { if (M.importFlow) M.importFlow.consent = (e.target as HTMLInputElement).checked; }} />
              <span>I understand this file has not been checked against a known model. CanonGraph will run it as-is and label it <b>unverified</b>.</span>
            </label>
            <div class="row">
              <button type="button" class="btn btn--sm" disabled={!f.consent} onclick={() => M.importPath(f.path, true)}>Install as unverified</button>
              <button type="button" class="btn btn--ghost btn--sm" onclick={() => (M.importFlow = null)}>Cancel</button>
            </div>
          </div>
        {:else if f.phase === "done"}
          <p class="good small"><Icon name="check" size={12} /> {f.message}</p>
        {:else if f.phase === "error"}
          <p class="err small">{f.message}</p>
        {/if}
      </div>
    {/if}
  </div>
</div>

<style>
  h1 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
  }
  h2 {
    font-size: var(--fs-13);
    font-weight: 600;
    margin: 30px 0 12px;
  }
  h2 .sub {
    font-family: var(--font-mono);
    font-size: var(--fs-11);
    color: var(--text-2);
    font-weight: 400;
    margin-left: 6px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
  }
  h3 {
    font-size: var(--fs-12);
    font-weight: 600;
    color: var(--text-1);
  }
  .lead {
    margin-top: 6px;
    color: var(--text-1);
  }
  .small {
    font-size: var(--fs-12);
  }
  .err {
    color: var(--danger);
    margin-top: 6px;
  }
  .good {
    color: var(--ok);
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .bad {
    color: var(--danger);
  }
  .loaded {
    color: var(--ok);
  }
  .upgrade {
    display: flex;
    align-items: flex-start;
    gap: 14px;
    margin-top: 12px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--accent-ring);
    background: linear-gradient(90deg, var(--accent-softer), transparent 70%);
  }
  .upgrade.done {
    border-color: var(--line);
    background: var(--ok-soft);
  }
  .up-icon {
    width: 32px;
    height: 32px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    flex: none;
    color: var(--accent);
    background: var(--accent-soft);
  }
  .upgrade.done .up-icon {
    color: var(--ok);
  }
  .up-t {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 3px;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .up-t b {
    color: var(--text-0);
    font-size: var(--fs-13);
    font-weight: 600;
  }
  .up-bar {
    margin-top: 6px;
    height: 5px;
    border-radius: var(--r-chip);
    background: var(--bg-3);
    overflow: hidden;
  }
  .up-bar span {
    display: block;
    height: 100%;
    background: var(--accent);
    transition: width 300ms var(--ease);
  }
  .grid3 {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
  .ecard {
    padding: 14px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    min-width: 0;
  }
  .ecard header {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .ecard header b {
    flex: 1;
  }
  .tiny {
    height: 18px;
    padding: 0 7px;
    font-size: 10.5px;
  }
  .role {
    margin-top: 4px;
    font-size: var(--fs-12);
    color: var(--text-2);
    min-height: 36px;
  }
  .mid {
    margin-top: 8px;
    font-size: var(--fs-11);
    color: var(--text-1);
  }
  .state {
    margin-top: 6px;
    font-size: var(--fs-12);
  }
  .sdot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--text-3);
    flex: none;
  }
  .sdot.ok {
    background: var(--ok);
    box-shadow: 0 0 8px var(--ok);
  }
  .sdot.warn {
    background: var(--danger);
  }
  .llm {
    padding: 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    transition: border-color var(--dur-2) var(--ease);
  }
  .llm.on {
    border-color: var(--accent-ring);
    box-shadow: 0 0 0 1px var(--accent-softer), 0 8px 30px var(--accent-softer);
  }
  .llm-head {
    display: flex;
    align-items: flex-start;
    gap: 14px;
  }
  .llm-icon {
    width: 36px;
    height: 36px;
    border-radius: calc(10px * var(--radius-scale));
    display: grid;
    place-items: center;
    flex: none;
    color: var(--text-2);
    background: var(--bg-3);
  }
  .tone-ok {
    color: var(--ok);
    background: var(--ok-soft);
  }
  .tone-info {
    color: var(--info);
    background: var(--info-soft);
  }
  .tone-warn {
    color: var(--warn);
    background: var(--warn-soft);
  }
  .llm-text {
    flex: 1;
    min-width: 0;
  }
  .llm-title {
    display: flex;
    align-items: baseline;
    gap: 8px;
    font-weight: 600;
    font-size: var(--fs-15);
  }
  .llm-detail {
    margin-top: 2px;
    color: var(--text-1);
    font-size: var(--fs-13);
    line-height: 1.5;
  }
  .llm-detail.warn {
    color: var(--warn);
  }
  .backoff {
    margin-top: 4px;
    font-size: var(--fs-11);
    color: var(--info);
  }
  .llm-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 16px;
    margin-top: 14px;
    padding-top: 12px;
    border-top: 1px solid var(--line);
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .llm-meta span {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .logbtn {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--text-1);
    font-size: var(--fs-12);
  }
  .log {
    margin: 10px 0 0;
    max-height: 180px;
    overflow: auto;
    padding: 12px;
    font-size: var(--fs-11);
    line-height: 1.6;
    color: var(--text-1);
    background: var(--bg-0);
    border: 1px solid var(--line);
    border-radius: calc(8px * var(--radius-scale));
    white-space: pre-wrap;
  }
  .toggle {
    display: flex;
    align-items: center;
    gap: 8px;
    cursor: pointer;
    flex: none;
  }
  .toggle input {
    position: absolute;
    opacity: 0;
  }
  .switch {
    width: 36px;
    height: 20px;
    border-radius: var(--r-chip);
    background: var(--bg-4);
    position: relative;
    transition: background var(--dur-1) var(--ease);
  }
  .switch::after {
    content: "";
    position: absolute;
    top: 3px;
    left: 3px;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: var(--text-1);
    transition: transform var(--dur-2) var(--ease);
  }
  .toggle input:checked + .switch {
    background: var(--accent);
  }
  .toggle input:checked + .switch::after {
    transform: translateX(16px);
    background: var(--text-on-accent);
  }
  .toggle input:disabled + .switch {
    opacity: 0.45;
  }
  .toggle input:focus-visible + .switch {
    box-shadow: var(--glow-focus);
  }
  .tlabel {
    font-size: var(--fs-12);
    color: var(--text-1);
    min-width: 58px;
  }
  .cat-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    margin: 22px 0 10px;
  }
  .catalog {
    display: grid;
    gap: 10px;
  }
  .mcard {
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .mcard.rec {
    border-color: var(--line-strong);
  }
  .mcard.live {
    border-color: var(--accent-ring);
  }
  .mname {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .mspec {
    margin-top: 3px;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .mnote,
  .fitwarn {
    margin-top: 8px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .fitwarn {
    color: var(--warn);
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .mactions {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 12px;
    min-width: 0;
  }
  .path {
    margin-left: auto;
    font-size: var(--fs-11);
    color: var(--text-3);
    max-width: 320px;
  }
  .prog {
    margin-top: 12px;
  }
  .bar {
    height: 6px;
    border-radius: var(--r-chip);
    background: var(--bg-3);
    overflow: hidden;
    position: relative;
  }
  .bar span {
    display: block;
    height: 100%;
    border-radius: var(--r-chip);
    background: var(--accent);
    box-shadow: 0 0 12px var(--accent-glow);
    transition: width 200ms linear;
  }
  .bar.verifying span {
    background: var(--info);
    animation: pulse 1s var(--ease) infinite alternate;
  }
  @keyframes pulse {
    to {
      opacity: 0.45;
    }
  }
  .pline {
    display: flex;
    align-items: center;
    gap: 16px;
    margin-top: 8px;
    font-size: var(--fs-11);
    color: var(--text-1);
  }
  .pline .btn {
    margin-left: auto;
  }
  .import {
    margin-top: 18px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px dashed var(--line-strong);
  }
  .imp-head {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    color: var(--text-2);
  }
  .imp-head div {
    flex: 1;
  }
  .imp-head b {
    color: var(--text-0);
    font-weight: 550;
  }
  .imp-head p {
    margin-top: 2px;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .imp-body {
    margin-top: 12px;
    display: grid;
    gap: 8px;
  }
  .consent {
    padding: 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--warn-soft);
    display: grid;
    gap: 10px;
  }
  .warnline {
    display: flex;
    gap: 8px;
    color: var(--warn);
    font-size: var(--fs-12);
    word-break: break-word;
  }
  .check {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    font-size: var(--fs-12);
    color: var(--text-0);
    cursor: pointer;
  }
  .check input {
    margin-top: 2px;
    accent-color: var(--accent);
  }
  .row {
    display: flex;
    gap: 6px;
  }
</style>
