<script lang="ts">
  // The small bar that floats above other windows while a call records (its own window; the shell
  // makes it, see src-tauri/src/recorder/bar.rs). It is a second view of the shell's one recorder
  // state: it reads `rec://status` (about 4 a second, the levels the recorder already computes) and
  // asks nothing of the engine. A mouse-down on its body drags the window (the shell moves it).
  import { onMount } from "svelte";
  import { errorMessage } from "../lib/errors";
  import { recApi, type RecStatus } from "../lib/recorder";
  import { barActions, barView } from "../lib/recorderBar";
  import { initTransport } from "../lib/transport";

  let status = $state<RecStatus | null>(null);
  let saved = $state(false);
  let err = $state<string | null>(null);

  const ready = initTransport();
  const act = barActions(ready, recApi, () => status?.phase, () => !!status?.mic?.muted, (e) => (err = errorMessage(e)));
  const v = $derived(barView(status, saved));

  onMount(() => {
    void ready
      .then((t) => {
        t.listen("rec://status", (p) => {
          const s = p as RecStatus;
          status = s;
          if (s.phase === "recording" || s.phase === "paused") saved = false;
        });
        t.listen("rec://stopped", () => (saved = true));
        return recApi.status();
      })
      .then((s) => (status = s))
      .catch((e) => (err = errorMessage(e)));
  });

  function down(e: MouseEvent) {
    if (e.button === 0 && !(e.target as HTMLElement).closest("button")) void act.drag();
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<main class="bar" data-testid="recorder-bar" data-mode={v.mode} onmousedown={down} role="group" aria-label="CanonGraph recording">
  {#if v.mode === "saved"}
    <span class="saved" data-testid="bar-saved">Saved</span>
    <button type="button" class="b open" data-testid="bar-open" onclick={() => void act.open()}>Open</button>
  {:else}
    <span class="dot" class:paused={v.mode === "paused"} aria-hidden="true"></span>
    <span class="meters" aria-hidden="true">
      <span class="m" data-testid="bar-others"><i style={`width:${Math.round(v.others * 100)}%`}></i></span>
      <span class="m mine" class:muted={v.muted} data-testid="bar-mine"><i style={`width:${Math.round(v.mine * 100)}%`}></i></span>
    </span>
    {#if v.muted}<span class="mutemark" data-testid="bar-muted" title="Your side is muted in CanonGraph">muted</span>{/if}
    <span class="clock mono" data-testid="bar-clock">{v.clock}</span>
    {#if v.warning}<span class="warn" data-testid="bar-warning" title={v.warning} role="img" aria-label={v.warning}></span>{/if}
    <button type="button" class="b" data-testid="bar-pause" aria-label={v.pauseLabel} title={v.pauseLabel} onclick={() => void act.pauseResume()}>{v.mode === "paused" ? "▶" : "❚❚"}</button>
    <button type="button" class="b stop" data-testid="bar-stop" aria-label="Stop recording" title="Stop recording" onclick={() => void act.stop()}>■</button>
    <button type="button" class="b" data-testid="bar-menu" aria-label="More" title="More" onclick={() => void act.menu()}>⋯</button>
  {/if}
  {#if err}<span class="err" data-testid="bar-error" title={err}>!</span>{/if}
</main>

<style>
  .bar { display: flex; align-items: center; gap: 8px; height: 100vh; box-sizing: border-box; padding: 0 10px 0 14px; background: var(--bg-2); color: var(--text-0); border: 1px solid var(--line); border-radius: 22px; font-size: var(--fs-13); overflow: hidden; user-select: none; -webkit-user-select: none; cursor: grab; }
  .dot { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--danger); }
  .dot.paused { background: var(--text-3); }
  .meters { flex: 1; min-width: 40px; display: grid; gap: 3px; }
  .m { display: block; height: 4px; border-radius: 2px; background: var(--line); overflow: hidden; }
  .m i { display: block; height: 100%; background: var(--accent); border-radius: 2px; transition: width 100ms linear; }
  .m.mine i { background: var(--text-0); opacity: 0.7; }
  .m.muted { opacity: 0.5; }
  .mutemark { flex: none; font-size: 11px; color: var(--text-3); border: 1px solid var(--line); border-radius: 8px; padding: 0 5px; }
  .clock { flex: none; font-size: var(--fs-12, 12px); font-variant-numeric: tabular-nums; }
  .warn { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--warn); }
  .b { flex: none; width: 26px; height: 26px; padding: 0; border: 0; border-radius: 13px; background: transparent; color: inherit; font-size: 11px; line-height: 26px; cursor: pointer; }
  .b:hover { background: var(--line); }
  .b.stop { color: var(--danger); }
  .b.open { width: auto; padding: 0 10px; font-size: var(--fs-13); background: var(--line); }
  .saved { flex: 1; }
  .err { flex: none; color: var(--danger); font-weight: 600; }
</style>
