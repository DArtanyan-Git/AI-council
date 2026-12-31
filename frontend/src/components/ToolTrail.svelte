<script lang="ts">
  import { Check, ChevronDown, ChevronRight, LoaderCircle, X } from "@lucide/svelte";
  import type { Dict } from "../lib/i18n";
  import type { ToolUse } from "../lib/types";

  /** What an agent does or has done: one line. The commands themselves are seen only after a click. */
  interface Props {
    tools: ToolUse[];
    t: Dict;
    live?: boolean;
  }
  let { tools, t, live = false }: Props = $props();
  let open = $state(false);

  function kind(tool: ToolUse): keyof Dict["ui"]["steps"] {
    const name = tool.name.toLowerCase();
    if (tool.status === "searching_web" || /web|url|browser/.test(name)) return "web";
    if (/bash|shell|command|terminal|exec/.test(name)) return "command";
    if (/edit|write|replace|patch|file_change|create_file/.test(name)) return "edit";
    if (/grep|glob|search|find|list/.test(name)) return "search";
    if (/read|view/.test(name)) return "read";
    return "other";
  }
  const label = (tool: ToolUse) => kind(tool) === "other" ? tool.name : t.ui.steps[kind(tool)];
  const last = $derived(tools[tools.length - 1]);
  const failed = $derived(tools.filter((x) => !x.ok).length);
</script>

{#if last}
  <div class="trail">
    <button type="button" class="trail-line" aria-expanded={open} onclick={() => (open = !open)}>
      {#if live}<LoaderCircle size={14} class="shrink-0 animate-spin" />{/if}
      {#if live}
        <span class="trail-now"><b>{label(last)}</b> {last.detail === last.name ? "" : last.detail}</span>
      {:else}
        <span class="trail-now">{t.ui.stepsDone}: {tools.length}{failed ? ` · ${t.ui.stepsFailed}: ${failed}` : ""}</span>
      {/if}
      {#if open}<ChevronDown size={14} class="shrink-0" />{:else}<ChevronRight size={14} class="shrink-0" />{/if}
    </button>
    {#if open}
      <ol class="trail-list">
        {#each tools as tool, i (i)}
          <li>
            {#if tool.running}<LoaderCircle size={13} class="animate-spin" />
            {:else if tool.ok}<Check size={13} style="color:var(--ok)" />
            {:else}<X size={13} style="color:var(--risk-text)" />{/if}
            <span><b>{label(tool)}</b>{#if tool.detail && tool.detail !== tool.name}{" "}<code>{tool.detail}</code>{/if}</span>
          </li>
        {/each}
      </ol>
    {/if}
  </div>
{/if}

<style>
  .trail { min-width: 0; font-size: .8125rem; color: var(--soft); }
  .trail-line { display: flex; align-items: center; gap: .4rem; max-width: 100%; padding: .2rem .45rem; margin-left: -.45rem; border-radius: 8px; text-align: left; }
  .trail-line:hover { background: var(--active); color: var(--ink); }
  .trail-now { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  b { font-weight: 500; }
  .trail-list { margin: .3rem 0 0; padding: .55rem .7rem; list-style: none; display: grid; grid-template-columns: minmax(0, 1fr); gap: .35rem; max-height: 19rem; overflow-y: auto; background: var(--field); border-radius: 12px; }
  .trail-list li { display: grid; grid-template-columns: 13px minmax(0, 1fr); gap: .5rem; align-items: start; }
  .trail-list li > :global(svg) { margin-top: .22rem; }
  code { background: none; padding: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
</style>
