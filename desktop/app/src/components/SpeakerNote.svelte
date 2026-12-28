<script lang="ts">
  // The one line above "Who is who": says how far the voices were told apart.
  let { diarized, untilS }: { diarized?: boolean; untilS?: number | null } = $props();
  const minutes = $derived(untilS != null && untilS > 0 ? Math.max(1, Math.round(untilS / 60)) : null);
  const text = $derived(
    diarized === false && minutes !== null
      ? `Speakers were told apart for the first ${minutes} ${minutes === 1 ? "minute" : "minutes"} only; the rest is shown as one speaker.`
      : diarized === false
        ? "The voices could not be told apart, so everyone is one speaker."
        : "The voices are separated by sound, so a name is a guess you can fix.");
</script>

{text}
