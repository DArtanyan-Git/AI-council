<script lang="ts">
  import { onMount } from "svelte";

  export interface TimelineMark {
    id: string;
    kind: "ask" | "round" | "verdict";
    title: string;
    note: string;
  }

  interface Props {
    marks: TimelineMark[];
    activeId: string;
    onJump: (id: string) => void;
  }

  let { marks, activeId, onJump }: Props = $props();
  let open = $state(false);
  let hideTimer: number | null = null;

  function show() {
    if (hideTimer) clearTimeout(hideTimer);
    open = true;
  }
  function hide() {
    hideTimer = window.setTimeout(() => (open = false), 200);
  }

  onMount(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown") || !marks.length) return;
      e.preventDefault();
      const idx = Math.max(0, marks.findIndex((m) => m.id === activeId));
      const next = Math.max(0, Math.min(marks.length - 1, idx + (e.key === "ArrowUp" ? -1 : 1)));
      onJump(marks[next].id);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
</script>

{#if marks.length > 0}
  <nav class="rail" aria-label="Навигация по обсуждению" onpointerleave={hide}>
    <div class="dots" onpointerenter={show}>
      {#each marks as m (m.id)}
        <button
          type="button"
          data-kind={m.kind}
          aria-current={m.id === activeId ? "true" : undefined}
          aria-label={`${m.title}. ${m.note}`}
          onclick={() => onJump(m.id)}
        ></button>
      {/each}
    </div>
    {#if open}
      <div class="jump-menu" onpointerenter={show}>
        {#each marks as m (m.id)}
          <button
            type="button"
            class="w-full text-left px-2.5 py-1.5 rounded-xl flex flex-col"
            style:background={m.id === activeId ? "var(--active)" : undefined}
            onclick={() => {
              onJump(m.id);
              open = false;
            }}
          >
            <span class="text-sm truncate" class:font-semibold={m.kind === "ask"} style:color={m.id === activeId ? "var(--main)" : undefined}>
              {m.title}
            </span>
            {#if m.note}
              <small class="truncate">{m.note}</small>
            {/if}
          </button>
        {/each}
      </div>
    {/if}
  </nav>
{/if}
