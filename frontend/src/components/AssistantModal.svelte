<script lang="ts">
  import { post } from "../lib/api";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Room } from "../lib/types";

  interface Props {
    room: Room;
    t: Dict;
    onClose: () => void;
    onSummonCouncil: () => void;
    onToast: (msg: string) => void;
  }

  let { room, t, onClose, onSummonCouncil, onToast }: Props = $props();
  let seatId = $state(room.seats[0]?.id || "");
  let input = $state("");
  let sending = $state(false);
  let speakReplies = $state(true);
  let history = $state<{ role: "user" | "assistant"; content: string }[]>([]);

  function speak(text: string) {
    if (!speakReplies || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/[#*_`]/g, ""));
    u.lang = /[А-Яа-яЁё]/.test(text) ? "ru-RU" : "en-US";
    window.speechSynthesis.speak(u);
  }

  function stopSpeaking() {
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  }

  async function send() {
    const text = input.trim();
    if (!text || sending) return;
    input = "";
    sending = true;
    try {
      const res = await post("/api/assistant/chat", {
        room_id: room.id,
        seat_id: seatId,
        message: text,
        history,
      });
      if (res.command === "stop_speaking") {
        stopSpeaking();
        onToast("Озвучка остановлена (0 токенов)");
        return;
      }
      if (res.command === "summon_council") {
        stopSpeaking();
        onSummonCouncil();
        onClose();
        return;
      }
      if (res.command === "hide_assistant") {
        stopSpeaking();
        onClose();
        return;
      }
      history = [...history, { role: "user", content: text }, { role: "assistant", content: res.reply }];
      speak(res.reply);
    } catch (err: any) {
      onToast(err?.message || "Ошибка помощника");
    } finally {
      sending = false;
    }
  }
</script>

<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
<div class="backdrop" onclick={(e) => e.target === e.currentTarget && onClose()}>
  <div class="modal-card" style="width:min(640px, 100%)">
    <header class="flex items-center justify-between px-4 py-3 border-b gap-2" style="border-color:var(--line)">
      <div class="flex items-center gap-2">
        <h2 style="font:var(--h2)">{t.assistantMode}</h2>
        <select class="text-xs px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={seatId}>
          {#each room.seats.filter((s) => s.transport !== "mcp") as s}
            <option value={s.id}>{s.name}</option>
          {/each}
        </select>
      </div>
      <div class="flex items-center gap-2 text-xs">
        <label class="flex items-center gap-1 cursor-pointer">
          <input type="checkbox" bind:checked={speakReplies} />
          <span>Вслух</span>
        </label>
        <button type="button" class="ghost text-xs" onclick={stopSpeaking}>Тихо</button>
        <button type="button" class="ghost text-xs" onclick={onClose}>{t.close}</button>
      </div>
    </header>

    <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-3 min-h-[280px] max-h-[55vh]">
      {#if !history.length}
        <p class="text-xs" style="color:var(--soft)">
          Чат один на один с выбранным персонажем. Локальные команды за 0 токенов: «замолчи», «собери совет», «спрячься».
        </p>
      {/if}
      {#each history as item}
        <div
          class="p-3 rounded-2xl text-sm max-w-[85%]"
          style:align-self={item.role === "user" ? "flex-end" : "flex-start"}
          style:background={item.role === "user" ? "var(--active)" : "var(--card)"}
          style="border:1px solid var(--line)"
        >
          <MarkdownView content={item.content} roomId={room.id} {onToast} />
        </div>
      {/each}
    </div>

    <form class="flex gap-2 p-3 border-t" style="border-color:var(--line)" onsubmit={(e) => { e.preventDefault(); send(); }}>
      <input
        class="flex-1 px-3 py-2 rounded-xl border text-sm"
        style="background:var(--field);border-color:var(--line)"
        bind:value={input}
        placeholder="Спросите помощника или скажите «собери совет»…"
      />
      <button type="submit" class="btn-main text-xs" disabled={sending || !input.trim()}>
        {sending ? "…" : t.send}
      </button>
    </form>
  </div>
</div>
