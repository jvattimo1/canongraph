<script lang="ts">
  import { errorMessage } from "../lib/errors";
  // The small window that appears over whatever the person is doing when a call starts. It offers
  // and goes away by itself; only the main window ever records.
  import { onMount } from "svelte";
  import { recApi, type Meeting } from "../lib/recorder";
  import { initTransport } from "../lib/transport";
  import { offerActions } from "../lib/offer";

  // the app closes this window by itself after 45 s; nothing here depends on a timer
  let m = $state<Meeting | null>(null);
  let err = $state<string | null>(null);

  const say = (e: unknown) => (err = errorMessage(e));
  // this window is its own page: it sets up its own connection to the app (App never mounts here)
  const actions = offerActions(initTransport(), recApi, (x) => (m = x), say);
  const answer = (record: boolean) => void actions.answer(record);

  onMount(() => {
    void actions.load();
  });
</script>

<main class="offer" data-testid="meeting-popup" data-tauri-drag-region>
  <b>{m?.title ? `${m.title} is starting` : "Looks like you're on a call"}</b>
  <span class="faint">{m?.attendees?.length ? `with ${m.attendees.slice(0, 3).join(", ")}` : "Record it with CanonGraph?"}</span>
  {#if err}<span class="err small" data-testid="meeting-error">Could not reach CanonGraph: {err}</span>{/if}
  <div class="row">
    <button type="button" class="btn btn--sm" data-testid="meeting-record" onclick={() => answer(true)}>Record</button>
    <button type="button" class="link" onclick={() => answer(false)}>Not now</button>
  </div>
</main>

<style>
  .offer { display: flex; flex-direction: column; gap: 4px; height: 100vh; box-sizing: border-box; padding: 12px 14px; font-size: var(--fs-13); background: var(--bg-2); border: 1px solid var(--line); overflow: hidden; }
  b { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .row { display: flex; gap: 12px; align-items: center; margin-top: auto; }
</style>
