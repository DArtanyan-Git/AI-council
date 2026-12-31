<script lang="ts">
  import { onMount, onDestroy, tick } from "svelte";
  import {
    AlertTriangle,
    AlignJustify,
    ArrowDown,
    ArrowUp,
    AtSign,
    Bot,
    Briefcase,
    Columns2,
    Globe,
    Menu,
    MessageSquare,
    Mic,
    MicOff,
    Moon,
    Paperclip,
    Plus,
    Search,
    Send,
    Settings,
    SlidersHorizontal,
    Smartphone,
    Sparkles,
    Stethoscope,
    Sun,
    Users,
    Wand2,
    X,
  } from "@lucide/svelte";
  import { connectWs, del, get, patch, post, put } from "./lib/api";
  import { assistantStore, type SettingsTab } from "./lib/assistantStore.svelte";
  import { shellDictating, shellDictation } from "./lib/shell";
  import { detectOsLang, STRINGS } from "./lib/i18n";
  import type {
    ApprovalCard,
    FeedView,
    Lang,
    LiveSeatState,
    Message,
    Room,
    RoomKind,
    Theme,
  } from "./lib/types";

  import DayLine from "./components/DayLine.svelte";
  import MessageCard from "./components/MessageCard.svelte";
  import MsgFoot from "./components/MsgFoot.svelte";
  import { dayStarts } from "./lib/time";
  import ToolTrail from "./components/ToolTrail.svelte";
  import VerdictCard from "./components/VerdictCard.svelte";
  import TimelineRail, { type TimelineMark } from "./components/TimelineRail.svelte";
  import RoomDrawer from "./components/RoomDrawer.svelte";

  import SettingsModal from "./components/SettingsModal.svelte";
  import WizardModal from "./components/WizardModal.svelte";
  import CommandPalette from "./components/CommandPalette.svelte";
  import AssistantView from "./components/AssistantView.svelte";
  import MarkdownView from "./components/MarkdownView.svelte";

  type MainMode = "council" | "work" | "assistant" | "chat";

  // Global UI state
  let theme = $state<Theme>("dark");
  let lang = $state<Lang>(detectOsLang());
  let hallCompact = $state(false);
  let feedView = $state<FeedView>("columns");
  let sidePinned = $state(typeof window !== "undefined" ? window.innerWidth >= 1100 : true);
  let sidePeek = $state(false);
  let peekTimer: number | null = null;

  // App modes & overlays
  let chooseProject = $state(false);
  let showAccess = $state(false);
  let mode = $state<MainMode>("council");
  let sideSection = $state<"council" | "work" | "assistant">("council");
  let workInitialTab = $state<"tasks" | "chat" | "files" | "changes" | "terminal" | "preview">("tasks");
  let workInitialFile = $state("");
  let showDrawer = $state(false);
  const SETTINGS_TABS: SettingsTab[] = ["connections", "character", "memory", "voice", "remote", "security", "doctor", "help"];
  let settingsTab = $state<SettingsTab | null>(null);
  let showWizard = $state(false);
  let showPalette = $state(false);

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
  let portraitsLoading = $state(true);

  // Live hall + streaming state
  let liveSeats = $state<Record<string, LiveSeatState>>({});
  let hallStep = $state<"idle" | "run" | "split" | "agree" | "merge" | "verdict">("idle");
  let handoff = $state<[string, string] | null>(null);

  // Council UX: collapsed/expanded cards in "Рядом", Verdict seat choice, scroll-synced rail
  let expandedByRound = $state<Record<string, number | null>>({});
  let verdictSeatId = $state("");
  let feedWrapEl: HTMLDivElement | null = null;
  let activeMarkId = $state("");
  let scrollRaf: number | null = null;

  // Composer & Voice
  let draft = $state("");
  let attachments = $state<{ name: string; path: string; url: string }[]>([]);
  let composerFocused = $state(false);
  let recording = $state(false);
  let mediaRecorder: MediaRecorder | null = null;
  let audioChunks: Blob[] = [];
  let speechRec: any = null;
  let mentionPrefix = $state("");
  let forceMentionMenu = $state(false);
  let composerEl: HTMLTextAreaElement | null = null;

  // Free Chat mode (ordinary 1-on-1 chat)
  let freeChatSeatId = $state("");

  // Toast
  let toastText = $state("");
  let toastTimer: number | null = null;

  const t = $derived(STRINGS[lang]);

  // Sorted room lists per section (freshest updated_at on top!)
  function sortByFreshness(list: Room[]): Room[] {
    return [...list].sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")));
  }

  const councilRooms = $derived(sortByFreshness(rooms.filter((r) => !r.room_kind || r.room_kind === "council")));
  const workRooms = $derived(sortByFreshness(rooms.filter((r) => r.room_kind === "work")));
  const chatRooms = $derived(sortByFreshness(rooms.filter((r) => r.room_kind === "chat")));

  function toast(msg: string) {
    toastText = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => (toastText = ""), 3600);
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

  async function loadRoom(roomId: string, switchMode = true) {
    const res = await get(`/api/rooms/${roomId}`);
    activeRoom = res.room;
    messages = res.messages || [];
    busy = !!res.busy;
    approvals = res.approvals || [];
    expandedByRound = {};
    verdictSeatId = res.room?.summary_seat_id || res.room?.seats?.[0]?.id || "";
    freeChatSeatId = res.room?.seats?.[0]?.id || "";
    resetLiveSeats(res.room);
    syncHallFromHistory(res.room, messages);
    if (switchMode && res.room) {
      chooseProject = false;
      showAccess = false;
      const k: RoomKind = res.room.room_kind || "council";
      if (k === "work") {
        mode = "work";
        sideSection = "work";
      } else if (k === "chat") {
        mode = "chat";
        sideSection = "assistant";
      } else if (k === "assistant") {
        mode = "assistant";
        sideSection = "assistant";
      } else {
        mode = "council";
        sideSection = "council";
      }
    }
    await tick();
    scrollToBottom(true);
    updateActiveMarkFromScroll();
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
      await loadRoom(targetId, !activeRoom);
    }
  }

  function handleWsEvent(ev: any) {
    if (!ev) return;
    assistantStore.handleWsEvent(ev);
    if (ev.type === "desktop_command" && ev.command === "open" && ["localhost", "127.0.0.1"].includes(location.hostname)) {
      if (ev.section) void openSection(ev.section, ev.room_id);
      return;
    }
    if (ev.type === "ui_prefs" && ev.prefs) {
      applyPrefs(ev.prefs);
      return;
    }
    if (!activeRoom) return;
    if (ev.type === "rooms_updated") {
      get("/api/rooms").then((r) => (rooms = r.rooms || []));
      return;
    }
    if (ev.type === "telegram_pair_requested") {
      toast(`${t.ui.telegramPairingRequestFrom} ${ev.label || t.ui.device} ${t.ui.codeLabel} ${ev.code}${t.ui.confirmInSettingsPhoneAndTelegram}`);
      return;
    }
    if (ev.type === "reminder_due" && ev.reminder) {
      toast(`${t.ui.reminder} ${ev.reminder.title}`);
      return;
    }
    if (ev.type === "memory_captured") {
      const parts: string[] = [];
      if (ev.preferences?.length) parts.push(`${t.ui.savedLabelText}${ev.preferences.length})`);
      if (ev.reminders?.length) parts.push(`${t.ui.reminderLabel}${ev.reminders[0].title}»`);
      if (parts.length) toast(parts.join(", "));
      return;
    }
    if (ev.room_id && ev.room_id !== activeRoom.id) {
      // Update busy badge in sidebar for background rooms
      if (ev.type === "round_started" || ev.type === "room_idle") {
        rooms = rooms.map((r) => (r.id === ev.room_id ? { ...r, busy: ev.type === "round_started" } : r));
      }
      return;
    }

    if (ev.type === "room_updated" || ev.type === "round_state") {
      if (ev.room?.id === activeRoom.id) activeRoom = ev.room;
    } else if (ev.type === "room_cleared") {
      if (ev.room) activeRoom = ev.room;
      messages = [];
      resetLiveSeats(activeRoom);
      hallStep = "idle";
    } else if (ev.type === "round_started") {
      busy = true;
      rooms = rooms.map((r) => (r.id === activeRoom!.id ? { ...r, busy: true } : r));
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
      const running = ev.phase === "call";
      // The result belongs to the step that has already been shown
      const at = running ? -1 : cur.tools.findIndex((x) => x.running && x.name === ev.tool.name && x.detail === ev.tool.detail);
      const step = { ...ev.tool, running };
      const tools = at < 0 ? [...cur.tools.slice(-299), step] : cur.tools.map((x, i) => (i === at ? step : x));
      liveSeats = { ...liveSeats, [sid]: { ...cur, tools } };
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
      toast(ev.message || t.ui.roomBudgetExceeded);
    } else if (ev.type === "room_idle") {
      busy = false;
      rooms = rooms.map((r) => (r.id === activeRoom!.id ? { ...r, busy: false } : r));
      if (activeRoom) syncHallFromHistory(activeRoom, messages);
    } else if (ev.type === "approval_requested" && ev.approval) {
      approvals = [...approvals.filter((a) => a.id !== ev.approval.id), ev.approval];
    } else if (ev.type === "approval_closed") {
      approvals = approvals.filter((a) => a.id !== ev.id);
    }
  }

  function scrollToBottom(instant = false) {
    requestAnimationFrame(() => {
      if (!feedWrapEl) return;
      feedWrapEl.scrollTo({ top: feedWrapEl.scrollHeight, behavior: instant ? "auto" : "smooth" });
    });
  }

  function scrollToTop() {
    if (!feedWrapEl) return;
    feedWrapEl.scrollTo({ top: 0, behavior: "smooth" });
  }

  function updateActiveMarkFromScroll() {
    if (!feedWrapEl || !timelineMarks.length) return;
    const containerTop = feedWrapEl.getBoundingClientRect().top;
    let bestId = timelineMarks[0].id;
    let bestDist = Infinity;
    for (const m of timelineMarks) {
      const el = document.getElementById(m.id);
      if (!el) continue;
      const top = el.getBoundingClientRect().top - containerTop;
      if (top <= 140) {
        bestId = m.id;
        bestDist = Math.abs(top);
      } else if (bestDist === Infinity && top < bestDist) {
        bestId = m.id;
        bestDist = top;
      }
    }
    if (feedWrapEl.scrollTop + feedWrapEl.clientHeight >= feedWrapEl.scrollHeight - 24) {
      bestId = timelineMarks[timelineMarks.length - 1].id;
    }
    activeMarkId = bestId;
  }

  function onFeedScroll() {
    if (scrollRaf) return;
    scrollRaf = requestAnimationFrame(() => {
      scrollRaf = null;
      updateActiveMarkFromScroll();
    });
  }

  /** The opened card is read from its beginning. The other one folds at the same moment, so the place is known only afterwards.
      A folded card stays in sight. */
  async function toggleExpandCard(blockId: string, msgId: number) {
    const open = expandedByRound[blockId] !== msgId;
    expandedByRound = { ...expandedByRound, [blockId]: open ? msgId : null };
    await tick();
    document.getElementById(`msg-${msgId}`)?.scrollIntoView({ behavior: "smooth", block: open ? "start" : "nearest" });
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
      n("propose") ? `${n("propose")} ${t.ui.proposals}` : "",
      n("agree") ? `${n("agree")} ${t.ui.for}` : "",
      n("partial") ? `${n("partial")} ${t.ui.withRisks}` : "",
      n("disagree") ? `${n("disagree")} ${t.ui.against}` : "",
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

  const newDays = $derived(dayStarts(messages));

  const timelineMarks = $derived.by((): TimelineMark[] => {
    const marks: TimelineMark[] = feedBlocks
      .filter((b) => b.kind !== "system")
      .map((b) => ({ id: b.id, kind: b.kind === "ask" ? "ask" : "round", title: b.title, note: b.note }));
    if (activeRoom?.summary_digest) {
      marks.push({ id: "verdict-card", kind: "verdict", title: t.verdictTitle, note: t.ui.verdict });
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
    let text = draft.trim();
    if (!text && !attachments.length) return;
    // In ordinary free chat mode, automatically route to the selected single model via @handle
    if (mode === "chat" && freeChatSeatId) {
      const seat = activeRoom.seats.find((s) => s.id === freeChatSeatId);
      if (seat && !text.includes("@")) {
        text = `${seat.mention_handle} ${text}`;
      }
      sendMode = "smart";
    }
    const reqId = crypto.randomUUID();
    const imgs = [...attachments];
    draft = "";
    attachments = [];
    forceMentionMenu = false;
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
      toast(err?.message || t.ui.sendFailed);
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
      toast(err?.message || t.ui.couldNotStartRound);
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
      toast(err?.message || t.ui.couldNotResumeRound);
    }
  }

  async function synthesizeVerdict() {
    if (!activeRoom) return;
    busy = true;
    hallStep = "merge";
    try {
      const seatId = verdictSeatId || activeRoom.summary_seat_id || activeRoom.seats[0]?.id;
      await post(`/api/rooms/${activeRoom.id}/verdict`, { seat_id: seatId });
      await loadRoom(activeRoom.id, false);
      hallStep = "verdict";
      toast(t.ui.finalVerdictReady);
    } catch (err: any) {
      toast(err?.message || t.ui.couldNotGenerateVerdict);
    } finally {
      busy = false;
    }
  }

  async function createNewRoom(kind: RoomKind = "council") {
    const defaults: Record<RoomKind, [string, string]> = {
      council: [t.ui.newCouncilName, t.ui.newDiscussion],
      work: [t.ui.projectName, t.ui.newProject],
      chat: [t.ui.chatName, t.ui.freeChat],
      assistant: [t.ui.assistant, t.ui.youwonAssistant],
    };
    const [promptText, fallback] = defaults[kind];
    const title = window.prompt(promptText, fallback);
    if (title === null) return;
    const res = await post("/api/rooms", { title: title.trim() || fallback, room_kind: kind });
    await refreshAll();
    await loadRoom(res.room.id, true);
    sidePeek = false;
  }

  async function deleteRoom(rid: string) {
    if (!window.confirm(t.ui.deleteThisRoom)) return;
    await del(`/api/rooms/${rid}`);
    await refreshAll();
  }

  function applyPrefs(prefs: any) {
    applyTheme(prefs.theme === "light" ? "light" : "dark", false);
    applyLang(prefs.lang === "en" ? "en" : "ru", false);
    hallCompact = !!prefs.hall_compact;
    feedView = prefs.feed_view === "feed" ? "feed" : "columns";
  }

  /** A section by the name the character and the tray use: council, work, members, settings:character… */
  async function openSection(section: string, roomId = "") {
    const [name, tab] = section.split(":");
    if (name === "settings") {
      settingsTab = SETTINGS_TABS.includes(tab as SettingsTab) ? (tab as SettingsTab) : "connections";
      return;
    }
    settingsTab = null;
    if (roomId) {
      rooms = (await get("/api/rooms")).rooms || [];
      if (rooms.some((r) => r.id === roomId)) await loadRoom(roomId, true);
    } else if (name === "council" || name === "work" || name === "assistant") await switchSection(name);
    if (name === "members") showDrawer = true;
  }

  async function switchSection(sec: "council" | "work" | "assistant") {
    sideSection = sec;
    chooseProject = false;
    showAccess = false;
    sidePeek = false;
    if (peekTimer) clearTimeout(peekTimer);
    if (sec === "assistant") {
      mode = "assistant";
      return;
    }
    if (sec === "work") {
      if (workRooms.length) {
        if (activeRoom?.room_kind !== "work") {
          await loadRoom(workRooms[0].id, true);
        } else {
          mode = "work";
        }
      } else {
        chooseProject = true;
        mode = "work";
      }
      return;
    }
    // Council
    if (councilRooms.length && activeRoom?.room_kind !== "council") {
      await loadRoom(councilRooms[0].id, true);
    } else {
      mode = "council";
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
      toast(err?.message || t.ui.couldNotUploadImage);
    }
  }

  async function toggleDictation() {
    if (recording) {
      recording = false;
      if (shellDictating()) { await shellDictation(() => {}, () => {}); return; }
      mediaRecorder?.stop();
      speechRec?.stop();
      return;
    }
    const vs = await get("/api/voice/status").catch(() => null);
    if (["auto", "browser"].includes(vs?.engine ?? "auto")
      && await shellDictation((txt) => (draft = draft ? `${draft} ${txt}` : txt), (on) => (recording = on))) return;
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
            toast(err?.message || t.ui.recognitionFailed);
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
      toast(t.ui.dictationUnavailableSetUpWhisperOr);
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
      toast(t.ui.couldNotStartBrowserMicrophone);
    };
    recording = true;
    speechRec.start();
  }

  async function polishDraft() {
    if (!draft.trim()) return;
    const res = await post("/api/voice/polish", { text: draft });
    draft = res.polished || draft;
    toast(t.ui.punctuationAndTermsCorrected);
  }

  function updateMentionHint() {
    const m = draft.match(/@([^\s@]*)$/);
    mentionPrefix = m ? m[1].toLowerCase() : "";
    if (!m) forceMentionMenu = false;
  }

  const mentionCandidates = $derived.by(() => {
    if (!activeRoom) return [];
    if (forceMentionMenu) return activeRoom.seats;
    if (!draft.match(/@([^\s@]*)$/)) return [];
    return activeRoom.seats.filter((s) => s.name.toLowerCase().includes(mentionPrefix) || s.mention_handle.toLowerCase().includes(mentionPrefix));
  });

  function triggerAtButton() {
    if (forceMentionMenu) {
      forceMentionMenu = false;
      return;
    }
    if (!draft.endsWith("@")) {
      draft = draft && !draft.endsWith(" ") ? `${draft} @` : `${draft}@`;
    }
    mentionPrefix = "";
    forceMentionMenu = true;
    composerEl?.focus();
  }

  function applyMention(handle: string) {
    if (draft.match(/@([^\s@]*)$/)) {
      draft = draft.replace(/@([^\s@]*)$/, `${handle} `);
    } else {
      draft = `${draft}${draft && !draft.endsWith(" ") ? " " : ""}${handle} `;
    }
    mentionPrefix = "";
    forceMentionMenu = false;
    composerEl?.focus();
  }

  function openWork(tab: typeof workInitialTab = "tasks", file = "") {
    chooseProject = false;
    workInitialTab = tab;
    workInitialFile = file;
    mode = "work";
    sideSection = "work";
  }

  async function launchWorkFromVerdict() {
    if (!activeRoom) return;
    try {
      const source = activeRoom;
      if (!workRooms.length) {
        if (!window.confirm(t.ui.aProjectIsRequiredForThis)) return;
        await createNewRoom("work");
        if (activeRoom.room_kind !== "work") return;
      }
      const targetRoomId = workRooms[0]?.id || activeRoom.id;
      await post(`/api/rooms/${targetRoomId}/tasks`, {
        title: source.title,
        source_room_id: source.id,
      });
      if (targetRoomId !== activeRoom.id) {
        await loadRoom(targetRoomId, true);
      }
      openWork("tasks");
      toast(t.ui.taskCreatedFromCouncil);
    } catch (err: any) {
      toast(err?.message || t.ui.couldNotCreateAssignment);
    }
  }

  async function saveBriefToProject() {
    if (!activeRoom) return;
    try {
      const res = await post(`/api/rooms/${activeRoom.id}/handoff/save`, { filename: "COUNCIL_DECISION.md" });
      toast(`${t.ui.saved} ${res.filename}`);
    } catch (err: any) {
      toast(err?.message || t.ui.selectAFolderInRoomSettings);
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
    if (!window.matchMedia("(hover: hover) and (pointer: fine) and (min-width: 1100px)").matches) return;
    peekTimer = window.setTimeout(() => {
      if (!sidePinned) sidePeek = on;
    }, delay);
  }

  let disconnectWs: (() => void) | null = null;

  onMount(() => {
    const onKey = (e: KeyboardEvent) => {
      if (settingsTab || showWizard) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        showPalette = !showPalette;
      } else if (e.key === "Escape") {
        showAccess = false;
        showPalette = false;
        showDrawer = false;
        sidePeek = false;
        forceMentionMenu = false;
      }
    };
    window.addEventListener("keydown", onKey);

    (async () => {
      const prefs = await get("/api/ui/prefs").catch(() => null);
      if (prefs) {
        applyPrefs(prefs);
        if (!prefs.wizard_done) showWizard = true;
      } else {
        applyTheme("dark", false);
      }
      await refreshAll();
      await assistantStore.loadHistory();
      await assistantStore.refreshOverlayStatus();
      disconnectWs = connectWs(handleWsEvent, (ok) => (wsConnected = ok));
      const query = new URLSearchParams(location.search);
      const section = query.get("open");
      if (section) await openSection(section, query.get("room") || "");
      if (section) history.replaceState(null, "", location.pathname);
      post("/api/agents/refresh").then((st) => (agentsStatus = st)).catch(() => {});
    })();

    const viewport = matchMedia("(min-width: 1100px)");
    const resize = () => { sidePinned = viewport.matches; sidePeek = false; };
    viewport.addEventListener("change", resize);
    const syncDesktop = () => assistantStore.refreshOverlayStatus();
    window.addEventListener("focus", syncDesktop);
    window.addEventListener("council-toggle-ywon", toggleYwon);
    function toggleYwon() { assistantStore.toggleDesktopOverlay(toast); }
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("focus", syncDesktop);
      window.removeEventListener("council-toggle-ywon", toggleYwon);
      viewport.removeEventListener("change", resize);
    };
  });

  onDestroy(() => {
    disconnectWs?.();
    if (scrollRaf) cancelAnimationFrame(scrollRaf);
  });
