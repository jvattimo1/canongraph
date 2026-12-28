<script lang="ts">
  // Settings → About. Version and build, "Check for updates" (a hook for the updater), and the
  // three legal texts: License (MIT), Privacy, Acknowledgements (the generated THIRD_PARTY_NOTICES).
  import Icon from "./Icon.svelte";
  import mark from "../assets/canongraph-mark.png";
  import { APP_BUILD, APP_VERSION, CALL_TRANSCRIPTION_CREDIT, findLines, loadDoc, noUpdater, summarizeNotices, type AboutDoc, type UpdateCheck } from "../lib/about";
  import { errorMessage } from "../lib/errors";
  import { USAGE_LOG_NOTICE, usageSwitch } from "../lib/usageEvent";
  import { shell } from "../lib/api";
  import { hasTauri } from "../lib/transport";
  import { updateSentence } from "../lib/about";

  // The real updater (src-tauri/src/updater.rs) inside the desktop shell; the explanatory stub
  // only in a plain browser preview. A caller may still pass its own hook.
  let available = $state(false);
  let installing = $state(false);
  const shellUpdater: UpdateCheck = async () => {
    const st = await shell.updateCheck();
    available = st.available;
    return updateSentence(st);
  };
  let { checkForUpdates = hasTauri() ? shellUpdater : noUpdater, bare = false }: { checkForUpdates?: UpdateCheck; bare?: boolean } = $props();   // bare: Advanced shows it under its own heading

  async function install() {
    installing = true;
    try {
      await shell.updateInstall(); // on success the app restarts and this never resolves
    } catch (e) {
      updateMsg = `Could not install the update: ${errorMessage(e)}`;
      installing = false;
    }
  }

  const TABS: { id: AboutDoc; label: string }[] = [
    { id: "license", label: "License" },
    { id: "privacy", label: "Privacy" },
    { id: "notices", label: "Acknowledgements" },
  ];
  let tab = $state<AboutDoc | null>(null);
  let texts = $state<Partial<Record<AboutDoc, string>>>({});
  let loadError = $state<string | null>(null);
  let query = $state("");
  let updateMsg = $state<string | null>(null);
  let checking = $state(false);
  // u1: the usage log switch (one marker file in the support folder; no project is touched)
  let usageOn = $state<boolean | null>(null);
  let usageEnvOff = $state(false);
  void usageSwitch.get().then((s) => { usageOn = s.enabled; usageEnvOff = s.environment_off; }).catch(() => {});
  async function setUsage(on: boolean) {
    try {
      const s = await usageSwitch.set(on);
      usageOn = s.enabled;
      usageEnvOff = s.environment_off;
    } catch { /* the switch keeps its old state */ }
  }

  const notices = $derived(texts.notices ? summarizeNotices(texts.notices) : null);
  const hits = $derived(tab === "notices" && texts.notices ? findLines(texts.notices, query) : []);
  let pre = $state<HTMLPreElement | null>(null);

  async function open(doc: AboutDoc) {
    tab = tab === doc ? null : doc;
    loadError = null;
    if (tab && texts[tab] == null) {
      try {
        texts = { ...texts, [doc]: await loadDoc(doc) };
      } catch (e) {
        loadError = `This text is not available in a development server (${errorMessage(e)}). The built app includes it.`;
      }
    }
  }

  function jump() {
    if (!pre || !hits.length || !texts.notices) return;
    const lineHeight = parseFloat(getComputedStyle(pre).lineHeight) || 16;
    pre.scrollTop = hits[0] * lineHeight;
  }

  async function check() {
    checking = true;
    updateMsg = null;
    try {
      updateMsg = await checkForUpdates();
    } catch (e) {
      updateMsg = `Could not check for updates: ${errorMessage(e)}`;
    } finally {
      checking = false;
    }
  }
</script>

