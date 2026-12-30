<script lang="ts">
  // Hidden Electron session. Only the original Ywon windows draw desktop UI.
  import { onMount } from "svelte";
  import { connectWs, get, post } from "../lib/api";
  import { assistantStore as assistant } from "../lib/assistantStore.svelte";
  import type { ApprovalCard, Lang } from "../lib/types";

  const desktop = (window as any).councilDesktop;
  const send = desktop.send;
  let lang: Lang = "ru";
  const notify = (text: string) => send("notice", text);
  const open = (section: string) => post("/api/assistant/overlay/open-main?section=" + section, {}).catch(e => notify(e.message));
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
  function handle(ev: any) {
    assistant.handleWsEvent(ev);
    if (ev.type === "assistant_turn_failed") send("state", "idle");
    if (ev.type === "assistant_stop_speaking") assistant.stopSpeaking();
    if (ev.type === "approval_requested") { revision++; approval(ev.approval); }
    if (ev.type === "approval_closed") { revision++; closed(ev.id); }
    if (ev.type === "assistant_message_created") {
      if (ev.message.sender === "user") send("state", "thinking");
      else {
        send("state", "idle");
        notify(ev.message.content);
        if (!assistant.sending) assistant.speak(ev.message.content, lang);
      }
    }
  }

  $effect(() => send("state", assistant.charState));
  $effect(() => send("level", assistant.talkLevel));
  $effect(() => send("mouth", assistant.mouthTrack
    ? { ...$state.snapshot(assistant.mouthTrack), text: assistant.spokenText } : null));
  $effect(() => send("event", assistant.speechEmotion
    ? { type:"speech", emotion:assistant.speechEmotion } : { type:"speech-end" }));
  $effect(() => {
    send("event", {type:"mic", open:assistant.recording, speaking:false});
    send("dictation", {on:assistant.recording});
  });

  onMount(() => {
    get("/api/ui/prefs").then(p => { lang = p.lang === "en" ? "en" : "ru"; send("locale",lang); });
    const ready = assistant.loadHistory();
    desktop.onAction(async (action: string, data: any) => {
      try {
        await ready;
        if (action === "home") await open("assistant");
        if (action === "stop") assistant.stopAll();
        if (action === "send") await assistant.sendMessage(data, "", lang, {
          onToast:notify, onHideWidget:()=>send("hide"), onSummonCouncil:()=>open("council"),
          onSelectRoom:()=>open("council"), onOpenSettings:()=>open("settings"),
        });
        if (action === "dictate") await assistant.toggleDictation(text => send("dictation",{on:false,text}), lang, notify);
        if (action === "answer" && cards.has(data.id)) {
          await post(`/api/rooms/${data.room}/approvals/${data.id}`, { verdict:data.verdict });
          closed(data.id);
        }
      } catch (e: any) {
        notify(e.message);
        if (action === "answer") { closed(data.id); await reconcile(); }
      }
    });
    return connectWs(handle, connected => { if (connected) reconcile().catch(e => notify(e.message)); });
  });
</script>
