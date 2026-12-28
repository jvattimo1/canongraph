<script module lang="ts">
  // Settings → AI → Reading: a model reads this memory's documents and records how they relate
  // and where they disagree, each with a quote from both documents. Off until turned on, memory by
  // memory, because the document text goes to Anthropic through the person's own Claude Code.
  //
  // One state, several places (cg307): Settings shows the choice and the switches on the AI screen, the
  // limits under "Limits" and the own-command box under Advanced. Each is this component with a `part`;
  // they share the state below. The part that loads (choice, or all) owns it.
  import { reading, type ReaderId, type ReadingStatus } from "../lib/api";
  import { clearPoll, pollTimeout } from "../lib/visibleTimer";
  import { errorMessage } from "../lib/errors";
  import { parseDayLimit } from "../lib/readingLimit";
  import { ui } from "../lib/stores/ui.svelte";
  import { conflictsShown } from "../lib/features";

  const S = $state({
    st: null as ReadingStatus | null,
    error: null as string | null,
    busy: false,
    stopAsked: false,            // Stop was pressed; true until the run has ended
    limitText: "",
    picked: null as ReaderId | null,   // chosen in the list, not yet agreed to
    commandText: "",             // one argument per line; the first is the program
  });
  /** For tests that render the page without a browser: put a status in the shared state. */
  export function seedReadingForTest(st: ReadingStatus | null) { S.st = st; }
  let limitBad = false;           // the field holds text that is not a number (its value reads "")
  let limitFor: number | null | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;

  async function load() {
    try {
      S.st = await reading.status();
      const st = S.st;
      S.error = null;
      if (!st.running) S.stopAsked = false;
      if (st.settings.daily_calls !== limitFor) {      // the saved limit changed: show it
        limitFor = st.settings.daily_calls;
        S.limitText = limitFor == null ? "" : String(limitFor);
      }
      clearPoll(timer);
      if (st.running) timer = pollTimeout(() => void load(), 5000);
    } catch (e) {
      S.error = errorMessage(e);
    }
  }

  function reset() {
    clearPoll(timer);
    S.st = null; S.error = null; S.busy = false; S.stopAsked = false; S.limitText = ""; S.picked = null; S.commandText = "";
    limitBad = false; limitFor = undefined;
  }

  async function save(body: Partial<ReadingStatus["settings"]> & { agreed?: string }) {
    S.busy = true;
    try {
      S.st = await reading.set(body);
    } catch (e) {
      S.error = errorMessage(e);
    } finally {
      S.busy = false;
    }
  }

  async function readNow() {
    S.busy = true;
    try {
      const r = await reading.run(true);
      if (!r.started) ui.toast("info", "Reading", r.reason ?? "Already running.");
      await load();
    } catch (e) {
      S.error = errorMessage(e);
    } finally {
      S.busy = false;
    }
  }

  async function stopNow() {
    S.stopAsked = true;
    try {
      const r = await reading.stop();
      if (!r.stopped) {
        S.stopAsked = false;
        ui.toast("info", "Reading", r.reason ?? "Nothing is being read.");
      }
      await load();
    } catch (e) {
      S.stopAsked = false;
      S.error = errorMessage(e);
    }
  }

  async function saveLimit() {
    const v = parseDayLimit(S.limitText, limitBad);
    if (v === undefined) {
      S.error = "The day's limit is a whole number of calls from 1 to 100000, or empty for no limit.";
      return;
    }
    if (v === (S.st?.settings.daily_calls ?? null)) return;
    await save({ daily_calls: v });
    if (S.st) {
      limitFor = S.st.settings.daily_calls;
      S.limitText = limitFor == null ? "" : String(limitFor);
    }
  }

  /** Agree: send the version of the disclosure that was shown with the choice. */
  async function agree(disclosureVersion: string) {
    const picked = S.picked;
    if (!picked) return;
    await save({ engine: picked === "claude-code" ? "claude" : picked, agreed: disclosureVersion });
    if (!S.error) S.picked = null;
  }

  async function saveCommand() {
    S.busy = true;
    try {
      const argv = S.commandText.split("\n").map((l) => l.trim()).filter(Boolean);
      await reading.setCommand(argv.length ? argv : null);
      S.commandText = "";
      await load();
    } catch (e) {
      S.error = errorMessage(e);
    } finally {
      S.busy = false;
    }
  }

  const when = (iso: string) => new Date(iso).toLocaleString();
  /** "today 09:10", else the date and time: the quiet status line. */
  function whenShort(iso: string) {
    const d = new Date(iso);
    const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
    return d.toDateString() === new Date().toDateString() ? `today ${hm}` : `${d.toLocaleDateString()} ${hm}`;
  }
