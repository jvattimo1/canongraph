<script lang="ts">
  // Domain packs: breadth earned per memory. A small universal core fits any project; packs add the
  // kinds of thing only some memories have, turned on by evidence (and undoable) or by hand.
  import Icon from "./Icon.svelte";
  import { packsStore as P, type PackView } from "../lib/stores/packs.svelte";
  import { typePlural } from "../lib/autopilot";
  import { typeColorRef } from "../lib/palette";

  $effect(() => {
    if (P.status === "idle") void P.load();
  });

  const ICON: Record<string, string> = { deals: "layers", legal: "file", personal: "sun", product: "package", research: "quote", software: "terminal" };
  const STATE_LABEL: Record<PackView["state"], string> = { "on-auto": "On · automatic", on: "On", partial: "Partly on", suggested: "Suggested", off: "Off" };
</script>

{#if P.status === "loaded" && P.rows.length}
  <section class="packs" aria-label="Domain packs" data-tour="packs">
    <div class="sec-head">
      <div class="label">Packs</div>
      <span class="faint small">Extra kinds of thing for a particular kind of work — turned on when your documents call for them.</span>
    </div>
    {#each (P.plan?.why ?? []).filter((w) => w.kind === "type") as w, ki (w.name + "#" + ki)}
      <div class="nexttype">
        <Icon name="sparkle" size={12} />
        <span>Next it would add the type <b>{w.name.replace(/_/g, " ")}</b>{w.mined_spans ? ` — ${w.mined_spans} mentions across ${w.mined_documents ?? "several"} documents` : ""}{w.examples?.length ? ` (e.g. ${w.examples.slice(0, 3).join(", ")})` : ""}.</span>
      </div>
    {/each}
    <div class="pgrid">
      {#each P.views as p, ki (p.pack + "#" + ki)}
        {@const on = p.state === "on" || p.state === "on-auto" || p.state === "partial"}
        <article class="pk pk--{p.state}">
          <header>
            <span class="pi"><Icon name={ICON[p.pack] ?? "package"} size={15} /></span>
            <div class="pt">
              <h3>{p.label}</h3>
              <span class="st st--{p.state}">{#if p.state === "on-auto"}<Icon name="sparkle" size={10} />{/if}{STATE_LABEL[p.state]}</span>
            </div>
            <button
              type="button"
              class="sw"
              class:on
              role="switch"
              aria-checked={on}
              aria-label="{on ? 'Turn off' : 'Turn on'} {p.label}"
              disabled={P.busy === p.pack}
              onclick={() => (P.confirming = P.confirming === p.pack ? null : p.pack)}
            ><span></span></button>
          </header>
          <p class="sum">{p.summary}</p>
          <p class="why">{p.why}</p>
          <div class="types">
            {#each p.types as t, ki (t + "#" + ki)}<span class="t" style:--c={typeColorRef(t)}><span class="d"></span>{t.replace(/_/g, " ")}</span>{/each}
          </div>
          {#if P.confirming === p.pack}
            <div class="confirm" class:off={on}>
              {#if on}
                <p>Turn off <b>{p.label}</b>? Its {p.types.length} types stop being extracted. Facts already found are kept, hidden, and come back if you turn it on again.</p>
              {:else}
                <p>Turn on <b>{p.label}</b>? {typePlural(p.types[0] ?? "type")} and {p.types.length - 1} more kind{p.types.length - 1 === 1 ? "" : "s"} are looked for from now on — in new documents and the next pass over existing ones. Undo any time from Activity.</p>
              {/if}
              <div class="cb">
                <button type="button" class="btn btn--sm btn--ghost" onclick={() => (P.confirming = null)}>Cancel</button>
                <button type="button" class="btn btn--sm {on ? 'btn--danger' : 'btn--primary'}" disabled={P.busy === p.pack} onclick={() => void P.set(p.pack, !on)}>
                  {#if P.busy === p.pack}<span class="spinner"></span>{/if}{on ? "Turn off" : "Turn on"}
                </button>
              </div>
            </div>
          {/if}
        </article>
      {/each}
    </div>
  </section>
{/if}

<style>
  .packs {
    margin: 8px 0 28px;
  }
  .sec-head {
    display: flex;
    align-items: baseline;
    gap: 12px;
    margin-bottom: 10px;
  }
  .small {
    font-size: var(--fs-12);
  }
  .nexttype {
    display: flex;
    gap: 8px;
    align-items: center;
    margin: -2px 0 10px;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .nexttype :global(svg) {
    color: var(--accent);
  }
  .pgrid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
    gap: 12px;
    align-items: start;
  }
  .pk {
    display: grid;
    gap: 8px;
    align-content: start;
    padding: 14px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    transition: border-color var(--dur-1) var(--ease);
  }
  .pk--on-auto,
  .pk--on {
    border-color: color-mix(in srgb, var(--accent) 30%, var(--line));
    background: linear-gradient(160deg, var(--accent-softer), transparent 55%), var(--bg-1);
  }
  .pk--suggested {
    border-style: dashed;
    border-color: var(--line-hover);
  }
  .pk--off {
    opacity: 0.86;
  }
  header {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .pi {
    width: 30px;
    height: 30px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    background: var(--bg-3);
    color: var(--text-1);
    flex: none;
  }
  .pk--on-auto .pi,
  .pk--on .pi {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .pt {
    display: grid;
    gap: 1px;
    min-width: 0;
    flex: 1;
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
  .st--on-auto,
  .st--on {
    color: var(--accent);
  }
  .st--suggested {
    color: var(--warn);
  }
  .sw {
    width: 32px;
    height: 18px;
    border-radius: var(--r-chip);
    border: 1px solid var(--line-strong);
    background: var(--bg-3);
    position: relative;
    cursor: pointer;
    flex: none;
    padding: 0;
    transition: background var(--dur-1) var(--ease);
  }
  .sw span {
    position: absolute;
    top: 2px;
    left: 2px;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--text-2);
    transition: transform var(--dur-2) var(--ease), background var(--dur-2) var(--ease);
  }
  .sw.on {
    background: var(--accent-soft);
    border-color: var(--accent-ring);
  }
  .sw.on span {
    transform: translateX(14px);
    background: var(--accent);
  }
  .sum {
    margin: 0;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .why {
    margin: 0;
    font-size: var(--fs-12);
    color: var(--text-0);
    line-height: 1.5;
  }
  .pk--off .why {
    color: var(--text-2);
  }
  .types {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 2px;
  }
  .t {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 20px;
    padding: 0 7px;
    border-radius: var(--r-chip);
    font-size: var(--fs-11);
    color: var(--text-1);
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .t .d {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--c);
  }
  .confirm {
    margin-top: 4px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--accent-softer);
    border: 1px solid var(--accent-soft);
    display: grid;
    gap: 8px;
    animation: fade-up var(--dur-2) var(--ease);
  }
  .confirm.off {
    background: var(--danger-soft);
    border-color: color-mix(in srgb, var(--danger) 25%, transparent);
  }
  .confirm p {
    margin: 0;
    font-size: var(--fs-12);
    line-height: 1.5;
    color: var(--text-0);
  }
  .cb {
    display: flex;
    justify-content: flex-end;
    gap: 6px;
  }
</style>
