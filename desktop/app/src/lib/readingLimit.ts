/** Reading's day limit in calls (setting `daily_calls`, canongraph/reading.py): a whole number from
 *  1 to 100000, or null for no limit. What the person typed in the field -> what is saved. */
export const DAILY_CALLS_MAX = 100_000;

/** "" -> null (no limit); a whole number in range -> that number; anything else -> undefined (not saved). */
export function parseDayLimit(text: string, badInput = false): number | null | undefined {
  if (badInput) return undefined;      // cg183: a number field with text that is not a number reads ""
  const t = text.trim();
  if (t === "") return null;
  if (!/^\d+$/.test(t)) return undefined;
  const n = Number(t);
  return n >= 1 && n <= DAILY_CALLS_MAX ? n : undefined;
}
