// One confirmation step before a one-click delete: the question names what goes, the destructive button is
// labelled by its verb, Cancel is the default focus, Escape cancels, and focus goes back to where it was.
// Nothing is removed until confirm(). No DOM of its own, so it is tested without a browser.

export type RemoveAskState = { what: string; verb: string; key: string };

export type RemoveAskDeps = {
  /** Runs the real removal; called once, only from confirm(). `key` is what open() was given (an id, or the name). */
  remove: (key: string, what: string) => unknown;
  /** Put focus back: the element that opened the question if it is still there, else a fallback of the caller's. */
  restoreFocus: (opener: HTMLElement | null) => void;
};

export class RemoveAsk {
  state = $state<RemoveAskState | null>(null);
  #opener: HTMLElement | null = null;
  #deps: RemoveAskDeps;

  constructor(deps: RemoveAskDeps) {
    this.#deps = deps;
  }

  /** The plain-words question: what will be removed. */
  static question(noun: string, what: string): string {
    return `Remove the ${noun} “${what}”?`;
  }

  open(what: string, verb: string, opener: HTMLElement | null = null, key: string = what) {
    this.#opener = opener;
    this.state = { what, verb, key };
  }

  cancel() {
    if (!this.state) return;
    this.state = null;
    this.#deps.restoreFocus(this.#opener);
  }

  async confirm() {
    const s = this.state;
    if (!s) return;
    this.state = null; // closing first makes a second click a no-op: the removal runs once
    await this.#deps.remove(s.key, s.what);
    this.#deps.restoreFocus(this.#opener);
  }

  /** Close without moving focus (what it was about is out of view, e.g. another tab was chosen). */
  dismiss() {
    this.state = null;
  }

  /** Escape cancels. Returns true when it handled the key. */
  onKey(key: string): boolean {
    if (key === "Escape" && this.state) {
      this.cancel();
      return true;
    }
    return false;
  }
}
