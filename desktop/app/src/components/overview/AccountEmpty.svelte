<script lang="ts">
  // cg375 — an empty block of the account page says why in plain words: never an empty frame.
  let { text }: { text: string } = $props();
</script>

<p class="ae" data-testid="account-empty">{text}</p>

<style>
  .ae { margin: 0; padding: 14px 16px; border: 1px dashed var(--line-strong); border-radius: var(--r-panel); font-size: var(--fs-13); color: var(--text-1); line-height: 1.5; background: var(--bg-1); }
</style>