</script>

<script lang="ts">
  import { untrack } from "svelte";
  import { memory } from "../lib/stores/memory.svelte";

  type Part = "all" | "choice" | "does" | "limits" | "command";
  let { part = "all" }: { part?: Part } = $props();
  const all = $derived(part === "all");
  const leader = $derived(part === "all" || part === "choice");   // the part that loads and owns the state

  const st = $derived(S.st);
  const error = $derived(S.error);
  const busy = $derived(S.busy);
  const picked = $derived(S.picked);

  $effect(() => {
    if (!leader) return;
    void memory.active;
    untrack(() => void load());
    return () => clearPoll(timer);
  });
  $effect(() => () => { if (untrack(() => leader)) reset(); });

  const on = $derived(!!st && st.settings.engine !== "off" && !!st.provider);
  const current = $derived(st?.providers?.find((p) => p.id === st?.provider) ?? null);
  // every sentence that names the reader says the selected provider's label
  const label = $derived((picked ? st?.providers?.find((p) => p.id === picked) : current)?.label ?? "Claude Code");
  const shown = $derived(picked ? st?.providers?.find((p) => p.id === picked) : null);
  const disclosure = $derived(picked ? st?.disclosures?.[picked] : undefined);
  const STATE_WORDS: Record<string, string> = {
    ready: "ready", not_installed: "not installed", not_signed_in: "not signed in",
    no_model: "no model loaded", not_configured: "not configured",
  };
</script>

