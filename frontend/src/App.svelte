<script lang="ts">
  import { onMount, onDestroy } from "svelte";
  import { connectWs, del, get, patch, post, put } from "./lib/api";
  import { detectOsLang, STRINGS } from "./lib/i18n";
  import type {
    ApprovalCard,
    DiscussionProfile,
    FeedView,
    Lang,
    LiveSeatState,
    Message,
    Room,
    Theme,
  } from "./lib/types";
  import CouncilHall from "./components/CouncilHall.svelte";
  import MessageCard from "./components/MessageCard.svelte";
  import VerdictCard from "./components/VerdictCard.svelte";
  import TimelineRail, { type TimelineMark } from "./components/TimelineRail.svelte";
  import RoomDrawer from "./components/RoomDrawer.svelte";
  import WorkMode from "./components/WorkMode.svelte";
  import SettingsModal from "./components/SettingsModal.svelte";
  import WizardModal from "./components/WizardModal.svelte";
  import CommandPalette from "./components/CommandPalette.svelte";
  import AssistantModal from "./components/AssistantModal.svelte";
  import MarkdownView from "./components/MarkdownView.svelte";

  // Global UI state
  let theme = $state<Theme>("dark");
  let lang = $state<Lang>(detectOsLang());
  let hallCompact = $state(false);
  let feedView = $state<FeedView>("columns");
  let sidePinned = $state(typeof window !== "undefined" ? window.innerWidth >= 1100 : true);
  let sidePeek = $state(false);
  let peekTimer: number | null = null;

  // App modes & overlays
  let mode = $state<"council" | "work">("council");
  let workInitialTab = $state<"chat" | "files" | "changes" | "terminal" | "tasks" | "preview">("tasks");
  let workInitialFile = $state("");
  let showDrawer = $state(false);
  let settingsTab = $state<"connections" | "memory" | "voice" | "remote" | "security" | "doctor" | "help" | null>(null);
  let showWizard = $state(false);
  let showPalette = $state(false);
  let showAssistant = $state(false);

  // Data
  let rooms = $state<Room[]>([]);
  let activeRoom = $state<Room | null>(null);
  let messages = $state<Message[]>([]);
  let busy = $state(false);
  let approvals = $state<ApprovalCard[]>([]);
  let agentsStatus = $state<any>(null);
  let allModels = $state<any[]>([]);
  let wsConnected = $state(false);
  let portraits = $state<Record<string, string>>({});

  // Live hall + streaming state
  let liveSeats = $state<Record<string, LiveSeatState>>({});
  let hallStep = $state<"idle" | "run" | "split" | "agree" | "merge" | "verdict">("idle");
  let handoff = $state<[string, string] | null>(null);

  // Composer & Voice
  let draft = $state("");
  let attachments = $state<{ name: string; path: string; url: string }[]>([]);
  let composerFocused = $state(false);
  let recording = $state(false);
  let mediaRecorder: MediaRecorder | null = null;
  let audioChunks: Blob[] = [];
  let speechRec: any = null;
  let mentionPrefix = $state("");
  let feedWrapEl: HTMLDivElement | null = null;
  let activeMarkId = $state("");

  // Toast
  let toastText = $state("");
  let toastTimer: number | null = null;

  const t = $derived(STRINGS[lang]);

  function toast(msg: string) {
    toastText = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => (toastText = ""), 3400);
  }

  function freshSeatState(): LiveSeatState {
    return { status: "idle", tool: "", detail: "", verdict: "", progress: 0, placed: false, streamText: "", tools: [] };
  }

  function resetLiveSeats(room: Room | null) {
    const map: Record<string, LiveSeatState> = {};
    for (const s of room?.seats || []) {
      map[s.id] = freshSeatState();
    }
    liveSeats = map;
  }

  async function saveUiPrefs(partial: Record<string, unknown>) {
    try {
      await put("/api/ui/prefs", partial);
    } catch {
      /* non-fatal */
    }
  }

  function applyTheme(next: Theme, persist = true) {
    theme = next;
    document.documentElement.dataset.theme = next;
    if (persist) saveUiPrefs({ theme: next });
  }

  function applyLang(next: Lang, persist = true) {
    lang = next;
    document.documentElement.lang = next;
    if (persist) saveUiPrefs({ lang: next });
  }

  async function loadRoom(roomId: string) {
    const res = await get(`/api/rooms/${roomId}`);
    activeRoom = res.room;
    messages = res.messages || [];
    busy = !!res.busy;
    approvals = res.approvals || [];
    resetLiveSeats(res.room);
    syncHallFromHistory(res.room, messages);
  }

  function syncHallFromHistory(room: Room, msgs: Message[]) {
    if (room.summary_digest) {
      hallStep = "verdict";
      return;
    }
    const cur = room.current_round || 0;
    if (cur === 0) {
      hallStep = "idle";
      return;
    }
    const roundMsgs = msgs.filter((m) => m.sender_type === "seat" && m.round_num === cur && !m.is_error);
    const nextMap: Record<string, LiveSeatState> = {};
    for (const s of room.seats) {
      const m = [...roundMsgs].reverse().find((x) => x.sender === s.id);
      const st = m?.stance || m?.meta?.stance;
      nextMap[s.id] = {
        ...freshSeatState(),
        status: s.paused_reason ? "quota" : m ? (m.is_pass || m.meta?.is_pass ? "pass" : "done") : "idle",
        verdict: st?.verdict || "",
        placed: Boolean(m),
        progress: m ? 1 : 0,
      };
    }
    liveSeats = nextMap;
    hallStep = room.round_status === "consensus_reached" ? "agree" : roundMsgs.length ? "split" : "idle";
  }

  async function refreshAll() {
    const [rData, aData, mData] = await Promise.all([
      get("/api/rooms"),
      get("/api/agents/status"),
      get("/api/models").catch(() => ({ models: [] })),
    ]);
    rooms = rData.rooms || [];
    agentsStatus = aData;
    allModels = mData.models || [];
    const targetId = activeRoom?.id && rooms.some((r) => r.id === activeRoom!.id) ? activeRoom.id : rData.active_room_id;
    if (targetId) {
      await loadRoom(targetId);
    }
  }

  function handleWsEvent(ev: any) {
    if (!ev || !activeRoom) return;
    if (ev.type === "rooms_updated") {
      get("/api/rooms").then((r) => (rooms = r.rooms || []));
      return;
    }
    if (ev.type === "telegram_pair_requested") {
      toast(`Telegram: запрос подключения от ${ev.label || "устройства"} (код ${ev.code}). Подтвердите в Настройки → Телефон и Telegram.`);
      return;
    }
    if (ev.type === "reminder_due" && ev.reminder) {
      toast(`⏰ Напоминание: ${ev.reminder.title}`);
      return;
    }
    if (ev.type === "memory_captured") {
      const parts: string[] = [];
      if (ev.preferences?.length) parts.push(`запомнил (${ev.preferences.length})`);
      if (ev.reminders?.length) parts.push(`напоминание: «${ev.reminders[0].title}»`);
      if (parts.length) toast(`🧠 ${parts.join(", ")}`);
      return;
    }
    if (ev.room_id && ev.room_id !== activeRoom.id) return;

    if (ev.type === "room_updated" || ev.type === "round_state") {
      if (ev.room) activeRoom = ev.room;
    } else if (ev.type === "room_cleared") {
      if (ev.room) activeRoom = ev.room;
      messages = [];
      resetLiveSeats(activeRoom);
      hallStep = "idle";
    } else if (ev.type === "round_started") {
      busy = true;
      hallStep = "run";
      handoff = null;
      const next = { ...liveSeats };
      for (const sid of ev.seats || []) {
        next[sid] = { ...freshSeatState(), status: "thinking" };
      }
      liveSeats = next;
    } else if (ev.type === "agent_status") {
      const sid = ev.seat_id;
      if (sid === "all") return;
      const cur = liveSeats[sid] || freshSeatState();
      if (ev.status === "thinking") {
        let mapped: LiveSeatState["status"] = "thinking";
        let tool: LiveSeatState["tool"] = "";
        if (ev.phase === "reading_file") {
          mapped = "reading";
          tool = "file";
        } else if (ev.phase === "searching_web" || ev.phase === "searching_memory") {
          mapped = "reading";
          tool = "web";
        } else if (ev.phase === "running_tool") {
          mapped = "reading";
          tool = "code";
        } else if (ev.phase === "drafting") {
          mapped = "speaking";
        } else if (ev.phase === "paused_quota") {
          mapped = "quota";
        }
        liveSeats = { ...liveSeats, [sid]: { ...cur, status: mapped, tool, detail: ev.detail || "" } };
      } else if (ev.status === "done" || ev.status === "error") {
        liveSeats = { ...liveSeats, [sid]: { ...cur, status: "done", progress: 1, placed: true } };
      }
    } else if (ev.type === "text_delta") {
      const sid = ev.seat_id;
      const cur = liveSeats[sid] || freshSeatState();
      const nextText = cur.streamText + (ev.text || "");
      liveSeats = {
        ...liveSeats,
        [sid]: { ...cur, status: "speaking", streamText: nextText, progress: Math.min(0.95, nextText.length / 900) },
      };
    } else if (ev.type === "tool_event") {
      const sid = ev.seat_id;
      const cur = liveSeats[sid] || freshSeatState();
      liveSeats = { ...liveSeats, [sid]: { ...cur, tools: [...cur.tools.slice(-8), ev.tool] } };
    } else if (ev.type === "message_created" && ev.message) {
      const msg: Message = ev.message;
      if (!messages.some((m) => m.id === msg.id)) {
        messages = [...messages, msg];
      }
      if (msg.sender_type === "seat") {
        const st = msg.stance || msg.meta?.stance;
        liveSeats = {
          ...liveSeats,
          [msg.sender]: {
            ...freshSeatState(),
            status: msg.is_pass || msg.meta?.is_pass ? "pass" : "done",
            verdict: st?.verdict || "",
            progress: 1,
            placed: true,
          },
        };
      }
      scrollToBottom();
    } else if (ev.type === "consensus_reached") {
      hallStep = "agree";
      toast(t.consensusReached);
    } else if (ev.type === "budget_exceeded") {
      toast(ev.message || "Превышен бюджет комнаты");
    } else if (ev.type === "room_idle") {
      busy = false;
      if (activeRoom) syncHallFromHistory(activeRoom, messages);
    } else if (ev.type === "approval_requested" && ev.approval) {
      approvals = [...approvals.filter((a) => a.id !== ev.approval.id), ev.approval];
    } else if (ev.type === "approval_closed") {
      approvals = approvals.filter((a) => a.id !== ev.id);
    }
  }

  function scrollToBottom() {
    requestAnimationFrame(() => {
      if (feedWrapEl) feedWrapEl.scrollTop = feedWrapEl.scrollHeight;
    });
  }

  // Group messages into clean visual blocks (user asks + round groups)
  interface FeedBlock {
    id: string;
    kind: "ask" | "round" | "system";
    roundNum: number;
    title: string;
    note: string;
    messages: Message[];
  }

  function tallyStances(msgs: Message[]): string {
    const verdicts = msgs.map((m) => m.stance?.verdict || m.meta?.stance?.verdict || (m.is_pass ? "agree" : "")).filter(Boolean);
    const n = (v: string) => verdicts.filter((x) => x === v).length;
    const parts = [
      n("propose") ? `${n("propose")} предл.` : "",
      n("agree") ? `${n("agree")} за` : "",
      n("partial") ? `${n("partial")} с риском` : "",
      n("disagree") ? `${n("disagree")} против` : "",
    ].filter(Boolean);
    return parts.join(", ");
  }

  const feedBlocks = $derived.by((): FeedBlock[] => {
    const out: FeedBlock[] = [];
    let currentRoundBlock: FeedBlock | null = null;
    for (const m of messages) {
      if (m.sender === "user") {
        currentRoundBlock = null;
        out.push({
          id: `ask-${m.id}`,
          kind: "ask",
          roundNum: m.round_num,
          title: m.content.slice(0, 48) + (m.content.length > 48 ? "…" : ""),
          note: "",
          messages: [m],
        });
      } else if (m.sender === "system") {
        currentRoundBlock = null;
        out.push({ id: `sys-${m.id}`, kind: "system", roundNum: m.round_num, title: "AI Council", note: "", messages: [m] });
      } else {
        if (!currentRoundBlock || currentRoundBlock.roundNum !== m.round_num) {
          currentRoundBlock = {
            id: `round-${m.round_num}-${m.id}`,
            kind: "round",
            roundNum: m.round_num,
            title: `${t.roundLabel} ${m.round_num}`,
            note: "",
            messages: [],
          };
          out.push(currentRoundBlock);
        }
        currentRoundBlock.messages.push(m);
      }
    }
    for (const b of out) {
      if (b.kind === "round") b.note = tallyStances(b.messages);
    }
    return out;
  });

  const timelineMarks = $derived.by((): TimelineMark[] => {
    const marks: TimelineMark[] = feedBlocks
      .filter((b) => b.kind !== "system")
      .map((b) => ({ id: b.id, kind: b.kind === "ask" ? "ask" : "round", title: b.title, note: b.note }));
    if (activeRoom?.summary_digest) {
      marks.push({ id: "verdict-card", kind: "verdict", title: t.verdictTitle, note: "Итог" });
    }
    return marks;
  });

  const activeStreamingSeats = $derived.by(() => {
    if (!activeRoom || !busy) return [];
    return activeRoom.seats.filter((s) => {
      const st = liveSeats[s.id];
      return st && ["reading", "thinking", "speaking"].includes(st.status);
    });
  });

  const roomStats = $derived.by(() => {
    let totalIn = 0, cacheRead = 0;
    for (const m of messages) {
      const u = m.meta?.usage;
      if (u) {
        totalIn += (u.input_tokens || 0) + (u.cache_read_tokens || 0);
        cacheRead += u.cache_read_tokens || 0;
      }
    }
    const cachePct = totalIn ? Math.round((cacheRead / totalIn) * 100) : 0;
    return { cachePct, spent: activeRoom?.budget_spent_usd || 0 };
  });

  // Contextual single primary action button (SPEC §10.1)
  const primaryAction = $derived.by(() => {
    if (!activeRoom) return { label: t.startRound1, fn: () => {} };
    if (busy) return { label: t.stop, fn: stopRoom };
    if (activeRoom.round_status === "interrupted") return { label: t.resumeRound, fn: resumeInterrupted };
    if (draft.trim() || attachments.length) {
      return {
        label: activeRoom.current_round === 0 ? t.startRound1 : t.send,
        fn: () => sendComposer("round"),
      };
    }
    if (activeRoom.round_status === "consensus_reached" && !activeRoom.summary_digest) {
      return { label: t.synthesizeVerdict, fn: synthesizeVerdict };
    }
    if (activeRoom.current_round === 0) return { label: t.startRound1, fn: () => sendComposer("round") };
    return { label: t.nextRound, fn: runNextRound };
  });

  async function sendComposer(sendMode: "smart" | "round" = "smart") {
    if (!activeRoom) return;
    const text = draft.trim();
    if (!text && !attachments.length) return;
    const reqId = crypto.randomUUID();
    const imgs = [...attachments];
    draft = "";
    attachments = [];
    try {
      await post(`/api/rooms/${activeRoom.id}/messages`, {
        content: text,
        mode: sendMode,
        attachments: imgs,
        client_request_id: reqId,
      });
    } catch (err: any) {
      draft = text;
      attachments = imgs;
      toast(err?.message || "Ошибка отправки");
    }
  }

  async function runNextRound() {
    if (!activeRoom) return;
    try {
      await post(`/api/rooms/${activeRoom.id}/next-round`, {
        comment: draft.trim(),
        attachments,
        client_request_id: crypto.randomUUID(),
      });
      draft = "";
      attachments = [];
    } catch (err: any) {
      toast(err?.message || "Не удалось запустить раунд");
    }
  }

  async function stopRoom() {
    if (!activeRoom) return;
    await post(`/api/rooms/${activeRoom.id}/cancel`);
    busy = false;
  }

  async function resumeInterrupted() {
    if (!activeRoom) return;
    try {
      await post(`/api/rooms/${activeRoom.id}/resume-round`);
      busy = true;
    } catch (err: any) {
      toast(err?.message || "Не удалось продолжить раунд");
    }
  }

  async function synthesizeVerdict() {
    if (!activeRoom) return;
    busy = true;
    hallStep = "merge";
    try {
      const seatId = activeRoom.summary_seat_id || activeRoom.seats[0]?.id;
      await post(`/api/rooms/${activeRoom.id}/verdict`, { seat_id: seatId });
      await loadRoom(activeRoom.id);
      hallStep = "verdict";
      toast("Итоговый вердикт готов");
    } catch (err: any) {
      toast(err?.message || "Ошибка синтеза вердикта");
    } finally {
      busy = false;
    }
  }

  async function createNewRoom() {
    const title = window.prompt("Название нового совета:", "Новая дискуссия");
    if (title === null) return;
    const res = await post("/api/rooms", { title: title.trim() || "Новая дискуссия" });
    await refreshAll();
    await loadRoom(res.room.id);
    mode = "council";
  }

  async function deleteRoom(rid: string) {
    if (!window.confirm("Удалить эту комнату?")) return;
    await del(`/api/rooms/${rid}`);
    await refreshAll();
  }

  async function renameSeatInline(seatId: string, name: string) {
    if (!activeRoom) return;
    try {
      const res = await patch(`/api/rooms/${activeRoom.id}/seats/${seatId}`, { name });
      activeRoom = res.room;
    } catch (err: any) {
      toast(err?.message || "Не удалось переименовать");
    }
  }

  async function answerApproval(cardId: string, verdict: "once" | "turn" | "deny") {
    if (!activeRoom) return;
    await post(`/api/rooms/${activeRoom.id}/approvals/${cardId}`, { verdict });
    approvals = approvals.filter((a) => a.id !== cardId);
  }

  async function handlePaste(e: ClipboardEvent) {
    if (!activeRoom) return;
    const items = e.clipboardData?.items || [];
    for (const it of items) {
      if (it.type.startsWith("image/")) {
        e.preventDefault();
        const file = it.getAsFile();
        if (!file) continue;
        await uploadImageFile(file);
      }
    }
  }

  async function uploadImageFile(file: File) {
    if (!activeRoom) return;
    const dataUrl = await new Promise<string>((resolve) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result || ""));
      r.readAsDataURL(file);
    });
    try {
      const res = await post(`/api/rooms/${activeRoom.id}/upload-image`, { filename: file.name || "shot.png", data_url: dataUrl });
      attachments = [...attachments, { name: res.name, path: res.path, url: res.url }];
    } catch (err: any) {
      toast(err?.message || "Ошибка загрузки изображения");
    }
  }

  // Dictation: tries backend Whisper (local or cloud), falls back cleanly to browser Web Speech API
  async function toggleDictation() {
    if (recording) {
      recording = false;
      mediaRecorder?.stop();
      speechRec?.stop();
      return;
    }
    const vs = await get("/api/voice/status").catch(() => null);
    const useBackend = vs && (vs.local_ready || vs.cloud_ready?.groq || vs.cloud_ready?.openai) && vs.engine !== "browser";

    if (useBackend && navigator.mediaDevices?.getUserMedia) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        audioChunks = [];
        mediaRecorder = new MediaRecorder(stream);
        mediaRecorder.ondataavailable = (ev) => ev.data.size && audioChunks.push(ev.data);
        mediaRecorder.onstop = async () => {
          stream.getTracks().forEach((tr) => tr.stop());
          const blob = new Blob(audioChunks, { type: "audio/webm" });
          const b64 = await new Promise<string>((resolve) => {
            const r = new FileReader();
            r.onload = () => resolve(String(r.result || ""));
            r.readAsDataURL(blob);
          });
          try {
            const res = await post("/api/voice/transcribe", { audio_b64: b64, filename: "dictation.webm" });
            let txt = res.text || "";
            if (txt && vs?.polish_enabled) {
              const p = await post("/api/voice/polish", { text: txt });
              txt = p.polished || txt;
            }
            if (txt) draft = draft ? `${draft} ${txt}` : txt;
          } catch (err: any) {
            toast(err?.message || "Ошибка распознавания");
          }
        };
        mediaRecorder.start();
        recording = true;
        return;
      } catch {
        /* fallback to browser speech */
      }
    }

    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      toast("Диктовка недоступна: подключите whisper.cpp или ключ Groq/OpenAI в Настройках → Голос.");
      return;
    }
    speechRec = new SR();
    speechRec.lang = lang === "ru" ? "ru-RU" : "en-US";
    speechRec.interimResults = false;
    speechRec.onresult = async (ev: any) => {
      const raw = ev.results?.[0]?.[0]?.transcript || "";
      if (!raw) return;
      const p = await post("/api/voice/polish", { text: raw }).catch(() => ({ polished: raw }));
      draft = draft ? `${draft} ${p.polished}` : p.polished;
    };
    speechRec.onend = () => (recording = false);
    speechRec.onerror = () => {
      recording = false;
      toast("Не удалось запустить микрофон в браузере");
    };
    recording = true;
    speechRec.start();
  }

  async function polishDraft() {
    if (!draft.trim()) return;
    const res = await post("/api/voice/polish", { text: draft });
    draft = res.polished || draft;
  }

  function updateMentionHint() {
    const m = draft.match(/@([^\s@]*)$/);
    mentionPrefix = m ? m[1].toLowerCase() : "";
  }

  const mentionCandidates = $derived.by(() => {
    if (!activeRoom || !draft.match(/@([^\s@]*)$/)) return [];
    return activeRoom.seats.filter((s) => s.name.toLowerCase().includes(mentionPrefix) || s.mention_handle.toLowerCase().includes(mentionPrefix));
  });

  function applyMention(handle: string) {
    draft = draft.replace(/@([^\s@]*)$/, `${handle} `);
    mentionPrefix = "";
  }

  function openWork(tab: typeof workInitialTab = "tasks", file = "") {
    workInitialTab = tab;
    workInitialFile = file;
    mode = "work";
  }

  async function launchWorkFromVerdict() {
    if (!activeRoom) return;
    try {
      await post(`/api/rooms/${activeRoom.id}/tasks`, { title: activeRoom.title });
      openWork("tasks");
      toast("Создана карточка задания (.council/tasks/)");
    } catch (err: any) {
      toast(err?.message || "Не удалось создать задание");
    }
  }

  async function saveBriefToProject() {
    if (!activeRoom) return;
    try {
      const res = await post(`/api/rooms/${activeRoom.id}/handoff/save`, { filename: "COUNCIL_DECISION.md" });
      toast(`Сохранено: ${res.filename}`);
    } catch (err: any) {
      toast(err?.message || "Выберите папку проекта в настройках комнаты");
    }
  }

  function jumpToMark(id: string) {
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
      activeMarkId = id;
    }
  }

  function peekSide(on: boolean, delay = 0) {
    if (peekTimer) clearTimeout(peekTimer);
    peekTimer = window.setTimeout(() => {
      if (!sidePinned) sidePeek = on;
    }, delay);
  }

  let disconnectWs: (() => void) | null = null;

  onMount(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        showPalette = !showPalette;
      } else if (e.key === "Escape") {
        showPalette = false;
        showDrawer = false;
        sidePeek = false;
      }
    };
    window.addEventListener("keydown", onKey);

    (async () => {
      const prefs = await get("/api/ui/prefs").catch(() => null);
      if (prefs) {
        applyTheme(prefs.theme === "light" ? "light" : "dark", false);
        applyLang(prefs.lang === "en" ? "en" : "ru", false);
        hallCompact = !!prefs.hall_compact;
        feedView = prefs.feed_view === "feed" ? "feed" : "columns";
        if (!prefs.wizard_done) showWizard = true;
      } else {
        applyTheme("dark", false);
      }
      await refreshAll();
      disconnectWs = connectWs(handleWsEvent, (ok) => (wsConnected = ok));
      post("/api/agents/refresh").then((st) => (agentsStatus = st)).catch(() => {});
    })();

    return () => window.removeEventListener("keydown", onKey);
  });

  onDestroy(() => disconnectWs?.());
