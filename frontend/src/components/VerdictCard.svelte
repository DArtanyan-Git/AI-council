<script lang="ts">
  import { Check, Copy, Flag, Play, Save } from "@lucide/svelte";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Seat } from "../lib/types";

  interface Props {
    verdict: string;
    minorityRisks: string[];
    seats: Seat[];
    roomId: string;
    t: Dict;
    onRunWork: () => void;
    onSaveBrief: () => void;
    onOpenFile?: (path: string, line?: number) => void;
    onToast?: (msg: string) => void;
  }

  let { verdict, minorityRisks, seats, roomId, t, onRunWork, onSaveBrief, onOpenFile, onToast }: Props = $props();
  let copied = $state(false);

  const sealArcs = $derived.by(() => {
    const n = Math.max(1, seats.length);
    const r = 50, c = 60, gap = 0.06;
    return Array.from({ length: n }, (_, k) => {
      const at = (d: number) => `${(c + Math.sin(d) * r).toFixed(2)} ${(c - Math.cos(d) * r).toFixed(2)}`;
      const w = (Math.PI * 2) / n;
      const m = (k - (n - 1) / 2) * w;
      const a = m - w / 2 + gap;
      const z = m + w / 2 - gap;
      return {
        d: n < 2 ? "" : `M${at(a)}A${r} ${r} 0 ${z - a > Math.PI ? 1 : 0} 1 ${at(z)}`,
        color: seats[k]?.color || "var(--ok)",
      };
    });
  });

  async function copyVerdict() {
    await navigator.clipboard.writeText(verdict);
    copied = true;
    setTimeout(() => (copied = false), 1500);
  }
</script>

<section class="verdict-card" data-nav="verdict" data-title={t.verdictTitle}>
  <div class="grid place-items-center" aria-hidden="true">
    <svg viewBox="0 0 120 120" class="w-28 h-28">
      {#if seats.length < 2}
        <circle cx="60" cy="60" r="50" fill="none" stroke="var(--ok)" stroke-width="6" />
      {:else}
        {#each sealArcs as arc}
          <path d={arc.d} fill="none" stroke={arc.color} stroke-width="6" stroke-linecap="round" />
        {/each}
      {/if}
      <path d="M40 61l14 14 27-30" fill="none" stroke="var(--ok)" stroke-width="8" stroke-linecap="round" stroke-linejoin="round" />
    </svg>
  </div>

  <div class="min-w-0 flex flex-col gap-3">
    <h2 style="font:var(--h2v)">{t.verdictTitle}</h2>
    <MarkdownView content={verdict} {roomId} {onOpenFile} {onToast} />

    {#if minorityRisks.length}
      <div class="p-3 rounded-xl text-sm flex flex-col gap-1" style="background:color-mix(in srgb, var(--risk) 10%, var(--field));color:var(--risk-text)">
        <strong class="inline-flex items-center gap-1.5"><Flag size={14} /> {t.minorityRisk}:</strong>
        {#each minorityRisks as risk}
          <div>• {risk}</div>
        {/each}
      </div>
    {/if}

    <div class="flex flex-wrap gap-2 pt-1">
      <button type="button" class="btn-main text-sm inline-flex items-center gap-1.5" onclick={onRunWork}><Play size={14} /> {t.runWork}</button>
      <button type="button" class="btn-sec text-sm inline-flex items-center gap-1.5" onclick={copyVerdict}>
        {#if copied}<Check size={14} />{:else}<Copy size={14} />{/if}
        {copied ? t.copied : t.copyAll}
      </button>
      <button type="button" class="btn-sec text-sm inline-flex items-center gap-1.5" onclick={onSaveBrief}><Save size={14} /> {t.saveToFile}</button>
    </div>
  </div>
</section>
