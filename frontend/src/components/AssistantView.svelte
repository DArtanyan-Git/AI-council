<script lang="ts">
  import { put } from "../lib/api";
  import { onMount } from "svelte";
  import {
    Bot,
    Camera,
    ExternalLink,
    Mic,
    MicOff,
    Monitor,
    Send,
    Shield,
    Users,
    Volume2,
    VolumeX,
  } from "@lucide/svelte";
  import { assistantStore, type SettingsTab } from "../lib/assistantStore.svelte";
  import DayLine from "./DayLine.svelte";
  import MarkdownView from "./MarkdownView.svelte";
  import MsgFoot from "./MsgFoot.svelte";
  import { dayStarts } from "../lib/time";
  import type { Dict } from "../lib/i18n";
  import type { Lang, Room } from "../lib/types";

  interface Props {
    activeRoom: Room;
    lang?: Lang;
    t: Dict;
    onSummonCouncil: () => void;
    onOpenSettings: (tab: SettingsTab) => void;
    onSelectRoom: (roomId: string) => void;
    onToast: (msg: string) => void;
  }

  let { activeRoom, lang = "ru", t, onSummonCouncil, onOpenSettings, onSelectRoom, onToast }: Props = $props();

  let input = $state("");
  let scrollEl: HTMLDivElement | null = null;
  const newDays = $derived(dayStarts(assistantStore.messages));

  const availableSeats = $derived(activeRoom.seats.filter((s) => s.transport !== "mcp"));

  $effect(() => {
    if (!availableSeats.some(s => s.id === assistantStore.seatId)) assistantStore.seatId = availableSeats[0]?.id || "";
  });

  function scrollBottom() {
    requestAnimationFrame(() => {
      if (scrollEl) scrollEl.scrollTop = scrollEl.scrollHeight;
    });
  }

  async function send(overrideText?: string) {
    const text = (overrideText ?? input).trim();
    if (!text || assistantStore.sending) return;
    if (!overrideText) input = "";
    await assistantStore.sendMessage(text, activeRoom.id, lang, {
      onOpenSettings,
      onSelectRoom,
      onSummonCouncil,
      onHideWidget: () => { if (assistantStore.overlayRunning) assistantStore.toggleDesktopOverlay(onToast); },
      onToast,
    });
    scrollBottom();
  }

  function toggleVoice() {
    assistantStore.toggleDictation(
      (txt) => send(txt),
      lang,
      onToast
    );
  }

  $effect(() => {
    assistantStore.messages.length;
    scrollBottom();
  });

  onMount(() => {
    assistantStore.loadHistory().then(scrollBottom);
    assistantStore.refreshOverlayStatus();
    assistantStore.loadCharacter().catch(() => {});
  });
</script>