</script>

<div class="app-shell" class:side-off={!sidePinned} class:side-peek={sidePeek}>
  <!-- Collapsible / Hover-peek Sidebar -->
  <nav
    class="side"
    aria-label="Комнаты"
    onpointerenter={() => peekSide(true)}
    onpointerleave={() => peekSide(false, 220)}
  >
    <div class="flex items-center gap-2.5 px-2 pb-2">
      <svg viewBox="0 0 32 32" class="w-7 h-7 shrink-0" fill="none" stroke-width="4.2" stroke-linecap="round">
        <path d="M16 4.5 A11.5 11.5 0 0 1 26.8 19.5" stroke="var(--ink)" />
        <path d="M24.2 24.0 A11.5 11.5 0 0 1 7.8 24.0" stroke="var(--main)" />
        <path d="M5.2 19.5 A11.5 11.5 0 0 1 16 4.5" stroke="var(--ink)" />
      </svg>
      <strong style="font-family:var(--display);font-size:1rem">{t.appName}</strong>
      <span class="ml-auto w-2 h-2 rounded-full" title={wsConnected ? "WS OK" : "Reconnecting"} style:background={wsConnected ? "var(--ok)" : "var(--risk)"}></span>
    </div>

    <button type="button" class="flex items-center justify-between text-xs px-3 py-2 rounded-xl" style="background:var(--field);color:var(--soft)" onclick={() => (showPalette = true)}>
      <span>🔍 {t.searchChats}</span>
      <kbd class="text-[11px] opacity-75">Ctrl K</kbd>
    </button>

    <button type="button" class="text-left text-sm font-semibold px-3 py-2 rounded-xl" onclick={createNewRoom}>
      + {t.newCouncil}
    </button>

    <ul class="flex-1 overflow-y-auto flex flex-col gap-0.5 list-none m-0 p-0">
      {#each rooms as r (r.id)}
        <li class="group flex items-center gap-1">
          <button
            type="button"
            class="flex-1 min-w-0 text-left px-3 py-2 rounded-xl flex flex-col"
            style:background={activeRoom?.id === r.id ? "var(--active)" : undefined}
            onclick={() => { loadRoom(r.id); mode = "council"; sidePeek = false; }}
          >
            <span class="text-sm truncate font-medium">{r.title}</span>
            <small class="truncate">
              {r.round_status === "consensus_reached" ? "консенсус" : r.current_round > 0 ? `${t.roundLabel} ${r.current_round}` : "новый"}
            </small>
          </button>
          {#if rooms.length > 1}
            <button type="button" class="ghost opacity-0 group-hover:opacity-100 text-xs px-1.5" onclick={() => deleteRoom(r.id)} title="Удалить">✕</button>
          {/if}
        </li>
      {/each}
    </ul>

    <div class="grid gap-0.5 pt-2 border-t text-xs" style="border-color:var(--line)">
      <button type="button" class="text-left px-3 py-2 rounded-xl" onclick={() => openWork("tasks")}>🛠 {t.workMode}</button>
      <button type="button" class="text-left px-3 py-2 rounded-xl" onclick={() => (showAssistant = true)}>💬 {t.assistantMode}</button>
      <button type="button" class="text-left px-3 py-2 rounded-xl" onclick={() => (settingsTab = "remote")}>📱 Телефон и Telegram</button>
      <button type="button" class="text-left px-3 py-2 rounded-xl" onclick={() => (settingsTab = "doctor")}>🩺 {t.helpAndDoctor}</button>
      <button type="button" class="text-left px-3 py-2 rounded-xl" onclick={() => (settingsTab = "connections")}>⚙ {t.settings}</button>
    </div>
  </nav>

  <!-- Main Workspace -->
  <main class="flex flex-col min-w-0 h-dvh relative">
    {#if mode === "work" && activeRoom}
      <WorkMode
        room={activeRoom}
        {messages}
        {theme}
        initialTab={workInitialTab}
        initialFile={workInitialFile}
        {t}
        onBack={() => (mode = "council")}
        onToast={toast}
      />
    {:else if activeRoom}
      <!-- Top Bar -->
      <header class="flex items-center gap-2 px-4 py-2 border-b shrink-0" style="border-color:var(--line)">
        <button
          type="button"
          class="ghost px-2 py-1.5"
          aria-label="Меню комнат"
          onpointerenter={() => !sidePinned && peekSide(true, 80)}
          onclick={() => {
            if (window.innerWidth < 760) sidePeek = !sidePeek;
            else { sidePinned = !sidePinned; sidePeek = false; }
          }}
        >
          ☰
        </button>
        <h1 class="truncate flex-1 min-w-0" style="font:var(--h1)">{activeRoom.title}</h1>
        {#if activeRoom.yolo_mode}
          <span class="text-xs px-2 py-0.5 rounded-lg font-semibold" style="background:var(--risk);color:#fff">YOLO</span>
        {/if}
        <button type="button" class="ghost text-xs" onclick={() => openWork("tasks")}>{t.workMode}</button>
        <button type="button" class="ghost text-xs" onclick={() => applyTheme(theme === "dark" ? "light" : "dark")}>
          {theme === "dark" ? t.lightTheme : t.darkTheme}
        </button>
        <button type="button" class="ghost text-xs" onclick={() => (showDrawer = !showDrawer)}>⚙ {t.tuneCouncil}</button>
      </header>

      <!-- 3D Council Chamber -->
      <CouncilHall
        room={activeRoom}
        {liveSeats}
        step={hallStep}
        {handoff}
        {theme}
        compact={hallCompact}
        listeningMode={recording ? 2 : composerFocused && draft.trim() ? 1 : 0}
        {t}
        onToggleCompact={() => { hallCompact = !hallCompact; saveUiPrefs({ hall_compact: hallCompact }); }}
        onRenameSeat={renameSeatInline}
        onPortraitsReady={(p) => (portraits = p)}
      />

      <!-- Discussion Feed + Timeline Rail -->
      <div class="talk">
        <TimelineRail marks={timelineMarks} activeId={activeMarkId} onJump={jumpToMark} />

        <div class="feed-wrap" bind:this={feedWrapEl}>
          <div class="feed">
            {#if activeRoom.round_status === "interrupted"}
              <div class="p-3.5 rounded-2xl border flex items-center justify-between gap-3 flex-wrap text-sm" style="background:var(--card);border-color:var(--risk)">
                <span>⚠ {t.interruptedBanner}</span>
                <button type="button" class="btn-main text-xs" onclick={resumeInterrupted}>{t.resumeRound}</button>
              </div>
            {/if}

            <!-- Approval Cards (Commands & MCP External Sends) -->
            {#each approvals as card (card.id)}
              <div class="p-4 rounded-2xl border flex flex-col gap-2.5" style="background:var(--card);border-color:var(--risk)">
                <div class="font-semibold text-sm" style="color:var(--risk-text)">
                  {card.send ? `Подтверждение отправки: ${card.send.connection} → ${card.send.tool}` : "Подтверждение команды исполнителя"}
                </div>
                {#if card.reason}<div class="text-xs" style="color:var(--risk-text)">⚠ {card.reason}</div>{/if}
                <pre class="text-xs p-2.5 rounded-xl overflow-x-auto" style="background:var(--field)">{card.command}</pre>
                {#if card.send?.files?.length}
                  <div class="text-xs" style="color:var(--soft)">Файлы: {card.send.files.join(", ")}</div>
                {/if}
                <div class="flex flex-wrap gap-2">
                  <button type="button" class="btn-main text-xs" onclick={() => answerApproval(card.id, "once")}>
                    {card.send ? t.sendApprove : t.allowOnce}
                  </button>
                  {#if !card.send && !card.reason}
                    <button type="button" class="btn-sec text-xs" onclick={() => answerApproval(card.id, "turn")}>{t.allowTurn}</button>
                  {/if}
                  <button type="button" class="btn-risk text-xs" onclick={() => answerApproval(card.id, "deny")}>{t.deny}</button>
                </div>
              </div>
            {/each}

            {#if !feedBlocks.length}
              <div class="p-8 text-center rounded-2xl border text-sm" style="background:var(--card);border-color:var(--line);color:var(--soft)">
                {t.emptyRoomHint}
              </div>
            {/if}

            {#each feedBlocks as block (block.id)}
              {#if block.kind === "ask"}
                <section id={block.id} class="flex flex-col items-end gap-1">
                  <div class="ask-bubble">
                    <MarkdownView content={block.messages[0].content} roomId={activeRoom.id} onOpenFile={(p) => openWork("files", p)} onToast={toast} />
                  </div>
                </section>
              {:else if block.kind === "system"}
                <section id={block.id} class="p-4 rounded-2xl border text-sm" style="background:var(--card);border-color:var(--line)">
                  <MarkdownView content={block.messages[0].content} roomId={activeRoom.id} onToast={toast} />
                </section>
              {:else}
                <section id={block.id} class="flex flex-col gap-3">
                  <div class="flex items-baseline flex-wrap gap-2">
                    <h2 style="font:var(--h2)">{block.title}</h2>
                    <span class="text-xs flex-1" style="color:var(--soft)">
                      {block.roundNum === 1 ? t.r1Lead : t.r2Lead}{block.note ? ` · ${block.note}` : ""}
                    </span>
                    <div class="flex gap-1 text-xs">
                      <button
                        type="button"
                        class="px-2 py-1 rounded-lg"
                        style:background={feedView === "columns" ? "var(--active)" : "transparent"}
                        onclick={() => { feedView = "columns"; saveUiPrefs({ feed_view: "columns" }); }}
                      >
                        {t.columnsView}
                      </button>
                      <button
                        type="button"
                        class="px-2 py-1 rounded-lg"
                        style:background={feedView === "feed" ? "var(--active)" : "transparent"}
                        onclick={() => { feedView = "feed"; saveUiPrefs({ feed_view: "feed" }); }}
                      >
                        {t.feedView}
                      </button>
                    </div>
                  </div>

                  <div class="replies-grid" class:columns={feedView === "columns"} class:feed={feedView === "feed"}>
                    {#each block.messages as msg (msg.id)}
                      <MessageCard
                        message={msg}
                        seat={activeRoom.seats.find((s) => s.id === msg.sender)}
                        portrait={portraits[msg.sender]}
                        roomId={activeRoom.id}
                        {t}
                        onOpenFile={(p) => openWork("files", p)}
                        onOpenRollback={() => openWork("changes")}
                        onToast={toast}
                      />
                    {/each}
                  </div>
                </section>
              {/if}
            {/each}

            <!-- Live Streaming Cards during an active round -->
            {#if activeStreamingSeats.length}
              <div class="replies-grid" class:columns={feedView === "columns"} class:feed={feedView === "feed"}>
                {#each activeStreamingSeats as s (s.id)}
                  {@const st = liveSeats[s.id]}
                  <article class="reply-card">
                    <div class="flex items-center gap-2">
                      <span class="w-2.5 h-2.5 rounded-full animate-pulse" style:background={s.color || "var(--main)"}></span>
                      <strong class="text-sm">{s.name}</strong>
                      <small>{st.status === "speaking" ? "пишет ответ…" : st.detail || "думает…"}</small>
                    </div>
                    {#if st.tools.length}
                      <div class="flex flex-wrap gap-1">
                        {#each st.tools as tl}
                          <span class="text-xs px-2 py-0.5 rounded-lg" style="background:var(--field);color:var(--soft)">
                            {tl.name}{tl.detail ? `: ${tl.detail}` : ""}
                          </span>
                        {/each}
                      </div>
                    {/if}
                    {#if st.streamText}
                      <MarkdownView content={st.streamText} roomId={activeRoom.id} />
                    {/if}
                  </article>
                {/each}
              </div>
            {/if}

            <!-- Verdict Seal Card -->
            {#if activeRoom.summary_digest}
              <div id="verdict-card">
                <VerdictCard
                  verdict={activeRoom.summary_digest}
                  minorityRisks={activeRoom.summary_board?.minority_risks || []}
                  seats={activeRoom.seats}
                  roomId={activeRoom.id}
                  {t}
                  onRunWork={launchWorkFromVerdict}
                  onSaveBrief={saveBriefToProject}
                  onOpenFile={(p) => openWork("files", p)}
                  onToast={toast}
                />
              </div>
            {/if}
          </div>
        </div>
      </div>

      <!-- Composer -->
      <div class="composer-box">
        {#if mentionCandidates.length}
          <div class="absolute bottom-full left-3 mb-1.5 p-1.5 rounded-xl border flex gap-1 flex-wrap shadow-lg" style="background:var(--side);border-color:var(--line)">
            {#each mentionCandidates as s}
              <button type="button" class="btn-sec text-xs py-1 px-2" onclick={() => applyMention(s.mention_handle)}>
                {s.mention_handle}
              </button>
            {/each}
          </div>
        {/if}

        <div class="flex-1 min-w-0 flex flex-col gap-1">
          {#if attachments.length}
            <div class="flex flex-wrap gap-1.5 pt-1">
              {#each attachments as a, idx}
                <span class="text-xs px-2 py-0.5 rounded-lg flex items-center gap-1" style="background:var(--active)">
                  🖼 {a.name}
                  <button type="button" class="p-0 text-xs" onclick={() => (attachments = attachments.filter((_, i) => i !== idx))}>✕</button>
                </span>
              {/each}
            </div>
          {/if}
          <textarea
            rows="1"
            bind:value={draft}
            placeholder={t.composerPlaceholder}
            onfocus={() => (composerFocused = true)}
            onblur={() => (composerFocused = false)}
            oninput={updateMentionHint}
            onpaste={handlePaste}
            onkeydown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendComposer("smart");
              }
            }}
          ></textarea>
        </div>

        <label class="ghost text-xs px-2 py-1.5 rounded-xl cursor-pointer hover:bg-black/10" title={t.attach}>
          📎
          <input type="file" accept="image/*" class="hidden" onchange={(e) => { const f = (e.target as HTMLInputElement).files?.[0]; if (f) uploadImageFile(f); }} />
        </label>

        <button
          type="button"
          class="ghost text-xs"
          style:background={recording ? "var(--main)" : undefined}
          style:color={recording ? "var(--on-main)" : undefined}
          onclick={toggleDictation}
          title={t.dictate}
        >
          {recording ? t.stopDictate : "🎙️"}
        </button>

        {#if draft.trim()}
          <button type="button" class="ghost text-xs" onclick={polishDraft} title={t.polish}>✨</button>
        {/if}

        {#if activeRoom.current_round > 0 && !busy && !activeRoom.summary_digest && primaryAction.label !== t.synthesizeVerdict}
          <button type="button" class="btn-sec text-xs" onclick={synthesizeVerdict}>{t.synthesizeVerdict}</button>
        {/if}

        <button type="button" class="btn-main text-sm" onclick={primaryAction.fn}>
          {primaryAction.label}
        </button>
      </div>

      <!-- Thin Status Line (SPEC §10.1) -->
      <div class="statusline">
        <button type="button" onclick={() => (showDrawer = true)}>
          {t.profile}: {activeRoom.discussion_profile === "economy" ? t.profileEconomy : activeRoom.discussion_profile === "deep" ? t.profileDeep : t.profileBalance} ▾
        </button>
        <button type="button" onclick={() => (showDrawer = true)}>
          Папка: {activeRoom.project_dir ? activeRoom.project_dir.split(/[\\/]/).pop() : "—"} ({activeRoom.access_mode === "full" ? t.fullAccess : t.readonly}) ▾
        </button>
        <button
          type="button"
          onclick={async () => {
            const res = await patch(`/api/rooms/${activeRoom!.id}`, { web_search_enabled: !activeRoom!.web_search_enabled });
            activeRoom = res.room;
          }}
        >
          🌐 {activeRoom.web_search_enabled ? t.internetOn : t.internetOff}
        </button>
        <span>Кэш {roomStats.cachePct}%</span>
        <span>${roomStats.spent.toFixed(3)}{activeRoom.budget_limit_usd !== null ? ` / $${activeRoom.budget_limit_usd.toFixed(2)}` : ""}</span>
      </div>
    {/if}
  </main>
</div>

<!-- Drawers & Modals -->
{#if showDrawer && activeRoom}
  <RoomDrawer
    room={activeRoom}
    {agentsStatus}
    {allModels}
    {t}
    onClose={() => (showDrawer = false)}
    onRoomChanged={(r) => (activeRoom = r)}
    onToast={toast}
  />
{/if}

{#if settingsTab && activeRoom}
  <SettingsModal
    initialTab={settingsTab}
    roomId={activeRoom.id}
    {lang}
    {theme}
    {t}
    onClose={() => (settingsTab = null)}
    onOpenWizard={() => (showWizard = true)}
    onSetLang={applyLang}
    onSetTheme={applyTheme}
    onRefreshApp={refreshAll}
    onToast={toast}
  />
{/if}

{#if showWizard && activeRoom}
  <WizardModal
    room={activeRoom}
    {lang}
    {theme}
    {t}
    onSetLang={applyLang}
    onSetTheme={applyTheme}
    onDone={async () => { showWizard = false; await saveUiPrefs({ wizard_done: true }); await refreshAll(); }}
    onToast={toast}
  />
{/if}

{#if showPalette && activeRoom}
  <CommandPalette
    roomId={activeRoom.id}
    onClose={() => (showPalette = false)}
    onSelectRoom={(rid) => { loadRoom(rid); mode = "council"; }}
    onOpenFile={(p) => openWork("files", p)}
  />
{/if}

{#if showAssistant && activeRoom}
  <AssistantModal
    room={activeRoom}
    {t}
    onClose={() => (showAssistant = false)}
    onSummonCouncil={() => { mode = "council"; toast("Совет собран"); }}
    onToast={toast}
  />
{/if}

{#if toastText}
  <div class="fixed bottom-14 right-4 z-[60] px-4 py-2.5 rounded-xl text-sm shadow-xl border" style="background:var(--side);border-color:var(--main);color:var(--ink)">
    {toastText}
  </div>
{/if}
