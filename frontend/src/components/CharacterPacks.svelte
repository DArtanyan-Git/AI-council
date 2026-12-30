<script lang="ts">
  // Parts of the character that are downloaded once: hearing, voices and the built-in model.
  import { onDestroy, onMount } from "svelte";
  import { CheckCircle2, Download, Trash2, X } from "@lucide/svelte";
  import { del, get, post, put } from "../lib/api";
  import type { Dict } from "../lib/i18n";
  import type { Lang } from "../lib/types";

  interface Props {
    t: Dict;
    lang: Lang;
    /** Onboarding: a short choice instead of the whole list. */
    simple?: boolean;
    /** Nothing that can think is connected: offer the built-in model by default. */
    needBrain?: boolean;
    onToast: (msg: string) => void;
    onChanged?: () => void;
  }
  let { t, lang, simple = false, needBrain = true, onToast, onChanged }: Props = $props();
  const c = $derived(t.character);

  interface Part { id: string; title: string; about: string; bytes: number; group: string; state: string; done: number; error: string; shared: boolean; lang?: string }
  let data = $state<{ items: Part[]; bundles: Record<string, Record<Lang, string[]>>; free: number; folder: string; busy: boolean } | null>(null);
  let hearing = $state(true);
  let voice = $state<"voice" | "voice_fast" | "">("voice_fast");
  let brain = $state<boolean | null>(null);
  let timer: ReturnType<typeof setInterval> | undefined;

  const size = (n: number) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} ${c.gb}` : `${Math.max(1, Math.round(n / 1e6))} ${c.mb}`;
  const title = (p: Part) => lang === "en" ? (c.packs as Record<string, string>)[p.id] || p.title : p.title;
  const wantBrain = $derived(brain ?? needBrain);
  const bundle = (name: string) => data?.bundles[name]?.[lang] || [];
  const chosen = $derived([...new Set([...(hearing ? bundle("hearing") : []), ...(voice ? bundle(voice) : []), ...(wantBrain ? bundle("brain") : [])])]
    .map(id => data?.items.find(p => p.id === id)).filter(p => !!p));
  const missing = $derived(chosen.filter(p => p.state !== "ready"));
  const bytes = (parts: Part[]) => parts.reduce((sum, p) => sum + p.bytes, 0);
  const active = $derived((data?.items || []).filter(p => ["downloading", "verifying", "unpacking", "queued"].includes(p.state)));
  // Only what the languages of the app can use: the rest of the catalogue has no voice to choose in the settings
  const useful = $derived(new Set(Object.values(data?.bundles || {}).flatMap(b => [...b.ru, ...b.en]).concat(["tts-piper-en_GB-alba", "tts-piper-en_US-john", "tts-piper-en_US-joe"])));

  async function load() {
    const before = data?.items.filter(p => p.state === "ready").length;
    data = await get("/api/assistant/packs");
    if (before !== undefined && before !== data!.items.filter(p => p.state === "ready").length) onChanged?.();
    if (data!.busy && !timer) timer = setInterval(() => load().catch(() => {}), 1000);
    if (!data!.busy && timer) { clearInterval(timer); timer = undefined; }
  }
  async function run(fn: () => Promise<unknown>) {
    try { await fn(); } catch (e: any) { onToast(e?.message || c.failed); }
    await load().catch(() => {});
  }
  const start = (ids: string[]) => run(() => post("/api/assistant/packs/start", { ids }));
  const cancel = (ids: string[]) => run(() => post("/api/assistant/packs/cancel", { ids }));
  const remove = (id: string) => run(() => del(`/api/assistant/packs/${id}`));
  async function startChosen() {
    // The voice that was chosen here is the voice it will speak with
    if (voice) await put("/api/assistant/character", voice === "voice_fast"
      ? { voiceId: "supertonic-ru-f1", voiceIdEn: "supertonic-en-f1" } : { voiceId: "vosk-female_1", voiceIdEn: "en_US-ljspeech" }).catch((e: any) => onToast(e.message));
    await start(missing.map(p => p.id));
  }
  onMount(() => { load().catch((e: any) => onToast(e.message)); });
  onDestroy(() => clearInterval(timer));
</script>

{#snippet progress(p: Part)}
  <div class="flex flex-col gap-1">
    <div class="flex items-center justify-between gap-2">
      <span>{title(p)}</span>
      <span style="color:var(--soft)">{p.state === "downloading" ? `${size(p.done)} / ${size(p.bytes)}` : (c.packStates as Record<string, string>)[p.state]}</span>
    </div>
    <progress class="w-full" max={p.bytes} value={p.state === "queued" ? 0 : p.done} aria-label={title(p)}></progress>
  </div>
{/snippet}

{#if data}
  {#if simple}
    <div class="grid gap-2 text-xs">
      <label class="flex items-start gap-2.5 p-3 rounded-xl border cursor-pointer" style="background:var(--card);border-color:var(--line)">
        <input type="checkbox" class="shrink-0" bind:checked={hearing} />
        <span><strong>{c.packHearing}</strong> · {size(bytes(bundle("hearing").map(id => data!.items.find(p => p.id === id)!)))}<br /><span style="color:var(--soft)">{c.packHearingHint}</span></span>
      </label>
      <label class="flex items-center gap-2.5 p-3 rounded-xl border flex-wrap" style="background:var(--card);border-color:var(--line)">
        <strong>{c.packVoice}</strong>
        <select class="px-2 py-1 rounded-lg border flex-1" style="background:var(--field);border-color:var(--line)" bind:value={voice}>
          <option value="voice_fast">{c.packVoiceFast} · {size(bytes(bundle("voice_fast").map(id => data!.items.find(p => p.id === id)!)))}</option>
          <option value="voice">{c.packVoiceMain} · {size(bytes(bundle("voice").map(id => data!.items.find(p => p.id === id)!)))}</option>
          <option value="">{c.packVoiceNone}</option>
        </select>
      </label>
      <label class="flex items-start gap-2.5 p-3 rounded-xl border cursor-pointer" style="background:var(--card);border-color:var(--line)">
        <input type="checkbox" class="shrink-0" checked={wantBrain} onchange={(e) => (brain = (e.target as HTMLInputElement).checked)} />
        <span><strong>{c.packBrain}</strong> · {size(bytes(bundle("brain").map(id => data!.items.find(p => p.id === id)!)))}<br /><span style="color:var(--soft)">{c.packBrainHint}</span></span>
      </label>
      {#if active.length}
        {#each active as p (p.id)}{@render progress(p)}{/each}
        <div class="flex items-center gap-2"><button type="button" class="btn-sec text-xs" onclick={() => cancel([])}>{c.packPause}</button><span style="color:var(--soft)">{c.packBackground}</span></div>
      {:else if missing.length}
        <div class="flex items-center gap-3 flex-wrap">
          <button type="button" class="btn-main text-xs inline-flex items-center gap-1.5" disabled={bytes(missing) > data.free} onclick={startChosen}><Download size={14} /> {c.packDownload} {size(bytes(missing))}</button>
          <span style="color:var(--soft)">{c.packFree} {size(data.free)}</span>
        </div>
      {:else if chosen.length}
        <span class="inline-flex items-center gap-1.5"><CheckCircle2 size={14} style="color:var(--ok)" /> {c.packAllReady}</span>
      {/if}
      {#each data.items.filter(p => p.state === "error") as p (p.id)}<p role="alert" style="color:var(--risk-text)">{title(p)}: {p.error}</p>{/each}
    </div>
  {:else}
    <div class="grid gap-2">
      {#each data.items.filter(p => useful.has(p.id) || p.state !== "absent") as p (p.id)}
        <div class="p-3 rounded-xl border flex flex-col gap-1.5" style="background:var(--card);border-color:var(--line)">
          <div class="flex items-start justify-between gap-3">
            <div>
              <div class="font-semibold inline-flex items-center gap-1.5">{#if p.state === "ready"}<CheckCircle2 size={13} style="color:var(--ok)" />{/if} {title(p)}</div>
              {#if lang === "ru"}<div style="color:var(--soft)">{p.about}</div>{/if}
            </div>
            {#if p.state === "ready"}
              {#if p.shared}<span class="shrink-0" style="color:var(--soft)" title={c.packSharedHint}>{c.packShared}</span>
              {:else}<button type="button" class="ghost shrink-0 inline-flex items-center gap-1" title={c.packRemove} aria-label={`${c.packRemove}: ${title(p)}`} onclick={() => remove(p.id)}><Trash2 size={13} /> {size(p.bytes)}</button>{/if}
            {:else if p.state === "absent" || p.state === "error"}
              <button type="button" class="btn-sec text-xs shrink-0 inline-flex items-center gap-1" onclick={() => start([p.id])}><Download size={13} /> {size(p.bytes)}</button>
            {:else}
              <button type="button" class="ghost shrink-0 inline-flex items-center gap-1" onclick={() => cancel([p.id])}><X size={13} /> {c.packPause}</button>
            {/if}
          </div>
          {#if !["ready", "absent", "error"].includes(p.state)}{@render progress(p)}{/if}
          {#if p.error}<p role="alert" style="color:var(--risk-text)">{p.error}</p>{/if}
        </div>
      {/each}
      <p style="color:var(--soft)">{c.packFolder} {data.folder} · {c.packFree} {size(data.free)}</p>
    </div>
  {/if}
{/if}