<div class="flex flex-col h-full min-h-0">
  <header class="flex items-center justify-between gap-2 px-4 py-2.5 border-b flex-wrap shrink-0" style="border-color:var(--line);background:var(--side)">
    <div class="flex items-center gap-2.5 flex-wrap">
      <div class="w-8 h-8 rounded-xl grid place-items-center" style="background:color-mix(in srgb, var(--main) 20%, var(--field));color:var(--main)">
        <Bot size={18} />
      </div>
      <div>
        <div class="font-semibold text-sm flex items-center gap-2" style="font-family:var(--display)">
          <span>{t.ui.youwonAssistant}</span>
          {#if assistantStore.activeSeatInfo?.provider_id}
            <span class="text-[11px] font-normal px-2 py-0.5 rounded-lg" style="background:var(--field);color:var(--soft);font-family:var(--ui)">
              {t.ui.replying} {assistantStore.activeSeatInfo.seat_name} ({assistantStore.activeSeatInfo.model || assistantStore.activeSeatInfo.provider_id})
            </span>
          {/if}
        </div>
        <div class="text-[11px]" style="color:var(--soft)">
          {t.ui.sharedDesktopChatPCControlsReminders}
        </div>
      </div>
    </div>

    <div class="flex items-center gap-2 text-xs flex-wrap">
      {#if assistantStore.overlaySupported}
        <button
          type="button"
          class={assistantStore.overlayRunning ? "btn-risk text-xs inline-flex items-center gap-1" : "btn-main text-xs inline-flex items-center gap-1"}
          onclick={() => assistantStore.toggleDesktopOverlay(onToast)}
          title={t.ui.keepYouWonAboveOtherWindowsEven}
        >
          <Monitor size={14} /> {assistantStore.overlayRunning ? t.ui.hideYouWon : t.ui.showYouWonOnDesktop}
        </button>
      {/if}
      <select
        class="px-2 py-1.5 rounded-lg border"
        style="background:var(--field);border-color:var(--line)"
        bind:value={assistantStore.seatId}
        title={t.ui.baseModelForAICouncilMode}
      >
        {#each availableSeats as s}
          <option value={s.id}>{s.name} ({s.model || s.provider_id})</option>
        {/each}
      </select>

      <select
        class="px-2 py-1.5 rounded-lg border"
        style="background:var(--field);border-color:var(--line)"
        value={assistantStore.permissions.target_mode || "ai_council"}
        onchange={(e) => assistantStore.attach((e.target as HTMLSelectElement).value).then(onToast, (err) => onToast(err.message))}
        title={t.character.target}
      >
        <option value="ai_council">{t.ui.aiCouncilSelectedModel}</option>
        {#each assistantStore.characterInfo?.targets || [] as target (target.id)}<option value={target.id}>{target.name}</option>{/each}
      </select>

      <button
        type="button"
        class="ghost px-2 py-1.5 flex items-center gap-1"
        onclick={() => {
          put("/api/voice/settings", { tts_enabled: !assistantStore.speakAloud }).then(v => { assistantStore.speakAloud = v.tts_enabled; }).catch(e => onToast(e.message));
        }}
        title={assistantStore.speakAloud ? t.ui.voiceRepliesOn : t.ui.voiceRepliesOff}
      >
        {#if assistantStore.speakAloud}<Volume2 size={15} />{:else}<VolumeX size={15} />{/if}
      </button>

      <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={() => onOpenSettings("security")}>
        <Shield size={14} /> {t.ui.pcPermissions}
      </button>
      <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={() => onOpenSettings("character")}>
        <Bot size={14} /> {t.character.tab}
      </button>
    </div>
  </header>

  <div class="flex-1 min-h-0 overflow-y-auto px-4 py-4" bind:this={scrollEl}>
    <div class="max-w-3xl mx-auto flex flex-col gap-3">
      {#if assistantStore.rollingSummary}
        <details class="p-3 rounded-xl border text-xs" style="background:var(--field);border-color:var(--line);color:var(--soft)">
          <summary class="cursor-pointer font-medium">{t.ui.summaryOfEarlierRequestsSavesTokens}</summary>
          <pre class="mt-2 whitespace-pre-wrap font-sans">{assistantStore.rollingSummary}</pre>
        </details>
      {/if}

      {#if !assistantStore.messages.length}
        <div class="p-6 rounded-2xl border flex flex-col gap-3 text-sm" style="background:var(--card);border-color:var(--line)">
          <div class="font-semibold">{t.ui.hiIMYouWonYourDesktop}</div>
          <p class="text-xs" style="color:var(--soft)">
            {t.ui.thisChatAndTheDesktopAssistant}
          </p>
          <div class="flex flex-wrap gap-2 text-xs">
            <button type="button" class="btn-sec flex items-center gap-1.5" onclick={() => send("Открой YouTube")}>
              <ExternalLink size={13} /> {t.ui.openYouTube}
            </button>
            <button type="button" class="btn-sec flex items-center gap-1.5" onclick={() => send("Какие окна открыты?")}>
              <Monitor size={13} /> {t.ui.whichWindowsAreOpen}
            </button>
            <button type="button" class="btn-sec flex items-center gap-1.5" onclick={() => send("Сделай скриншот")}>
              <Camera size={13} /> {t.ui.takeAScreenshot}
            </button>
            <button type="button" class="btn-sec flex items-center gap-1.5" onclick={onSummonCouncil}>
              <Users size={13} /> {t.ui.goToCouncil}
            </button>
          </div>
        </div>
      {/if}

      {#each assistantStore.messages as m (m.id)}
        {#if newDays.has(m.id)}<DayLine iso={m.created_at} {t} />{/if}
        <div class="msg max-w-[88%]" style:align-self={m.sender === "user" ? "flex-end" : "flex-start"}>
        <div
          class="p-3.5 rounded-2xl border text-sm"
          style:background={m.sender === "user" ? "var(--active)" : "var(--card)"}
          style="border-color:var(--line)"
        >
          {#if m.sender !== "user"}
            <div class="text-xs font-semibold mb-1" style="color:var(--main)">{m.sender_label || t.ui.youwon}</div>
          {/if}
          <MarkdownView content={m.content} roomId={assistantStore.room?.id || activeRoom.id} {onToast} />
          {#if m.meta?.images?.length}
            <div class="mt-2 flex flex-wrap gap-2">
              {#each m.meta.images as img}
                <img src={img.url} alt={img.name} class="max-h-60 rounded-xl border" style="border-color:var(--line)" />
              {/each}
            </div>
          {/if}
        </div>
        <MsgFoot iso={m.created_at} text={m.content} {t} end={m.sender === "user"} {onToast} />
        </div>
      {/each}

      {#if assistantStore.sending}
        <div class="text-xs px-3 py-2 rounded-xl self-start" style="background:var(--card);color:var(--soft)">
          {t.ui.youwonIsThinking}
        </div>
      {/if}
    </div>
  </div>

  <form
    class="p-3 border-t shrink-0 max-w-3xl w-full mx-auto flex items-end gap-2"
    style="border-color:var(--line)"
    onsubmit={(e) => { e.preventDefault(); send(); }}
  >
    <button
      type="button"
      class="ghost p-2.5 rounded-xl"
      style:background={assistantStore.recording ? "var(--main)" : undefined}
      style:color={assistantStore.recording ? "var(--on-main)" : undefined}
      onclick={toggleVoice}
      title={t.ui.dictateWithWhisperOrYourBrowser}
    >
      {#if assistantStore.recording}<MicOff size={18} />{:else}<Mic size={18} />{/if}
    </button>
    <textarea
      rows="1"
      class="flex-1 px-3.5 py-2.5 rounded-2xl border text-sm resize-none"
      style="background:var(--field);border-color:var(--line)"
      bind:value={input}
      placeholder={t.ui.askYouWonAQuestionOrSet}
      onkeydown={(e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          send();
        }
      }}
    ></textarea>
    <button type="submit" class="btn-main text-sm flex items-center gap-1.5 py-2.5" disabled={assistantStore.sending || !input.trim()}>
      <Send size={15} /> {t.send}
    </button>
  </form>
</div>
