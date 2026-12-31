<script lang="ts">
  // Everything about the screen character. The list of the settings and their limits: backend/assistant_core/character.py
  import { onDestroy, onMount } from "svelte";
  import { Brain, Eye, Link2, MessageCircle, Monitor, Package, Play, Plus, Trash2, Volume2 } from "@lucide/svelte";
  import { get, put } from "../lib/api";
  import { assistantStore as store } from "../lib/assistantStore.svelte";
  import { shell, type ShellVoice } from "../lib/shell";
  import CharacterPacks from "./CharacterPacks.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Lang } from "../lib/types";

  interface Props { t: Dict; lang: Lang; onToast: (msg: string) => void }
  let { t, lang, onToast }: Props = $props();
  const c = $derived(t.character);
  const s = $derived(store.character);
  let desk = $state<{ close_to_tray: boolean }>({ close_to_tray: true });
  let live = $state<ShellVoice | null>(null);
  let word = $state("");
  let attaching = $state(false);
  let attachNote = $state("");

  const save = (changes: Record<string, unknown>) => store.setCharacter(changes, onToast);
  const voices = $derived((store.characterInfo?.voices || []).filter((v: any) => v.lang === lang));
  const voiceKey = $derived(lang === "en" ? "voiceIdEn" : "voiceId");
  const voiceReady = $derived(voices.find((v: any) => v.id === s?.[voiceKey])?.ready ?? false);

  async function attach(target: string) {
    attaching = true;
    attachNote = "";
    try { attachNote = await store.attach(target); } catch (e: any) { onToast(e.message); }
    attaching = false;
  }
  async function setTray(on: boolean) {
    try { desk = await put("/api/desktop/settings", { close_to_tray: on }); } catch (e: any) { onToast(e.message); }
  }
  async function listen() {
    if (!(await shell?.say(c.sample))) onToast(c.voiceNotReady);
  }
  function addStress() {
    const marked = word.trim().toLowerCase();
    const plain = marked.replaceAll("+", "");
    if (!plain || plain === marked) { onToast(c.stressHint); return; }
    save({ sayStress: { ...s.sayStress, [plain]: marked } });
    word = "";
  }
  /** A combination is pressed, not typed. */
  function hotkey(e: KeyboardEvent, name: string) {
    if (e.key === "Tab") return;
    e.preventDefault();
    if (e.key === "Backspace" || e.key === "Delete") { save({ [name]: "" }); return; }
    const key = /^Key[A-Z]$/.test(e.code) ? e.code.slice(3) : /^Digit\d$/.test(e.code) ? e.code.slice(5) : /^F\d+$/.test(e.code) || e.code === "Space" ? e.code : "";
    const mods = [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", e.metaKey && "Win"].filter(Boolean);
    if (key && mods.length) save({ [name]: [...mods, key].join("+") });
  }
  // A Mac has no such keys, and Caps Lock there does not tell that it is still held
  const keysOf = (name: string) => Object.entries((c.options as Record<string, Record<string, string>>)[name])
    .filter(([value]) => name !== "pttKey" || !store.characterInfo?.mac || !["capslock", "pause", "scroll"].includes(value))
    .map(([value, label]) => [value, name === "pttKey" && store.characterInfo?.mac ? label.replace("Ctrl", "Control ⌃").replace("Alt", "Option ⌥") : label]);
  type Pace = { who: string; count: number; pause: number | null; hearing: number | null; sentence: number | null; sound: number | null; total: number | null };
  let paces = $state<Pace[]>([]);
  const readPace = () => get("/api/assistant/timings").then((d) => (paces = d.groups)).catch(() => {});
  const seconds = (ms: number | null) => (ms === null ? "—" : `${(ms / 1000).toLocaleString(lang, { maximumFractionDigits: 1 })} ${c.sec}`);
  const readVoice = async () => { live = (await shell?.voice().catch(() => null)) ?? null; };
  let timer: ReturnType<typeof setInterval> | undefined;
  onMount(() => {
    store.loadCharacter().catch((e: any) => onToast(e.message));
    get("/api/desktop/settings").then((d) => (desk = d)).catch(() => {});
    void readPace();
    if (shell) { void readVoice(); timer = setInterval(readVoice, 1500); }
  });
  onDestroy(() => clearInterval(timer));
</script>

{#snippet toggle(name: string)}
  <label class="flex items-start gap-2.5 cursor-pointer">
    <input type="checkbox" checked={s[name]} onchange={(e) => save({ [name]: (e.target as HTMLInputElement).checked })} />
    <span>{(c.fields as Record<string, string>)[name]}</span>
  </label>
{/snippet}
{#snippet select(name: string)}
  <label class="flex items-center justify-between gap-3 flex-wrap">
    <span>{(c.fields as Record<string, string>)[name]}</span>
    <select class="px-2 py-1.5 rounded-lg border text-xs" style="background:var(--field);border-color:var(--line)" value={String(s[name])}
      onchange={(e) => { const v = (e.target as HTMLSelectElement).value; save({ [name]: typeof s[name] === "number" ? Number(v) : v }); }}>
      {#each keysOf(name) as [value, label] (value)}<option {value}>{label}</option>{/each}
    </select>
  </label>
{/snippet}
{#snippet range(name: string, min: number, max: number, step: number, unit: string)}
  <label class="flex items-center justify-between gap-3 flex-wrap">
    <span>{(c.fields as Record<string, string>)[name]}</span>
    <span class="inline-flex items-center gap-2"><input type="range" {min} {max} {step} value={s[name]} onchange={(e) => save({ [name]: Number((e.target as HTMLInputElement).value) })} />
      <span class="w-14 text-right" style="color:var(--soft)">{s[name]}{unit}</span></span>
  </label>
{/snippet}
{#snippet combo(name: string)}
  <label class="flex items-center justify-between gap-3 flex-wrap">
    <span>{(c.fields as Record<string, string>)[name]}</span>
    <input class="px-2 py-1.5 rounded-lg border text-xs w-40 text-center" style="background:var(--field);border-color:var(--line)" readonly value={s[name] || c.off} title={c.hotkeyHint} onkeydown={(e) => hotkey(e, name)} />
  </label>
{/snippet}

{#if s}
  <div class="flex flex-col gap-5 text-xs">
    <section class="flex flex-col gap-3">
      <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><Link2 size={15} /> {c.life}</h3>
      <div class="card">
        {#if store.overlaySupported}
          <div class="flex items-center justify-between gap-3 flex-wrap">
            <span>{store.overlayRunning ? c.onScreen : c.notOnScreen}</span>
            <button type="button" class={store.overlayRunning ? "btn-sec text-xs" : "btn-main text-xs"} onclick={() => store.toggleDesktopOverlay(onToast)}>{store.overlayRunning ? c.hide : c.show}</button>
          </div>
        {:else}
          <p style="color:var(--risk-text)">{c.noShell}</p>
        {/if}
        <label class="flex items-start gap-2.5 cursor-pointer">
          <input type="checkbox" checked={store.permissions.overlay_autostart} onchange={(e) => store.setPermissions({ overlay_autostart: (e.target as HTMLInputElement).checked }, onToast)} />
          <span>{c.autostart}</span>
        </label>
        <label class="flex items-start gap-2.5 cursor-pointer">
          <input type="checkbox" checked={desk.close_to_tray} onchange={(e) => setTray((e.target as HTMLInputElement).checked)} />
          <span>{c.closeToTray}</span>
        </label>
        <label class="flex items-center justify-between gap-3 flex-wrap pt-2 border-t" style="border-color:var(--line)">
          <strong>{c.target}</strong>
          <select class="px-2 py-1.5 rounded-lg border text-xs" style="background:var(--field);border-color:var(--line)" disabled={attaching} value={store.permissions.target_mode} onchange={(e) => attach((e.target as HTMLSelectElement).value)}>
            <option value="ai_council">{c.targetNone}</option>
            {#each store.characterInfo?.targets || [] as target (target.id)}<option value={target.id}>{target.name}</option>{/each}
          </select>
        </label>
        <p style="color:var(--soft)">{store.permissions.target_mode === "ai_council" ? c.targetNoneHint : c.targetHint}</p>
        {#if attachNote}<p role="status">{attachNote}</p>{/if}
        {#if store.permissions.target_mode !== "ai_council"}{@render select("delivery")}{/if}
      </div>
    </section>

    <section class="flex flex-col gap-3">
      <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><Volume2 size={15} /> {c.voice}</h3>
      <div class="card">
        {@render toggle("voiceEnabled")}
        {#if live}
          <p style="color:var(--soft)">{c.now} {live.running && !live.ready ? c.loading : `${live.hears ? c.hears : c.deaf}, ${live.speaks ? c.speaks : c.mute}, ${live.wake ? c.waitsName : c.noName}`}</p>
        {/if}
        <label class="flex items-center justify-between gap-3 flex-wrap">
          <span>{c.fields.voiceId}</span>
          <span class="inline-flex items-center gap-2">
            <select class="px-2 py-1.5 rounded-lg border text-xs" style="background:var(--field);border-color:var(--line)" value={s[voiceKey]} onchange={(e) => save({ [voiceKey]: (e.target as HTMLSelectElement).value })}>
              {#each voices as v (v.id)}<option value={v.id}>{v.label}{v.ready ? "" : ` — ${c.notDownloaded}`}</option>{/each}
            </select>
            {#if shell}<button type="button" class="btn-sec text-xs inline-flex items-center gap-1" onclick={listen}><Play size={12} /> {c.listen}</button>{/if}
          </span>
        </label>
        {#if !voiceReady}<p style="color:var(--risk-text)">{c.voiceMissing}</p>{/if}
        {@render toggle("wakeName")}
        {#if s.wakeName}{@render select("wakeSensitivity")}{@render toggle("wakeReply")}{@render toggle("bargeIn")}{/if}
        {@render toggle("keepListening")}
        {@render select("listenPauseMs")}
        {@render toggle("punctuation")}
        {@render select("pttKey")}
        {@render combo("talkHotkey")}
        {@render combo("stopHotkey")}
        {#if lang === "ru"}
          <div class="flex flex-col gap-2 pt-2 border-t" style="border-color:var(--line)">
            <span>{c.stress}</span>
            <form class="flex gap-2" onsubmit={(e) => { e.preventDefault(); addStress(); }}>
              <input class="flex-1 px-2 py-1.5 rounded-lg border text-xs" style="background:var(--field);border-color:var(--line)" bind:value={word} placeholder="Юв+он" aria-label={c.stress} />
              <button type="submit" class="btn-sec text-xs inline-flex items-center gap-1"><Plus size={12} /> {c.add}</button>
            </form>
            <div class="flex flex-wrap gap-1.5">
              {#each Object.entries(s.sayStress as Record<string, string>) as [plain, marked] (plain)}
                <button type="button" class="btn-sec text-xs inline-flex items-center gap-1" title={c.packRemove} onclick={() => save({ sayStress: Object.fromEntries(Object.entries(s.sayStress).filter(([k]) => k !== plain)) })}>{marked} <Trash2 size={11} /></button>
              {/each}
            </div>
          </div>
        {/if}
      </div>
    </section>

    <section class="flex flex-col gap-3">
      <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><Package size={15} /> {c.packsTitle}</h3>
      <p style="color:var(--soft)">{c.packsHint}</p>
      <CharacterPacks {t} {lang} {onToast} onChanged={() => store.loadCharacter().catch(() => {})} />
    </section>

    <section class="flex flex-col gap-3">
      <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><Brain size={15} /> {c.brain}</h3>
      <div class="card">
        {@render select("brain")}
        {#if s.brain === "local" && !store.characterInfo?.brain_ready}<p style="color:var(--risk-text)">{c.brainMissing}</p>{/if}
        {#if s.brain !== "local"}{@render select("pace")}<p style="color:var(--soft)">{c.paceHint}</p>{/if}
        {#if paces.length}
          <div class="flex flex-col gap-1.5 pt-2 border-t overflow-x-auto" style="border-color:var(--line)">
            <span>{c.speed}</span>
            <table class="text-left">
              <thead style="color:var(--soft)"><tr>{#each c.speedColumns as name (name)}<th class="pr-3 font-normal">{name}</th>{/each}</tr></thead>
              <tbody>{#each paces as p (p.who)}<tr><td class="pr-3">{p.who} · {p.count}</td><td class="pr-3">{seconds(p.hearing)}</td><td class="pr-3">{seconds(p.sentence ?? p.total)}</td><td class="pr-3">{seconds(p.sound)}</td><td class="pr-3">{seconds(p.total)}</td></tr>{/each}</tbody>
            </table>
          </div>
        {/if}
      </div>
    </section>

    <section class="flex flex-col gap-3">
      <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><Eye size={15} /> {c.look}</h3>
      <div class="card">
        <div class="flex items-center justify-between gap-3 flex-wrap">
          <span>{c.fields.characterId}</span>
          <span class="flex gap-2" role="radiogroup" aria-label={c.fields.characterId}>
            {#each Object.entries(c.options.characterId) as [who, label] (who)}
              <button type="button" role="radio" aria-checked={s.characterId === who} class="who" onclick={() => save({ characterId: who })}>
                <img src="/characters/{who}_original/preview.png" alt="" /> {label}
              </button>
            {/each}
          </span>
        </div>
        <p style="color:var(--soft)">{c.whoHint}</p>
        {@render select("mode")}{@render select("size")}{@render select("placement")}
        {#if s.placement === "corner"}{@render select("corner")}{/if}
        {@render select("glow")}
        {@render range("opacity", 30, 100, 5, "%")}{@render range("energy", 0, 100, 5, "")}
        {@render range("sleepAfterSec", 15, 3600, 15, ` ${c.sec}`)}
        {@render select("fullscreen")}
        {@render toggle("bubbleShow")}{@render toggle("quickBar")}{@render toggle("lookAtCursor")}{@render toggle("lowPower")}
      </div>
    </section>

    <section class="flex flex-col gap-3">
      <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><MessageCircle size={15} /> {c.manner}</h3>
      <div class="card">
        <label class="flex items-center justify-between gap-3 flex-wrap">
          <span>{c.fields.userName}</span>
          <input class="px-2 py-1.5 rounded-lg border text-xs" style="background:var(--field);border-color:var(--line)" maxlength="40" value={s.userName} onchange={(e) => save({ userName: (e.target as HTMLInputElement).value })} />
        </label>
        {@render select("relationship")}
        {#if lang === "ru"}{@render select("address")}{/if}
        {@render range("chattiness", 0, 100, 5, "")}{@render range("humor", 0, 100, 5, "")}
        {@render toggle("greet")}{@render toggle("celebrate")}
      </div>
    </section>
    <p class="inline-flex items-center gap-1.5" style="color:var(--soft)"><Monitor size={13} /> {c.byVoice}</p>
  </div>
{/if}

<style>
  .who { display: grid; justify-items: center; gap: .25rem; width: 6.5rem; padding: .5rem; border-radius: 12px; border: 1px solid var(--line); background: var(--field); }
  .who img { height: 84px; object-fit: contain; }
  .who[aria-checked="true"] { border-color: var(--main); background: var(--active); }
  .card { display: grid; gap: .7rem; padding: .9rem; border-radius: 14px; border: 1px solid var(--line); background: var(--card); }
</style>