</script>

<div class="app-shell" class:side-off={!sidePinned} class:side-peek={sidePeek}>
  <!-- Sidebar with clear 3-mode switcher & separated lists -->
  <nav
    class="side"
    aria-label={t.ui.navigation}
    onpointerenter={() => peekSide(true)}
    onpointerleave={() => peekSide(false, 220)}
  >
    <div class="flex items-center gap-2.5 px-2 pb-1.5">
      <svg viewBox="0 0 32 32" class="w-7 h-7 shrink-0" fill="none" stroke-width="4.2" stroke-linecap="round">
        <path d="M16 4.5 A11.5 11.5 0 0 1 26.8 19.5" stroke="var(--ink)" />
        <path d="M24.2 24.0 A11.5 11.5 0 0 1 7.8 24.0" stroke="var(--main)" />
        <path d="M5.2 19.5 A11.5 11.5 0 0 1 16 4.5" stroke="var(--ink)" />
      </svg>
      <strong style="font-family:var(--display);font-size:.98rem">{t.appName}</strong>
      <span class="ml-auto w-2 h-2 rounded-full" title={wsConnected ? t.ui.connectedLabel : t.ui.reconnecting} style:background={wsConnected ? "var(--ok)" : "var(--risk)"}></span>
    </div>

    <!-- 3-Mode Segmented Switcher -->
    <div class="grid grid-cols-3 gap-1 p-1 rounded-xl border text-[11px]" style="background:var(--field);border-color:var(--line)">
      <button
        type="button"
        class="flex flex-col items-center gap-0.5 py-1.5 px-1 rounded-lg font-medium"
        style:background={sideSection === "council" ? "var(--main)" : "transparent"}
        style:color={sideSection === "council" ? "var(--on-main)" : "var(--soft)"}
        onclick={() => switchSection("council")}
      >
        <Users size={14} />
        <span>{t.ui.council}</span>
      </button>
      <button
        type="button"
        class="flex flex-col items-center gap-0.5 py-1.5 px-1 rounded-lg font-medium"
        style:background={sideSection === "work" ? "var(--main)" : "transparent"}
        style:color={sideSection === "work" ? "var(--on-main)" : "var(--soft)"}
        onclick={() => switchSection("work")}
      >
        <Briefcase size={14} />
        <span>{t.ui.work}</span>
      </button>
      <button
        type="button"
        class="flex flex-col items-center gap-0.5 py-1.5 px-1 rounded-lg font-medium"
        style:background={sideSection === "assistant" ? "var(--main)" : "transparent"}
        style:color={sideSection === "assistant" ? "var(--on-main)" : "var(--soft)"}
        onclick={() => switchSection("assistant")}
      >
        <Bot size={14} />
        <span>{t.ui.assistantLabel}</span>
      </button>
    </div>

    <button type="button" class="flex items-center justify-between text-xs px-3 py-2 rounded-xl" style="background:var(--field);color:var(--soft)" onclick={() => (showPalette = true)}>
      <span class="inline-flex items-center gap-1.5"><Search size={13} /> {t.searchChats}</span>
      <kbd class="text-[11px] opacity-75">Ctrl K</kbd>
    </button>

    <!-- Section-specific Chat Lists -->
    {#if sideSection === "council"}
      <div class="flex items-center justify-between px-2 pt-1 text-[11px] uppercase tracking-wider font-semibold" style="color:var(--soft)">
        <span>{t.ui.councilChats}</span>
        <button type="button" class="ghost p-1 inline-flex items-center gap-0.5 text-xs normal-case" style="color:var(--main)" onclick={() => createNewRoom("council")} title={t.newCouncil}>
          <Plus size={14} /> {t.ui.new}
        </button>
      </div>
      <ul class="flex-1 overflow-y-auto flex flex-col gap-0.5 list-none m-0 p-0">
        {#each councilRooms as r (r.id)}
          {@const isRunning = r.busy || r.round_status === "collecting"}
          <li class="group flex items-center gap-1">
            <button
              type="button"
              class="flex-1 min-w-0 text-left px-3 py-2 rounded-xl flex items-center gap-2"
              style:background={mode === "council" && activeRoom?.id === r.id ? "var(--active)" : undefined}
              onclick={() => { loadRoom(r.id, true); sidePeek = false; }}
            >
              {#if isRunning}<span class="busy-dot" title={t.ui.discussionInProgress}></span>{/if}
              <div class="min-w-0 flex-1 flex flex-col">
                <span class="text-sm truncate font-medium">{r.title}</span>
                <small class="truncate">
                  {isRunning ? t.ui.discussing : r.round_status === "consensus_reached" ? t.ui.consensus : r.current_round > 0 ? `${t.roundLabel} ${r.current_round}` : t.ui.newLabel}
                </small>
              </div>
            </button>
            {#if councilRooms.length > 1}
              <button type="button" class="ghost room-delete p-1" onclick={() => deleteRoom(r.id)} title={t.ui.delete}><X size={13} /></button>
            {/if}
          </li>
        {/each}
      </ul>

    {:else if sideSection === "work"}
      <div class="flex items-center justify-between px-2 pt-1 text-[11px] uppercase tracking-wider font-semibold" style="color:var(--soft)">
        <span>{t.ui.projects}</span>
        <button type="button" class="ghost p-1 inline-flex items-center gap-0.5 text-xs normal-case" style="color:var(--main)" onclick={() => createNewRoom("work")}>
          <Plus size={14} /> {t.ui.project}
        </button>
      </div>
      <ul class="flex-1 overflow-y-auto flex flex-col gap-0.5 list-none m-0 p-0">
        {#each workRooms as r (r.id)}
          {@const isRunning = r.busy}
          <li class="group flex items-center gap-1">
            <button
              type="button"
              class="flex-1 min-w-0 text-left px-3 py-2 rounded-xl flex items-center gap-2"
              style:background={mode === "work" && activeRoom?.id === r.id ? "var(--active)" : undefined}
              onclick={() => { loadRoom(r.id, true); sidePeek = false; }}
            >
              {#if isRunning}<span class="busy-dot" title={t.ui.taskRunning}></span>{/if}
              <div class="min-w-0 flex-1 flex flex-col">
                <span class="text-sm truncate font-medium">{r.title}</span>
                <small class="truncate">{r.project_dir ? r.project_dir.split(/[\\/]/).pop() : t.ui.noFolderSelected}</small>
              </div>
            </button>
            <button type="button" class="ghost room-delete p-1" onclick={() => deleteRoom(r.id)} title={t.ui.delete}><X size={13} /></button>
          </li>
        {:else}
          <li class="p-3 text-xs rounded-xl border" style="color:var(--soft);border-color:var(--line)">
            {t.ui.createASeparateProjectWith} <strong>{t.ui.projectLabel}</strong> {t.ui.orWorkInTheCurrentRoom}
          </li>
        {/each}
      </ul>

    {:else}
      <!-- Assistant & Ordinary Free Chats -->
      <button
        type="button"
        class="text-left px-3 py-2.5 rounded-xl border flex items-center gap-2.5"
        style:background={mode === "assistant" ? "var(--active)" : "var(--card)"}
        style:border-color={mode === "assistant" ? "var(--main)" : "var(--line)"}
        onclick={() => { mode = "assistant"; sidePeek = false; }}
      >
        <span class="w-8 h-8 rounded-xl grid place-items-center shrink-0" style="background:color-mix(in srgb, var(--main) 20%, var(--field));color:var(--main)">
          <Bot size={16} />
        </span>
        <div class="min-w-0">
          <div class="text-sm font-semibold truncate">{t.ui.youwonAssistant}</div>
          <small class="block truncate">{t.ui.sharedChatPCMemory}</small>
        </div>
      </button>

      <div class="flex items-center justify-between px-2 pt-2 text-[11px] uppercase tracking-wider font-semibold" style="color:var(--soft)">
        <span>{t.ui.directChats}</span>
        <button type="button" class="ghost p-1 inline-flex items-center gap-0.5 text-xs normal-case" style="color:var(--main)" onclick={() => createNewRoom("chat")}>
          <Plus size={14} /> {t.ui.chat}
        </button>
      </div>
      <ul class="flex-1 overflow-y-auto flex flex-col gap-0.5 list-none m-0 p-0">
        {#each chatRooms as r (r.id)}
          <li class="group flex items-center gap-1">
            <button
              type="button"
              class="flex-1 min-w-0 text-left px-3 py-2 rounded-xl flex items-center gap-2"
              style:background={mode === "chat" && activeRoom?.id === r.id ? "var(--active)" : undefined}
              onclick={() => { loadRoom(r.id, true); sidePeek = false; }}
            >
              {#if r.busy}<span class="busy-dot"></span>{/if}
              <MessageSquare size={14} class="shrink-0 opacity-70" />
              <span class="text-sm truncate font-medium flex-1">{r.title}</span>
            </button>
            <button type="button" class="ghost room-delete p-1" onclick={() => deleteRoom(r.id)} title={t.ui.delete}><X size={13} /></button>
          </li>
        {:else}
          <li class="p-2.5 text-xs" style="color:var(--soft)">
            {t.ui.forANewOneToOne}
          </li>
        {/each}
      </ul>
    {/if}

    <div class="grid gap-0.5 pt-2 border-t text-xs" style="border-color:var(--line)">
      <button type="button" class="text-left px-3 py-2 rounded-xl inline-flex items-center gap-2" onclick={() => (settingsTab = "remote")}>
        <Smartphone size={14} /> {t.ui.phoneAndTelegram}
      </button>
      <button type="button" class="text-left px-3 py-2 rounded-xl inline-flex items-center gap-2" onclick={() => (settingsTab = "doctor")}>
        <Stethoscope size={14} /> {t.helpAndDoctor}
      </button>
      <button type="button" class="text-left px-3 py-2 rounded-xl inline-flex items-center gap-2" onclick={() => (settingsTab = "connections")}>
        <Settings size={14} /> {t.settings}
      </button>
    </div>
  </nav>

  <!-- Main Workspace -->
  <main class="flex flex-col min-w-0 h-dvh relative">
    {#if mode === "assistant" && activeRoom}
      <div class="flex items-center gap-2 px-3 py-1.5 border-b shrink-0 min-[1100px]:hidden" style="border-color:var(--line)">
        <button type="button" class="room-menu ghost px-2 py-1" onclick={() => (sidePeek = !sidePeek)} aria-label={t.ui.menu}>
          <Menu size={18} />
        </button>
        <span class="text-sm font-semibold">{t.ui.youwonAssistant}</span>
      </div>
      <AssistantView
        {activeRoom}
        {lang}
        {t}
        onSummonCouncil={() => switchSection("council")}
        onOpenSettings={(tb) => (settingsTab = tb)}
        onSelectRoom={(rid) => loadRoom(rid, true)}
        onToast={toast}
      />

    {:else if mode === "work" && activeRoom}
      <div class="flex items-center gap-2 px-3 py-1.5 border-b shrink-0 min-[1100px]:hidden" style="border-color:var(--line)">
        <button type="button" class="room-menu ghost px-2 py-1" onclick={() => (sidePeek = !sidePeek)} aria-label={t.ui.menu}>
          <Menu size={18} />
        </button>
        <span class="text-sm font-semibold truncate">{activeRoom.room_kind === "assistant" ? t.ui.youwonAssistant : activeRoom.title}</span>
      </div>
      {#if chooseProject}
        <section class="m-auto max-w-md p-5 grid gap-4">
          <h2 style="font:var(--h2)">{t.ui.workspace}</h2>
          <p>{t.ui.currentRoom} <strong>{activeRoom.room_kind === "assistant" ? t.ui.youwonAssistant : activeRoom.title}</strong></p>
          <p class="break-all">{activeRoom.project_dir || t.folderNone} · {activeRoom.access_mode === "full" ? t.fullAccess : t.readonly}</p>
          <button class="btn-main" onclick={() => createNewRoom("work")}>{t.ui.createProject}</button>
          <button class="btn-sec" onclick={() => openWork()}>{t.ui.continueInThisRoom}</button>
        </section>
      {:else}
      {#await import("./components/WorkMode.svelte")}
        <p role="status">{t.ui.loading}</p>
      {:then module}
      {#key activeRoom.id}
      <module.default
        room={activeRoom}
        allRooms={rooms}
        {messages}
        {theme}
        {busy}
        initialTab={workInitialTab}
        initialFile={workInitialFile}
        {t}
        onRoomChanged={(r) => (activeRoom = r)}
        onRefreshRoom={async () => { if (activeRoom) await loadRoom(activeRoom.id, false); }}
        onOpenDrawer={() => (showDrawer = true)}
        onToast={toast}
      />

      {/key}
      {:catch}
        <p role="alert">{t.ui.couldNotLoadWorkspaceReopenThis}</p>
      {/await}
      {/if}
    {:else if activeRoom}
      <!-- Top Bar (Council or Free Chat) -->
      <header class="flex items-center gap-2 px-4 py-2 border-b shrink-0" style="border-color:var(--line)">
        <button
          type="button"
          class="room-menu ghost p-1.5 inline-flex items-center"
          aria-label={t.ui.roomMenu}
          onpointerenter={() => !sidePinned && peekSide(true, 80)}
          onclick={() => {
            if (window.innerWidth < 1100) sidePeek = !sidePeek;
            else { sidePinned = !sidePinned; sidePeek = false; }
          }}
        >
          <Menu size={18} />
        </button>
        <h1 class="truncate flex-1 min-w-0" style="font:var(--h1)">{activeRoom.room_kind === "assistant" ? t.ui.youwonAssistant : activeRoom.title}</h1>

        {#if activeRoom.yolo_mode}
          <span class="text-xs px-2 py-0.5 rounded-lg font-semibold" style="background:var(--risk);color:#fff">YOLO</span>
        {/if}

        {#if mode === "chat"}
          <select
            class="px-2.5 py-1 rounded-xl border text-xs"
            style="background:var(--field);border-color:var(--line)"
            bind:value={freeChatSeatId}
            title={t.ui.chatModel}
          >
            {#each activeRoom.seats as s}
              <option value={s.id}>{s.name} ({s.model || s.provider_id})</option>
            {/each}
          </select>
        {:else}
          <!-- Single top-right Рядом / Лентой toggle -->
          <div class="flex items-center gap-0.5 p-0.5 rounded-xl border text-xs shrink-0" style="background:var(--field);border-color:var(--line)">
            <button
              type="button"
              class="px-2 py-1 rounded-lg inline-flex items-center gap-1"
              style:background={feedView === "columns" ? "var(--active)" : "transparent"}
              style:color={feedView === "columns" ? "var(--ink)" : "var(--soft)"}
              onclick={() => { feedView = "columns"; saveUiPrefs({ feed_view: "columns" }); }}
              title={t.ui.repliesSideBySide}
            >
              <Columns2 size={13} /> <span class="hidden sm:inline">{t.columnsView}</span>
            </button>
            <button
              type="button"
              class="px-2 py-1 rounded-lg inline-flex items-center gap-1"
              style:background={feedView === "feed" ? "var(--active)" : "transparent"}
              style:color={feedView === "feed" ? "var(--ink)" : "var(--soft)"}
              onclick={() => { feedView = "feed"; saveUiPrefs({ feed_view: "feed" }); }}
              title={t.ui.repliesInASingleFeed}
            >
              <AlignJustify size={13} /> <span class="hidden sm:inline">{t.feedView}</span>
            </button>
          </div>
        {/if}

        <button type="button" class="ghost p-1.5 inline-flex items-center" onclick={() => applyTheme(theme === "dark" ? "light" : "dark")} title={theme === "dark" ? t.lightTheme : t.darkTheme}>
          {#if theme === "dark"}<Sun size={16} />{:else}<Moon size={16} />{/if}
        </button>
        <button type="button" class="ghost text-xs inline-flex items-center gap-1.5" onclick={() => (showDrawer = !showDrawer)}>
          <SlidersHorizontal size={15} /> <span class="hidden sm:inline">{t.tuneCouncil}</span>
        </button>
      </header>

      <!-- 3D Council Chamber (only in Council mode, not ordinary free chat) -->
      {#if mode === "council"}
        {#await import("./components/CouncilHall.svelte")}
          <p role="status">{t.ui.loading}</p>
        {:then module}
        <module.default
          room={activeRoom}
          {liveSeats}
          step={hallStep}
          {handoff}
          {theme}
          compact={hallCompact}
          listeningMode={recording ? 2 : composerFocused && draft.trim() ? 1 : 0}
          {t}
          onToggleCompact={() => { hallCompact = !hallCompact; saveUiPrefs({ hall_compact: hallCompact }); }}
          onPortraitsReady={(p) => (portraits = p)}
          bind:loadingCast={portraitsLoading}
        />
        {:catch}
          <p role="alert">{t.ui.hallUnavailableYouCanStillJoin}</p>
        {/await}
      {/if}

      <!-- Discussion Feed + Scroll-synced Timeline Rail + Floating Top/Bottom Scroll Buttons -->
      <div class="talk">
        <TimelineRail marks={timelineMarks} activeId={activeMarkId} onJump={jumpToMark} />

        <div class="feed-wrap" bind:this={feedWrapEl} onscroll={onFeedScroll}>
          <div class="feed">
            {#if activeRoom.round_status === "interrupted"}
              <div class="p-3.5 rounded-2xl border flex items-center justify-between gap-3 flex-wrap text-sm" style="background:var(--card);border-color:var(--risk)">
                <span class="inline-flex items-center gap-2"><AlertTriangle size={16} style="color:var(--risk-text)" /> {t.interruptedBanner}</span>
                <button type="button" class="btn-main text-xs" onclick={resumeInterrupted}>{t.resumeRound}</button>
              </div>
            {/if}

            <!-- Approval Cards -->
            {#each approvals as card (card.id)}
              <div class="p-4 rounded-2xl border flex flex-col gap-2.5" style="background:var(--card);border-color:var(--risk)">
                <div class="font-semibold text-sm" style="color:var(--risk-text)">
                  {card.send ? `${t.ui.confirmSending} ${card.send.connection} → ${card.send.tool}` : t.ui.confirmExecutorCommand}
                </div>
                {#if card.reason}<div class="text-xs inline-flex items-center gap-1" style="color:var(--risk-text)"><AlertTriangle size={13} /> {card.reason}</div>{/if}
                <pre class="text-xs p-2.5 rounded-xl overflow-x-auto" style="background:var(--field)">{card.command}</pre>
                {#if card.send?.files?.length}
                  <div class="text-xs" style="color:var(--soft)">{t.ui.filesLabelText} {card.send.files.join(", ")}</div>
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
                {mode === "chat" ? t.ui.chooseAModelAboveAndAsk : t.emptyRoomHint}
              </div>
            {/if}

            {#each feedBlocks as block (block.id)}
              {#if newDays.has(block.messages[0].id)}<DayLine iso={block.messages[0].created_at} {t} />{/if}
              {#if block.kind === "ask"}
                <section id={block.id} class="msg">
                  <div class="ask-bubble">
                    <MarkdownView content={block.messages[0].content} roomId={activeRoom.id} onOpenFile={(p) => openWork("files", p)} onToast={toast} />
                  </div>
                  <MsgFoot iso={block.messages[0].created_at} text={block.messages[0].content} {t} end onToast={toast} />
                </section>
              {:else if block.kind === "system"}
                <section id={block.id} class="msg">
                  <div class="p-4 rounded-2xl border text-sm" style="background:var(--card);border-color:var(--line)">
                    <MarkdownView content={block.messages[0].content} roomId={activeRoom.id} onToast={toast} />
                  </div>
                  <MsgFoot iso={block.messages[0].created_at} text={block.messages[0].content} {t} onToast={toast} />
                </section>
              {:else}
                <section id={block.id} class="flex flex-col gap-3">
                  {#if mode === "council"}
                    <div class="flex items-baseline flex-wrap gap-2">
                      <h2 style="font:var(--h2)">{block.title}</h2>
                      <span class="text-xs flex-1" style="color:var(--soft)">
                        {block.roundNum === 1 ? t.r1Lead : t.r2Lead}{block.note ? ` · ${block.note}` : ""}
                      </span>
                    </div>
                  {/if}

                  <div
                    class="replies-grid"
                    class:columns={mode === "council" && feedView === "columns"}
                    class:feed={mode === "chat" || feedView === "feed"}
                  >
                    {#each block.messages as msg, i (msg.id)}
                      {#if i && newDays.has(msg.id)}<DayLine iso={msg.created_at} {t} />{/if}
                      <MessageCard
                        message={msg}
                        seat={activeRoom.seats.find((s) => s.id === msg.sender)}
                        portrait={portraits[msg.sender]}
                        portraitLoading={mode === "council" && portraitsLoading}
                        roomId={activeRoom.id}
                        {t}
                        collapsible={mode === "council" && feedView === "columns" && block.messages.length > 1}
                        expanded={expandedByRound[block.id] === msg.id}
                        onToggleExpand={() => toggleExpandCard(block.id, msg.id)}
                        onOpenFile={(p) => openWork("files", p)}
                        onOpenRollback={() => openWork("changes")}
                        onToast={toast}
                      />
                    {/each}
                  </div>
                </section>
              {/if}
            {/each}

            <!-- Live Streaming Cards -->
            {#if activeStreamingSeats.length}
              <div class="replies-grid" class:columns={mode === "council" && feedView === "columns"} class:feed={mode === "chat" || feedView === "feed"}>
                {#each activeStreamingSeats as s (s.id)}
                  {@const st = liveSeats[s.id]}
                  <article class="reply-card">
                    <div class="flex items-center gap-2 min-w-0">
                      <span class="w-2.5 h-2.5 rounded-full animate-pulse shrink-0" style:background={s.color || "var(--main)"}></span>
                      <strong class="text-sm">{s.name}</strong>
                      <small class="truncate">{st.status === "speaking" ? t.ui.writing : st.tools.length ? t.ui.thinking : st.detail || t.ui.thinking}</small>
                    </div>
                    <ToolTrail tools={st.tools} {t} live />
                    {#if st.streamText}
                      <MarkdownView content={st.streamText} roomId={activeRoom.id} />
                    {/if}
                  </article>
                {/each}
              </div>
            {/if}

            <!-- Verdict Seal Card -->
            {#if mode === "council" && activeRoom.summary_digest}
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

        <!-- Floating Right-Edge Scroll Up / Down Buttons -->
        {#if feedBlocks.length > 0}
          <div class="scroll-nav-btns">
            <button type="button" onclick={scrollToTop} title={t.ui.goToTop} aria-label={t.ui.scrollUp}>
              <ArrowUp size={16} />
            </button>
            <button type="button" onclick={() => scrollToBottom()} title={t.ui.goToBottom} aria-label={t.ui.scrollDown}>
              <ArrowDown size={16} />
            </button>
          </div>
        {/if}
      </div>

      <!-- Clear Verdict & Handoff Bar (Council mode after Round 1+) -->
      {#if mode === "council" && activeRoom.current_round > 0 && !busy}
        <div class="mx-3 sm:mx-5 mb-1 px-3 py-1.5 rounded-xl border flex items-center justify-between gap-2 flex-wrap text-xs" style="background:var(--card);border-color:var(--line)">
          <div class="flex items-center gap-2 flex-wrap">
            <span style="color:var(--soft)">{t.ui.summarizeWith}</span>
            <select
              class="px-2 py-1 rounded-lg border text-xs"
              style="background:var(--field);border-color:var(--line)"
              bind:value={verdictSeatId}
            >
              {#each activeRoom.seats as s}
                <option value={s.id}>{s.name} ({s.model || s.provider_id})</option>
              {/each}
            </select>
          </div>
          <div class="flex items-center gap-1.5">
            <button type="button" class="btn-sec text-xs py-1 inline-flex items-center gap-1.5" onclick={synthesizeVerdict}>
              <Sparkles size={13} /> {activeRoom.summary_digest ? t.ui.updateVerdict : t.synthesizeVerdict}
            </button>
            <button type="button" class="btn-sec text-xs py-1 inline-flex items-center gap-1.5" onclick={launchWorkFromVerdict}>
              <Briefcase size={13} /> {t.ui.sendToWork}
            </button>
          </div>
        </div>
      {/if}

      <!-- Composer -->
      <div class="composer-box">
        {#if mentionCandidates.length}
          <div class="absolute bottom-full left-3 mb-1.5 p-1.5 rounded-xl border flex gap-1 flex-wrap shadow-lg z-20" style="background:var(--side);border-color:var(--line)">
            <span class="text-[11px] px-1.5 py-1" style="color:var(--soft)">{t.ui.askDirectly}</span>
            {#each mentionCandidates as s}
              <button type="button" class="btn-sec text-xs py-1 px-2" onclick={() => applyMention(s.mention_handle)}>
                {s.mention_handle}
              </button>
            {/each}
          </div>
        {/if}

        <!-- Left @ button to mention any model -->
        {#if mode === "council"}
          <button
            type="button"
            class="ghost p-2 rounded-xl inline-flex items-center justify-center shrink-0"
            style:color={forceMentionMenu ? "var(--main)" : "var(--soft)"}
            onclick={triggerAtButton}
            title={t.ui.selectAModelToMention}
          >
            <AtSign size={18} />
          </button>
        {/if}

        <div class="flex-1 min-w-0 flex flex-col gap-1">
          {#if attachments.length}
            <div class="flex flex-wrap gap-1.5 pt-1">
              {#each attachments as a, idx}
                <span class="text-xs px-2 py-0.5 rounded-lg flex items-center gap-1" style="background:var(--active)">
                  <Paperclip size={11} /> {a.name}
                  <button type="button" class="p-0" onclick={() => (attachments = attachments.filter((_, i) => i !== idx))}><X size={11} /></button>
                </span>
              {/each}
            </div>
          {/if}
          <textarea
            bind:this={composerEl}
            rows="1"
            bind:value={draft}
            placeholder={mode === "chat" ? t.ui.writeAMessage : t.composerPlaceholder}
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

        <label class="ghost p-2 rounded-xl cursor-pointer inline-flex items-center justify-center shrink-0" title={t.attach}>
          <Paperclip size={18} />
          <input type="file" accept="image/*" class="hidden" onchange={(e) => { const f = (e.target as HTMLInputElement).files?.[0]; if (f) uploadImageFile(f); }} />
        </label>

        <button
          type="button"
          class="ghost p-2 rounded-xl inline-flex items-center justify-center shrink-0"
          style:background={recording ? "var(--main)" : undefined}
          style:color={recording ? "var(--on-main)" : undefined}
          onclick={toggleDictation}
          title={recording ? t.stopDictate : t.dictate}
        >
          {#if recording}<MicOff size={18} />{:else}<Mic size={18} />{/if}
        </button>

        {#if draft.trim()}
          <button
            type="button"
            class="ghost p-2 rounded-xl inline-flex items-center justify-center shrink-0"
            onclick={polishDraft}
            title={t.ui.correctPunctuationAndTechnicalTermsAfterLabel}
          >
            <Wand2 size={17} />
          </button>
        {/if}

        <button
          type="button"
          class="btn-main text-sm inline-flex items-center gap-1.5 shrink-0"
          onclick={mode === "chat" ? () => sendComposer("smart") : primaryAction.fn}
        >
          <Send size={15} />
          <span>{mode === "chat" ? t.send : primaryAction.label}</span>
        </button>
      </div>

      <!-- Thin Status Line -->
      <div class="statusline">
        <button type="button" class="access-toggle" aria-controls="room-access" aria-expanded={showAccess} onclick={() => showAccess = !showAccess}>
          <SlidersHorizontal size={15} /> {t.ui.accessAndNetwork}
        </button>
        <div id="room-access" class:expanded={showAccess}>
        <button type="button" onclick={() => { showAccess = false; showDrawer = true; }}>
          {t.profile}: {activeRoom.discussion_profile === "economy" ? t.profileEconomy : activeRoom.discussion_profile === "deep" ? t.profileDeep : t.profileBalance} ▾
        </button>
        <button type="button" onclick={() => { showAccess = false; showDrawer = true; }}>
          {t.ui.folder} {activeRoom.project_dir ? activeRoom.project_dir.split(/[\\/]/).pop() : "—"} ({activeRoom.access_mode === "full" ? t.fullAccess : t.readonly}) ▾
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1"
          style:color={activeRoom.web_search_enabled ? "var(--main)" : "var(--soft)"}
          onclick={async () => {
            const res = await patch(`/api/rooms/${activeRoom!.id}`, { web_search_enabled: !activeRoom!.web_search_enabled });
            activeRoom = res.room;
          }}
        >
          <Globe size={13} /> {activeRoom.web_search_enabled ? t.internetOn : t.internetOff}
        </button>
        </div>
        <span>{t.ui.cache} {roomStats.cachePct}%</span>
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
  {#key settingsTab}
  <SettingsModal
    initialTab={settingsTab}
    {toastText}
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
  {/key}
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
    onSelectRoom={(rid) => loadRoom(rid, true)}
    onOpenFile={(p) => openWork("files", p)}
  />
{/if}

{#if toastText && !settingsTab}
  <div class="fixed bottom-24 right-4 z-[60] px-4 py-2.5 rounded-xl text-sm shadow-xl border" style="background:var(--side);border-color:var(--main);color:var(--ink)">
    {toastText}
  </div>
{/if}
