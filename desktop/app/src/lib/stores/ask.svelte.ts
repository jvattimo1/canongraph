// Ask: the question, the numbered citation cards, and which entities they light up.

import { api } from "../api";
import { bus, EVENTS } from "../bus";
import { cardEntities, citedEntityIds, inferMentions } from "../citations";
import { graph } from "./graph.svelte";
import { modelsStore } from "./models.svelte";
import { errorMessage } from "../errors";
import type { AnswerResponse, Passage } from "../types";
import { parseCallError } from "../errors";

type Load = "idle" | "loading" | "loaded" | "error";

export type SynthAnswer = NonNullable<AnswerResponse["answer"]>;

export class AskStore {
  query = $state("");
  lastQuery = $state<string | null>(null);
  /** u1: the verdict given to the result on screen ("Useful" / "Wrong"); one per result, kept while the Ask screen is left and re-opened, dropped when a new question starts or the result is cleared */
  marked = $state<"useful" | "wrong" | null>(null);
  status = $state<Load>("idle");
  error = $state<string | null>(null);
  passages = $state<Passage[]>([]);
  reranked = $state<boolean | null>(null);
  answer = $state<SynthAnswer | null>(null);
  /** why there is no written answer (e.g. "no local model is running"), when the engine said */
  answerReason = $state<string | null>(null);
  /** false once the engine has 404'd /answer — it predates Phase 5b; plain search from then on */
  answerSupported = $state<boolean | null>(null);
  timings = $state<Record<string, number> | null>(null);
  /** 2.1: a numeric/aggregate question one of the memory's tables answered (SQLite computed it) */
  tableResult = $state<import("../types").TableResult | null>(null);
  /** the passages are shown and the local model is still writing the answer over them */
  writing = $state(false);
  /** 0-based card index under the pointer — its entities pulse in the graph pane */
  hoveredCard = $state<number | null>(null);
  /** bumps each time an answer lands — the graph pane plays the signature flourish on it */
  landed = $state(0);
  history = $state<string[]>([]);
  private gen = 0;

  get cited(): string[] {
    return citedEntityIds(this.passages);
  }

  get perCard(): string[][] {
    return cardEntities(this.passages);
  }

  async ask(raw?: string) {
    const q = String(raw ?? this.query).trim();
    this.query = q;
    if (!q) return;
    const my = ++this.gen;
    this.status = "loading";
    this.marked = null;
    this.error = null;
    this.hoveredCard = null;
    this.writing = false;
    this.lastLanded = null;
    // With a model running, /answer waits on generation (seconds to minutes on a busy Mac). Search
    // in parallel and show the passages as soon as they land; the answer replaces them when done.
    const modelOn = this.answerSupported !== false && modelsStore.llm?.status === "ready";
    if (modelOn) {
      void api.search(q, 10).then((s) => {
        if (my !== this.gen || this.status !== "loading") return;
        this.show(q, { answer: null, passages: s.passages, reranked: s.reranked, graph: s.graph, table_result: s.table_result });
        this.writing = true;
      }).catch(() => { /* the /answer call reports errors */ });
    }
    try {
      let res: (AnswerResponse & { reranked?: boolean }) | null = null;
      if (this.answerSupported !== false) {
        try {
          res = await api.answer(q, 10);
          this.answerSupported = true;
        } catch (e) {
          if (parseCallError(e).status !== 404) throw e;
          this.answerSupported = false;
        }
      }
      if (!res) {
        const s = await api.search(q, 10);
        res = { answer: null, passages: s.passages, reranked: s.reranked, graph: s.graph, table_result: s.table_result };
      }
      if (my !== this.gen) return;
      this.writing = false;
      this.show(q, res);
      this.answer = res.answer ?? null;
      this.answerReason = res.answer ? null : (res.reason ?? null);
      this.timings = res.timings ?? null;
    } catch (e) {
      if (my !== this.gen) return;
      this.writing = false;
      this.status = "error";
      this.error = errorMessage(e);
      this.passages = [];
    }
  }

  private show(q: string, res: AnswerResponse & { reranked?: boolean }) {
    const got = Array.isArray(res?.passages) ? res.passages : [];
    // The engine names the entities in each passage; name-matching is only a fallback for engines
    // (or passages) that send none.
    const next = got.map((p) => (p.mentions?.length ? p : { ...p, mentions: inferMentions(p.text, graph.nodes) }));
    const same = next.length === this.passages.length && next.every((p, i) => p.chunk_id === this.passages[i]?.chunk_id);
    this.passages = next;
    this.reranked = typeof res?.reranked === "boolean" ? res.reranked : null;
    this.tableResult = res?.table_result ?? (same && this.lastLanded === q ? this.tableResult : null);
    this.lastQuery = q;
    this.status = "loaded";
    this.answer = null;
    this.answerReason = null;
    if (!same || this.lastLanded !== q) this.landed++; // no second flourish when the answer only adds text
    this.lastLanded = q;
    this.history = [q, ...this.history.filter((h) => h !== q)].slice(0, 8);
  }
  private lastLanded: string | null = null;

  clear() {
    this.gen++;
    this.marked = null;
    this.query = "";
    this.lastQuery = null;
    this.passages = [];
    this.status = "idle";
    this.error = null;
    this.answer = null;
    this.answerReason = null;
    this.hoveredCard = null;
    this.writing = false;
    this.lastLanded = null;
    this.tableResult = null;
  }
}

export const ask = new AskStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => ask.clear());