{#if all || part === "choice"}
  {#if all}<h2>Reading</h2>{/if}
  <p class="lead small">A model reads <b>{memory.active}</b>'s documents and finds how they relate{#if conflictsShown()} and where they disagree{/if}, even when they use different words or names. Everything it keeps quotes both documents; links show in search{#if conflictsShown()} and disagreements on the Conflicts page{/if}.</p>
{/if}
{#if st}
  {#if all || part === "choice"}
  <fieldset class="pick" data-testid="reading-providers">
    <legend><b>Who reads this project</b></legend>
    <label class="row"><input type="radio" name="reader" checked={!on && !picked} disabled={busy}
      onchange={() => { S.picked = null; if (on) void save({ engine: "off" }); }} /><span>Nobody (off)</span></label>
    {#each st.providers ?? [] as p (p.id)}
      <label class="row" data-testid={`reading-provider-${p.id}`}>
        <input type="radio" name="reader" checked={picked ? picked === p.id : on && st.provider === p.id} disabled={busy}
          onchange={() => { S.picked = st?.provider === p.id ? null : p.id; }} />
        <span><b>{p.label}</b> <span class="hint">— {STATE_WORDS[p.state ?? ""] ?? (p.ready ? "ready" : "not ready")}{#if !p.ready && p.why} ({p.why}){/if}. Who receives the text: {p.receiver}.</span></span>
      </label>
    {/each}
  </fieldset>
  {#if picked && shown && disclosure}
    <div class="disc" data-testid="reading-disclosure">
      <p class="hint">{disclosure.text}</p>
      <div class="row">
        <button type="button" class="btn btn--sm" disabled={busy || !shown.ready} onclick={() => void agree(disclosure.version)} data-testid="reading-agree">I agree: read this project with {shown.label}</button>
        <button type="button" class="btn btn--sm" disabled={busy} onclick={() => (S.picked = null)}>Cancel</button>
        {#if !shown.ready}<span class="hint">{shown.why ?? "Not ready on this Mac"}.</span>{/if}
      </div>
    </div>
  {:else if on}
    <p class="hint" data-testid="reading-disclosure">{st.consent?.text} Up to ${st.settings.budget_usd.toFixed(2)} a run and ${st.settings.daily_usd.toFixed(2)} a day; a document is read again only when it changes, against what was read before.</p>
  {/if}
  {/if}
  {#if all || part === "command"}
  {#snippet commandBody()}
    <p class="hint">A program and its arguments, one per line (the first line is the program, by its full path). Saving it asks you to confirm in a system dialog that shows exactly what will run. It is run directly, with no shell, and given the text on standard input; it must answer on standard output. CanonGraph cannot know where it sends the text. {st!.command_set ? "A command is set." : "No command is set."}</p>
    <textarea class="input" rows="3" bind:value={S.commandText} placeholder="/usr/local/bin/my-model&#10;--json" data-testid="reading-command"></textarea>
    <div class="row"><button type="button" class="btn btn--sm" disabled={busy} onclick={() => void saveCommand()} data-testid="reading-command-save">{S.commandText.trim() ? "Save command" : "Clear command"}</button></div>
  {/snippet}
  {#if all}
  <details class="adv" data-testid="reading-advanced">
    <summary>Advanced: your own command</summary>
    {@render commandBody()}
  </details>
  {:else}
  <div class="adv" data-testid="reading-advanced">{@render commandBody()}</div>
  {/if}
  {/if}
  {#if all || part === "limits"}
    {#if st.sent_line}<p class="hint" data-testid="reading-sent">{st.sent_line}</p>{/if}
    {#if st.progress_line}<p class="hint" data-testid="reading-progress">{st.progress_line}</p>{/if}
  {/if}
  {#if on}
    {#if all || part === "does"}
    <label class="row" data-testid="reading-auto">
      <input type="checkbox" checked={st.settings.auto} disabled={busy}
        onchange={(e) => void save({ auto: (e.currentTarget as HTMLInputElement).checked })} />
      <span>Read new documents by itself, once imports have been quiet for 10 minutes</span>
    </label>
    {/if}
    {#if all || part === "limits"}
    <label class="row" data-testid="reading-limit">
      <span>Most calls to {label} in a day (empty = no limit)</span>
      <input type="number" min="1" max="100000" step="1" inputmode="numeric" class="num" value={S.limitText} oninput={(e) => { const el = e.currentTarget as HTMLInputElement; S.limitText = el.value; limitBad = el.validity.badInput; }}
        disabled={busy} onchange={() => void saveLimit()} data-testid="reading-daily-calls" />
    </label>
    {/if}
    {#if (all || part === "does") && current && !current.ready}<p class="err small">{current.label} is not ready on this Mac{#if current.why} ({current.why}){/if}.</p>{/if}
    {#if all || part === "does"}
    <div class="row">
      <button type="button" class="btn btn--sm" disabled={busy || st.running} onclick={() => void readNow()} data-testid="reading-now">{st.running ? "Reading…" : "Read now"}</button>
      {#if st.running}
        <button type="button" class="btn btn--sm" disabled={S.stopAsked || st.stopping} onclick={() => void stopNow()} data-testid="reading-stop">{S.stopAsked || st.stopping ? "Stopping…" : "Stop"}</button>
      {/if}
      {#if part === "does"}
        <span class="hint" data-testid="reading-status">{st.running ? "Reading now" : st.last ? `Last read ${whenShort(st.last.at)}` : "Not read yet"}</span>
      {/if}
      {#if all}
      <span class="hint" data-testid="reading-calls-today">Calls today: {st.calls_today ?? 0}</span>
      {#if st.last}
        <span class="hint" data-testid="reading-last">Last read {when(st.last.at)}: {st.last.documents} documents, {st.last.relations} links{#if conflictsShown()}, {st.last.conflicts} disagreements{/if} · {st.last.calls} calls{#if st.last.dropped_unquoted} · {st.last.dropped_unquoted} left out without quotes{/if}</span>
      {/if}
      {#if st.spent_today}
        <span class="hint">Today: {Math.round(100 * st.spent_today / st.settings.daily_usd)}% of this project's daily reading limit</span>
      {/if}
      {/if}
    </div>
    {/if}
    {#if part === "limits"}
    <div class="row">
      <span class="hint" data-testid="reading-calls-today">Calls today: {st.calls_today ?? 0}</span>
      {#if st.last}
        <span class="hint" data-testid="reading-last">Last read {when(st.last.at)}: {st.last.documents} documents, {st.last.relations} links{#if conflictsShown()}, {st.last.conflicts} disagreements{/if} · {st.last.calls} calls{#if st.last.dropped_unquoted} · {st.last.dropped_unquoted} left out without quotes{/if}</span>
      {/if}
      {#if st.spent_today}
        <span class="hint">Today: {Math.round(100 * st.spent_today / st.settings.daily_usd)}% of this project's daily reading limit</span>
      {/if}
    </div>
    {/if}
  {:else if part === "limits"}
    <p class="hint">The limits show once an AI is chosen.</p>
  {:else if part === "does"}
    <label class="row" data-testid="reading-auto">
      <input type="checkbox" checked={false} disabled />
      <span>Read new documents by itself, once imports have been quiet for 10 minutes</span>
    </label>
    <p class="hint">Choose an AI above to turn this on.</p>
  {/if}
{/if}
{#if error && part !== "does"}<p class="err">{error}</p>{/if}

<style>
  .row { display: flex; gap: 8px; align-items: flex-start; margin: 8px 0; }
  .num { width: 90px; }
  .pick { border: 0; padding: 0; margin: 8px 0; }
  .disc { margin: 8px 0; }
  .adv { margin: 8px 0; }
</style>
