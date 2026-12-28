<script lang="ts">
  // Settings → Calls (cg52): turn on transcription of recordings. The models (about 530 MB) are
  // fetched once, checksum-verified, and kept in Application Support; after that it works offline.
  // Nothing about a recording or its transcript ever leaves the Mac. The attribution NVIDIA's
  // licence (CC BY 4.0) asks for is shown here and under About.
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import { callsStore as C } from "../lib/stores/calls.svelte";
  import { bytesText } from "../lib/calls";
  import RecordingSettings from "./RecordingSettings.svelte";

  $effect(() => {
    untrack(() => {
      C.start();
      C.watch("settings-calls"); // s3a: the poll runs while this panel is open (watch reads once at once)
    });
    return () => C.unwatch("settings-calls");
  });

  const tx = $derived(C.tx);
  const dl = $derived(tx?.download);
  const pct = $derived(Math.round((dl?.progress ?? 0) * 100));
  let confirmRemove = $state(false);
</script>

<h1>Calls</h1>
<p class="lead">
  Drop a recording of a call (.m4a, .mp3, .wav, .mp4, .mov) and CanonGraph writes it out as a transcript with a
  speaker for each voice, here on this Mac. Nothing is uploaded, and it keeps working offline.
</p>

{#if !tx}
  <p class="hint">{C.txError ?? "Loading…"}</p>
{:else}
  <div class="card" data-testid="tx-card">
    <div class="top">
      <span class="ic"><Icon name="call" size={16} /></span>
      <div class="t">
        <b>Call transcription</b>
        <span>
          {#if tx.enabled && tx.installed}On. Recordings you drop are transcribed one at a time, in the background.
          {:else if C.downloading}Getting the speech models ({pct}%)…
          {:else}Off. Turning it on downloads {bytesText(tx.download_bytes) || "about 530 MB"} once.{/if}
        </span>
      </div>
      {#if tx.enabled && tx.installed}
        <button type="button" class="btn btn--sm" disabled={C.txBusy} onclick={() => void C.setEnabled(false)}>Turn off</button>
      {:else if C.downloading}
        <button type="button" class="btn btn--sm" onclick={() => void C.cancelDownload()}>Cancel</button>
      {:else}
        <button type="button" class="btn btn--primary btn--sm" disabled={C.txBusy} onclick={() => void C.setEnabled(true)}>Enable call transcription</button>
      {/if}
    </div>

    {#if C.downloading}
      <div class="prog">
        <span class="bar-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={pct} aria-label="Downloading the speech models"><span class="bar-fill" style:width="{pct}%"></span></span>
        <span class="hint">{dl?.stage}</span>
      </div>
    {/if}
    {#if dl?.state === "failed"}
      <p class="err" role="alert">{dl.error} <button type="button" class="link" onclick={() => void C.setEnabled(true)}>Try again</button></p>
    {/if}
    {#if C.txError}<p class="err" role="alert">{C.txError}</p>{/if}

    <ul class="models">
      {#each tx.models as m (m.key)}
        <li><span>{m.name}</span><span class="faint">{bytesText(m.bytes)}</span></li>
      {/each}
    </ul>
    {#if !tx.memory.ok}
      <p class="hint">
        Transcribing needs about {tx.memory.needed_gb} GB of free memory and this Mac has
        {tx.memory.available_gb ?? "?"} GB free right now. A recording waits until there is room.
      </p>
    {/if}
  </div>

  <label class="check">
    <input type="checkbox" checked={tx.keep_audio} disabled={C.txBusy} onchange={(e) => void C.setKeepAudio((e.currentTarget as HTMLInputElement).checked)} />
    <span><b>Keep a copy of each recording</b><br /><span class="hint">Off: the copy CanonGraph works from is deleted once the transcript is saved. Your original file is never changed or moved either way.</span></span>
  </label>

  {#if tx.installed}
    <div class="remove">
      {#if !confirmRemove}
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => (confirmRemove = true)}>Remove the downloaded models ({bytesText(tx.installed_bytes)})</button>
      {:else}
        <span class="hint">Delete the models and turn transcription off? Existing transcripts stay.</span>
        <button type="button" class="btn btn--sm" onclick={() => { confirmRemove = false; void C.removeModels(); }}>Remove</button>
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => (confirmRemove = false)}>Keep</button>
      {/if}
    </div>
  {/if}

  <RecordingSettings />

  <details class="more" data-testid="tx-credits">
    <summary>Credits and licences</summary>
    <p class="hint attrib" data-testid="tx-attribution">{tx.attribution}</p>
    <ul class="lic">
      {#each tx.licences as l, ki (l.component + "#" + ki)}
        <li><span>{l.component}</span><span class="faint">{l.licence}</span></li>
      {/each}
    </ul>
  </details>
{/if}

<style>
  h1 { font-size: var(--fs-24); font-weight: 600; letter-spacing: -0.02em; margin: 0 0 6px; }
  .lead { color: var(--text-1); max-width: 64ch; margin: 0 0 18px; font-size: var(--fs-13); line-height: 1.5; }
  .card { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 14px; display: grid; gap: 12px; max-width: 640px; }
  .top { display: flex; align-items: center; gap: 12px; }
  .ic { display: grid; place-items: center; width: 32px; height: 32px; border-radius: 8px; background: var(--bg-2); flex: none; }
  .t { display: grid; gap: 2px; flex: 1; min-width: 0; font-size: var(--fs-12); color: var(--text-1); }
  .t b { color: var(--text-0); font-size: var(--fs-13); }
  .prog { display: grid; gap: 6px; }
  .bar-track { height: 6px; border-radius: 3px; background: var(--bg-2); overflow: hidden; display: block; }
  .bar-fill { display: block; height: 100%; background: var(--accent); transition: width 0.4s ease; }
  .models, .lic { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; font-size: var(--fs-12); color: var(--text-1); }
  .models li, .lic li { display: flex; justify-content: space-between; gap: 12px; }
  .check { display: flex; gap: 10px; align-items: flex-start; margin-top: 16px; max-width: 640px; font-size: var(--fs-13); }
  .remove { margin-top: 14px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .hint { font-size: var(--fs-12); color: var(--text-2); max-width: 64ch; line-height: 1.5; margin: 0; }
  .more { margin-top: 30px; }
  .more summary { cursor: pointer; font-size: var(--fs-13); font-weight: 600; margin-bottom: 8px; }
  .attrib { margin-bottom: 8px; }
  .lic { max-width: 640px; }
  .err { color: var(--danger); font-size: var(--fs-12); margin: 0; }
  .link { border: 0; background: transparent; padding: 0; font: inherit; color: var(--accent); cursor: pointer; text-decoration: underline dotted; text-underline-offset: 2px; }
  .faint { color: var(--text-2); }
</style>
