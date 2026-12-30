<script lang="ts">
  import { FileText, Search } from "@lucide/svelte";
  import { get } from "../lib/api";

  interface Props {
    roomId: string;
    onClose: () => void;
    onSelectRoom: (roomId: string) => void;
    onOpenFile: (path: string) => void;
  }

  let { roomId, onClose, onSelectRoom, onOpenFile }: Props = $props();
  let query = $state("");
  let result = $state<{ rooms: any[]; messages: any[]; files: any[] }>({ rooms: [], messages: [], files: [] });
  let loading = $state(false);
  let timer: number | null = null;

  function searchNow() {
    if (timer) clearTimeout(timer);
    const q = query.trim();
    if (!q) {
      result = { rooms: [], messages: [], files: [] };
      return;
    }
    timer = window.setTimeout(async () => {
      loading = true;
      try {
        result = await get(`/api/search?q=${encodeURIComponent(q)}&room_id=${encodeURIComponent(roomId)}`);
      } finally {
        loading = false;
      }
    }, 140);
  }
</script>

<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
<div class="backdrop" onclick={(e) => e.target === e.currentTarget && onClose()}>
  <div class="modal-card" style="width:min(680px, 100%)">
    <div class="flex items-center gap-2 px-4 py-3 border-b" style="border-color:var(--line)">
      <Search size={16} style="color:var(--soft)" />
      <input
        class="flex-1 bg-transparent border-0 outline-none text-base"
        placeholder="Поиск по комнатам, решениям (FTS5) и файлам проекта…"
        bind:value={query}
        oninput={searchNow}
        onkeydown={(e) => e.key === "Escape" && onClose()}
      />
      <button type="button" class="ghost text-xs" onclick={onClose}>Esc</button>
    </div>

    <div class="p-3 max-h-[65vh] overflow-y-auto flex flex-col gap-3">
      {#if loading}
        <p class="text-xs px-2" style="color:var(--soft)">Ищу…</p>
      {/if}

      {#if result.rooms.length}
        <div>
          <div class="text-xs font-semibold px-2 pb-1" style="color:var(--soft)">Комнаты</div>
          {#each result.rooms as r}
            <button type="button" class="w-full text-left px-3 py-2 rounded-xl hover:bg-black/10 flex justify-between" onclick={() => { onSelectRoom(r.id); onClose(); }}>
              <span class="font-medium text-sm">{r.title}</span>
              <small>{r.project_dir || ""}</small>
            </button>
          {/each}
        </div>
      {/if}

      {#if result.messages.length}
        <div>
          <div class="text-xs font-semibold px-2 pb-1" style="color:var(--soft)">Сообщения и решения (SQLite FTS5)</div>
          {#each result.messages as m}
            <button type="button" class="w-full text-left px-3 py-2 rounded-xl hover:bg-black/10 flex flex-col gap-0.5" onclick={() => { onSelectRoom(m.room_id); onClose(); }}>
              <div class="text-xs font-semibold">{m.room_title} · {m.sender_label} (Раунд {m.round_num})</div>
              <div class="text-xs" style="color:var(--soft)">{m.snippet}</div>
            </button>
          {/each}
        </div>
      {/if}

      {#if result.files.length}
        <div>
          <div class="text-xs font-semibold px-2 pb-1" style="color:var(--soft)">Файлы проекта</div>
          {#each result.files as f}
            <button type="button" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-black/10 text-sm inline-flex items-center gap-2" onclick={() => { onOpenFile(f.path); onClose(); }}>
              <FileText size={14} style="color:var(--soft)" /> {f.path}
            </button>
          {/each}
        </div>
      {/if}

      {#if query.trim() && !loading && !result.rooms.length && !result.messages.length && !result.files.length}
        <p class="text-sm px-2" style="color:var(--soft)">Ничего не найдено.</p>
      {/if}
    </div>
  </div>
</div>
