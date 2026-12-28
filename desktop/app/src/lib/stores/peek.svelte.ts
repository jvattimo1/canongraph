// cg171 — the source popover of a fact on the Overview: hover or focus shows it, a click pins it
// (then Correct and Undo are reachable). One at a time, drawn once by the screen.

import type { Fact } from "../overview";

class Peek {
  fact = $state<Fact | null>(null);
  rect = $state<{ left: number; top: number; right: number; bottom: number } | null>(null);
  pinned = $state(false);
  editing = $state(false);
  anchor: HTMLElement | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;

  private set(f: Fact, el: HTMLElement) {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    if (this.fact?.id !== f.id) this.editing = false;
    this.fact = f;
    this.anchor = el;
    const r = el.getBoundingClientRect();
    this.rect = { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
  }
  /** pointer or keyboard focus arrived */
  show(f: Fact, el: HTMLElement) {
    if (this.pinned && this.fact?.id !== f.id) return;
    if (this.pinned) return;
    this.set(f, el);
  }
  /** pointer or focus left (the popover stays while the pointer is over it, or when pinned) */
  hideSoon() {
    if (this.pinned) return;
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.close(false), 220);
  }
  keep() {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
  /** a click: pin it, or unpin when it is already pinned on this fact */
  toggle(f: Fact, el: HTMLElement) {
    if (this.pinned && this.fact?.id === f.id) return this.close(true);
    this.pinned = true;
    this.set(f, el);
  }
  close(focusBack: boolean) {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const a = this.anchor;
    this.fact = null;
    this.pinned = false;
    this.editing = false;
    if (focusBack) a?.focus();
  }
}

export const peek = new Peek();
