<script lang="ts">

  import { CheckCircle2, Circle } from "@lucide/svelte";
  import { get, patch, post } from "../lib/api";
  import CharacterPacks from "./CharacterPacks.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Lang, Room, Theme } from "../lib/types";

  interface Props {
    room: Room;
    lang: Lang;
    theme: Theme;
    t: Dict;
    onSetLang: (l: Lang) => void;
    onSetTheme: (th: Theme) => void;
    onDone: () => void;
    onToast: (msg: string) => void;
  }

  let { room, lang, theme, t, onSetLang, onSetTheme, onDone, onToast }: Props = $props();
  let step = $state(1);
  let status = $state<any>(null);
  let localFound = $state<Record<string, number>>({});
  let orKey = $state("");
  let busy = $state(false);
  let selectedDir = $state(room.project_dir || "");
  let error = $state("");

  // Something that can answer is already connected: then the built-in model is offered, but not chosen
  const canThink = $derived((Object.values(status?.cli || {}) as any[]).some((c) => c.cli_available) || !!status?.connections?.connected?.length);

  async function scanPc() {
    error = "";
    busy = true;
    try {
      const [st, loc] = await Promise.all([get("/api/agents/status"), post("/api/connections/detect")]);
      status = st;
      localFound = loc.found || {};
    } catch {
      status = null;
      localFound = {};
      error = t.ui.couldNotCheckConnectionsScanAgain;
    } finally {
      busy = false;
    }
  }

  async function connectOpenRouterFree() {
    if (!orKey.trim()) return;
    error = "";
    busy = true;
    try {
      await post("/api/connections", { app: "openrouter", key: orKey.trim() });
      const { models } = await get("/api/models");
      const freeModels = (models || []).filter((m: any) => m.provider_id === "http_openrouter" && m.free && m.tools);
      const picks = freeModels.slice(0, room.seats.length);
      for (let i = 0; i < picks.length; i++) {
        await patch(`/api/rooms/${room.id}/seats/${room.seats[i].id}`, {
          provider_id: "http_openrouter",
          model: picks[i].id,
        });
      }
      onToast(`${t.ui.openrouterConnectedFreeModelsSelected} ${picks.length}`);
      await scanPc();
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotConnectToOpenRouter);
    } finally {
      busy = false;
    }
  }

  async function pickFolder() {
    busy = true;
    error = "";
    try {
      const res = await post("/api/project/pick-folder", { initial_dir: selectedDir });
      if (!res.path) return;
      const saved = await patch(`/api/rooms/${room.id}`, { project_dir: res.path, access_mode: "readonly" });
      selectedDir = saved.room.project_dir;
      onToast(t.ui.folderSelectedWithReadOnlyAccess);
    } catch {
      error = t.ui.couldNotSaveTheFolderSelect;
    } finally {
      busy = false;
    }
  }

  function go(next: number) {
    error = "";
    step = next;
    if (next === 2 && !status) void scanPc();
  }
</script>