{#if !bare}<h1>About CanonGraph</h1>{/if}
<div class="hero">
  <img src={mark} alt="" width="44" height="44" />
  <div class="id">
    <b>CanonGraph</b>
    <span class="mono">Version {APP_VERSION} · build {APP_BUILD}</span>
    <span class="hint">© 2026 The CanonGraph Authors. Released under the MIT license.</span>
  </div>
  <button type="button" class="btn btn--sm" disabled={checking} onclick={check} data-testid="about-check-updates">
    <Icon name="refresh" size={13} /> {checking ? "Checking…" : "Check for updates"}
  </button>
</div>
{#if updateMsg}<p class="hint upd" role="status">{updateMsg}</p>{/if}
{#if available}
  <button type="button" class="btn btn--primary btn--sm" disabled={installing} onclick={install} data-testid="about-install-update">
    {installing ? "Installing…" : "Install and restart"}
  </button>
{/if}

<p class="lead">
  Your documents and everything CanonGraph builds from them stay on this Mac. CanonGraph includes open-source software and
  models, listed with their licences under Acknowledgements.
</p>
<p class="hint credit" data-testid="about-call-credit">{CALL_TRANSCRIPTION_CREDIT}</p>
<p class="hint" data-testid="about-usage-log">{USAGE_LOG_NOTICE}</p>
{#if usageOn !== null}
  <label class="hint" data-testid="about-usage-switch"><input type="checkbox" checked={usageOn} disabled={usageEnvOff} onchange={(e) => void setUsage((e.currentTarget as HTMLInputElement).checked)} /> Keep the usage log{usageEnvOff ? " (turned off by the environment)" : ""}</label>
{/if}

<div class="tabs" role="tablist" aria-label="Legal documents">
  {#each TABS as t (t.id)}
    <button type="button" role="tab" aria-selected={tab === t.id} class:on={tab === t.id} onclick={() => open(t.id)}>{t.label}</button>
  {/each}
</div>

{#if loadError}
  <p class="err">{loadError}</p>
{:else if tab && texts[tab] == null}
  <p class="hint">Loading…</p>
{:else if tab === "notices" && texts.notices}
  <div class="toolbar">
    <span class="hint">
      {notices?.bundled ?? "?"} components included{#if notices?.downloaded}, {notices.downloaded} downloadable on request{/if}
    </span>
    <input class="input sm" type="search" placeholder="Find a component or licence…" bind:value={query} onkeydown={(e) => e.key === "Enter" && jump()} aria-label="Search acknowledgements" />
    {#if query.trim()}<span class="hint">{hits.length}{hits.length === 200 ? "+" : ""} matches{#if hits.length}&nbsp;— Enter to jump{/if}</span>{/if}
  </div>
  <pre class="doc mono" bind:this={pre}>{texts.notices}</pre>
{:else if tab && texts[tab]}
  <pre class="doc">{texts[tab]}</pre>
{/if}

<style>
  h1 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
  }
  .hero {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-top: 18px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .hero img {
    border-radius: calc(10px * var(--radius-scale));
    flex: none;
  }
  .id {
    display: grid;
    gap: 2px;
    flex: 1;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .id b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .lead {
    margin-top: 16px;
    color: var(--text-1);
  }
  .hint {
    color: var(--text-2);
    font-size: var(--fs-12);
  }
  .upd {
    margin-top: 8px;
  }
  .err {
    margin-top: 12px;
    color: var(--danger);
    font-size: var(--fs-12);
  }
  .tabs {
    display: flex;
    gap: 6px;
    margin: 22px 0 12px;
    flex-wrap: wrap;
  }
  .tabs button {
    height: 28px;
    padding: 0 12px;
    border-radius: calc(8px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    color: var(--text-1);
    font-size: var(--fs-12);
    cursor: pointer;
  }
  .tabs button:hover {
    border-color: var(--line-hover);
    color: var(--text-0);
  }
  .tabs button.on {
    border-color: var(--accent-ring);
    color: var(--accent);
    background: var(--accent-softer);
  }
  .toolbar {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 8px;
    flex-wrap: wrap;
  }
  .toolbar .input {
    flex: 1;
    min-width: 200px;
    height: 26px;
    font-size: var(--fs-12);
    padding: 0 8px;
  }
  .doc {
    max-height: 60vh;
    overflow: auto;
    padding: 14px 16px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    color: var(--text-1);
    font-size: var(--fs-12);
    line-height: 1.5;
    white-space: pre-wrap;
    word-break: break-word;
    user-select: text;
  }
  .doc.mono {
    white-space: pre;
    word-break: normal;
  }
</style>
