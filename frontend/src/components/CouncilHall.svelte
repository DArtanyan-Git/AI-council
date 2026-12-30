<script lang="ts">
  import { onMount, onDestroy } from "svelte";
  import { createHall } from "../hall/scene.js";
  import { loadCast, hasCast, GENIES, glowOf, stills } from "../hall/genies.js";
  import type { Dict } from "../lib/i18n";
  import type { LiveSeatState, Room, Seat, Theme } from "../lib/types";

  const SHAPES = ["orb", "cube", "stack", "wide", "gem"];
  const FALLBACK_COLORS = ["#9a7be0", "#f0773f", "#f2b632", "#35b3a6", "#e86a9c"];

  interface Props {
    room: Room;
    liveSeats: Record<string, LiveSeatState>;
    step: "idle" | "run" | "split" | "agree" | "merge" | "verdict";
    handoff: [string, string] | null;
    theme: Theme;
    compact: boolean;
    listeningMode: 0 | 1 | 2;
    t: Dict;
    onToggleCompact: () => void;
    onRenameSeat: (seatId: string, name: string) => Promise<void>;
    onPortraitsReady?: (portraits: Record<string, string>) => void;
  }

  let {
    room,
    liveSeats,
    step,
    handoff,
    theme,
    compact,
    listeningMode,
    t,
    onToggleCompact,
    onRenameSeat,
    onPortraitsReady,
  }: Props = $props();

  let stageEl: HTMLDivElement | null = null;
  let hall: any = null;
  let has3d = $state(true);
  let loadingCast = $state(true);
  let anchors = $state<Record<string, number>>({});
  let portraits = $state<Record<string, string>>({});
  let editingId = $state<string | null>(null);
  let editingVal = $state("");
  let lastSeatKey = "";

  function seatHero(s: Seat, idx: number): string {
    if (GENIES.includes(s.avatar_id)) return s.avatar_id;
    return GENIES[idx % GENIES.length];
  }

  function sayText(st: LiveSeatState | undefined): string {
    if (!st) return "";
    if (st.status === "done" && st.verdict) {
      return { propose: "предложение", disagree: "возражает", partial: "за, но есть риск", agree: "за" }[st.verdict] || "";
    }
    if (st.status === "reading") {
      const prefix = { web: "ищет:", peers: "читает", code: "пишет", file: "читает" }[st.tool || "file"];
      return `${prefix} ${st.detail}`.trim();
    }
    const map: Record<string, string> = {
      idle: "слушает",
      thinking: "думает",
      speaking: "отвечает",
      done: "ответ готов",
      pass: "добавить нечего",
      quota: "лимит",
      handoff: "передаёт слово",
    };
    return `${map[st.status] || ""} ${st.detail || ""}`.trim();
  }

  function buildHallState() {
    const seatsMap: Record<string, any> = {};
    for (const s of room.seats) {
      const st = liveSeats[s.id];
      seatsMap[s.id] = st
        ? {
            status: s.paused_reason ? "quota" : st.status,
            tool: st.tool,
            detail: st.detail,
            verdict: st.verdict,
            progress: st.progress,
            placed: st.placed,
          }
        : { status: s.paused_reason ? "quota" : "idle", tool: "", detail: "", verdict: "", progress: 0, placed: false };
    }
    return { step, round: room.current_round, handoff, seats: seatsMap };
  }

  function syncSeats(force = false) {
    if (!hall) return;
    const key = room.seats.map((s, i) => `${s.id}:${seatHero(s, i)}:${s.color}:${hasCast}`).join("|");
    if (!force && key === lastSeatKey) return;
    lastSeatKey = key;
    const configs = room.seats.map((s, idx) => {
      const hero = hasCast ? seatHero(s, idx) : "";
      return {
        id: s.id,
        hero,
        shape: SHAPES[idx % SHAPES.length],
        color: hero ? glowOf(hero) || s.color || FALLBACK_COLORS[idx % 5] : s.color || FALLBACK_COLORS[idx % 5],
      };
    });
    hall.setSeats(configs);
    const nextPortraits: Record<string, string> = {};
    for (const c of configs) {
      try {
        nextPortraits[c.id] = hall.portrait(c.id) || (stills as Record<string, string>)[c.hero] || "";
      } catch {
        nextPortraits[c.id] = (stills as Record<string, string>)[c.hero] || "";
      }
    }
    portraits = nextPortraits;
    onPortraitsReady?.(nextPortraits);
    hall.update(buildHallState());
  }

  onMount(() => {
    if (!stageEl) {
      loadingCast = false;
      return;
    }
    try {
      hall = createHall(stageEl, (id: string, x: number) => {
        if (Math.abs((anchors[id] ?? -9999) - x) > 0.6) {
          anchors = { ...anchors, [id]: x };
        }
      });
      has3d = hall.has3d;
      hall.setTheme(theme);
      hall.setCompact(compact || !has3d);
      syncSeats(true);
      hall.start();
    } catch (err) {
      console.error("CouncilHall init failed:", err);
      has3d = false;
      loadingCast = false;
      return;
    }
    if (has3d) {
      loadCast()
        .catch(() => false)
        .finally(() => {
          loadingCast = false;
          try {
            syncSeats(true);
          } catch (err) {
            console.error("CouncilHall cast sync failed:", err);
          }
        });
    } else {
      loadingCast = false;
    }
  });

  onDestroy(() => {
    hall?.setCompact(true);
  });

  $effect(() => {
    if (hall) {
      hall.setTheme(theme);
    }
  });

  $effect(() => {
    if (hall) {
      hall.setCompact(compact || !has3d);
    }
  });

  $effect(() => {
    if (hall) {
      hall.setListening(listeningMode);
    }
  });

  $effect(() => {
    room.seats;
    syncSeats(false);
  });

  $effect(() => {
    if (hall) {
      // Touch reactive fields
      step;
      handoff;
      room.current_round;
      liveSeats;
      hall.update(buildHallState());
    }
  });

  function startEdit(s: Seat) {
    editingId = s.id;
    editingVal = s.name;
  }

  async function commitEdit(s: Seat) {
    const val = editingVal.trim();
    editingId = null;
    if (val && val !== s.name) {
      await onRenameSeat(s.id, val);
    }
  }
