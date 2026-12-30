<script lang="ts">
  import MarkdownView from "./MarkdownView.svelte";
  import { post } from "../lib/api";
  import type { Dict } from "../lib/i18n";
  import type { Message, Seat } from "../lib/types";

  interface Props {
    message: Message;
    seat?: Seat;
    portrait?: string;
    roomId: string;
    t: Dict;
    onOpenFile?: (path: string, line?: number) => void;
    onOpenRollback?: (snapshotId: number, messageId: number) => void;
    onToast?: (msg: string) => void;
  }

  let { message, seat, portrait = "", roomId, t, onOpenFile, onOpenRollback, onToast }: Props = $props();
  let copied = $state(false);
  let showMemory = $state(false);
  let showDiff = $state(false);
  let diffText = $state("");

  const stance = $derived(message.stance || message.meta?.stance || null);
  const verdict = $derived(stance?.verdict || "");
  const usage = $derived(message.meta?.usage || null);
  const sources = $derived(message.meta?.sources || []);
  const citations = $derived(message.meta?.memory_citations || []);
  const changes = $derived(message.meta?.changes || null);
  const tools = $derived(message.meta?.tools || []);

  const verdictBadge: Record<string, string> = {
    agree: "За",
    partial: "За, но есть риск",
    disagree: "Возражает",
    propose: "Предложение",
  };

  async function copyFull() {
    const clean = (message.content || "").replace(/<stance>[\s\S]*?<\/stance>/gi, "").trim();
    await navigator.clipboard.writeText(clean);
    copied = true;
    setTimeout(() => (copied = false), 1500);
  }

  async function saveToFile() {
    const suggested = `${message.sender_label.toLowerCase()}_r${message.round_num}.md`;
    const path = window.prompt("Сохранить ответ в файл проекта:", suggested);
    if (!path) return;
    try {
      const res = await post(`/api/rooms/${roomId}/project/save-file`, { path, content: message.content });
      onToast?.(`Сохранено: ${res.path}`);
    } catch (err: any) {
      onToast?.(err?.message || "Не удалось сохранить");
    }
  }

  async function toggleDiff() {
    showDiff = !showDiff;
    if (showDiff && !diffText) {
      try {
        const resp = await fetch(`/api/rooms/${roomId}/messages/${message.id}/diff`, { credentials: "same-origin" });
        const data = await resp.json();
        diffText = data.patch || "(нет diff)";
      } catch {
        diffText = "Diff недоступен";
      }
    }
  }

  function cachePct(): number | null {
    if (!usage) return null;
    const totalIn = (usage.input_tokens || 0) + (usage.cache_read_tokens || 0);
    if (!totalIn) return null;
    return Math.round(((usage.cache_read_tokens || 0) / totalIn) * 100);
  }
</script>

<article
  class="reply-card"
  class:agree={verdict === "agree"}
  class:partial={verdict === "partial"}
  class:disagree={verdict === "disagree"}
  style:border-color={message.is_error ? "var(--risk)" : undefined}
