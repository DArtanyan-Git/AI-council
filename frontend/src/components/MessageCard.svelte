<script lang="ts">
  import { Brain, Check, ChevronDown, ChevronUp, Copy, Flag, Globe, Maximize2, Minimize2, Save } from "@lucide/svelte";
  import MarkdownView from "./MarkdownView.svelte";
  import ToolTrail from "./ToolTrail.svelte";
  import { post } from "../lib/api";
  import type { Dict } from "../lib/i18n";
  import type { Message, Seat } from "../lib/types";

  interface Props {
    message: Message;
    seat?: Seat;
    portrait?: string;
    portraitLoading?: boolean;
    roomId: string;
    t: Dict;
    collapsible?: boolean;
    expanded?: boolean;
    onToggleExpand?: () => void;
    onOpenFile?: (path: string, line?: number) => void;
    onOpenRollback?: (snapshotId: number, messageId: number) => void;
    onToast?: (msg: string) => void;
  }

  let {
    message,
    seat,
    portrait = "",
    portraitLoading = false,
    roomId,
    t,
    collapsible = false,
    expanded = false,
    onToggleExpand,
    onOpenFile,
    onOpenRollback,
    onToast,
  }: Props = $props();
  let copied = $state(false);
  let showMemory = $state(false);
  let showDiff = $state(false);
  let diffText = $state("");

  const stance = $derived(message.stance || message.meta?.stance || null);
  const verdict = $derived(stance?.verdict || "");
  // Without a stance of its own the summary is only the beginning of the same answer
  const summary = $derived(stance && stance.parsed_from_xml !== false ? stance.summary : "");
  const usage = $derived(message.meta?.usage || null);
  const sources = $derived(message.meta?.sources || []);
  const citations = $derived(message.meta?.memory_citations || []);
  const changes = $derived(message.meta?.changes || null);
  const tools = $derived(message.meta?.tools || []);
  const isLong = $derived((message.content || "").length > 340);
  const isCollapsed = $derived(collapsible && !expanded);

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
  class:collapsed-card={isCollapsed}
  class:expanded-full={collapsible && expanded}
  style:border-color={message.is_error ? "var(--risk)" : undefined}
>
  <header class="flex items-center gap-2.5">
    {#if portrait}
      <img src={portrait} alt={message.sender_label} class="w-9 h-9 rounded-xl object-cover shrink-0" style="background:var(--field)" />
    {:else if portraitLoading}
      <span class="w-9 h-9 grid place-items-center shrink-0"><span class="ring" role="status" aria-label={t.ui.loading}></span></span>
    {:else}
      <div
        class="w-9 h-9 rounded-xl grid place-items-center font-semibold shrink-0"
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
    <div class="flex items-center gap-0.5 shrink-0">
      {#if collapsible && onToggleExpand}
        <button
          type="button"
          class="ghost p-1.5"
          onclick={onToggleExpand}
          title={expanded ? "Свернуть карточку" : "Развернуть на всю ширину"}
        >
          {#if expanded}
            <Minimize2 size={15} />
          {:else}
            <Maximize2 size={15} />
          {/if}
        </button>
      {/if}
      <button type="button" class="ghost p-1.5" onclick={copyFull} title={t.copyAll}>
        {#if copied}
          <Check size={15} />
        {:else}
          <Copy size={15} />
        {/if}
      </button>
      <button type="button" class="ghost p-1.5" onclick={saveToFile} title={t.saveToFile}>
        <Save size={15} />
      </button>
    </div>
  </header>

  {#if tools.length && !isCollapsed}
    <ToolTrail {tools} {t} />
  {/if}

  <div class="card-content-wrap" class:is-clamped={isCollapsed}>
    <MarkdownView content={message.content} {roomId} {onOpenFile} {onToast} />
  </div>

  {#if collapsible && onToggleExpand && (isLong || isCollapsed)}
    <button
      type="button"
      class="btn-sec text-xs w-full flex items-center justify-center gap-1.5 py-1.5 mt-auto"
      onclick={onToggleExpand}
    >
      {#if expanded}
        <ChevronUp size={14} /> Свернуть
      {:else}
        <ChevronDown size={14} /> Развернуть целиком
      {/if}
    </button>
  {/if}

  {#if !isCollapsed && message.meta?.images?.length}
    <div class="flex flex-wrap gap-2">
      {#each message.meta.images as img}
        <img src={img.url} alt={img.name} class="max-h-52 rounded-xl border" style="border-color:var(--line)" />
      {/each}
    </div>
  {/if}

  {#if !isCollapsed && stance && (summary || stance.risks?.length)}
    <footer class="text-sm pt-2 border-t flex flex-col gap-1" style="border-color:var(--line)">
      {#if summary}
        <div style="color:var(--soft)">{summary}</div>
      {/if}
      {#if stance.risks?.length}
        {#each stance.risks as risk}
          <div class="flex items-start gap-1.5" style="color:var(--risk-text)">
            <Flag size={14} class="shrink-0 mt-0.5" />
            <span>{t.minorityRisk}: {risk}</span>
          </div>
        {/each}
      {/if}
    </footer>
  {/if}

  {#if !isCollapsed && sources.length}
    <div class="flex flex-wrap items-center gap-1.5 text-xs pt-1">
      <span class="flex items-center gap-1" style="color:var(--soft)"><Globe size={13} /> {t.webSources}:</span>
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

  {#if !isCollapsed && citations.length}
    <div class="text-xs pt-1">
      <button type="button" class="ghost text-xs px-1.5 py-0.5 flex items-center gap-1" onclick={() => (showMemory = !showMemory)}>
        <Brain size={13} /> {t.memorySources}: {citations.length}
        {#if showMemory}<ChevronUp size={12} />{:else}<ChevronDown size={12} />{/if}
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

  {#if !isCollapsed && changes && changes.files?.length}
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
