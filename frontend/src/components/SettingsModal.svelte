<script lang="ts">
  import { onMount } from "svelte";
  import { del, get, patch, post, put } from "../lib/api";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Lang, Theme } from "../lib/types";

  type Tab = "connections" | "memory" | "voice" | "security" | "doctor" | "help";

  interface Props {
    initialTab?: Tab;
    roomId: string;
    lang: Lang;
    theme: Theme;
    t: Dict;
    onClose: () => void;
    onOpenWizard: () => void;
    onSetLang: (l: Lang) => void;
    onSetTheme: (th: Theme) => void;
    onRefreshApp: () => Promise<void>;
    onToast: (msg: string) => void;
  }

  let {
    initialTab = "connections",
    roomId,
    lang,
    theme,
    t,
    onClose,
    onOpenWizard,
    onSetLang,
    onSetTheme,
    onRefreshApp,
    onToast,
  }: Props = $props();

  let tab = $state<Tab>(initialTab);

  // Connections (API + MCP)
  let statusData = $state<any>(null);
  let integrations = $state<any[]>([]);
  let importCandidates = $state<any[]>([]);
  let selectedImports = $state<Record<string, boolean>>({});
  let apiPreset = $state("openrouter");
  let apiKey = $state("");
  let customName = $state("");
  let customUrl = $state("");
  let mcpName = $state("");
  let mcpTransport = $state<"stdio" | "http" | "sse">("stdio");
  let mcpTarget = $state("");
  let mcpArgs = $state("");

  // Memory / personal preferences
  let prefs = $state<{ key: string; value: string }[]>([]);
  let prefKey = $state("");
  let prefVal = $state("");

  // Voice
  let voice = $state<any>(null);

  // Security permissions
  let perms = $state<any[]>([]);

  // Doctor
  let diag = $state<any>(null);

  // Docs
  let docsList = $state<{ slug: string; title: string }[]>([]);
  let activeDoc = $state("");
  let docContent = $state("");

  async function loadConnections() {
    const [st, integ] = await Promise.all([get("/api/agents/status"), get("/api/integrations")]);
    statusData = st;
    integrations = integ.integrations || [];
  }

  async function connectApi() {
    try {
      const body = apiPreset === "custom" ? { name: customName, base_url: customUrl, key: apiKey } : { app: apiPreset, key: apiKey };
      const res = await post("/api/connections", body);
      apiKey = "";
      onToast(res.message || "Подключено");
      await loadConnections();
      await onRefreshApp();
    } catch (err: any) {
      onToast(err?.message || "Ошибка подключения");
    }
  }

  async function disconnectApi(app: string) {
    try {
      await del(`/api/connections/${app}`);
      await loadConnections();
      await onRefreshApp();
      onToast("Подключение удалено");
    } catch (err: any) {
      onToast(err?.message || "Не удалось удалить");
    }
  }

  async function scanImports() {
    try {
      const res = await get(`/api/integrations/import?room_id=${encodeURIComponent(roomId)}`);
      importCandidates = res.found || [];
      selectedImports = Object.fromEntries(importCandidates.map((c: any) => [c.id, true]));
    } catch (err: any) {
      onToast(err?.message || "Ошибка сканирования");
    }
  }

  async function doImport() {
    const sources = Object.entries(selectedImports)
      .filter(([, v]) => v)
      .map(([k]) => k);
    if (!sources.length) return;
    try {
      const res = await post("/api/integrations/import", { sources, room_id: roomId });
      integrations = res.integrations || [];
      importCandidates = [];
      onToast(`Импортировано подключений: ${res.added}`);
    } catch (err: any) {
      onToast(err?.message || "Ошибка импорта");
    }
  }

  async function addMcpPreset(name: string, transport: "stdio" | "http" | "sse", target: string, args: string[] = []) {
    try {
      const res = await post("/api/integrations", { name, transport, target, args });
      integrations = res.integrations || [];
      onToast(`Подключение ${name} добавлено`);
    } catch (err: any) {
      onToast(err?.message || "Ошибка добавления MCP");
    }
  }

  async function loadPrefs() {
    prefs = (await get("/api/preferences")).preferences || [];
  }

  async function addPref() {
    if (!prefKey.trim() || !prefVal.trim()) return;
    try {
      prefs = (await put("/api/preferences", { key: prefKey, value: prefVal })).preferences || [];
      prefKey = "";
      prefVal = "";
    } catch (err: any) {
      onToast(err?.message || "Ошибка сохранения правила");
    }
  }

  async function loadVoice() {
    voice = await get("/api/voice/status");
  }

  async function updateVoice(patchBody: Record<string, unknown>) {
    voice = await put("/api/voice/settings", patchBody);
    onToast("Настройки голоса сохранены");
  }

  async function loadPerms() {
    perms = (await get("/api/permissions")).permissions || [];
  }

  async function loadDoctor() {
    diag = await get("/api/doctor");
  }

  async function runFix(fixId: string) {
    if (fixId === "open_wizard") {
      onClose();
      onOpenWizard();
      return;
    }
    try {
      const res = await post("/api/doctor/fix", { fix_id: fixId });
      diag = res.diagnostics || (await get("/api/doctor"));
      onToast(res.message || "Готово");
    } catch (err: any) {
      onToast(err?.message || "Не удалось починить");
    }
  }

  async function copyDoctorReport() {
    const res = await get("/api/doctor/report");
    await navigator.clipboard.writeText(res.report || "");
    onToast("Очищенный отчёт скопирован в буфер");
  }

  async function loadDocs() {
    const res = await get(`/api/docs?lang=${lang}`);
    docsList = res.docs || [];
    if (docsList.length) {
      await openDoc(docsList[0].slug);
    }
  }

  async function openDoc(slug: string) {
    activeDoc = slug;
    const res = await get(`/api/docs/${slug}?lang=${lang}`);
    docContent = res.content || "";
  }

  onMount(() => {
    loadConnections();
    loadPrefs();
    loadVoice();
    loadPerms();
    loadDoctor();
    loadDocs();
  });

  $effect(() => {
    lang;
    loadDocs();
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
<div class="backdrop" onclick={(e) => e.target === e.currentTarget && onClose()}>
  <div class="modal-card">
    <header class="flex items-center justify-between px-5 py-3.5 border-b" style="border-color:var(--line)">
      <div class="flex items-center gap-3 flex-wrap">
        <h2 style="font:var(--h2)">{t.settings}</h2>
        <div class="flex gap-1 text-xs">
          <button type="button" class="btn-sec text-xs" onclick={() => onSetTheme(theme === "dark" ? "light" : "dark")}>
            {theme === "dark" ? t.lightTheme : t.darkTheme}
          </button>
          <button type="button" class="btn-sec text-xs" onclick={() => onSetLang(lang === "ru" ? "en" : "ru")}>
            {lang.toUpperCase()}
          </button>
          <button type="button" class="btn-sec text-xs" onclick={() => { onClose(); onOpenWizard(); }}>{t.runWizard}</button>
        </div>
      </div>
      <button type="button" class="ghost text-sm" onclick={onClose}>{t.close}</button>
    </header>

    <div class="flex gap-1 px-4 py-2 border-b overflow-x-auto text-xs" style="border-color:var(--line)">
      {#each [["connections", "Подключения (API + MCP)"], ["memory", "Память и правила"], ["voice", "Голос"], ["security", "Безопасность и доступы"], ["doctor", "Доктор"], ["help", "Помощь"]] as [id, label]}
        <button
          type="button"
          class="px-3 py-1.5 rounded-xl whitespace-nowrap"
          style:background={tab === id ? "var(--main)" : "transparent"}
          style:color={tab === id ? "var(--on-main)" : "var(--soft)"}
          onclick={() => (tab = id as Tab)}
        >
          {label}
        </button>
      {/each}
    </div>

    <div class="flex-1 overflow-y-auto p-5 flex flex-col gap-5">
      {#if tab === "connections"}
        <section class="flex flex-col gap-3">
          <h3 class="font-semibold text-sm">API и локальные модели</h3>
          <div class="grid md:grid-cols-[180px_1fr_auto] gap-2 text-xs">
            <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={apiPreset}>
              <option value="openrouter">OpenRouter (:free + все)</option>
              <option value="anthropic">Anthropic API</option>
              <option value="ollama">Ollama (локально)</option>
              <option value="lmstudio">LM Studio (локально)</option>
              <option value="openai">OpenAI</option>
              <option value="deepseek">DeepSeek</option>
              <option value="groq">Groq (LLM + Whisper)</option>
              <option value="custom">Свой OpenAI-сервер…</option>
            </select>
            {#if apiPreset === "custom"}
              <div class="grid grid-cols-2 gap-2">
                <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={customName} placeholder="Название" />
                <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={customUrl} placeholder="https://server/v1" />
              </div>
            {:else}
              <input
                type="password"
                class="px-2.5 py-2 rounded-xl border"
                style="background:var(--field);border-color:var(--line)"
                bind:value={apiKey}
                placeholder={apiPreset === "ollama" || apiPreset === "lmstudio" ? "Ключ не требуется" : "Вставьте API-ключ (хранится в keyring ОС)"}
              />
            {/if}
            <button type="button" class="btn-main text-xs" onclick={connectApi}>Подключить</button>
          </div>

          <div class="grid gap-2">
            {#each statusData?.connections?.connected || [] as c}
              <div class="flex items-center justify-between p-3 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <div>
                  <strong>{c.name}</strong> · {c.models} моделей · <span style="color:var(--soft)">{c.base_url}</span>
                  {#if c.error}<div style="color:var(--risk-text)">{c.error}</div>{/if}
                </div>
                <button type="button" class="btn-risk text-xs" onclick={() => disconnectApi(c.app)}>Отключить</button>
              </div>
            {/each}
          </div>
        </section>

        <section class="flex flex-col gap-3 pt-3 border-t" style="border-color:var(--line)">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <h3 class="font-semibold text-sm">Подключения MCP (каталог и импорт)</h3>
            <button type="button" class="btn-sec text-xs" onclick={scanImports}>Импортировать мои подключения</button>
          </div>

          <div class="flex flex-wrap gap-2 text-xs">
            <button type="button" class="btn-sec text-xs" onclick={() => addMcpPreset("GitHub", "http", "https://api.githubcopilot.com/mcp/")}>+ GitHub</button>
            <button type="button" class="btn-sec text-xs" onclick={() => addMcpPreset("Notion", "http", "https://mcp.notion.com/mcp")}>+ Notion</button>
            <button type="button" class="btn-sec text-xs" onclick={() => addMcpPreset("Linear", "http", "https://mcp.linear.app/mcp")}>+ Linear</button>
            <button type="button" class="btn-sec text-xs" onclick={() => addMcpPreset("Playwright", "stdio", "npx", ["-y", "@playwright/mcp@latest"])}>+ Playwright</button>
          </div>

          {#if importCandidates.length}
            <div class="p-3 rounded-xl border flex flex-col gap-2 text-xs" style="background:var(--field);border-color:var(--line)">
              <div class="font-semibold">Найдено в Claude / Codex / Antigravity / Cursor:</div>
              {#each importCandidates as item}
                <label class="flex items-center gap-2">
                  <input type="checkbox" bind:checked={selectedImports[item.id]} />
                  <span><strong>{item.name}</strong> ({item.source}) · {item.transport}</span>
                </label>
              {/each}
              <button type="button" class="btn-main text-xs self-start" onclick={doImport}>Импортировать отмеченные</button>
            </div>
          {/if}

          <div class="grid md:grid-cols-[140px_90px_1fr_1fr_auto] gap-1.5 text-xs">
            <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={mcpName} placeholder="Имя MCP" />
            <select class="px-2 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={mcpTransport}>
              <option value="stdio">stdio</option>
              <option value="http">http</option>
              <option value="sse">sse</option>
            </select>
            <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={mcpTarget} placeholder="Команда или https://…" />
            <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={mcpArgs} placeholder="Аргументы через пробел" />
            <button
              type="button"
              class="btn-sec text-xs"
              onclick={() => addMcpPreset(mcpName, mcpTransport, mcpTarget, mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [])}
            >
              Добавить
            </button>
          </div>

          <div class="grid gap-2">
            {#each integrations as it (it.id)}
              <div class="flex items-center justify-between gap-2 p-3 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <div class="min-w-0">
                  <strong>{it.name}</strong> ({it.transport}) · инструментов: {it.tools?.length || 0}
                  {#if it.error}<div style="color:var(--risk-text)">{it.error}</div>{/if}
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  <select
                    class="px-2 py-1 rounded-lg border"
                    style="background:var(--field);border-color:var(--line)"
                    value={it.level}
                    onchange={async (e) => { integrations = (await patch(`/api/integrations/${it.id}`, { level: (e.target as HTMLSelectElement).value })).integrations; }}
                  >
                    <option value="read">Читать</option>
                    <option value="send">Читать и отправлять</option>
                  </select>
                  <button type="button" class="btn-risk text-xs" onclick={async () => { integrations = (await del(`/api/integrations/${it.id}`)).integrations; }}>Удалить</button>
                </div>
              </div>
            {/each}
          </div>
        </section>

      {:else if tab === "memory"}
        <section class="flex flex-col gap-3">
          <h3 class="font-semibold text-sm">Персональная память (уровень 4)</h3>
          <p class="text-xs" style="color:var(--soft)">
            До 10 кратких правил (стек, стиль кода, запреты) — автоматически добавляются в стабильный кэшируемый префикс всех советов.
          </p>
          <div class="grid md:grid-cols-[180px_1fr_auto] gap-2 text-xs">
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={prefKey} placeholder="Например: Стек" />
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={prefVal} placeholder="Python 3.12 + FastAPI + Svelte 5" />
            <button type="button" class="btn-main text-xs" onclick={addPref}>Добавить</button>
          </div>
          <div class="grid gap-1.5">
            {#each prefs as p}
              <div class="flex items-center justify-between p-2.5 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <span><strong>{p.key}:</strong> {p.value}</span>
                <button type="button" class="ghost text-xs" onclick={async () => { prefs = (await del(`/api/preferences/${encodeURIComponent(p.key)}`)).preferences; }}>✕</button>
              </div>
            {:else}
              <p class="text-xs" style="color:var(--soft)">Пока нет сохранённых правил.</p>
            {/each}
          </div>
        </section>

      {:else if tab === "voice"}
        {#if voice}
          <section class="flex flex-col gap-3 text-xs">
            <h3 class="font-semibold text-sm">Голосовая диктовка и синтез (SPEC §8)</h3>
            <div class="p-3 rounded-xl border flex flex-col gap-1" style="background:var(--card);border-color:var(--line)">
              <div>Рекомендуемая модель под {voice.ram_gb} ГБ ОЗУ: <strong>{voice.recommended_model}</strong> (тег whisper.cpp: <code>{voice.whisper_tag}</code>)</div>
              <div>Локальный whisper.cpp: <strong>{voice.local_ready ? "готов" : "не установлен"}</strong> · Облако Groq: <strong>{voice.cloud_ready.groq ? "готов" : "нет ключа"}</strong> · OpenAI: <strong>{voice.cloud_ready.openai ? "готов" : "нет ключа"}</strong></div>
            </div>
            <div class="grid md:grid-cols-3 gap-2">
              <label class="flex flex-col gap-1">
                <span>Движок</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.engine} onchange={(e) => updateVoice({ engine: (e.target as HTMLSelectElement).value })}>
                  <option value="auto">Авто (локально → облако → браузер)</option>
                  <option value="local">Локальный whisper.cpp</option>
                  <option value="groq">Облачный Groq Whisper</option>
                  <option value="openai">Облачный OpenAI Whisper</option>
                  <option value="browser">Web Speech API (браузер)</option>
                </select>
              </label>
              <label class="flex flex-col gap-1">
                <span>Модель Whisper</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.model} onchange={(e) => updateVoice({ model: (e.target as HTMLSelectElement).value })}>
                  {#each Object.entries(voice.models_catalog) as [id, meta]}
                    <option value={id}>{(meta as any).label}</option>
                  {/each}
                </select>
              </label>
              <label class="flex flex-col gap-1">
                <span>Язык диктовки</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.language} onchange={(e) => updateVoice({ language: (e.target as HTMLSelectElement).value })}>
                  <option value="ru">Русский</option>
                  <option value="en">English</option>
                  <option value="auto">Авто</option>
                </select>
              </label>
            </div>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={voice.polish_enabled} onchange={(e) => updateVoice({ polish_enabled: (e.target as HTMLInputElement).checked })} />
              <span>✨ Автоматически «причёсывать» диктовку (пунктуация и IT-термины)</span>
            </label>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={voice.tts_enabled} onchange={(e) => updateVoice({ tts_enabled: (e.target as HTMLInputElement).checked })} />
              <span>🔊 Озвучивать ответы в чате один на один с помощником</span>
            </label>
          </section>
        {/if}

      {:else if tab === "security"}
        <section class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <h3 class="font-semibold text-sm">Доступы к папкам (2 уровня)</h3>
            <button type="button" class="btn-risk text-xs" onclick={async () => { perms = (await post("/api/permissions/revoke-all")).permissions; await onRefreshApp(); onToast("Все права отозваны"); }}>
              Отозвать всё в 1 клик
            </button>
          </div>
          {#each perms as p}
            <div class="flex items-center justify-between gap-2 p-3 rounded-xl border" style="background:var(--card);border-color:var(--line)">
              <div class="min-w-0">
                <div class="font-semibold truncate">{p.path}</div>
                <div style="color:var(--soft)">Уровень {p.trust_level}: {p.trust_level === 2 ? "Чтение и изменение" : "Только чтение"}</div>
                {#each p.warnings || [] as w}
                  <div style="color:var(--risk-text)">⚠ {w}</div>
                {/each}
              </div>
              <button type="button" class="btn-risk text-xs shrink-0" onclick={async () => { perms = (await post("/api/permissions/revoke", { path: p.path })).permissions; await onRefreshApp(); }}>
                Отозвать
              </button>
            </div>
          {:else}
            <p style="color:var(--soft)">Нет активных выданных прав на папки.</p>
          {/each}
        </section>

      {:else if tab === "doctor"}
        <section class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <h3 class="font-semibold text-sm">Диагностика «Доктор»</h3>
            <div class="flex gap-2">
              <button type="button" class="btn-sec text-xs" onclick={loadDoctor}>Перепроверить</button>
              <button type="button" class="btn-sec text-xs" onclick={copyDoctorReport}>Скопировать отчёт (без секретов)</button>
            </div>
          </div>
          {#if diag}
            <div class="grid gap-2">
              {#each diag.checks as c}
                <div class="flex items-center justify-between gap-2 p-3 rounded-xl border" style="background:var(--card);border-color:var(--line)">
                  <div>
                    <div class="font-semibold">
                      {c.status === "ok" ? "✅" : c.status === "warn" ? "⚠️" : "❌"} {c.title}
                    </div>
                    <div style="color:var(--soft)">{c.detail}</div>
                  </div>
                  {#if c.fix}
                    <button type="button" class="btn-sec text-xs shrink-0" onclick={() => runFix(c.fix)}>{c.fix_label || "Починить"}</button>
                  {/if}
                </div>
              {/each}
            </div>
          {/if}
        </section>

      {:else if tab === "help"}
        <section class="grid md:grid-cols-[220px_1fr] gap-4 min-h-[340px]">
          <div class="flex flex-col gap-1">
            {#each docsList as d}
              <button
                type="button"
                class="text-left text-xs px-3 py-2 rounded-xl"
                style:background={activeDoc === d.slug ? "var(--active)" : "transparent"}
                onclick={() => openDoc(d.slug)}
              >
                {d.title}
              </button>
            {/each}
            <button type="button" class="btn-main text-xs mt-3" onclick={() => { onClose(); onOpenWizard(); }}>{t.runWizard}</button>
          </div>
          <div class="p-4 rounded-2xl border overflow-y-auto" style="background:var(--card);border-color:var(--line)">
            <MarkdownView content={docContent} {roomId} {onToast} />
          </div>
        </section>
      {/if}
    </div>
  </div>
</div>
