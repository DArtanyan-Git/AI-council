<script lang="ts">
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
  import { get, post, put } from "../lib/api";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Message, Room } from "../lib/types";

  interface Props {
    activeRoom: Room;
    t: Dict;
    onSummonCouncil: () => void;
    onOpenSettings: (tab: "connections" | "memory" | "voice" | "remote" | "security" | "doctor" | "help") => void;
    onSelectRoom: (roomId: string) => void;
    onToast: (msg: string) => void;
  }

  let { activeRoom, t, onSummonCouncil, onOpenSettings, onSelectRoom, onToast }: Props = $props();

  let assistantRoom = $state<Room | null>(null);
  let history = $state<Message[]>([]);
  let rollingSummary = $state("");
  let perms = $state<any>({ open_links_apps: true, read_screen: false, input_control: false, app_control: true, target_mode: "ai_council" });
  let seatId = $state("");
  let input = $state("");
  let sending = $state(false);
  let speakReplies = $state(true);
  let recording = $state(false);
  let speechRec: any = null;
  let scrollEl: HTMLDivElement | null = null;
  let overlayRunning = $state(false);
  let overlaySupported = $state(false);

  async function refreshOverlay() {
    try {
      const st = await get("/api/assistant/overlay/status");
      overlayRunning = !!st.running;
      overlaySupported = !!st.supported;
    } catch {
      /* ignore */
    }
  }

  async function toggleDesktopOverlay() {
    try {
      const res = await post(overlayRunning ? "/api/assistant/overlay/stop" : "/api/assistant/overlay/start", {});
      overlayRunning = !!res.running;
      onToast(overlayRunning ? "3D Ювон закреплён на рабочем столе поверх всех окон" : "Экранный виджет Ювона закрыт");
    } catch (err: any) {
      onToast(err?.message || "Не удалось переключить виджет");
    }
  }

  const availableSeats = $derived((assistantRoom || activeRoom).seats.filter((s) => s.transport !== "mcp"));

  async function loadHistory() {
    try {
      const res = await get("/api/assistant/history");
      assistantRoom = res.room;
      history = res.messages || [];
      rollingSummary = res.rolling_summary || "";
      if (res.permissions) perms = res.permissions;
      if (!seatId && availableSeats.length) seatId = availableSeats[0].id;
      scrollBottom();
    } catch (err: any) {
      onToast(err?.message || "Не удалось загрузить историю помощника");
    }
  }

  function scrollBottom() {
    setTimeout(() => {
      if (scrollEl) scrollEl.scrollTop = scrollEl.scrollHeight;
    }, 30);
  }

  function speakText(text: string) {
    if (!speakReplies || typeof window === "undefined" || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const clean = text.slice(0, 700);
    if (!clean) return;
    const ut = new SpeechSynthesisUtterance(clean);
    ut.lang = "ru-RU";
    window.speechSynthesis.speak(ut);
  }

  function stopSpeaking() {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }

  async function updateTargetMode(target_mode: string) {
    try {
      const res = await put("/api/assistant/permissions", { target_mode });
      perms = res.permissions;
      onToast(`Режим помощника: ${target_mode === "ai_council" ? "AI Council" : target_mode}`);
    } catch (err: any) {
      onToast(err?.message || "Не удалось сменить режим");
    }
  }

  async function send(presetText?: string) {
    const text = (presetText ?? input).trim();
    if (!text || sending) return;
    if (!presetText) input = "";
    sending = true;

    // Optimistic local bubble
    const tempId = Date.now();
    history = [
      ...history,
      {
        id: tempId,
        room_id: assistantRoom?.id || activeRoom.id,
        sender: "user",
        sender_label: "Вы",
        sender_type: "user",
        via: "assistant",
        content: text,
        round_num: 0,
        is_error: false,
        meta: {},
        created_at: new Date().toISOString(),
      },
    ];
    scrollBottom();

    try {
      const res = await post("/api/assistant/chat", {
        room_id: activeRoom.id,
        seat_id: seatId,
        message: text,
      });

      if (res.command === "stop_speaking") {
        stopSpeaking();
        onToast("Озвучка остановлена (0 токенов)");
      } else if (res.command === "summon_council") {
        onSummonCouncil();
      } else if (res.reply) {
        if (res.message) {
          history = [...history, res.message];
        } else {
          history = [
            ...history,
            {
              id: tempId + 1,
              room_id: assistantRoom?.id || activeRoom.id,
              sender: res.seat_id || "assistant",
              sender_label: res.seat_name || "Ювон",
              sender_type: "seat",
              via: "assistant",
              content: res.reply,
              round_num: 0,
              is_error: false,
              meta: {},
              created_at: new Date().toISOString(),
            },
          ];
        }
        speakText(res.speech || res.reply);
        for (const act of res.actions || []) {
          if (act.action === "open_settings" && act.tab) onOpenSettings(act.tab);
          if ((act.action === "create_council" || act.action === "send_to_council") && act.room_id) {
            onSelectRoom(act.room_id);
          }
        }
      }
      scrollBottom();
    } catch (err: any) {
      onToast(err?.message || "Ошибка ответа помощника");
    } finally {
      sending = false;
    }
  }

  function toggleVoice() {
    if (recording) {
      recording = false;
      speechRec?.stop();
      return;
    }
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      onToast("Голосовой ввод браузера недоступен — настройте локальный Whisper в Настройках → Голос");
      return;
    }
    speechRec = new SR();
    speechRec.lang = "ru-RU";
    speechRec.interimResults = false;
    speechRec.onresult = (ev: any) => {
      const text = ev.results?.[0]?.[0]?.transcript || "";
      if (text) send(text);
    };
    speechRec.onend = () => (recording = false);
    speechRec.onerror = () => (recording = false);
    recording = true;
    speechRec.start();
  }

  onMount(() => {
    loadHistory();
    refreshOverlay();
  });
