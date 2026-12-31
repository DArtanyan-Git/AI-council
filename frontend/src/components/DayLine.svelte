<script lang="ts">
  // The line between two days of a chat
  import { dayLabel } from "../lib/time";
  import type { Dict } from "../lib/i18n";

  let { iso, t }: { iso: string; t: Dict } = $props();
</script>

<div class="day-line" role="separator" aria-label={dayLabel(iso, t.locale)}><time datetime={iso}>{dayLabel(iso, t.locale)}</time></div>

<style>
  .day-line { grid-column: 1 / -1; align-self: stretch; display: flex; align-items: center; gap: .8rem; font-size: .75rem; color: var(--soft); }
  .day-line::before, .day-line::after { content: ""; flex: 1; height: 1px; background: var(--line); }
</style>
