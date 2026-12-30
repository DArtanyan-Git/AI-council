<script lang="ts">
  import { onMount } from "svelte";
  import { CheckCircle2, Circle } from "@lucide/svelte";
  import { get, patch, post } from "../lib/api";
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

  async function scanPc() {
    busy = true;
    try {
      const [st, loc] = await Promise.all([get("/api/agents/status"), post("/api/connections/detect")]);
      status = st;
      localFound = loc.found || {};
    } finally {
      busy = false;
    }
  }

  async function connectOpenRouterFree() {
    if (!orKey.trim()) return;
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
      onToast(`OpenRouter подключён! Подобрано бесплатных моделей: ${picks.length}`);
      await scanPc();
    } catch (err: any) {
      onToast(err?.message || "Не удалось подключить OpenRouter");
    } finally {
      busy = false;
    }
  }

  async function pickFolder() {
    const res = await post("/api/project/pick-folder", { initial_dir: selectedDir });
    if (res.path) {
      selectedDir = res.path;
      await patch(`/api/rooms/${room.id}`, { project_dir: res.path, access_mode: "readonly" });
      onToast("Папка выбрана (Уровень 1: только чтение)");
    }
  }

  onMount(scanPc);
</script>

<div class="backdrop">
  <div class="modal-card" style="width:min(680px, 100%)">
    <header class="flex items-center justify-between px-5 py-3.5 border-b" style="border-color:var(--line)">
      <h2 style="font:var(--h2)">{t.wizardTitle} · Шаг {step}/4</h2>
      <button type="button" class="ghost text-xs" onclick={onDone}>Пропустить</button>
    </header>

    <div class="p-5 flex flex-col gap-4 text-sm">
      {#if step === 1}
        <p>Выберите язык и оформление «Зала совета» (палитра «Обсидиан, кость и нефрит»):</p>
        <div class="grid grid-cols-2 gap-3">
          <div class="flex flex-col gap-2">
            <strong class="text-xs" style="color:var(--soft)">Язык / Language</strong>
            <div class="flex gap-2">
              <button type="button" class="btn-sec flex-1" style:outline={lang === "ru" ? "2px solid var(--main)" : undefined} onclick={() => onSetLang("ru")}>Русский</button>
              <button type="button" class="btn-sec flex-1" style:outline={lang === "en" ? "2px solid var(--main)" : undefined} onclick={() => onSetLang("en")}>English</button>
            </div>
          </div>
          <div class="flex flex-col gap-2">
            <strong class="text-xs" style="color:var(--soft)">Тема / Theme</strong>
            <div class="flex gap-2">
              <button type="button" class="btn-sec flex-1" style:outline={theme === "dark" ? "2px solid var(--main)" : undefined} onclick={() => onSetTheme("dark")}>{t.darkTheme}</button>
              <button type="button" class="btn-sec flex-1" style:outline={theme === "light" ? "2px solid var(--main)" : undefined} onclick={() => onSetTheme("light")}>{t.lightTheme}</button>
            </div>
          </div>
        </div>

      {:else if step === 2}
        <div class="flex items-center justify-between">
          <strong>Автоскан CLI и локальных серверов</strong>
          <button type="button" class="btn-sec text-xs" disabled={busy} onclick={scanPc}>Обновить скан</button>
        </div>
        <div class="grid gap-2 text-xs">
          {#each (Object.values(status?.cli || {}) as any[]) as c}
            <div class="flex items-center justify-between p-3 rounded-xl border" style="background:var(--card);border-color:var(--line)">
              <span class="inline-flex items-center gap-2">
                {#if c.cli_available}<CheckCircle2 size={14} style="color:var(--ok)" />{:else}<Circle size={14} style="color:var(--soft)" />{/if}
                <strong>{c.name}</strong> — {c.cli_available ? "установлен" : "не найден"}
              </span>
              {#if c.cli_available}
                <button type="button" class="btn-sec text-xs" onclick={() => post(`/api/agents/${c.id}/login`)}>Войти</button>
              {/if}
            </div>
          {/each}
          {#each Object.entries(localFound) as [app, count]}
            <div class="flex items-center justify-between p-3 rounded-xl border" style="background:var(--card);border-color:var(--line)">
              <span class="inline-flex items-center gap-2"><CheckCircle2 size={14} style="color:var(--ok)" /> Найден локальный <strong>{app}</strong> ({count} моделей)</span>
              <button type="button" class="btn-main text-xs" onclick={async () => { await post("/api/connections", { app }); await scanPc(); onToast(`${app} подключён`); }}>Подключить</button>
            </div>
          {/each}
        </div>

      {:else if step === 3}
        <strong>Быстрый старт через OpenRouter (есть бесплатные `:free`)</strong>
        <p class="text-xs" style="color:var(--soft)">
          Ключ сохранится в системном хранилище ОС. Можно пропустить, если вы используете подписки CLI.
        </p>
        <div class="flex gap-2">
          <input type="password" class="flex-1 px-3 py-2 rounded-xl border text-xs" style="background:var(--field);border-color:var(--line)" bind:value={orKey} placeholder="sk-or-v1-…" />
          <button type="button" class="btn-main text-xs" disabled={busy || !orKey.trim()} onclick={connectOpenRouterFree}>
            Подобрать 3 `:free` модели
          </button>
        </div>

      {:else if step === 4}
        <strong>Первая папка проекта (опционально)</strong>
        <p class="text-xs" style="color:var(--soft)">
          По умолчанию папка открывается в безопасном режиме «Уровень 1: Только чтение».
        </p>
        <div class="flex gap-2">
          <input class="flex-1 px-3 py-2 rounded-xl border text-xs" style="background:var(--field);border-color:var(--line)" bind:value={selectedDir} placeholder={t.folderNone} />
          <button type="button" class="btn-sec text-xs" onclick={pickFolder}>Выбрать папку</button>
        </div>
      {/if}
    </div>

    <footer class="flex items-center justify-between px-5 py-3.5 border-t" style="border-color:var(--line)">
      <button type="button" class="btn-sec text-xs" disabled={step === 1} onclick={() => (step -= 1)}>Назад</button>
      {#if step < 4}
        <button type="button" class="btn-main text-xs" onclick={() => (step += 1)}>Далее</button>
      {:else}
        <button type="button" class="btn-main text-xs" onclick={onDone}>Перейти в Зал совета</button>
      {/if}
    </footer>
  </div>
</div>
