<script lang="ts">
  // In-app updates. Two faces of one small component:
  //   variant="banner"   — mounted once in App.svelte; checks quietly a few seconds after launch and
  //                        shows a pill ONLY when an update exists ("Update available → Install and
  //                        restart"). Silent on no-update, on errors and outside the desktop shell.
  //   variant="settings" — Settings → Advanced: current version, "Check for updates", the result.
  // The feed, the signature check and the install live in Rust (src-tauri/src/updater.rs).
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  import { shell } from "../lib/api";
  import { hasTauri } from "../lib/transport";
  import { errorMessage } from "../lib/errors";
  import type { UpdateStatus } from "../lib/types";

  let { variant = "banner" }: { variant?: "banner" | "settings" } = $props();

  let st = $state<UpdateStatus | null>(null);
  let checking = $state(false);
  let installing = $state(false);
  let err = $state<string | null>(null);
  let dismissed = $state(false);

  async function check() {
    checking = true;
    err = null;
    try {
      st = await shell.updateCheck();
    } catch (e) {
      err = errorMessage(e);
    } finally {
      checking = false;
    }
  }
  async function install() {
    installing = true;
    err = null;
    try {
      await shell.updateInstall(); // on success the app restarts and this never resolves
    } catch (e) {
      err = errorMessage(e);
      installing = false;
    }
  }
  onMount(() => {
    if (variant !== "banner" || !hasTauri()) return;
    const t = setTimeout(() => void check(), 8000);
    return () => clearTimeout(t);
  });
</script>

{#if variant === "banner"}
  {#if st?.available && !dismissed}
    <div class="upd-pill" role="status">
      <Icon name="download" size={14} />
      <span><b>CanonGraph {st.version}</b> is available</span>
      <button type="button" class="btn btn--primary btn--sm" disabled={installing} onclick={() => void install()}>
        {#if installing}<span class="spinner"></span> Installing…{:else}Install and restart{/if}
      </button>
      {#if !installing}<button type="button" class="btn btn--ghost btn--icon btn--sm" aria-label="Later" onclick={() => (dismissed = true)}><Icon name="x" size={13} /></button>{/if}
      {#if err}<span class="upd-err">{err}</span>{/if}
    </div>
  {/if}
{:else}
  <div class="upd-row">
    <div class="upd-t">
      {#if st?.available}
        <b>CanonGraph {st.version} is available</b><span>You have {st.current}. {st.notes ?? ""}</span>
      {:else if st}
        <b>You're up to date</b><span>CanonGraph {st.current} is the latest release.</span>
      {:else}
        <b>Automatic updates</b><span>{hasTauri() ? "Checked automatically at launch. Every update is signature-verified before it installs." : "Available in the desktop app."}</span>
      {/if}
      {#if err}<span class="upd-err">{err}</span>{/if}
    </div>
    {#if st?.available}
      <button type="button" class="btn btn--primary btn--sm" disabled={installing} onclick={() => void install()}>{#if installing}<span class="spinner"></span> Installing…{:else}Install and restart{/if}</button>
    {:else}
      <button type="button" class="btn btn--sm" disabled={checking || !hasTauri()} onclick={() => void check()}>{#if checking}<span class="spinner"></span>{:else}<Icon name="refresh" size={13} />{/if} Check for updates</button>
    {/if}
  </div>
{/if}

<style>
  .upd-pill {
    position: fixed;
    right: 18px;
    bottom: 18px;
    z-index: 60;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 8px 8px 14px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-glass-strong);
    border: 1px solid var(--accent-ring);
    box-shadow: 0 10px 30px var(--accent-glow);
    color: var(--text-0);
    font-size: var(--fs-13);
    flex-wrap: wrap;
    max-width: calc(100vw - 36px);
  }
  .upd-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    padding: 12px 14px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .upd-t {
    display: grid;
    gap: 2px;
  }
  .upd-t span {
    color: var(--text-2);
    font-size: var(--fs-12);
  }
  .upd-err {
    color: var(--danger);
    font-size: var(--fs-12);
  }
</style>
