// A shared cache of evidence quotes in paragraph context: (doc, span) → the surrounding sentences
// with the cited span's offsets inside them. One fetch per distinct span, however many surfaces
// (dossier, Ask) show it.
import { api } from "../api";
import { bus, EVENTS } from "../bus";
import { errorMessage } from "../errors";
import { contextWindow, trimContext } from "../quote";

export interface CtxQuote {
  status: "loading" | "loaded" | "error";
  text: string;
  start: number;
  end: number;
  error: string | null;
}

class QuoteStore {
  map = $state<Record<string, CtxQuote>>({});
  private gen = 0;

  key(docId: string, start: number, end: number) {
    return `${docId}:${start}:${end}`;
  }

  get(docId: string, start: number, end: number): CtxQuote | null {
    return this.map[this.key(docId, start, end)] ?? null;
  }

  ensure(docId: string, start: number, end: number) {
    const k = this.key(docId, start, end);
    if (this.map[k]) return;
    this.map = { ...this.map, [k]: { status: "loading", text: "", start: 0, end: 0, error: null } };
    const my = this.gen;
    const w = contextWindow(start, end);
    api
      .document(docId, w.offset, w.maxChars)
      .then((res) => {
        if (my !== this.gen) return;
        const t = trimContext(res?.text ?? "", start - w.offset, end - w.offset);
        this.map = { ...this.map, [k]: { status: "loaded", ...t, error: null } };
      })
      .catch((e) => {
        if (my !== this.gen) return;
        this.map = { ...this.map, [k]: { status: "error", text: "", start: 0, end: 0, error: errorMessage(e) } };
      });
  }

  clear() {
    this.gen++;
    this.map = {};
  }
}

export const quotes = new QuoteStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => quotes.clear());
bus.on(EVENTS.DOCUMENTS_CHANGED, () => quotes.clear());
