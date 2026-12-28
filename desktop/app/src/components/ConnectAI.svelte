<script lang="ts">
  // Connect your AI — one click per client. The ENGINE writes the client's MCP config (backup first,
  // other servers preserved) pointing at the app's own launcher for this memory
  // (POST /v1/clients/connect); the entry names no project, so it follows the open one; the status comes from reading each client's own config file.
  // Claude Code gets the whole integration (skills + hooks + server): previewed before anything is
  // written, removable in one click (GET/POST /v1/integrations/claude-code).
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { clientsConnect } from "../lib/api";
  import { errorMessage, errorReason } from "../lib/errors";
  import type { ClientId, ConnectResult, ConnectStatus, IntegrationPlan } from "../lib/types";
  import { afterWriteNote, clientView, TRY_ASKING, useLine } from "../lib/clientState";
  import { fixSteps, pluginApi, pluginView, switchSteps, tilde, type PluginCheck } from "../lib/pluginCheck";

  const CLIENTS: { id: ClientId; name: string; initials: string; blurb: string; restart: string }[] = [
    { id: "claude_code", name: "Claude Code", initials: "CC", blurb: "Your coding agent reads and writes this project while it works.", restart: "Start a new Claude Code session" },
    { id: "claude_desktop", name: "Claude Desktop", initials: "CD", blurb: "Ask Claude about anything in this project, with citations.", restart: "Quit and reopen Claude Desktop" },
    { id: "codex", name: "Codex", initials: "Cx", blurb: "Codex gets the same tools — search, describe, run_script, propose.", restart: "Quit and reopen Codex (the desktop app), or start a new command-line session" },
    { id: "cursor", name: "Cursor", initials: "Cu", blurb: "Cursor's agent can pull context from this project.", restart: "Reload Cursor's MCP servers" },
  ];

  let st = $state<ConnectStatus | null>(null);
  let loadErr = $state<string | null>(null);
  let busy = $state<ClientId | null>(null);
  let done = $state<Partial<Record<ClientId, ConnectResult>>>({});
  let errors = $state<Partial<Record<ClientId, string>>>({});
  let cliMissing = $state(false);
  let checking = $state(false);
  let preview = $state<IntegrationPlan | null>(null);

  // Claude Code through the PLUGIN: what it really runs (src-tauri/src/plugin_check.rs). Loaded
  // after the status, off the UI thread, cached by the shell; "Check again" re-asks the login shell.
  let plugin = $state<PluginCheck | null>(null);
  let pluginErr = $state<string | null>(null);
  let pConfirm = $state<"fix" | "switch" | null>(null);
  let pBusy = $state(false);
  async function loadPlugin(force = false) {
    if (!row("claude_code")?.via_plugin) return;
    try {
      plugin = await pluginApi.check(active, force);
      pluginErr = null;
    } catch (e) {
      pluginErr = errorMessage(e);
    }
  }
  async function pluginAction(kind: "fix" | "switch" | "undo_fix" | "undo_switch") {
    pBusy = true;
    try {
      const r =
        kind === "fix" ? await pluginApi.fixEngine(active)
        : kind === "switch" ? await pluginApi.switchMemory(active)
        : kind === "undo_fix" ? await pluginApi.undoEngine(active)
        : await pluginApi.undoMemory();
      const title =
        kind === "fix" ? "Claude Code now runs this app's engine"
        : kind === "switch" ? `Claude Code now uses ${active}`
        : kind === "undo_fix" ? "The previous canongraph is back"
        : "The plugin's settings are back";
      const kept = r.backups.length ? ` The old one is kept as ${r.backups.map(tilde).join(", ")}.` : "";
      ui.toast("ok", title, r.note.charAt(0).toUpperCase() + r.note.slice(1) + "." + kept, 7000);
      pConfirm = null;
    } catch (e) {
      errors = { ...errors, claude_code: errorMessage(e) };
    } finally {
      pBusy = false;
      await loadPlugin(true);
    }
  }

  /** Claude Code: show what would be written (or removed) before doing it. */
  async function previewClaudeCode(action: "install" | "uninstall") {
    errors = { ...errors, claude_code: "" };
    try {
      preview = await clientsConnect.claudeCodePlan(action, active);
    } catch (e) {
      errors = { ...errors, claude_code: errorMessage(e) };
    }
  }
  async function applyPreview() {
    if (!preview) return;
    if (preview.action === "install") {
      preview = null;
      return connect("claude_code");
    }
    busy = "claude_code";
    try {
      await clientsConnect.claudeCodeApply("uninstall", active);
      ui.toast("ok", "Removed CanonGraph from Claude Code", "Skills, hooks and the server entry are gone; everything else was kept.");
      preview = null;
      done = { ...done, claude_code: undefined };
      await load();
      void memory.loadClients();
    } catch (e) {
      errors = { ...errors, claude_code: errorMessage(e) };
    } finally {
      busy = null;
    }
  }

  async function load() {
    checking = true;
    try {
      st = await clientsConnect.status();
      cliMissing = !st.command_found;
      loadErr = null;
    } catch (e) {
      loadErr = errorMessage(e);
    } finally {
      checking = false;
    }
  }
  $effect(() => {
    untrack(() => void load().then(() => loadPlugin()));
  });
  // the memory open here changed: the answer to "does it use THIS memory" did too
  $effect(() => {
    const a = active;
    untrack(() => {
      if (plugin && plugin.active !== a) void loadPlugin();
    });
  });
  async function checkAgain() {
    await load();
    await loadPlugin(true);
  }

  /** Show a client config path relative to the home folder it lives in. */
  function tildify(p: string): string {
    const m = /^(.*?)(\/(?:Library\/Application Support|\.[A-Za-z][^/]*)(?:\/.*)?)$/.exec(p);
    return m && m[1].split("/").length >= 3 ? "~" + m[2] : p;
  }
  const row = (id: ClientId) => st?.clients.find((c) => c.client === id);
  const active = $derived(memory.active ?? "default");
  const pv = $derived(pluginView(plugin, active));

  async function connect(id: ClientId) {
    busy = id;
    errors = { ...errors, [id]: "" };
    try {
      const r = await clientsConnect.connect(id, active);
      done = { ...done, [id]: r };
      const name = CLIENTS.find((c) => c.id === id)?.name ?? id;
      if (r.via_plugin) ui.toast("ok", `${name} is already connected`, "Through the CanonGraph plugin — nothing was written.");
      else ui.toast("ok", r.written ? `${name} is connected` : `${name} is already connected`, afterWriteNote(name, r.written), 7000);
      await load();
      void memory.loadClients();
    } catch (e) {
      if (errorReason(e) === "cli_missing" || /^409/.test(String((e as Error)?.message ?? e))) cliMissing = true;
      else errors = { ...errors, [id]: errorMessage(e) };
    } finally {
      busy = null;
    }
  }