>
  <header class="flex items-center gap-2.5">
    {#if portrait}
      <img src={portrait} alt={message.sender_label} class="w-10 h-10 rounded-xl object-cover shrink-0" style="background:var(--field)" />
    {:else}
      <div
        class="w-10 h-10 rounded-xl grid place-items-center font-semibold shrink-0"
        style:background={`color-mix(in srgb, ${seat?.color || "var(--main)"} 22%, var(--field))`}
      >
        {message.sender_label[0]}
      </div>
    {/if}
    <div class="min-w-0 flex-1">
      <div class="flex items-center gap-1.5 flex-wrap">
        <strong class="font-semibold truncate">{message.sender_label}</strong>
        {#if message.meta?.model}
          <span class="text-xs px-1.5 py-0.5 rounded-md" style="background:var(--field);color:var(--soft)">
            {message.meta.model}
          </span>
        {/if}
        {#if message.is_pass || message.meta?.is_pass}
          <span class="text-xs px-1.5 py-0.5 rounded-md" style="background:var(--active);color:var(--soft)">ПАС</span>
        {:else if verdict}
          <span
            class="text-xs px-1.5 py-0.5 rounded-md font-medium"
            style:background={verdict === "disagree" || verdict === "partial"
              ? "color-mix(in srgb, var(--risk) 18%, var(--field))"
              : "color-mix(in srgb, var(--ok) 18%, var(--field))"}
            style:color={verdict === "disagree" || verdict === "partial" ? "var(--risk-text)" : "var(--ok)"}
          >
            {verdictBadge[verdict] || verdict}
          </span>
        {/if}
      </div>
      {#if usage}
        <div class="text-xs flex flex-wrap gap-2 mt-0.5" style="color:var(--soft)">
          <span>in {usage.input_tokens} / out {usage.output_tokens}</span>
          {#if cachePct() !== null && cachePct()! > 0}
            <span>кэш {cachePct()}%</span>
          {/if}
          {#if usage.cost_usd !== null && usage.cost_usd !== undefined}
            <span>{usage.is_estimated ? "~" : ""}${usage.cost_usd.toFixed(4)}</span>
          {/if}
          {#if message.meta?.duration_ms}
            <span>{(message.meta.duration_ms / 1000).toFixed(1)}с</span>
          {/if}
        </div>
      {/if}
    </div>
    <div class="flex items-center gap-1 shrink-0">
      <button type="button" class="ghost text-xs" onclick={copyFull} title={t.copyAll}>
        {copied ? t.copied : "📋"}
      </button>
      <button type="button" class="ghost text-xs" onclick={saveToFile} title={t.saveToFile}>💾</button>
    </div>
  </header>

  {#if tools.length}
    <div class="flex flex-wrap gap-1.5">
      {#each tools.slice(0, 8) as tool}
        <span class="text-xs px-2 py-0.5 rounded-lg" style="background:var(--field);color:var(--soft)">
          {tool.ok ? "✓" : "✕"} {tool.name}{tool.detail ? `: ${tool.detail}` : ""}
        </span>
      {/each}
    </div>
  {/if}

  <MarkdownView content={message.content} {roomId} {onOpenFile} {onToast} />

  {#if message.meta?.images?.length}
    <div class="flex flex-wrap gap-2">
      {#each message.meta.images as img}
        <img src={img.url} alt={img.name} class="max-h-52 rounded-xl border" style="border-color:var(--line)" />
      {/each}
    </div>
  {/if}

  {#if stance && (stance.summary || stance.risks?.length)}
    <footer class="text-sm pt-2 border-t flex flex-col gap-1" style="border-color:var(--line)">
      {#if stance.summary}
        <div style="color:var(--soft)">{stance.summary}</div>
      {/if}
      {#if stance.risks?.length}
        {#each stance.risks as risk}
          <div style="color:var(--risk-text)">⚑ {t.minorityRisk}: {risk}</div>
        {/each}
      {/if}
    </footer>
  {/if}

  {#if sources.length}
    <div class="flex flex-wrap items-center gap-1.5 text-xs pt-1">
      <span style="color:var(--soft)">🌐 {t.webSources}:</span>
      {#each sources as src}
        <button
          type="button"
          class="underline text-left px-1 py-0"
          style="color:var(--main)"
          onclick={() => post("/api/open-link", { url: src.url }).catch(() => window.open(src.url, "_blank"))}
        >
          {src.title}
        </button>
      {/each}
    </div>
  {/if}

  {#if citations.length}
    <div class="text-xs pt-1">
      <button type="button" class="ghost text-xs px-1.5 py-0.5" onclick={() => (showMemory = !showMemory)}>
        🧠 {t.memorySources}: {citations.length} {showMemory ? "▴" : "▾"}
      </button>
      {#if showMemory}
        <div class="mt-1.5 grid gap-1.5 pl-2 border-l-2" style="border-color:var(--main)">
          {#each citations as c}
            <div class="p-2 rounded-lg" style="background:var(--field)">
              <div style="color:var(--soft)">Комната {c.source_room_id}{c.source_message_id ? ` · #${c.source_message_id}` : ""}</div>
              <div>{c.snippet}</div>
            </div>
          {/each}
        </div>
      {/if}
    </div>
  {/if}

  {#if changes && changes.files?.length}
    <div class="pt-2 border-t flex flex-col gap-2" style="border-color:var(--line)">
      <div class="flex items-center justify-between flex-wrap gap-2 text-xs">
        <span style="color:var(--soft)">
          Изменено файлов: {changes.files.length} ({changes.files.map((f) => f.path).slice(0, 4).join(", ")})
        </span>
        <div class="flex gap-1.5">
          <button type="button" class="btn-sec text-xs" onclick={toggleDiff}>
            {showDiff ? "Скрыть diff" : "Показать diff"}
          </button>
          {#if changes.snapshot_id && onOpenRollback}
            <button type="button" class="btn-risk text-xs" onclick={() => onOpenRollback?.(changes.snapshot_id!, message.id)}>
              {t.viewChanges}
            </button>
          {/if}
        </div>
      </div>
      {#if showDiff}
        <pre class="text-xs p-2.5 rounded-xl overflow-x-auto max-h-64" style="background:var(--field)">{diffText}</pre>
      {/if}
    </div>
  {/if}
</article>
