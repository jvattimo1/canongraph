// The one switch for the Conflicts feature in the desktop app. It is paused while it is
// reworked (too many false alarms): with the switch OFF the app shows no
// conflict text, link, count or screen. Nothing is deleted: the engine, the store, the REST
// routes, the AI-app tools and the Conflicts screen all stay, and flipping this back to true
// brings every entry point back. Not a user-facing setting.

let shown = false;

/** Is the Conflicts feature shown anywhere in the app? Read at the moment of use, never cached. */
export function conflictsShown(): boolean {
  return shown;
}

/** For tests only (and for flipping the feature back on): set the switch. */
export function setConflictsShown(v: boolean): void {
  shown = v;
}
