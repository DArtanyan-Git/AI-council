<script lang="ts">
  // Under a message: when it was written, and copying. Seen while the pointer is over the message (.msg in app.css)
  import { Check, Copy } from "@lucide/svelte";
  import { clock, moment } from "../lib/time";
  import type { Dict } from "../lib/i18n";

  interface Props { iso: string; text: string; t: Dict; end?: boolean; onToast?: (msg: string) => void }
  let { iso, text, t, end = false, onToast }: Props = $props();
  let copied = $state(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text.replace(/<stance>[\s\S]*?<\/stance>/gi, "").trim());
      copied = true;
      setTimeout(() => (copied = false), 1500);
    } catch (e: any) { onToast?.(e.message); }
  }
</script>

<div class="msg-foot" style:justify-content={end ? "flex-end" : "flex-start"}>
  {#if iso}<time datetime={iso} title={moment(iso, t.locale)}>{clock(iso, t.locale)}</time>{/if}
  <button type="button" class="ghost" onclick={copy} title={t.copyAll} aria-label={copied ? t.copied : t.copyAll}>
    {#if copied}<Check size={13} /> {t.copied}{:else}<Copy size={13} /> {t.copy}{/if}
  </button>
</div>