</script>

<div class="cai" data-tour="connect-ai">
  {#if cliMissing}
    <div class="missing" role="alert">
      <Icon name="terminal" size={16} />
      <div>
        <b>The connector is not installed yet</b>
        <span>AI tools start CanonGraph through a small launcher this app installs each time it opens. Quit and reopen CanonGraph, then Check again.</span>
      </div>
    </div>
  {/if}
  {#if loadErr}<p class="err">{loadErr}</p>{/if}
  <div class="cards">
    {#each CLIENTS as c (c.id)}
      {@const r = row(c.id)}
      {@const res = done[c.id]}
      {@const viaPlugin = !!r?.wired && !!r.via_plugin}
      {@const view = clientView(r, pv.ok)}
      {@const use = useLine(r, c.name)}
      {@const here = viaPlugin ? pv.ok : view.kind === "connected"}
      {@const needsRepair = !viaPlugin && view.kind === "repair"}
      <article class="card" class:wired={here} class:warned={(viaPlugin && pv.warn) || needsRepair} data-testid="client-{c.id}" data-state={viaPlugin ? "connected" : view.kind}>
        <header>
          <span class="logo">{c.initials}</span>
          <div class="ht">
            <h3>{c.name}</h3>
            <span class="st" class:ok={here} class:warn={(viaPlugin && pv.warn) || needsRepair}>
              {#if !st && loadErr}<span class="faint">status unknown</span>
              {:else if !st}<span class="skeleton" style="height:10px;width:80px"></span>
              {:else if viaPlugin}{#if pv.ok}<Icon name="check" size={11} stroke={2.2} />{:else}<Icon name="info" size={11} stroke={2.2} />{/if} {pv.status}
              {:else if here}<Icon name="check" size={11} stroke={2.2} /> {use.text}
              {:else}{view.status}{/if}
            </span>
          </div>
        </header>
        <p class="blurb">{c.blurb}</p>
        {#if c.id === "claude_code" && preview}
          <div class="pv">
            <b>{preview.action === "install" ? "This will write:" : "This will remove:"}</b>
            <ul>
              {#each preview.changes as ch, ki (ch.path + "#" + ki)}
                <li><span class="chip tiny">{ch.change}</span> <span>{ch.what}</span> <span class="mono faint" title={ch.path}>{tildify(ch.path)}</span></li>
              {/each}
            </ul>
            <div class="pv-act">
              <button type="button" class="btn btn--sm {preview.action === 'install' ? 'btn--primary' : 'btn--danger'}" disabled={busy === c.id} onclick={() => void applyPreview()}>{preview.action === "install" ? "Install" : "Remove"}</button>
              <button type="button" class="btn btn--ghost btn--sm" onclick={() => (preview = null)}>Cancel</button>
            </div>
          </div>
        {:else if viaPlugin}
          <div class="plug" data-testid="plugin-check">
            {#each pv.lines as l, i (i)}
              <p class="note pl {l.tone}">{l.text}</p>
              {#if l.action && !pConfirm}
                <button type="button" class="btn btn--sm btn--primary" disabled={pBusy} onclick={() => (pConfirm = l.action ?? null)}>{l.label}</button>
              {:else if l.blocked}
                <p class="note faint">{l.blocked}</p>
              {/if}
            {/each}
            {#if pConfirm && plugin}
              <div class="pv">
                <b>{pConfirm === "fix" ? "This will:" : "This will change the plugin's settings:"}</b>
                <ul>
                  {#each pConfirm === "fix" ? fixSteps(plugin) : switchSteps(plugin) as step, ki (step + "#" + ki)}<li><span>{step}</span></li>{/each}
                </ul>
                <p class="note faint">You can undo it here. Start a new Claude Code session afterwards.</p>
                <div class="pv-act">
                  <button type="button" class="btn btn--sm btn--primary" disabled={pBusy} onclick={() => void pluginAction(pConfirm!)}>{#if pBusy}<span class="spinner"></span>{/if}{pConfirm === "fix" ? "Repoint canongraph" : `Switch to ${active}`}</button>
                  <button type="button" class="btn btn--ghost btn--sm" disabled={pBusy} onclick={() => (pConfirm = null)}>Cancel</button>
                </div>
              </div>
            {/if}
            {#if pv.undoFix || pv.undoSwitch}
              <div class="pv-act">
                {#if pv.undoFix}<button type="button" class="btn btn--ghost btn--sm" disabled={pBusy} onclick={() => void pluginAction("undo_fix")}>Undo the engine fix</button>{/if}
                {#if pv.undoSwitch}<button type="button" class="btn btn--ghost btn--sm" disabled={pBusy} onclick={() => void pluginAction("undo_switch")}>Undo the project switch</button>{/if}
              </div>
            {/if}
            {#if pluginErr}<p class="note faint">Could not check what the plugin runs: {pluginErr}</p>{/if}
            <p class="note faint">Registered by the CanonGraph plugin — connecting writes nothing (a second entry would start two servers).</p>
          </div>
        {:else if here && res?.written}
          <p class="note ok"><Icon name="info" size={12} /> {c.restart} to pick it up, then start a new chat and ask: “{TRY_ASKING}”</p>
          {#if c.id === "claude_code" && r?.integration?.installed}<button type="button" class="btn btn--ghost btn--sm" onclick={() => void previewClaudeCode("uninstall")}>Remove from Claude Code…</button>{/if}
        {:else if here}
          <p class="note">It uses whichever project you have open{#if r && !r.command_ok} <span class="warnc">— but the program it starts no longer exists. Connect again.</span>{/if}.</p>
          {#if r?.command_ok && !use.used}<p class="note" data-testid="try-asking">Start a new chat and ask: “{TRY_ASKING}”{#if c.id === "claude_desktop"} If it can't see CanonGraph, click + next to the message box, open Connectors and check that canongraph is on.{/if}</p>{/if}
          {#if r && !r.command_ok}<button type="button" class="btn btn--sm btn--primary" disabled={busy === c.id || cliMissing} onclick={() => void connect(c.id)}>Reconnect</button>{/if}
          {#if c.id === "claude_code" && r?.integration?.installed}<button type="button" class="btn btn--ghost btn--sm" onclick={() => void previewClaudeCode("uninstall")}>Remove from Claude Code…</button>{/if}
        {:else if needsRepair && !view.button}
          <p class="note warnc" data-testid="repair-why">{view.why}</p>
        {:else}
          {#if needsRepair}<p class="note warnc" data-testid="repair-why">{view.why}</p>{/if}
          <button type="button" class="btn btn--sm btn--primary" disabled={!st || busy === c.id || cliMissing} onclick={() => void (c.id === "claude_code" ? previewClaudeCode("install") : connect(c.id))}>
            {#if busy === c.id}<span class="spinner"></span>{:else}<Icon name="plug" size={13} />{/if}
            {needsRepair && view.button ? view.button : "Connect"}
          </button>
          <p class="note faint">{#if needsRepair && c.id !== "claude_code"}Rewrites only CanonGraph's own entry in <span class="mono">{r?.config_path ? tildify(r.config_path) : "its settings file"}</span> — the old file is kept beside it, everything else stays. {c.restart} afterwards.{:else if c.id === "claude_code"}Installs CanonGraph's skills, hooks and server into Claude Code — you'll see every file first.{:else}Writes one entry to <span class="mono">{r?.config_path ? tildify(r.config_path) : "its settings file"}</span> — backed up first, other servers kept.{/if}</p>
        {/if}
        {#if errors[c.id]}<p class="err">{errors[c.id]}</p>{/if}
      </article>
    {/each}
  </div>
  <div class="foot">
    <button type="button" class="btn btn--sm" disabled={checking} onclick={() => void checkAgain()}>{#if checking}<span class="spinner"></span>{:else}<Icon name="refresh" size={13} />{/if} Check again</button>
    <span class="faint">{st?.command ? `Clients start ${st.command_kind === "app" ? "CanonGraph's own engine" : tildify(st.command)} for ${active}.` : ""} No tokens are written anywhere.</span>
  </div>
</div>

<style>
  .cai {
    display: grid;
    gap: 14px;
    margin-top: 18px;
  }
  .missing {
    display: flex;
    gap: 12px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--warn-soft);
    color: var(--warn);
    border: 1px solid color-mix(in srgb, var(--warn) 30%, transparent);
  }
  .missing > div {
    display: grid;
    gap: 6px;
    flex: 1;
  }
  .missing b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .missing span {
    color: var(--text-1);
    font-size: var(--fs-12);
    line-height: 1.5;
  }
  .cards {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
    gap: 12px;
  }
  .card {
    display: grid;
    gap: 10px;
    align-content: start;
    padding: 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .card.wired {
    border-color: color-mix(in srgb, var(--ok) 30%, var(--line));
  }
  .card.warned {
    border-color: color-mix(in srgb, var(--warn) 40%, var(--line));
  }
  .st.warn {
    color: var(--warn);
  }
  .plug {
    display: grid;
    gap: 8px;
    justify-items: start;
  }
  .note.pl.warn {
    color: var(--text-0);
    padding-left: 8px;
    border-left: 2px solid var(--warn);
  }
  .note.pl.ok {
    color: var(--text-0);
  }
  header {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .logo {
    width: 34px;
    height: 34px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    background: var(--bg-3);
    color: var(--text-0);
    font-weight: 600;
    font-size: var(--fs-12);
  }
  .card.wired .logo {
    background: var(--ok-soft);
    color: var(--ok);
  }
  .ht {
    display: grid;
    gap: 2px;
  }
  h3 {
    margin: 0;
    font-size: var(--fs-13);
    font-weight: 600;
  }
  .st {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .st.ok {
    color: var(--ok);
  }
  .blurb,
  .note {
    margin: 0;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .note.ok {
    display: flex;
    gap: 6px;
    align-items: center;
    color: var(--text-0);
  }
  .warnc {
    color: var(--warn);
  }
  .card .btn--primary {
    justify-self: start;
  }
  .pv {
    display: grid;
    gap: 8px;
    font-size: var(--fs-12);
  }
  .pv ul {
    display: grid;
    gap: 4px;
    max-height: 180px;
    overflow: auto;
  }
  .pv li {
    display: flex;
    gap: 6px;
    align-items: baseline;
    min-width: 0;
  }
  .pv li .mono {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: var(--fs-11);
  }
  .pv-act {
    display: flex;
    gap: 8px;
  }
  .err {
    margin: 0;
    font-size: var(--fs-12);
    color: var(--danger);
  }
  .foot {
    display: flex;
    align-items: center;
    gap: 12px;
    font-size: var(--fs-12);
  }
</style>