</script>

<div class="flex flex-col h-full min-h-0">
  <header class="flex items-center justify-between gap-2 px-4 py-2.5 border-b flex-wrap shrink-0" style="border-color:var(--line);background:var(--side)">
    <div class="flex items-center gap-2.5 flex-wrap">
      <div class="w-8 h-8 rounded-xl grid place-items-center" style="background:color-mix(in srgb, var(--main) 20%, var(--field));color:var(--main)">
        <Bot size={18} />
      </div>
      <div>
        <div class="font-semibold text-sm" style="font-family:var(--display)">Помощник Ювон</div>
        <div class="text-[11px]" style="color:var(--soft)">
          Единый чат со сжатием контекста · управление ПК, напоминания и запуск совета
        </div>
      </div>
    </div>

    <div class="flex items-center gap-2 text-xs flex-wrap">
      {#if overlaySupported}
        <button
          type="button"
          class={overlayRunning ? "btn-risk text-xs inline-flex items-center gap-1" : "btn-main text-xs inline-flex items-center gap-1"}
          onclick={toggleDesktopOverlay}
          title="3D экранный помощник Ювон поверх всех окон Windows (остаётся на экране при свёрнутом приложении)"
        >
          <Monitor size={14} /> {overlayRunning ? "Снять 3D виджет" : "3D виджет поверх окон"}
        </button>
      {/if}
      <select
        class="px-2 py-1.5 rounded-lg border"
        style="background:var(--field);border-color:var(--line)"
        title="Модель для ответов помощника"
        bind:value={seatId}
      >
        {#each availableSeats as s}
          <option value={s.id}>{s.name} ({s.model || s.app})</option>
        {/each}
      </select>

      <select
        class="px-2 py-1.5 rounded-lg border"
        style="background:var(--field);border-color:var(--line)"
        title="Режим работы помощника"
        value={perms.target_mode || "ai_council"}
        onchange={(e) => updateTargetMode((e.target as HTMLSelectElement).value)}
      >
        <option value="ai_council">Режим: AI Council</option>
        <option value="antigravity">Надстройка: Antigravity</option>
        <option value="codex">Надстройка: Codex</option>
        <option value="claude">Надстройка: Claude Code</option>
      </select>

      <button
        type="button"
        class="ghost p-1.5"
        title={speakReplies ? "Выключить озвучку" : "Включить озвучку"}
        onclick={() => { speakReplies = !speakReplies; if (!speakReplies) stopSpeaking(); }}
      >
        {#if speakReplies}<Volume2 size={16} />{:else}<VolumeX size={16} />{/if}
      </button>

      <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={() => onOpenSettings("security")}>
        <Shield size={14} /> Разрешения ПК
      </button>
    </div>
  </header>

  {#if rollingSummary}
    <div class="px-4 py-1.5 text-[11px] border-b truncate shrink-0" style="background:var(--field);border-color:var(--line);color:var(--soft)">
      Сжатая память прошлых дел активна (экономия токенов)
    </div>
  {/if}

  <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-3 max-w-4xl w-full mx-auto" bind:this={scrollEl}>
    {#if !history.length}
      <div class="p-6 rounded-2xl border flex flex-col gap-3 text-sm" style="background:var(--card);border-color:var(--line)">
        <div class="font-semibold">Привет! Я Ювон — ваш постоянный помощник.</div>
        <p class="text-xs" style="color:var(--soft)">
          История этого чата сохраняется и автоматически сжимается, чтобы не тратить лишние токены. Можно просить открыть сайты и программы, сделать скриншот, запомнить правило, поставить напоминание или созвать совет.
        </p>
        <div class="flex flex-wrap gap-2 text-xs">
          <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={() => send("Открой YouTube")}>
            <ExternalLink size={13} /> Открой YouTube
          </button>
          <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={() => send("Какие окна открыты?")}>
            <Monitor size={13} /> Какие окна открыты?
          </button>
          <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={() => send("Сделай скриншот")}>
            <Camera size={13} /> Сделай скриншот
          </button>
          <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={onSummonCouncil}>
            <Users size={13} /> Перейти в совет
          </button>
        </div>
      </div>
    {/if}

    {#each history.filter((m) => m.sender !== "system") as item (item.id)}
      <div
        class="p-3.5 rounded-2xl text-sm max-w-[85%] border flex flex-col gap-2"
        style:align-self={item.sender === "user" ? "flex-end" : "flex-start"}
        style:background={item.sender === "user" ? "var(--active)" : "var(--card)"}
        style="border-color:var(--line)"
      >
        <MarkdownView content={item.content} roomId={assistantRoom?.id || activeRoom.id} {onToast} />
        {#if item.meta?.images?.length}
          <div class="flex flex-wrap gap-2">
            {#each item.meta.images as img}
              <img src={img.url} alt={img.name} class="max-h-56 rounded-xl border" style="border-color:var(--line)" />
            {/each}
          </div>
        {/if}
      </div>
    {/each}
  </div>

  <form
    class="flex items-center gap-2 p-3 border-t shrink-0 max-w-4xl w-full mx-auto"
    style="border-color:var(--line)"
    onsubmit={(e) => { e.preventDefault(); send(); }}
  >
    <button
      type="button"
      class="ghost p-2 rounded-xl"
      style:background={recording ? "var(--main)" : undefined}
      style:color={recording ? "var(--on-main)" : undefined}
      title={recording ? "Остановить запись" : "Сказать голосом"}
      onclick={toggleVoice}
    >
      {#if recording}<MicOff size={18} />{:else}<Mic size={18} />{/if}
    </button>
    <input
      class="flex-1 px-3 py-2.5 rounded-xl border text-sm"
      style="background:var(--field);border-color:var(--line)"
      bind:value={input}
      placeholder="Напишите просьбу, «открой YouTube», «напомни завтра…» или вопрос по AI Council…"
    />
    <button type="submit" class="btn-main text-xs flex items-center gap-1.5 py-2.5 px-4" disabled={sending || !input.trim()}>
      <Send size={15} /> {sending ? "…" : t.send}
    </button>
  </form>
</div>
