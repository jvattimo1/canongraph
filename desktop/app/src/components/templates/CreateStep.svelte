<script lang="ts">
  // Templates, step 4: hand the job to the person's own AI app, or copy the request.
  import { untrack } from "svelte";
  import Icon from "../Icon.svelte";
  import { appState, makeStore as M } from "../../lib/stores/make.svelte";
  import { memory } from "../../lib/stores/memory.svelte";
  import { library } from "../../lib/stores/library.svelte";
  import { templatesStore as T } from "../../lib/stores/templates.svelte";
  import { isDesktopAgent } from "../../lib/handoff";
  import { needsLook } from "../../lib/templates";
  import { ui } from "../../lib/stores/ui.svelte";

  $effect(() => {
    untrack(() => {
      void library.loadConnect();
      if (memory.agentsStatus === "idle" || memory.agentsStatus === "error") void memory.loadAgents();
    });
  });
  const ready = $derived(memory.agents.filter((a) => appState(a).ready));
  const checking = $derived(memory.agentsStatus === "idle" || memory.agentsStatus === "loading" || (memory.agents.some((a) => isDesktopAgent(a.id)) && !library.connectRows));
  const blocked = $derived(!M.look || M.status !== "loaded" || M.allOut || !!M.busy || !!memory.switching);
  const time = (at: number) => new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
</script>

<label class="note">
  <span>Anything your AI app should know? <span class="faint">Optional</span></span>
  <textarea class="input" rows="2" maxlength="1000" data-testid="make-note" placeholder="For the steering committee, keep it to 5 slides" value={M.note} oninput={(e) => M.setNote(e.currentTarget.value)}></textarea>
</label>

{#if M.look && M.look.kind !== "xlsx"}
  <label class="marks">
    <input type="checkbox" checked={M.marks} data-testid="make-marks" onchange={(e) => M.setMarks(e.currentTarget.checked)} />
    <span>Show source numbers on the pages{" "}<span class="faint">· {M.marks ? "each fact gets a number like [1] and the sources are listed at the end" : M.look.kind === "pptx" ? "the sources are in the speaker notes" : "the sources are listed at the end"}</span></span>
  </label>
{/if}

<div class="go">
  {#each ready as a, i (a.id)}
    <button type="button" class="btn" class:btn--primary={i === 0} disabled={blocked} data-testid="send-{a.id}" onclick={() => void M.send(a)}>
      {#if M.busy === a.id}<span class="spinner"></span>{/if}{isDesktopAgent(a.id) ? "Create in" : "Create with"} {a.name}
    </button>
  {/each}
  <button type="button" class="btn" class:btn--primary={!ready.length && !checking} disabled={blocked} data-testid="copy-request" onclick={() => void M.copy()}>
    {#if M.busy === "copy"}<span class="spinner"></span>{:else}<Icon name={M.copied ? "check" : "copy"} size={13} />{/if} {M.copied ? "Copied" : "Copy the request"}
  </button>
</div>
<p class="faint small" aria-live="polite">
  {#if M.copied}Copied. Paste it into your AI app.
  {:else if M.status === "error"}This opens once step 3 has worked.
  {:else if M.status === "loading"}This opens when the project has been looked through.
  {:else if M.allOut}Every part is left out. Tick at least one.
  {:else if checking}Checking which AI apps are connected…
  {:else if memory.agentsStatus === "error"}CanonGraph could not check which AI apps are connected. You can copy the request and paste it into yours.
  {:else if !ready.length}No connected AI app was found on this Mac. <button type="button" class="link" onclick={() => ui.go("settings", "connections")}>Connect one</button>, or copy the request and paste it into yours.
  {:else}Your AI app opens with the request and makes the file. This can take a few minutes.{/if}
</p>

{#if M.error}
  <div class="tell bad" role="alert"><Icon name="alert" size={15} /><p>{M.error}</p></div>
{:else if M.made}
  {@const o = M.made}
  <div class="tell ok" role="status" data-testid="made-line"><Icon name="check" size={15} />
    <p><b>{o.file}</b> is ready.{#if needsLook(o)} Something in it needs a look.{/if}</p>
    <button type="button" class="btn btn--sm" disabled={!o.exists || T.opening === o.file} onclick={() => void T.openOutput(o.file, false)}>Open</button>
  </div>
{:else if M.sent}
  <div class="tell" role="status" data-testid="sent-line"><Icon name="check" size={15} />
    <p>{M.sent.notice ?? `Opened ${M.sent.to} with the request at ${time(M.sent.at)}.`} When the file is made, it shows below under “Made from this project”.</p>
  </div>
{/if}

<details class="see" ontoggle={(e) => { if (e.currentTarget.open && !M.request && !blocked) void M.showRequest(); }} open={!!M.error && !!M.request}>
  <summary>See the request</summary>
  {#if M.request}<pre class="mono">{M.request}</pre>
  {:else if M.busy}<span class="skeleton" style="height:60px"></span>
  {:else}<button type="button" class="btn btn--sm" disabled={blocked} onclick={() => void M.showRequest()}>Show it as it is now</button>{/if}
</details>

<style>
  .note { display: grid; gap: 6px; font-size: var(--fs-13); color: var(--text-0); max-width: 620px; }
  textarea { width: 100%; height: auto; min-height: 56px; padding: 8px 10px; resize: vertical; line-height: 1.5; font: inherit; font-size: var(--fs-13); }
  .marks { display: flex; gap: 8px; align-items: baseline; font-size: var(--fs-13); color: var(--text-0); max-width: 620px; line-height: 1.5; }
  .marks input { flex: none; margin: 0; }
  .go { display: flex; flex-wrap: wrap; gap: 8px; }
  .small { margin: 0; font-size: var(--fs-12); line-height: 1.5; }
  .link { padding: 0; font: inherit; color: var(--accent); text-decoration: underline dotted; text-underline-offset: 2px; }
  .tell { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); color: var(--text-1); font-size: var(--fs-13); max-width: 620px; }
  .tell p { margin: 0; flex: 1; min-width: 0; line-height: 1.5; overflow-wrap: anywhere; }
  .tell b { color: var(--text-0); font-weight: 600; }
  .tell.ok { border-color: var(--ok); }
  .tell.bad { border-color: var(--danger); }
  .see summary { cursor: pointer; font-size: var(--fs-12); color: var(--text-1); width: fit-content; }
  .see[open] summary { margin-bottom: 8px; }
  pre { margin: 0; padding: 12px 14px; max-height: 260px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; user-select: text; font-size: var(--fs-12); line-height: 1.55; color: var(--text-1); background: var(--bg-1); border: 1px solid var(--line); border-radius: var(--r-panel); }
</style>
