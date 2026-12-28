<script lang="ts">
  // Settings → Privacy: the one switch for the anonymous "app opened" count. On by default.
  import { onMount } from "svelte";
  import { LEAD, NO_KEY_SENTENCE, SENT_SENTENCE, SWITCH_LABEL, UNKNOWN_SENTENCE } from "../lib/usageCount";

  // One store for the switch, shared with the first-launch notice: both show the same state.
  import { usageNotice as n } from "../lib/stores/usageNotice.svelte";

  const configured = $derived(!n.loaded || n.configured);
  onMount(() => void n.load());

  async function change(el: HTMLInputElement) {
    await n.setEnabled(el.checked);
    el.checked = n.enabled; // a refused change puts the box back where the saved state is
  }
</script>

<p class="lead">{LEAD}</p>
{#if n.unknown}
<p class="faint" data-testid="usage-unknown">{UNKNOWN_SENTENCE}</p>
{:else if !configured}
<p class="faint" data-testid="usage-none">{NO_KEY_SENTENCE}</p>
{:else}
<label class="toggle">
  <input type="checkbox" checked={n.enabled} disabled={n.busy} data-testid="usage-switch" onchange={(e) => void change(e.target as HTMLInputElement)} />
  <span class="switch"></span>
  <span><b>{SWITCH_LABEL}</b><span class="faint">{SENT_SENTENCE} Turning it off takes effect from the next time you open the app.</span></span>
</label>
{/if}
{#if n.failure}<p class="faint" role="alert">{n.failure}</p>{/if}
