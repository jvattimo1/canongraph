// s8: where Tab goes inside a modal dialog. `items` are its focusable controls in order, `dialog` the dialog
// itself (it takes focus when it opens, so a stray Enter or Space does nothing), `active` the focused element.
// Returns the element to focus instead of the browser's own move, or null to let the browser move focus.
export function trapTab<T>(items: T[], dialog: T, active: T | null, shift: boolean, inside: (el: T | null) => boolean): T | null {
  if (!items.length) return dialog;
  const first = items[0];
  const last = items[items.length - 1];
  if (!inside(active)) return shift ? last : first;
  if (active === dialog) return shift ? last : first;
  if (shift && active === first) return last;
  if (!shift && active === last) return first;
  return null;
}
