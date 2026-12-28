<script lang="ts">
  // Activity: the sessions AI apps had in this project. One row each (when, app, first question,
  // counts); a row opens to its entries; a document or a saved answer opens on click.
  import { onDestroy } from "svelte";
  import { bus, EVENTS } from "../lib/bus";
  import { relativeTime } from "../lib/format";
  import { ui } from "../lib/stores/ui.svelte";
  import {
    appName, countsLine, entryWords, placeLine, savedAnswerId, sessionsApi, SESSIONS_EMPTY, SESSIONS_OFF,
    type SavedAnswer, type SessionDetail, type SessionList,
  } from "../lib/sessions";

  let list = $state<SessionList | null>(null);
  let open = $state<string | null>(null);
  let detail = $state<SessionDetail | null>(null);
  let answer = $state<SavedAnswer | null>(null);
  let gone = $state(false);
  let q = $state("");
  let error = $state<string | null>(null);
  let timer: ReturnType<typeof setTimeout> | undefined;

  const iso = (at: number) => new Date(at * 1000).toISOString();

  async function load() {
    try {
      list = await sessionsApi.list(q);
      error = null;
    } catch {
      list = null;                      // an older engine has no session log: no card, no error
    }
  }
  function typing() {
    clearTimeout(timer);
    timer = setTimeout(() => void load(), 250);
  }
  async function toggle(id: string) {
    answer = null;
    gone = false;
    if (open === id) { open = null; detail = null; return; }
    open = id;
    detail = null;
    try { detail = await sessionsApi.one(id); } catch { error = "That session could not be opened."; }
  }
  async function showAnswer(n: number) {
    gone = false;
    answer = null;
    try { answer = await sessionsApi.answer(n); } catch { gone = true; }
  }
  void load().then(() => { const p = ui.route.param; if (ui.route.screen === "activity" && p && list?.sessions.some((x) => x.id === p)) void toggle(p); });   // cg255: a page's "asked before" opens its session
  const off = bus.on(EVENTS.MEMORY_SWITCHED, () => { open = null; detail = null; answer = null; void load(); });
  onDestroy(() => { off?.(); clearTimeout(timer); });
</script>

{#if list}
  <section class="sess" aria-label="Sessions: what AI apps did in this project" data-testid="sessions">
    <header>
      <h2>Sessions</h2>
      <input type="search" placeholder="Search what was asked" aria-label="Search what was asked" bind:value={q} oninput={typing} />
    </header>
    {#if error}<p class="err">{error}</p>{/if}
    {#if !list.sessions.length}
      <p class="empty" data-testid="sessions-empty">{q.trim() ? "No session asked anything like that." : list.log.on ? SESSIONS_EMPTY : SESSIONS_OFF}</p>
    {:else}
      <ol>
        {#each list.sessions as s (s.id)}
          <li>
            <button type="button" class="row" aria-expanded={open === s.id} onclick={() => void toggle(s.id)}>
              <time datetime={iso(s.start)} title={iso(s.start)}>{relativeTime(iso(s.start))}</time>
              <span class="app">{appName(s.app)}</span>
              <span class="title">{s.title || "No question recorded"}</span>
              <span class="counts">{countsLine(s)}</span>
            </button>
            {#if open === s.id}
              <div class="entries">
                {#if !detail}<p class="faint">Opening…</p>{:else}
                  <ol>
                    {#each detail.entries as e (e.id)}
                      <li>
                        <div class="e-h"><span>{entryWords(e)}</span><time datetime={iso(e.at)}>{relativeTime(iso(e.at))}</time></div>
                        {#if e.query}<p class="q">{e.query}</p>{/if}
                        {#if e.returned.length || e.removed}
                          <p class="places">
                            {#each e.returned.slice(0, 6) as [d, loc], ki (d + loc + "#" + ki)}
                              <button type="button" class="link" onclick={() => ui.go("library", d)}>{detail.names[d] ?? d}{loc ? ` · ${loc}` : ""}</button>
                            {/each}
                            <span class="faint">{placeLine({ ...e, returned: [] }, detail.names)}</span>
                          </p>
                        {/if}
                        {#each e.written as w, ki (w[0] + w[1] + "#" + ki)}
                          {@const n = savedAnswerId(w)}
                          <p class="wrote">
                            {#if n !== null}
                              <button type="button" class="link" onclick={() => void showAnswer(n)}>Saved answer #{n}</button>
                            {:else}
                              <span>Wrote {w[0]}{w[1] ? ` ${w[1]}` : ""}</span>
                              {#if w[1].startsWith("notes/")}<button type="button" class="link" onclick={() => ui.go("library", w[1])}>Open</button>{/if}
                            {/if}
                          </p>
                        {/each}
                      </li>
                    {/each}
                  </ol>
                  {#if answer}
                    <div class="answer" data-testid="session-answer"><b>{answer.question}</b><pre>{answer.text}</pre></div>
                  {:else if gone}
                    <p class="faint">That answer no longer stands: the documents it cited changed.</p>
                  {/if}
                {/if}
              </div>
            {/if}
          </li>
        {/each}
      </ol>
    {/if}
  </section>
{/if}

<style>
  .sess { margin: 18px 0; padding: 14px 16px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-2); }
  header { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
  h2 { font-size: var(--fs-15); margin: 0; }
  input[type="search"] { min-width: 220px; padding: 6px 10px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg-1); color: var(--text-0); }
  ol { list-style: none; margin: 10px 0 0; padding: 0; }
  .row { display: grid; grid-template-columns: 90px 120px 1fr auto; gap: 12px; width: 100%; text-align: left; padding: 8px 4px; background: none; border: 0; border-top: 1px solid var(--border); color: inherit; cursor: pointer; }
  .row:focus-visible { outline: 2px solid var(--accent); }
  .title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .counts, time, .faint, .app { color: var(--text-2); font-size: var(--fs-12); }
  .entries { padding: 4px 8px 12px 24px; }
  .entries li { padding: 6px 0; border-top: 1px dashed var(--border); }
  .e-h { display: flex; justify-content: space-between; font-size: var(--fs-12); }
  .q { margin: 2px 0; white-space: pre-wrap; overflow-wrap: anywhere; }
  .places, .wrote { margin: 2px 0; display: flex; flex-wrap: wrap; gap: 4px 10px; font-size: var(--fs-12); }
  .link { background: none; border: 0; padding: 0; color: var(--accent); cursor: pointer; text-decoration: underline; font: inherit; }
  .answer { margin-top: 8px; padding: 8px 10px; border-radius: 8px; background: var(--bg-1); }
  .answer pre { white-space: pre-wrap; margin: 4px 0 0; font: inherit; }
  .empty, .err { color: var(--text-2); margin: 10px 0 0; }
  .err { color: var(--danger); }
  @media (max-width: 720px) { .row { grid-template-columns: 1fr; } }
</style>