<div class="backdrop">
  <div class="modal-card wizard" role="dialog" aria-modal="true" aria-labelledby="wizard-title" style="width:min(680px, 100%)">
    <header class="flex items-center justify-between px-5 py-3.5 border-b" style="border-color:var(--line)">
      <h2 id="wizard-title" style="font:var(--h2)">{t.wizardTitle} {t.ui.step} {step}/5</h2>
      <button type="button" class="ghost text-xs" disabled={busy} onclick={onDone}>{t.ui.skip}</button>
    </header>

    <div class="wizard-body p-5 flex flex-col gap-4 text-sm min-h-0 overflow-y-auto">
      {#if error}<p role="alert">{error}</p>{/if}
      {#if step === 1}
        <p>{t.ui.chooseTheLanguageAndThemeFor}</p>
        <div class="grid sm:grid-cols-2 gap-3">
          <div class="flex flex-col gap-2">
            <strong class="text-xs" style="color:var(--soft)">{t.ui.language}</strong>
            <div class="flex gap-2">
              <button type="button" class="btn-sec flex-1" style:outline={lang === "ru" ? "2px solid var(--main)" : undefined} onclick={() => onSetLang("ru")}>{t.ui.russian}</button>
              <button type="button" class="btn-sec flex-1" style:outline={lang === "en" ? "2px solid var(--main)" : undefined} onclick={() => onSetLang("en")}>English</button>
            </div>
          </div>
          <div class="flex flex-col gap-2">
            <strong class="text-xs" style="color:var(--soft)">{t.ui.theme}</strong>
            <div class="flex gap-2">
              <button type="button" class="btn-sec flex-1" style:outline={theme === "dark" ? "2px solid var(--main)" : undefined} onclick={() => onSetTheme("dark")}>{t.darkTheme}</button>
              <button type="button" class="btn-sec flex-1" style:outline={theme === "light" ? "2px solid var(--main)" : undefined} onclick={() => onSetTheme("light")}>{t.lightTheme}</button>
            </div>
          </div>
        </div>

      {:else if step === 2}
        <div class="flex items-center justify-between">
          <strong>{t.ui.scanCLIToolsAndLocalServers}</strong>
          <button type="button" class="btn-sec text-xs" disabled={busy} onclick={scanPc}>{t.ui.scanAgain}</button>
        </div>
        <div class="grid gap-2 text-xs">
          {#each (Object.values(status?.cli || {}) as any[]) as c}
            <div class="flex items-center justify-between p-3 rounded-xl border" style="background:var(--card);border-color:var(--line)">
              <span class="inline-flex items-center gap-2">
                {#if c.cli_available}<CheckCircle2 size={14} style="color:var(--ok)" />{:else}<Circle size={14} style="color:var(--soft)" />{/if}
                <strong>{c.name}</strong> — {c.cli_available ? t.ui.installed : t.ui.notFound}
              </span>
              {#if c.cli_available}
                <button type="button" class="btn-sec text-xs" onclick={() => post(`/api/agents/${c.id}/login`)}>{t.ui.signIn}</button>
              {/if}
            </div>
          {/each}
          {#each Object.entries(localFound) as [app, count]}
            <div class="flex items-center justify-between p-3 rounded-xl border" style="background:var(--card);border-color:var(--line)">
              <span class="inline-flex items-center gap-2"><CheckCircle2 size={14} style="color:var(--ok)" /> {t.ui.localServiceFound} <strong>{app}</strong> ({count} {t.ui.models}</span>
              <button type="button" class="btn-main text-xs" onclick={async () => { await post("/api/connections", { app }); await scanPc(); onToast(`${app} ${t.ui.connected}`); }}>{t.ui.connect}</button>
            </div>
          {/each}
        </div>

      {:else if step === 3}
        <strong>{t.ui.quickStartWithOpenRouterFreeModels}</strong>
        <p class="text-xs" style="color:var(--soft)">
          {t.ui.theKeyIsStoredInThe}
        </p>
        <div class="flex gap-2">
          <input type="password" class="flex-1 px-3 py-2 rounded-xl border text-xs" style="background:var(--field);border-color:var(--line)" bind:value={orKey} placeholder="sk-or-v1-…" />
          <button type="button" class="btn-main text-xs" disabled={busy || !orKey.trim()} onclick={connectOpenRouterFree}>
            {t.ui.select3FreeModels}
          </button>
        </div>

      {:else if step === 4}
        <strong>{t.character.wizardTitle}</strong>
        <p class="text-xs" style="color:var(--soft)">{t.character.wizardHint}</p>
        <CharacterPacks {t} {lang} {onToast} simple needBrain={!canThink} />

      {:else if step === 5}
        <strong>{t.ui.firstProjectFolderOptional}</strong>
        <p class="text-xs" style="color:var(--soft)">
          {t.ui.theFolderOpensInReadOnly}
        </p>
        <div class="flex gap-2">
          <input class="flex-1 px-3 py-2 rounded-xl border text-xs" style="background:var(--field);border-color:var(--line)" readonly value={selectedDir} title={selectedDir} placeholder={t.folderNone} />
          <button type="button" class="btn-sec text-xs" disabled={busy} onclick={pickFolder}>{t.ui.chooseFolder}</button>
        </div>
      {/if}
    </div>

    <footer class="flex items-center justify-between px-5 py-3.5 border-t" style="border-color:var(--line)">
      <button type="button" class="btn-sec text-xs" disabled={step === 1 || busy} onclick={() => go(step - 1)}>{t.ui.back}</button>
      {#if step < 5}
        <button type="button" class="btn-main text-xs" disabled={busy} onclick={() => go(step + 1)}>{t.ui.next}</button>
      {:else}
        <button type="button" class="btn-main text-xs" disabled={busy} onclick={onDone}>{t.ui.openCouncilHall}</button>
      {/if}
    </footer>
  </div>
</div>
