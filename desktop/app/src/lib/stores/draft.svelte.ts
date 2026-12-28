// cg324 — the edit of one written section or diagram: a draft that is only the person's until Save.
// Save / Cancel / Undo of the last save. The engine checks what is saved (caps, citations, quotes); its one-sentence
// refusal is shown as it is and the draft stays, so nothing typed is lost. Tested in tests/cg324-editor.test.ts.
import { errorMessage } from "../errors";

const copy = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

export class Draft<T> {
  doc = $state<T>() as T;
  /** what is saved now */
  base: T;
  /** what was saved before the last save: Undo puts it back (once) */
  previous = $state<T | null>(null);
  error = $state<string | null>(null);
  saving = $state(false);
  private readonly clean: (v: T) => T;
  private readonly check: (v: T) => string | null;

  constructor(initial: T, clean: (v: T) => T = (v) => v, check: (v: T) => string | null = () => null) {
    this.base = copy(initial);
    this.doc = copy(initial);
    this.clean = clean;
    this.check = check;
  }

  get dirty(): boolean {
    return JSON.stringify(this.clean(copy(this.doc))) !== JSON.stringify(this.base);
  }
  get canUndo(): boolean {
    return this.previous !== null;
  }

  /** the saved content changed elsewhere (a new page read): take it unless the person has typed since */
  adopt(saved: T) {
    if (this.dirty || this.saving) return;
    this.base = copy(saved);
    this.doc = copy(saved);
  }

  /** Cancel: back to what is saved; nothing is sent. */
  cancel() {
    this.doc = copy(this.base);
    this.error = null;
  }

  /** Save: `commit` sends it. False (and the draft kept, with the reason) when it is refused. */
  async save(commit: (v: T) => Promise<unknown>): Promise<boolean> {
    if (this.saving) return false;
    const clean = this.clean(copy(this.doc));
    const why = this.check(clean);
    if (why) {
      this.error = why;
      return false;
    }
    this.saving = true;
    try {
      await commit(clean);
      this.previous = this.base;
      this.base = copy(clean);
      this.doc = copy(clean);
      this.error = null;
      return true;
    } catch (e) {
      this.error = errorMessage(e);
      return false;
    } finally {
      this.saving = false;
    }
  }

  /** Undo the last save: the content before it is saved again. */
  async undo(commit: (v: T) => Promise<unknown>): Promise<boolean> {
    if (!this.previous || this.saving) return false;
    const prev = this.previous;
    this.saving = true;
    try {
      await commit(copy(prev));
      this.base = copy(prev);
      this.doc = copy(prev);
      this.previous = null;
      this.error = null;
      return true;
    } catch (e) {
      this.error = errorMessage(e);
      return false;
    } finally {
      this.saving = false;
    }
  }
}
