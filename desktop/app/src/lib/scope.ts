// cg151 — requests made on behalf of the open screen are dropped when the person leaves it.
// `screenSignal()` is passed to `call` by loads that only matter while the screen is open (one
// document, one entity). `leaveScreen()` runs when the route changes.

let ctl = new AbortController();

export function screenSignal(): AbortSignal {
  return ctl.signal;
}

export function leaveScreen(): void {
  const old = ctl;
  ctl = new AbortController();
  old.abort();
}
