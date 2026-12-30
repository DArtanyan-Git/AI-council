<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import {
    AlertTriangle,
    Bell,
    Brain,
    CheckCircle2,
    ChevronDown,
    Download,
    FolderPlus,
    HelpCircle,
    KeyRound,
    LogIn,
    Mic,
    MicOff,
    Monitor,
    Plug,
    RefreshCw,
    Shield,
    Smartphone,
    Stethoscope,
    Trash2,
    Volume2,
    X,
    XCircle,
  } from "@lucide/svelte";
  import { del, get, patch, post, put } from "../lib/api";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Lang, Theme } from "../lib/types";

  type Tab = "connections" | "memory" | "voice" | "remote" | "security" | "doctor" | "help";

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

  // Connections (CLI + API + MCP)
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
  let mcpBusy = $state("");
  let cliRefreshing = $state(false);

  const MCP_PRESETS = [
    {
      name: "GitHub",
      desc: "Чтение задач, PR и кода из репозиториев",
      transport: "http" as const,
      target: "https://api.githubcopilot.com/mcp/",
      args: [] as string[],
    },
    {
      name: "Notion",
      desc: "Доступ к страницам и заметкам Notion",
      transport: "http" as const,
      target: "https://mcp.notion.com/mcp",
      args: [] as string[],
    },
    {
      name: "Linear",
      desc: "Просмотр и обновление задач в Linear",
      transport: "http" as const,
      target: "https://mcp.linear.app/mcp",
      args: [] as string[],
    },
    {
      name: "Playwright",
      desc: "Дополнительный инструмент браузера для проверки сайтов и скриншотов",
      transport: "stdio" as const,
      target: "npx",
      args: ["-y", "@playwright/mcp@latest"],
    },
  ];

  // Memory & Reminders
  let prefs = $state<{ key: string; value: string }[]>([]);
  let prefKey = $state("");
  let prefVal = $state("");
  let reminders = $state<any[]>([]);
  let remTitle = $state("");
  let remWhen = $state("");

  // Voice
  let voice = $state<any>(null);
  let voicePollTimer: number | null = null;

  // Remote (PWA / Tunnel / Tailscale / Telegram)
  let remoteState = $state<any>(null);
  let tunnelMode = $state<"quick" | "named" | "tailscale">("quick");
  let customDomain = $state("");
  let cfToken = $state("");
  let tailscaleHost = $state("");
  let pairDeviceName = $state("Телефон (PWA)");
  let pairAllowWrite = $state(false);
  let pairResult = $state<{ pair_url: string; pin: string; qr_svg: string } | null>(null);
  let tgToken = $state("");
  let tgPrivacyMode = $state<"notifications_only" | "full">("notifications_only");
  let tgFullConfirmed = $state(false);
  let idleMinutes = $state(60);
  let remoteBusy = $state(false);

  // Security permissions & Assistant PC control permissions
  let perms = $state<any[]>([]);
  let assistantPerms = $state<any>({
    open_links_apps: true,
    read_screen: false,
    input_control: false,
    app_control: true,
    target_mode: "ai_council",
  });

  // Voice dictation inside Settings inputs (Memory & Reminders)
  let activeMicField = $state<"pref" | "rem" | null>(null);
  let fieldSpeechRec: any = null;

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

  async function refreshCliStatus() {
    cliRefreshing = true;
    try {
      statusData = await post("/api/agents/refresh");
      await loadDoctor();
      await onRefreshApp();
      onToast("Статус подключений обновлён");
    } finally {
      cliRefreshing = false;
    }
  }

  async function launchCliLogin(appId: string, name: string) {
    try {
      const res = await post(`/api/agents/${appId}/login`);
      onToast(res.message || `Открыто окно входа для ${name}. После входа нажмите «Обновить статус».`);
    } catch (err: any) {
      onToast(err?.message || "Не удалось открыть окно входа");
    }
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
      if (!importCandidates.length) {
        onToast("В других приложениях (Claude, Codex, Antigravity, Cursor) MCP-подключений не найдено");
        return;
      }
      selectedImports = Object.fromEntries(
        importCandidates.filter((c: any) => !c.added).map((c: any) => [c.source, true])
      );
    } catch (err: any) {
      onToast(err?.message || "Ошибка сканирования");
    }
  }

  async function doImport() {
    const sources = Object.entries(selectedImports)
      .filter(([, v]) => v)
      .map(([k]) => k);
    if (!sources.length) {
      onToast("Отметьте хотя бы одно новое подключение для импорта");
      return;
    }
    mcpBusy = "Импортируем и проверяем выбранные сервисы…";
    try {
      const res = await post("/api/integrations/import", { sources, room_id: roomId });
      integrations = res.integrations || [];
      importCandidates = [];
      const probs = (res.problems || []).length ? ` (ошибок: ${res.problems.length})` : "";
      onToast(`Импортировано подключений: ${res.added}${probs}`);
    } catch (err: any) {
      onToast(err?.message || "Ошибка импорта");
    } finally {
      mcpBusy = "";
    }
  }

  async function addMcpPreset(name: string, transport: "stdio" | "http" | "sse", target: string, args: string[] = []) {
    if (!name.trim() || !target.trim()) {
      onToast("Укажите название и команду или адрес сервера");
      return;
    }
    mcpBusy = `Подключаем ${name} и загружаем список инструментов…`;
    try {
      const res = await post("/api/integrations", { name, transport, target, args });
      integrations = res.integrations || [];
      if (name === mcpName) {
        mcpName = "";
        mcpTarget = "";
        mcpArgs = "";
      }
      onToast(`Подключение «${name}» добавлено`);
    } catch (err: any) {
      onToast(err?.message || "Ошибка добавления сервиса");
    } finally {
      mcpBusy = "";
    }
  }

  async function loadMemoryAndReminders() {
    const [p, r] = await Promise.all([get("/api/preferences"), get("/api/reminders")]);
    prefs = p.preferences || [];
    reminders = r.reminders || [];
  }

  async function addPref() {
    if (!prefKey.trim() || !prefVal.trim()) return;
    try {
      prefs = (await put("/api/preferences", { key: prefKey, value: prefVal })).preferences || [];
      prefKey = "";
      prefVal = "";
      onToast("Правило сохранено в память");
    } catch (err: any) {
      onToast(err?.message || "Ошибка сохранения правила");
    }
  }

  async function addReminder() {
    if (!remTitle.trim() || !remWhen) {
      onToast("Укажите текст и время напоминания");
      return;
    }
    try {
      const iso = new Date(remWhen).toISOString();
      reminders = (await post("/api/reminders", { title: remTitle.trim(), remind_at: iso })).reminders || [];
      remTitle = "";
      remWhen = "";
      onToast("Напоминание добавлено");
    } catch (err: any) {
      onToast(err?.message || "Не удалось создать напоминание");
    }
  }

  async function loadVoice() {
    voice = await get("/api/voice/status");
    if (voice?.install?.running && !voicePollTimer) {
      startVoicePolling();
    }
  }

  function startVoicePolling() {
    if (voicePollTimer) clearInterval(voicePollTimer);
    voicePollTimer = window.setInterval(async () => {
      try {
        const res = await get("/api/voice/install-status");
        voice = res.status;
        if (!res.install?.running) {
          if (voicePollTimer) clearInterval(voicePollTimer);
          voicePollTimer = null;
          if (res.install?.stage === "done") {
            onToast(res.install.detail || "Локальная модель распознавания установлена!");
          } else if (res.install?.error) {
            onToast(`Ошибка установки: ${res.install.error}`);
          }
        }
      } catch {
        if (voicePollTimer) clearInterval(voicePollTimer);
        voicePollTimer = null;
      }
    }, 1000);
  }

  async function installLocalVoice() {
    try {
      const res = await post("/api/voice/install", { model: voice?.model });
      voice = res.status;
      startVoicePolling();
      onToast("Начинаем загрузку локального распознавания речи…");
    } catch (err: any) {
      onToast(err?.message || "Не удалось начать загрузку");
    }
  }

  async function updateVoice(patchBody: Record<string, unknown>) {
    voice = await put("/api/voice/settings", patchBody);
    onToast("Настройки голоса сохранены");
  }

  async function loadRemote() {
    try {
      const st = await get("/api/remote/status");
      remoteState = st;
      tunnelMode = st.tunnel?.mode || "quick";
      customDomain = st.tunnel?.custom_domain || st.settings?.custom_domain || "";
      tailscaleHost = st.settings?.tailscale_host || st.tunnel?.tailscale?.dns_name || "";
      tgPrivacyMode = st.telegram?.privacy_mode || "notifications_only";
      tgFullConfirmed = !!st.telegram?.full_confirmed;
      idleMinutes = st.settings?.idle_minutes || 60;
    } catch {
      /* ignore when remote status unavailable */
    }
  }

  async function startTunnel() {
    remoteBusy = true;
    try {
      await post("/api/remote/tunnel/start", {
        mode: tunnelMode,
        custom_domain: customDomain,
        cloudflare_token: cfToken,
        tailscale_host: tailscaleHost,
      });
      cfToken = "";
      await loadRemote();
      onToast("Удалённый канал запущен");
    } catch (err: any) {
      onToast(err?.message || "Не удалось запустить туннель");
    } finally {
      remoteBusy = false;
    }
  }

  async function stopTunnel() {
    remoteBusy = true;
    try {
      await post("/api/remote/tunnel/stop");
      pairResult = null;
      await loadRemote();
      onToast("Туннель остановлен");
    } finally {
      remoteBusy = false;
    }
  }

  async function generateQr() {
    try {
      pairResult = await post("/api/remote/pair/start", {
        device_name: pairDeviceName,
        allow_write: pairAllowWrite,
      });
    } catch (err: any) {
      onToast(err?.message || "Не удалось создать QR-код");
    }
  }

  async function saveTelegramConfig() {
    try {
      await post("/api/remote/telegram/config", {
        token: tgToken.trim() ? tgToken.trim() : undefined,
        privacy_mode: tgPrivacyMode,
        full_confirmed: tgFullConfirmed,
      });
      tgToken = "";
      await loadRemote();
      onToast("Настройки Telegram сохранены");
    } catch (err: any) {
      onToast(err?.message || "Ошибка настроек Telegram");
    }
  }

  async function toggleTelegramBot(run: boolean) {
    remoteBusy = true;
    try {
      await post(run ? "/api/remote/telegram/start" : "/api/remote/telegram/stop");
      await loadRemote();
      onToast(run ? "Telegram-бот запущен" : "Telegram-бот остановлен");
    } catch (err: any) {
      onToast(err?.message || "Ошибка запуска Telegram-бота");
    } finally {
      remoteBusy = false;
    }
  }

  async function approveTelegram(code: string) {
    try {
      await post("/api/remote/telegram/approve", { code, allow_write: false });
      await loadRemote();
      onToast("Устройство Telegram подтверждено");
    } catch (err: any) {
      onToast(err?.message || "Не удалось подтвердить");
    }
  }

  async function rejectTelegram(code: string) {
    await post("/api/remote/telegram/reject", { code });
    await loadRemote();
  }

  async function updateIdleLock() {
    await put("/api/remote/settings", { idle_minutes: Number(idleMinutes) || 60 });
    await loadRemote();
    onToast("Таймер пробуждения ПК сохранён");
  }

  async function signInMcp(it: any) {
    mcpBusy = `Открываем окно входа для ${it.name}…`;
    try {
      const res = await post(`/api/integrations/${it.id}/sign-in`);
      integrations = res.integrations || integrations;
      onToast(res.message || `Вход для ${it.name} выполнен`);
    } catch (err: any) {
      onToast(err?.message || `Не удалось выполнить вход для ${it.name}`);
    } finally {
      mcpBusy = "";
    }
  }

  async function refreshMcp(it: any) {
    mcpBusy = `Проверяем инструменты ${it.name}…`;
    try {
      const res = await post(`/api/integrations/${it.id}/refresh`);
      integrations = res.integrations || integrations;
      onToast(`Список инструментов ${it.name} обновлён`);
    } catch (err: any) {
      onToast(err?.message || `Ошибка обновления ${it.name}`);
    } finally {
      mcpBusy = "";
    }
  }

  function dictateIntoField(target: "pref" | "rem") {
    if (activeMicField === target) {
      fieldSpeechRec?.stop();
      activeMicField = null;
      return;
    }
    if (fieldSpeechRec) {
      try { fieldSpeechRec.stop(); } catch { /* ignore */ }
    }
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      onToast("Голосовой ввод в этом окне использует микрофон браузера. Настройте микрофон в Chrome/Edge.");
      return;
    }
    fieldSpeechRec = new SR();
    fieldSpeechRec.lang = lang === "ru" ? "ru-RU" : "en-US";
    fieldSpeechRec.interimResults = false;
    fieldSpeechRec.onresult = (ev: any) => {
      const raw = ev.results?.[0]?.[0]?.transcript || "";
      if (!raw) return;
      if (target === "pref") {
        prefVal = prefVal ? `${prefVal} ${raw}` : raw;
        if (!prefKey.trim()) prefKey = "Предпочтение";
      } else {
        remTitle = remTitle ? `${remTitle} ${raw}` : raw;
      }
    };
    fieldSpeechRec.onend = () => (activeMicField = null);
    fieldSpeechRec.onerror = () => {
      activeMicField = null;
      onToast("Не удалось получить доступ к микрофону");
    };
    activeMicField = target;
    fieldSpeechRec.start();
  }

  async function loadPerms() {
    const [pRes, aRes] = await Promise.all([
      get("/api/permissions"),
      get("/api/assistant/permissions").catch(() => ({ permissions: assistantPerms })),
    ]);
    perms = pRes.permissions || [];
    if (aRes?.permissions) assistantPerms = aRes.permissions;
  }

  async function addFolderPermission() {
    try {
      const pick = await post("/api/project/pick-folder", {});
      if (!pick?.path) return;
      const res = await post("/api/permissions", { path: pick.path, trust_level: 1 });
      perms = res.permissions || [];
      await onRefreshApp();
      onToast("Папка добавлена (только чтение)");
    } catch (err: any) {
      onToast(err?.message || "Не удалось добавить папку");
    }
  }

  async function changeFolderLevel(path: string, trust_level: number) {
    try {
      const res = await post("/api/permissions", { path, trust_level });
      perms = res.permissions || [];
      await onRefreshApp();
      onToast(trust_level === 2 ? "Уровень изменён: чтение и изменение" : "Уровень изменён: только чтение");
    } catch (err: any) {
      onToast(err?.message || "Не удалось обновить права папки");
    }
  }

  async function saveAssistantPerms(partial: Record<string, unknown>) {
    try {
      const next = { ...assistantPerms, ...partial };
      const res = await put("/api/assistant/permissions", next);
      assistantPerms = res.permissions || next;
      onToast("Разрешения помощника обновлены");
    } catch (err: any) {
      onToast(err?.message || "Ошибка сохранения разрешений");
    }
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
      await loadConnections();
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
    loadMemoryAndReminders();
    loadVoice();
    loadRemote();
    loadPerms();
    loadDoctor();
    loadDocs();
  });

  onDestroy(() => {
    if (voicePollTimer) clearInterval(voicePollTimer);
    try { fieldSpeechRec?.stop(); } catch { /* ignore */ }
  });

  $effect(() => {
    lang;
    loadDocs();
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
<div class="backdrop modal-top" onclick={(e) => e.target === e.currentTarget && onClose()}>
  <div class="modal-card">
    <header class="flex items-center justify-between px-5 py-3.5 border-b shrink-0" style="border-color:var(--line)">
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
      <button type="button" class="ghost text-sm inline-flex items-center gap-1" onclick={onClose}>
        <X size={15} /> {t.close}
      </button>
    </header>

    <div class="settings-tabs">
      <button type="button" class="settings-tab-btn" class:active={tab === "connections"} onclick={() => (tab = "connections")}>
        <Plug size={14} /> Подключения
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "memory"} onclick={() => (tab = "memory")}>
        <Brain size={14} /> Память и напоминания
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "voice"} onclick={() => (tab = "voice")}>
        <Mic size={14} /> Голос
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "remote"} onclick={() => (tab = "remote")}>
        <Smartphone size={14} /> Телефон и Telegram
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "security"} onclick={() => (tab = "security")}>
        <Shield size={14} /> Безопасность
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "doctor"} onclick={() => (tab = "doctor")}>
        <Stethoscope size={14} /> Доктор
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "help"} onclick={() => (tab = "help")}>
        <HelpCircle size={14} /> Помощь
      </button>
    </div>

    <div class="flex-1 overflow-y-auto p-5 flex flex-col gap-5">
      {#if tab === "connections"}
        <!-- 1. Subscriptions / Installed CLI tools -->
        <section class="flex flex-col gap-2.5">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">Подписки (установленные CLI)</h3>
              <p class="text-xs" style="color:var(--soft)">
                Работают по вашим действующим подпискам Claude, Codex и Antigravity. После входа в браузере нажмите «Обновить статус».
              </p>
            </div>
            <button type="button" class="btn-sec text-xs" disabled={cliRefreshing} onclick={refreshCliStatus}>
              {cliRefreshing ? "Проверяем…" : "Обновить статус"}
            </button>
          </div>
          <div class="grid md:grid-cols-3 gap-2 text-xs">
            {#each Object.values(statusData?.cli || {}) as any[] as c (c.id)}
              <div class="p-3 rounded-xl border flex flex-col gap-2 justify-between" style="background:var(--card);border-color:var(--line)">
                <div>
                  <div class="font-semibold text-sm">{c.name}</div>
                  {#if !c.cli_available}
                    <div style="color:var(--soft)">Не установлен на ПК</div>
                  {:else if c.cli_authenticated}
                    <div class="inline-flex items-center gap-1" style="color:var(--ok)"><CheckCircle2 size={13} /> Готов к работе (вход выполнен)</div>
                  {:else}
                    <div class="inline-flex items-center gap-1" style="color:var(--risk-text)"><KeyRound size={13} /> Установлен, нужен вход</div>
                  {/if}
                </div>
                {#if c.cli_available}
                  <button
                    type="button"
                    class={c.cli_authenticated ? "ghost text-xs self-start px-2 py-1" : "btn-main text-xs self-start"}
                    onclick={() => launchCliLogin(c.id, c.name)}
                  >
                    {c.cli_authenticated ? "Сменить аккаунт" : "Войти"}
                  </button>
                {/if}
              </div>
            {/each}
          </div>
        </section>

        <!-- 2. Cloud APIs & Local Models -->
        <section class="flex flex-col gap-3 pt-3 border-t" style="border-color:var(--line)">
          <div>
            <h3 class="font-semibold text-sm">API-ключи и локальные модели (Ollama / LM Studio)</h3>
            <p class="text-xs" style="color:var(--soft)">
              Добавляйте OpenRouter (включая бесплатные модели), прямые API-ключи или полностью локальные модели без интернета. Ключи хранятся в защищённом хранилище паролей ОС.
            </p>
          </div>
          <div class="grid md:grid-cols-[190px_1fr_auto] gap-2 text-xs">
            <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={apiPreset}>
              <option value="openrouter">OpenRouter (есть бесплатные)</option>
              <option value="anthropic">Anthropic (Claude API)</option>
              <option value="ollama">Ollama (локально на ПК)</option>
              <option value="lmstudio">LM Studio (локально на ПК)</option>
              <option value="openai">OpenAI</option>
              <option value="deepseek">DeepSeek</option>
              <option value="groq">Groq (LLM + быстрый Whisper)</option>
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
                placeholder={apiPreset === "ollama" || apiPreset === "lmstudio" ? "Ключ не нужен — просто нажмите «Подключить»" : "Вставьте API-ключ"}
              />
            {/if}
            <button type="button" class="btn-main text-xs" onclick={connectApi}>Подключить</button>
          </div>

          <div class="grid gap-2">
            {#each statusData?.connections?.connected || [] as c}
              <div class="flex items-center justify-between p-3 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <div>
                  <strong>{c.name}</strong> · моделей: {c.models} · <span style="color:var(--soft)">{c.base_url}</span>
                  {#if c.error}<div style="color:var(--risk-text)">{c.error}</div>{/if}
                </div>
                <button type="button" class="btn-risk text-xs" onclick={() => disconnectApi(c.app)}>Отключить</button>
              </div>
            {/each}
          </div>
        </section>

        <!-- 3. External Services (MCP) -->
        <section class="flex flex-col gap-3 pt-3 border-t" style="border-color:var(--line)">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">Внешние сервисы и инструменты (MCP)</h3>
              <p class="text-xs" style="color:var(--soft)">
                Необязательные подключения: позволяют моделям работать с GitHub, Notion, Linear или открывать сайты через браузер. По умолчанию всем доступен только режим чтения.
              </p>
            </div>
            <button type="button" class="btn-sec text-xs" disabled={!!mcpBusy} onclick={scanImports}>
              Импортировать из других ИИ-приложений
            </button>
          </div>

          <div class="grid sm:grid-cols-2 gap-2 text-xs">
            {#each MCP_PRESETS as preset}
              <button
                type="button"
                class="text-left p-2.5 rounded-xl border flex flex-col gap-0.5"
                style="background:var(--card);border-color:var(--line)"
                disabled={!!mcpBusy}
                onclick={() => addMcpPreset(preset.name, preset.transport, preset.target, preset.args)}
              >
                <span class="font-semibold">+ {preset.name}</span>
                <span style="color:var(--soft)">{preset.desc}</span>
              </button>
            {/each}
          </div>

          {#if mcpBusy}
            <div class="p-2.5 rounded-xl border text-xs" style="background:var(--field);border-color:var(--main);color:var(--main)">
              ⏳ {mcpBusy}
            </div>
          {/if}

          {#if importCandidates.length}
            <div class="p-3 rounded-xl border flex flex-col gap-2 text-xs" style="background:var(--field);border-color:var(--line)">
              <div class="font-semibold">Найдено в Claude / Codex / Antigravity / Cursor ({importCandidates.length}):</div>
              {#each importCandidates as item (item.source)}
                <label class="flex items-center gap-2">
                  <input type="checkbox" disabled={item.added} bind:checked={selectedImports[item.source]} />
                  <span>
                    <strong>{item.name}</strong>
                    <span style="color:var(--soft)">({item.app}, {item.transport})</span>
                    {#if item.added}<span class="ml-1" style="color:var(--ok)">· уже добавлено</span>{/if}
                  </span>
                </label>
              {/each}
              <div class="flex gap-2">
                <button type="button" class="btn-main text-xs" disabled={!!mcpBusy} onclick={doImport}>Импортировать отмеченные</button>
                <button type="button" class="ghost text-xs" onclick={() => (importCandidates = [])}>Скрыть список</button>
              </div>
            </div>
          {/if}

          <details class="rounded-xl border p-2.5 text-xs" style="background:var(--field);border-color:var(--line)">
            <summary class="cursor-pointer font-medium inline-flex items-center gap-1.5" style="color:var(--soft)">
              <ChevronDown size={13} /> Для продвинутых: добавить свой MCP-сервер вручную
            </summary>
            <div class="grid md:grid-cols-[140px_90px_1fr_1fr_auto] gap-1.5 pt-2.5">
              <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpName} placeholder="Название" />
              <select class="px-2 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpTransport}>
                <option value="stdio">stdio</option>
                <option value="http">http</option>
                <option value="sse">sse</option>
              </select>
              <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpTarget} placeholder="Команда (npx) или https://…" />
              <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpArgs} placeholder="Аргументы через пробел" />
              <button
                type="button"
                class="btn-sec text-xs"
                disabled={!!mcpBusy}
                onclick={() => addMcpPreset(mcpName, mcpTransport, mcpTarget, mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [])}
              >
                Добавить
              </button>
            </div>
            <p class="mt-1.5 text-[11px]" style="color:var(--soft)">
              Совет: если не знаете команду — просто попросите помощника Ювона в чате подключить нужный MCP-сервер, он подскажет параметры.
            </p>
          </details>

          <div class="grid gap-2">
            {#each integrations as it (it.id)}
              {@const needsAuth = /вход|auth|401|token|oauth|sign/i.test(String(it.error || "")) || (it.transport !== "stdio" && !it.tools?.length)}
              <div class="flex items-center justify-between gap-2 p-3 rounded-xl border text-xs flex-wrap" style="background:var(--card);border-color:var(--line)">
                <div class="min-w-0 flex-1">
                  <strong>{it.name}</strong> ({it.transport}) ·
                  {#if it.tools?.length}
                    <span style="color:var(--ok)">инструментов: {it.tools.length}</span>
                  {:else if it.error}
                    <span style="color:var(--risk-text)">требуется действие</span>
                  {:else}
                    <span style="color:var(--soft)">проверка инструментов…</span>
                  {/if}
                  {#if it.error}<div style="color:var(--risk-text)">{it.error}</div>{/if}
                </div>
                <div class="flex items-center gap-1.5 shrink-0 flex-wrap">
                  {#if needsAuth && it.transport !== "stdio"}
                    <button type="button" class="btn-main text-xs inline-flex items-center gap-1" disabled={!!mcpBusy} onclick={() => signInMcp(it)}>
                      <LogIn size={13} /> Войти
                    </button>
                  {/if}
                  <button type="button" class="btn-sec text-xs inline-flex items-center gap-1" disabled={!!mcpBusy} onclick={() => refreshMcp(it)} title="Перепроверить инструменты">
                    <RefreshCw size={12} />
                  </button>
                  <select
                    class="px-2 py-1 rounded-lg border"
                    style="background:var(--field);border-color:var(--line)"
                    value={it.level}
                    onchange={async (e) => { integrations = (await patch(`/api/integrations/${it.id}`, { level: (e.target as HTMLSelectElement).value })).integrations; }}
                  >
                    <option value="read">Читать</option>
                    <option value="send">Читать и отправлять</option>
                  </select>
                  <button type="button" class="btn-risk text-xs inline-flex items-center gap-1" onclick={async () => { integrations = (await del(`/api/integrations/${it.id}`)).integrations; }}>
                    <Trash2 size={12} /> Удалить
                  </button>
                </div>
              </div>
            {/each}
          </div>
        </section>

      {:else if tab === "memory"}
        <section class="flex flex-col gap-3">
          <div>
            <h3 class="font-semibold text-sm">Что совет помнит о вас</h3>
            <p class="text-xs" style="color:var(--soft)">
              Ваши постоянные предпочтения (стек, стиль кода, правила общения). Вы можете добавлять их здесь или просто написать в чате или помощнику: <em>«Запомни, что я пишу на FastAPI»</em> — они сохранятся автоматически.
            </p>
          </div>
          <div class="grid md:grid-cols-[170px_1fr_auto_auto] gap-2 text-xs items-center">
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={prefKey} placeholder="Тема (например: Стек)" />
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={prefVal} placeholder="Python 3.12 + FastAPI + Svelte 5" />
            <button
              type="button"
              class="btn-sec px-2.5 py-2 inline-flex items-center justify-center"
              style:background={activeMicField === "pref" ? "var(--main)" : undefined}
              style:color={activeMicField === "pref" ? "var(--on-main)" : undefined}
              title="Надиктовать правило голосом"
              onclick={() => dictateIntoField("pref")}
            >
              {#if activeMicField === "pref"}<MicOff size={15} />{:else}<Mic size={15} />{/if}
            </button>
            <button type="button" class="btn-main text-xs" onclick={addPref}>Запомнить</button>
          </div>
          <div class="grid gap-1.5">
            {#each prefs as p}
              <div class="flex items-center justify-between p-2.5 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <span><strong>{p.key}:</strong> {p.value}</span>
                <button type="button" class="ghost text-xs" onclick={async () => { prefs = (await del(`/api/preferences/${encodeURIComponent(p.key)}`)).preferences; }}>✕</button>
              </div>
            {:else}
              <p class="text-xs" style="color:var(--soft)">Пока пусто. Напишите правило выше или попросите помощника в чате: «Запомни…».</p>
            {/each}
          </div>
        </section>

        <section class="flex flex-col gap-3 pt-4 border-t" style="border-color:var(--line)">
          <div>
            <h3 class="font-semibold text-sm">Напоминания</h3>
            <p class="text-xs" style="color:var(--soft)">
              Создавайте напоминания вручную или упоминайте их в чате/помощнику (например: <em>«Напомни через неделю к зубному»</em> или <em>«Напомни завтра в 10:00 позвонить»</em>). В нужное время появится уведомление в приложении и в Telegram.
            </p>
          </div>
          <div class="grid md:grid-cols-[1fr_auto_190px_auto] gap-2 text-xs items-center">
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={remTitle} placeholder="О чём напомнить?" />
            <button
              type="button"
              class="btn-sec px-2.5 py-2 inline-flex items-center justify-center"
              style:background={activeMicField === "rem" ? "var(--main)" : undefined}
              style:color={activeMicField === "rem" ? "var(--on-main)" : undefined}
              title="Надиктовать напоминание голосом"
              onclick={() => dictateIntoField("rem")}
            >
              {#if activeMicField === "rem"}<MicOff size={15} />{:else}<Mic size={15} />{/if}
            </button>
            <input type="datetime-local" class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={remWhen} />
            <button type="button" class="btn-main text-xs" onclick={addReminder}>Добавить</button>
          </div>
          <div class="grid gap-1.5">
            {#each reminders as r (r.id)}
              <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <div class="min-w-0">
                  <div class="font-semibold">{r.status === "fired" ? "⏰ " : ""}{r.title}</div>
                  <div style="color:var(--soft)">{new Date(r.remind_at).toLocaleString()}</div>
                </div>
                <div class="flex gap-1.5 shrink-0">
                  <button
                    type="button"
                    class="btn-sec text-xs"
                    onclick={async () => { reminders = (await patch(`/api/reminders/${r.id}`, { status: "done" })).reminders; }}
                  >
                    Готово
                  </button>
                  <button
                    type="button"
                    class="ghost text-xs"
                    onclick={async () => { reminders = (await del(`/api/reminders/${r.id}`)).reminders; }}
                  >
                    ✕
                  </button>
                </div>
              </div>
            {:else}
              <p class="text-xs" style="color:var(--soft)">Активных напоминаний нет.</p>
            {/each}
          </div>
        </section>

      {:else if tab === "voice"}
        {#if voice}
          <section class="flex flex-col gap-3.5 text-xs">
            <div>
              <h3 class="font-semibold text-sm">Голосовая диктовка и озвучка</h3>
              <p style="color:var(--soft)">
                Быстрая диктовка через браузер работает сразу. Для идеальной русской пунктуации и работы без интернета скачайте локальную модель Whisper в 1 клик (не вшивается в установщик, чтобы не раздувать размер программы) или подключите ключ Groq/OpenAI.
              </p>
            </div>

            <div class="p-3.5 rounded-xl border flex flex-col gap-2" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <div>
                  <div>
                    Локальный Whisper:
                    <strong style:color={voice.local_ready ? "var(--ok)" : "var(--soft)"}>
                      {voice.local_ready ? `✅ установлен (${voice.installed_models.join(", ")})` : "ещё не скачан"}
                    </strong>
                  </div>
                  <div style="color:var(--soft)">
                    Под ваш ПК ({voice.ram_gb} ГБ ОЗУ) лучше всего подойдёт модель <strong>{voice.recommended_model}</strong>.
                    Облако: Groq ({voice.cloud_ready.groq ? "✅ готов" : "нет ключа"}) · OpenAI ({voice.cloud_ready.openai ? "✅ готов" : "нет ключа"}).
                  </div>
                </div>
                {#if voice.can_auto_install}
                  <button
                    type="button"
                    class="btn-main text-xs"
                    disabled={voice.install?.running}
                    onclick={installLocalVoice}
                  >
                    {#if voice.install?.running}
                      Скачивание ({voice.install.progress}%)…
                    {:else if voice.installed_models?.includes(voice.model) && voice.whisper_cli}
                      ✅ Модель «{voice.model}» установлена
                    {:else}
                      ⬇ Скачать и установить «{voice.model}» (~{voice.models_catalog[voice.model]?.size_mb || 488} МБ)
                    {/if}
                  </button>
                {/if}
              </div>

              {#if voice.install?.running}
                <div class="flex flex-col gap-1 pt-1">
                  <div class="w-full h-2 rounded-full overflow-hidden" style="background:var(--field)">
                    <div class="h-full transition-all" style:width={`${voice.install.progress}%`} style="background:var(--main)"></div>
                  </div>
                  <div style="color:var(--soft)">{voice.install.detail}</div>
                </div>
              {:else if voice.install?.error}
                <div style="color:var(--risk-text)">⚠ {voice.install.error}</div>
              {/if}
            </div>

            <div class="grid md:grid-cols-3 gap-2">
              <label class="flex flex-col gap-1">
                <span>Способ распознавания</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.engine} onchange={(e) => updateVoice({ engine: (e.target as HTMLSelectElement).value })}>
                  <option value="auto">Авто (локально → облако → браузер)</option>
                  <option value="local">Локально на ПК (Whisper)</option>
                  <option value="groq">Облако Groq Whisper</option>
                  <option value="openai">Облако OpenAI Whisper</option>
                  <option value="browser">Встроенная диктовка браузера</option>
                </select>
              </label>
              <label class="flex flex-col gap-1">
                <span>Модель для скачивания и работы</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.model} onchange={(e) => updateVoice({ model: (e.target as HTMLSelectElement).value })}>
                  {#each Object.entries(voice.models_catalog) as [id, meta]}
                    <option value={id}>
                      {(meta as any).label}{voice.installed_models?.includes(id) ? " ✓" : ""}
                    </option>
                  {/each}
                </select>
              </label>
              <label class="flex flex-col gap-1">
                <span>Язык речи</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.language} onchange={(e) => updateVoice({ language: (e.target as HTMLSelectElement).value })}>
                  <option value="ru">Русский</option>
                  <option value="en">English</option>
                  <option value="auto">Автоопределение</option>
                </select>
              </label>
            </div>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={voice.polish_enabled} onchange={(e) => updateVoice({ polish_enabled: (e.target as HTMLInputElement).checked })} />
              <span>Автоматически исправлять пунктуацию и технические термины после диктовки</span>
            </label>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={voice.tts_enabled} onchange={(e) => updateVoice({ tts_enabled: (e.target as HTMLInputElement).checked })} />
              <span class="inline-flex items-center gap-1.5"><Volume2 size={14} /> Озвучивать ответы помощника Ювона (с расстановкой ударений и чтением чисел по-русски)</span>
            </label>
          </section>
        {/if}

      {:else if tab === "remote"}
        <section class="flex flex-col gap-4 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">Управление с телефона и Telegram</h3>
              <p style="color:var(--soft)">Управляйте советом с телефона при включённом ПК. Все токены хранятся в защищённом хранилище паролей ОС.</p>
            </div>
            <button type="button" class="btn-sec text-xs" onclick={loadRemote}>Обновить статус</button>
          </div>

          {#if remoteState}
            <!-- Wake Lock -->
            <div class="p-3 rounded-xl border flex items-center justify-between flex-wrap gap-2" style="background:var(--card);border-color:var(--line)">
              <div>
                <strong>Не давать ПК засыпать:</strong>
                {remoteState.wake_lock?.active ? "включено" : "включится автоматически с туннелем или ботом"}
              </div>
              <div class="flex items-center gap-2">
                <span>Автоотключение при простое (мин):</span>
                <input type="number" min="5" max="720" class="w-20 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={idleMinutes} />
                <button type="button" class="btn-sec text-xs" onclick={updateIdleLock}>Сохранить</button>
              </div>
            </div>

            <!-- Tunnel & PWA QR -->
            <div class="p-4 rounded-xl border flex flex-col gap-3" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <h4 class="font-semibold">1. Полный интерфейс на телефоне (QR-вход)</h4>
                <span class="px-2 py-0.5 rounded-full border" style="border-color:var(--line)">
                  {remoteState.tunnel?.running ? `Активен: ${remoteState.tunnel.public_url}` : "Остановлен"}
                </span>
              </div>

              <div class="grid md:grid-cols-3 gap-2">
                <label class="flex flex-col gap-1">
                  <span>Канал подключения</span>
                  <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={tunnelMode}>
                    <option value="quick">Быстрый туннель Cloudflare (без домена)</option>
                    <option value="named">Cloudflare на свой домен</option>
                    <option value="tailscale">Tailscale (личная сеть без прокси)</option>
                  </select>
                </label>
                {#if tunnelMode === "named"}
                  <input class="px-2.5 py-2 rounded-xl border self-end" style="background:var(--field);border-color:var(--line)" bind:value={customDomain} placeholder="council.example.com" />
                  <input type="password" class="px-2.5 py-2 rounded-xl border self-end" style="background:var(--field);border-color:var(--line)" bind:value={cfToken} placeholder={remoteState.tunnel?.has_cloudflare_token ? "Токен сохранён (оставьте пустым)" : "Токен Cloudflare Tunnel"} />
                {:else if tunnelMode === "tailscale"}
                  <input class="px-2.5 py-2 rounded-xl border self-end md:col-span-2" style="background:var(--field);border-color:var(--line)" bind:value={tailscaleHost} placeholder={remoteState.tunnel?.tailscale?.dns_name || "pc-name.tailnet.ts.net"} />
                {:else}
                  <div class="md:col-span-2 self-end" style="color:var(--soft)">
                    cloudflared: <strong>{remoteState.tunnel?.cloudflared_installed ? "установлен" : "не найден на ПК"}</strong> · Tailscale: <strong>{remoteState.tunnel?.tailscale?.running ? remoteState.tunnel.tailscale.dns_name : "не запущен"}</strong>
                  </div>
                {/if}
              </div>

              <div class="flex flex-wrap gap-2 items-center">
                {#if remoteState.tunnel?.running}
                  <button type="button" class="btn-risk text-xs" disabled={remoteBusy} onclick={stopTunnel}>Остановить канал</button>
                {:else}
                  <button type="button" class="btn-main text-xs" disabled={remoteBusy} onclick={startTunnel}>Запустить канал</button>
                {/if}
                <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={pairDeviceName} placeholder="Имя телефона" />
                <label class="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" bind:checked={pairAllowWrite} />
                  <span>Разрешить правки файлов с телефона</span>
                </label>
                <button type="button" class="btn-sec text-xs" onclick={generateQr}>Показать QR-код</button>
              </div>

              {#if pairResult}
                <div class="p-3 rounded-xl border flex flex-col sm:flex-row items-center gap-4" style="background:var(--bg);border-color:var(--line)">
                  <div class="bg-white p-2 rounded-xl shrink-0">{@html pairResult.qr_svg}</div>
                  <div class="flex flex-col gap-1.5 min-w-0">
                    <div class="font-semibold">Отсканируйте QR-код на телефоне (одноразовый, действует 5 минут)</div>
                    <div>Код подтверждения: <code>{pairResult.pin}</code></div>
                    <div class="truncate" style="color:var(--soft)">{pairResult.pair_url}</div>
                    <button type="button" class="btn-sec text-xs self-start" onclick={async () => { await navigator.clipboard.writeText(pairResult!.pair_url); onToast("Ссылка входа скопирована"); }}>
                      Скопировать ссылку
                    </button>
                  </div>
                </div>
              {/if}
            </div>

            <!-- Telegram Bot -->
            <div class="p-4 rounded-xl border flex flex-col gap-3" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <h4 class="font-semibold">2. Telegram-бот (работает без домена и туннеля)</h4>
                <span class="px-2 py-0.5 rounded-full border" style="border-color:var(--line)">
                  {remoteState.telegram?.running ? `Запущен (@${remoteState.telegram.bot_username || "bot"})` : "Остановлен"}
                </span>
              </div>

              <div class="grid md:grid-cols-[1fr_230px_auto] gap-2">
                <input type="password" class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={tgToken} placeholder={remoteState.telegram?.has_token ? "Токен сохранён (введите новый для замены)" : "Токен бота от @BotFather"} />
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={tgPrivacyMode}>
                  <option value="notifications_only">Приватный: только статусы и кнопки</option>
                  <option value="full">Полный: переписка и голосовые</option>
                </select>
                <button type="button" class="btn-sec text-xs" onclick={saveTelegramConfig}>Сохранить</button>
              </div>

              {#if tgPrivacyMode === "full"}
                <label class="flex items-center gap-2 cursor-pointer" style="color:var(--risk-text)">
                  <input type="checkbox" bind:checked={tgFullConfirmed} />
                  <span>Я понимаю, что тексты сообщений, ответов и голосовые будут проходить через серверы Telegram.</span>
                </label>
              {/if}

              <div class="flex gap-2 items-center flex-wrap">
                {#if remoteState.telegram?.running}
                  <button type="button" class="btn-risk text-xs" disabled={remoteBusy} onclick={() => toggleTelegramBot(false)}>Остановить бота</button>
                {:else}
                  <button type="button" class="btn-main text-xs" disabled={remoteBusy} onclick={() => toggleTelegramBot(true)}>Запустить бота</button>
                {/if}
                {#if remoteState.telegram?.error}
                  <span style="color:var(--risk-text)">⚠ {remoteState.telegram.error}</span>
                {/if}
              </div>

              {#if remoteState.telegram?.pending_pairings?.length}
                <div class="p-3 rounded-xl border flex flex-col gap-2" style="background:var(--bg);border-color:var(--main)">
                  <strong style="color:var(--main)">Ожидают подтверждения на экране ПК:</strong>
                  {#each remoteState.telegram.pending_pairings as p}
                    <div class="flex items-center justify-between gap-2 flex-wrap">
                      <span><strong>{p.label}</strong> · код <code>{p.code}</code> ({p.created_at})</span>
                      <div class="flex gap-1.5">
                        <button type="button" class="btn-main text-xs" onclick={() => approveTelegram(p.code)}>Разрешить это устройство</button>
                        <button type="button" class="btn-risk text-xs" onclick={() => rejectTelegram(p.code)}>Отклонить</button>
                      </div>
                    </div>
                  {/each}
                </div>
              {/if}
            </div>

            <!-- Paired Devices -->
            <div class="p-4 rounded-xl border flex flex-col gap-2" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <h4 class="font-semibold">Привязанные устройства ({remoteState.devices?.length || 0})</h4>
                {#if remoteState.devices?.length}
                  <button type="button" class="btn-risk text-xs" onclick={async () => { await post("/api/remote/devices/revoke-all"); await loadRemote(); onToast("Все устройства отозваны"); }}>
                    Отозвать все устройства
                  </button>
                {/if}
              </div>
              {#each remoteState.devices || [] as dev}
                <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl border flex-wrap" style="background:var(--bg);border-color:var(--line)">
                  <div>
                    <strong>{dev.device_name}</strong>
                    <span class="ml-1.5 opacity-75">[{dev.channel}]</span>
                    {#if dev.telegram_user_id}<span class="ml-1 opacity-75">ID: {dev.telegram_user_id}</span>{/if}
                  </div>
                  <div class="flex items-center gap-2">
                    <label class="flex items-center gap-1 cursor-pointer">
                      <input type="checkbox" checked={dev.allow_write} onchange={async (e) => { await patch(`/api/remote/devices/${dev.id}`, { allow_write: (e.target as HTMLInputElement).checked }); await loadRemote(); }} />
                      <span>Запись</span>
                    </label>
                    <button type="button" class="btn-risk text-xs" onclick={async () => { await post(`/api/remote/devices/${dev.id}/revoke`); await loadRemote(); onToast("Устройство отозвано"); }}>
                      Отозвать
                    </button>
                  </div>
                </div>
              {:else}
                <p style="color:var(--soft)">Привязанных телефонов и Telegram-устройств пока нет.</p>
              {/each}
            </div>
          {/if}
        </section>

      {:else if tab === "security"}
        <section class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">Доступы к папкам проектов</h3>
              <p style="color:var(--soft)">Добавляйте папки заранее и гибко переключайте между «Только чтение» и «Чтение и изменение».</p>
            </div>
            <div class="flex gap-2">
              <button type="button" class="btn-main text-xs inline-flex items-center gap-1.5" onclick={addFolderPermission}>
                <FolderPlus size={14} /> Добавить папку
              </button>
              {#if perms.length}
                <button type="button" class="btn-risk text-xs" onclick={async () => { perms = (await post("/api/permissions/revoke-all")).permissions; await onRefreshApp(); onToast("Все права отозваны"); }}>
                  Отозвать всё
                </button>
              {/if}
            </div>
          </div>
          {#each perms as p (p.path)}
            <div class="flex items-center justify-between gap-2 p-3 rounded-xl border flex-wrap" style="background:var(--card);border-color:var(--line)">
              <div class="min-w-0 flex-1">
                <div class="font-semibold truncate">{p.path}</div>
                {#each p.warnings || [] as w}
                  <div class="inline-flex items-center gap-1" style="color:var(--risk-text)"><AlertTriangle size={12} /> {w}</div>
                {/each}
              </div>
              <div class="flex items-center gap-2 shrink-0">
                <select
                  class="px-2 py-1 rounded-lg border text-xs"
                  style="background:var(--field);border-color:var(--line)"
                  value={String(p.trust_level)}
                  onchange={(e) => changeFolderLevel(p.path, Number((e.target as HTMLSelectElement).value))}
                >
                  <option value="1">Только чтение</option>
                  <option value="2">Чтение и изменение</option>
                </select>
                <button type="button" class="btn-risk text-xs shrink-0" onclick={async () => { perms = (await post("/api/permissions/revoke", { path: p.path })).permissions; await onRefreshApp(); }}>
                  Отозвать
                </button>
              </div>
            </div>
          {:else}
            <p style="color:var(--soft)">Нет активных выданных прав на папки. Нажмите «Добавить папку», чтобы разрешить доступ.</p>
          {/each}
        </section>

        <section class="flex flex-col gap-3 pt-4 border-t text-xs" style="border-color:var(--line)">
          <div>
            <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><Monitor size={15} /> Разрешения экранного помощника (Ювон)</h3>
            <p style="color:var(--soft)">
              Управляйте тем, что встроенный помощник может делать на вашем компьютере. Вы можете включить или выключить любое право в 1 клик.
            </p>
          </div>
          <div class="grid gap-2 p-3.5 rounded-xl border" style="background:var(--card);border-color:var(--line)">
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.open_links_apps} onchange={(e) => saveAssistantPerms({ open_links_apps: (e.target as HTMLInputElement).checked })} />
              <span><strong>Открывать сайты и программы</strong> (YouTube, браузер, Telegram, VS Code, локальные приложения)</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.read_screen} onchange={(e) => saveAssistantPerms({ read_screen: (e.target as HTMLInputElement).checked })} />
              <span><strong>Читать экран и список окон</strong> (делать скриншот экрана по вашей просьбе, подсказывать в приложениях)</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.input_control} onchange={(e) => saveAssistantPerms({ input_control: (e.target as HTMLInputElement).checked })} />
              <span><strong>Громкость, медиа и ввод</strong> (громче/тише, выключить звук, пауза/воспроизведение)</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.app_control} onchange={(e) => saveAssistantPerms({ app_control: (e.target as HTMLInputElement).checked })} />
              <span><strong>Управлять AI Council</strong> (создавать советы, отправлять вопросы в нужный совет, открывать настройки)</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.overlay_autostart !== false} onchange={(e) => saveAssistantPerms({ overlay_autostart: (e.target as HTMLInputElement).checked })} />
              <span><strong>Автозапуск 3D виджета Ювона поверх всех окон Windows</strong> (остаётся на экране даже при свёрнутом приложении)</span>
            </label>

            <div class="flex items-center gap-2 pt-2 mt-1 border-t flex-wrap" style="border-color:var(--line)">
              <span class="font-semibold">Режим надстройки помощника:</span>
              <select
                class="px-2.5 py-1.5 rounded-xl border text-xs"
                style="background:var(--field);border-color:var(--line)"
                value={assistantPerms.target_mode || "ai_council"}
                onchange={(e) => saveAssistantPerms({ target_mode: (e.target as HTMLSelectElement).value })}
              >
                <option value="ai_council">AI Council (полное управление программой + ПК)</option>
                <option value="antigravity">Надстройка над Antigravity</option>
                <option value="codex">Надстройка над Codex</option>
                <option value="claude">Надстройка над Claude Code</option>
              </select>
            </div>
          </div>
        </section>

      {:else if tab === "doctor"}
        <section class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <h3 class="font-semibold text-sm">Диагностика системы</h3>
            <div class="flex gap-2">
              <button type="button" class="btn-sec text-xs" onclick={loadDoctor}>Перепроверить</button>
              <button type="button" class="btn-sec text-xs" onclick={copyDoctorReport}>Скопировать отчёт (без ключей)</button>
            </div>
          </div>
          {#if diag}
            <div class="grid gap-2">
              {#each diag.checks as c}
                <div class="flex items-center justify-between gap-2 p-3 rounded-xl border" style="background:var(--card);border-color:var(--line)">
                  <div>
                    <div class="font-semibold inline-flex items-center gap-1.5">
                      {#if c.status === "ok"}
                        <CheckCircle2 size={14} style="color:var(--ok)" />
                      {:else if c.status === "warn"}
                        <AlertTriangle size={14} style="color:var(--risk-text)" />
                      {:else}
                        <XCircle size={14} style="color:var(--risk-text)" />
                      {/if}
                      {c.title}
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