</script>

<section class="scene" class:compact={compact || !has3d} aria-label={t.councilMode}>
  <div class="stage" bind:this={stageEl} hidden={compact || !has3d} aria-hidden="true">
    {#if loadingCast && has3d}
      <div class="absolute inset-0 grid place-items-center text-sm" style="color:var(--soft)">
        Участники занимают места…
      </div>
    {/if}
  </div>

  {#if !compact && has3d}
    <div class="plates">
      {#each room.seats as s (s.id)}
        {@const st = liveSeats[s.id]}
        <div
          class="plate"
          data-status={s.paused_reason ? "quota" : st?.status || "idle"}
          data-verdict={st?.status === "done" ? st.verdict : ""}
          style:transform={anchors[s.id] !== undefined ? `translateX(calc(-50% + ${anchors[s.id].toFixed(1)}px))` : "translateX(-9999px)"}
        >
          {#if editingId === s.id}
            <input
              bind:value={editingVal}
              maxlength="18"
              aria-label="Имя участника"
              onblur={() => commitEdit(s)}
              onkeydown={(e) => {
                if (e.key === "Enter") commitEdit(s);
                if (e.key === "Escape") editingId = null;
              }}
            />
          {:else}
            <button type="button" title="Нажмите, чтобы переименовать" onclick={() => startEdit(s)}>
              <b>{s.name}{#if s.is_executor} ✦{/if}</b>
            </button>
          {/if}
          <span class="says">{sayText(st)}</span>
        </div>
      {/each}
    </div>
  {:else}
    <div class="strip">
      {#each room.seats as s, idx (s.id)}
        {@const st = liveSeats[s.id]}
        <div class="chip" style:--c={s.color || FALLBACK_COLORS[idx % 5]}>
          {#if portraits[s.id]}
            <img src={portraits[s.id]} alt={s.name} />
          {:else}
            <span class="dot-avatar grid place-items-center font-semibold text-sm">{s.name[0]}</span>
          {/if}
          <div class="min-w-0">
            <div class="font-semibold text-sm truncate">{s.name}{#if s.is_executor} ✦{/if}</div>
            <div class="text-xs truncate" style="color:var(--soft)">{sayText(st) || s.model || s.app}</div>
          </div>
        </div>
      {/each}
    </div>
  {/if}

  {#if has3d}
    <button
      type="button"
      class="ghost fold-btn"
      aria-expanded={!compact}
      onclick={onToggleCompact}
    >
      {compact ? t.expandHall : t.foldHall}
    </button>
  {/if}
</section>
