<script lang="ts">
  // Hidden Electron session: the link between the server and the desktop shell. It draws nothing.
  import { onMount } from "svelte";
  import { connectWs, get, post, put } from "../lib/api";
  import { assistantStore as assistant } from "../lib/assistantStore.svelte";
  import type { ApprovalCard, Lang } from "../lib/types";

  const desktop = (window as any).councilDesktop;
  const send = desktop.send;
  let lang: Lang = "ru";
  const notify = (text: string) => send("notice", text);
  const open = (section: string) => post("/api/assistant/overlay/open-main?section=" + encodeURIComponent(section), {}).catch(e => notify(e.message));
  const cards = new Set<string>();
  function approval(card: ApprovalCard) {
    cards.add(card.id);
    send("approval", card);
  }
  function closed(id: string) {
    cards.delete(id);
    send("closed", id);
  }
  let revision = 0;
  async function reconcile(): Promise<void> {
    const start = revision;
    const { cards: live } = await get("/api/assistant/overlay/pending");
    if (revision !== start) return reconcile();
    for (const id of cards) if (!live.some((c: ApprovalCard) => c.id === id)) closed(id);
    live.forEach(approval);
  }

  function setLang(value: string) {
    lang = value === "en" ? "en" : "ru";
    send("locale", lang);
  }
  // The first reading of the rules takes the built-in model a minute, and a CLI loads for seconds, so the server does it
  // before the first question. The shell says when: hearing and voice are loaded, and the two do not fight for the processor
  const warm = () => post("/api/assistant/brain/warm", {}).catch(() => {});
  let took: any = null, answered = true;
  function timing() {
    if (!took || !answered) return;
    post("/api/assistant/timings", took).catch(() => {});
    took = null;
  }
  async function loadCharacter() {
    const info = await get("/api/assistant/character");
    send("settings", info.settings);
  }
  const readState = () => get("/api/desktop/state").then(s => send("desktop", s)).catch(() => {});

  function handle(ev: any) {
    if (ev.type === "voice_settings") assistant.handleWsEvent(ev);
    if (ev.type === "assistant_turn_failed") send("state", "idle");
    if (ev.type === "assistant_stop_speaking") { assistant.stopSpeaking(); send("quiet"); }
    if (ev.type === "approval_requested") { revision++; approval(ev.approval); }
    if (ev.type === "approval_closed") { revision++; closed(ev.id); }
    if (ev.type === "character_settings") send("settings", ev.settings);
    if (ev.type === "desktop_settings") readState();
    if (ev.type === "assistant_permissions_updated") readState();
    if (ev.type === "ui_prefs" && ev.prefs?.lang) setLang(ev.prefs.lang);
    if (ev.type === "desktop_command") {
      send("command", ev);
      if (ev.command === "rescan") loadCharacter().catch(() => {});
    }
    if (ev.type === "room_idle") send("done");
    if (ev.type === "assistant_message_created") {
      if (ev.message.sender === "user") { answered = false; send("state", "thinking"); }
      else { send("reply", { text: ev.message.content, said: ev.say_id || "" }); answered = true; timing(); }
    }
    if (ev.type === "assistant_say") send("say", { id: ev.id, text: ev.text });
  }

  // more: said over the answer, so it goes on with the last request
  async function say(message: string, more = false) {
    try {
      const res = await post("/api/assistant/chat", { room_id: "", seat_id: "", message, more });
      if (res.command === "stop_speaking") { assistant.stopSpeaking(); send("quiet"); send("state", "idle"); notify(lang === "en" ? "Speech is stopped" : "Озвучка остановлена"); }
      else if (res.command === "hide_assistant") send("hide");
      else if (res.command === "summon_council") { send("state", "idle"); await open("council"); }
      else if (res.command && res.command !== "replaced") send("state", "idle");
      for (const act of res.actions || []) {
        if (act.action === "open_settings" && act.tab) await open("settings:" + act.tab);
        else if (act.ok === false && act.error) notify(act.error);
      }
    } catch (e: any) {
      send("state", "idle");
      notify(e.message);
    }
  }

  const actions: Record<string, (data: any) => unknown> = {
    send: text => say(text),
    more: text => say(text, true),
    warm,
    ready: warm,
    timing: data => { took = data; timing(); },
    open: section => open(section),
    stop: () => { assistant.stopAll(); return post("/api/assistant/stop", {}); },
    patch: changes => put("/api/assistant/character", changes),
    character: on => post(`/api/assistant/overlay/${on ? "start" : "stop"}`, {}),
    speak: text => assistant.speak(text, lang), // no voice of the character: the voice of the system, when it is switched on
    dictate: () => assistant.toggleDictation(text => send("dictation", { on: false, text }), lang, notify),
    async answer(data) {
      if (!cards.has(data.id)) return;
      try {
        await post(`/api/rooms/${data.room}/approvals/${data.id}`, { verdict: data.verdict });
        closed(data.id);
      } catch (e) {
        closed(data.id);
        await reconcile();
        throw e;
      }
    },
  };

  $effect(() => { if (assistant.charState === "speaking") { send("state", "speaking"); return () => send("state", "idle"); } });
  $effect(() => send("level", assistant.talkLevel));
  $effect(() => send("mouth", assistant.mouthTrack
    ? { ...$state.snapshot(assistant.mouthTrack), text: assistant.spokenText } : null));
  $effect(() => { if (assistant.speechEmotion) { send("event", { type: "speech", emotion: assistant.speechEmotion }); return () => send("event", { type: "speech-end" }); } });
  $effect(() => { if (assistant.recording) { send("dictation", { on: true }); return () => send("dictation", { on: false }); } });

  onMount(() => {
    get("/api/ui/prefs").then(p => setLang(p.lang)).catch(() => {});
    assistant.loadHistory();
    desktop.onAction(async (action: string, data: any) => {
      try { await actions[action]?.(data); } catch (e: any) { notify(e.message); }
    });
    const timer = setInterval(readState, 1500); // the character leaves together with the app it is attached to
    const disconnect = connectWs(handle, connected => {
      if (!connected) return;
      reconcile().catch(e => notify(e.message));
      loadCharacter().catch(e => notify(e.message));
      readState();
    });
    return () => { clearInterval(timer); disconnect(); };
  });
</script>
