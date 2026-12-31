<script lang="ts">
  import { onMount, onDestroy } from "svelte";
  import { ChevronDown, ChevronUp } from "@lucide/svelte";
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
    onPortraitsReady?: (portraits: Record<string, string>) => void;
    loadingCast?: boolean;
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
    onPortraitsReady,
    loadingCast = $bindable(true),
  }: Props = $props();

  let stageEl: HTMLDivElement | null = null;
  let hall: any = null;
  let has3d = $state(true);
  let anchors = $state<Record<string, number>>({});
  let portraits = $state<Record<string, string>>({});
  let lastSeatKey = "";

  function seatHero(s: Seat, idx: number): string {
    if (GENIES.includes(s.avatar_id)) return s.avatar_id;
    return GENIES[idx % GENIES.length];
  }

  function sayText(st: LiveSeatState | undefined): string {
    if (!st) return "";
    if (st.status === "done" && st.verdict) {
      return { propose: t.ui.proposal, disagree: t.ui.objects, partial: t.ui.agreesWithReservations, agree: t.ui.for }[st.verdict] || "";
    }
    if (st.status === "reading") {
      const prefix = { web: t.ui.searching, peers: t.ui.reading, code: t.ui.writingLabel, file: t.ui.reading }[st.tool || "file"];
      return `${prefix} ${st.detail}`.trim();
    }
    const map: Record<string, string> = {
      idle: t.ui.listening,
      thinking: t.ui.thinkingLabel,
      speaking: t.ui.replyingLabel,
      done: t.ui.replyReady,
      pass: t.ui.nothingToAdd,
      quota: t.ui.limit,
      handoff: t.ui.passesTheFloor,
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
    if (!hall || loadingCast) return; // nobody sits at the table until the real characters are here
    const key = room.seats.map((s, i) => `${s.id}:${seatHero(s, i)}:${s.color}:${hasCast}`).join("|");
    if (!force && key === lastSeatKey) return;
    lastSeatKey = key;
    const configs = room.seats.map((s, idx) => {
      const hero = hasCast ? seatHero(s, idx) : "";
      const chosenColor = s.color || (hero ? glowOf(hero) : "") || FALLBACK_COLORS[idx % 5];
      return {
        id: s.id,
        hero,
        shape: SHAPES[idx % SHAPES.length],
        color: chosenColor,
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
    loadingCast = true;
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
      syncSeats(true);
    }
  });

  onDestroy(() => {
    hall?.setCompact(true);
  });

  $effect(() => {
    if (hall) hall.setTheme(theme);
  });

  $effect(() => {
    if (hall) hall.setCompact(compact || !has3d);
  });

  $effect(() => {
    if (hall) hall.setListening(listeningMode);
  });

  $effect(() => {
    room.seats;
    syncSeats(false);
  });

  $effect(() => {
    if (hall) {
      step;
      handoff;
      room.current_round;
      liveSeats;
      hall.update(buildHallState());
    }
  });
</script>

<section class="scene" class:compact={compact || !has3d} aria-label={t.councilMode}>
  <div class="stage" bind:this={stageEl} hidden={compact || !has3d} aria-hidden="true">
    {#if loadingCast && has3d}
      <div class="absolute inset-0 z-10 grid place-content-center justify-items-center gap-3 text-sm" style="color:var(--soft)">
        <span class="ring ring-big"></span>
        {t.ui.membersAreTakingTheirSeats}
      </div>
    {/if}
  </div>

  {#if !compact && has3d}
    <div class="plates" hidden={loadingCast}>
      {#each room.seats as s (s.id)}
        {@const st = liveSeats[s.id]}
        <div
          class="plate plate-compact"
          data-status={s.paused_reason ? "quota" : st?.status || "idle"}
          data-verdict={st?.status === "done" ? st.verdict : ""}
          style:transform={anchors[s.id] !== undefined ? `translateX(calc(-50% + ${anchors[s.id].toFixed(1)}px))` : "translateX(-9999px)"}
        >
          <span class="plate-name">
            <span class="plate-dot" style:background={s.color || "var(--main)"}></span>
            <b>{s.name}{#if s.is_executor} ✦{/if}</b>
          </span>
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
          {:else if loadingCast}
            <span class="dot-avatar grid place-items-center"><span class="ring" role="status" aria-label={t.ui.loading}></span></span>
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
      class="ghost fold-btn flex items-center gap-1"
      aria-expanded={!compact}
      onclick={onToggleCompact}
    >
      {#if compact}
        <ChevronDown size={14} /> {t.expandHall}
      {:else}
        <ChevronUp size={14} /> {t.foldHall}
      {/if}
    </button>
  {/if}
</section>
