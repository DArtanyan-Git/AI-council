<script lang="ts">
  import { onDestroy, untrack } from "svelte";
  import {
    AlertTriangle,
    Bell,
    Bot,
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
  import { assistantStore } from "../lib/assistantStore.svelte";
  import CharacterSettings from "./CharacterSettings.svelte";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Lang, Theme } from "../lib/types";

  type Tab = "connections" | "character" | "memory" | "voice" | "remote" | "security" | "doctor" | "help";

  interface Props {
    initialTab?: Tab;
    toastText: string;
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
    toastText,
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

  const MCP_PRESETS = $derived([
    {
      name: "GitHub",
      desc: t.ui.readIssuesPullRequestsAndRepository,
      transport: "http" as const,
      target: "https://api.githubcopilot.com/mcp/",
      args: [] as string[],
    },
    {
      name: "Notion",
      desc: t.ui.accessNotionPagesAndNotes,
      transport: "http" as const,
      target: "https://mcp.notion.com/mcp",
      args: [] as string[],
    },
    {
      name: "Linear",
      desc: t.ui.viewAndUpdateLinearIssues,
      transport: "http" as const,
      target: "https://mcp.linear.app/mcp",
      args: [] as string[],
    },
    {
      name: "Playwright",
      desc: t.ui.browserToolForTestingSitesAnd,
      transport: "stdio" as const,
      target: "npx",
      args: ["-y", "@playwright/mcp@latest"],
    },
  ]);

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
  let pairDeviceName = $state(t.ui.phonePWA);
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
      delete states.doctor;
      await onRefreshApp();
      onToast(t.ui.connectionStatusUpdated);
    } finally {
      cliRefreshing = false;
    }
  }

  async function launchCliLogin(appId: string, name: string) {
    try {
      const res = await post(`/api/agents/${appId}/login`);
      onToast(res.message || `${t.ui.signInWindowOpenedFor} ${name}${t.ui.afterSigningInClickRefreshStatus}`);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotOpenSignInWindow);
    }
  }

  async function connectApi() {
    try {
      const body = apiPreset === "custom" ? { name: customName, base_url: customUrl, key: apiKey } : { app: apiPreset, key: apiKey };
      const res = await post("/api/connections", body);
      apiKey = "";
      onToast(res.message || t.ui.connectedLabel);
      await loadConnections();
      await onRefreshApp();
    } catch (err: any) {
      onToast(err?.message || t.ui.connectionFailed);
    }
  }

  async function disconnectApi(app: string) {
    try {
      await del(`/api/connections/${app}`);
      await loadConnections();
      await onRefreshApp();
      onToast(t.ui.connectionRemoved);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotRemove);
    }
  }

  async function scanImports() {
    try {
      const res = await get(`/api/integrations/import?room_id=${encodeURIComponent(roomId)}`);
      importCandidates = res.found || [];
      if (!importCandidates.length) {
        onToast(t.ui.noMCPConnectionsFoundInClaude);
        return;
      }
      selectedImports = Object.fromEntries(
        importCandidates.filter((c: any) => !c.added).map((c: any) => [c.source, true])
      );
    } catch (err: any) {
      onToast(err?.message || t.ui.scanFailed);
    }
  }

  async function doImport() {
    const sources = Object.entries(selectedImports)
      .filter(([, v]) => v)
      .map(([k]) => k);
    if (!sources.length) {
      onToast(t.ui.selectAtLeastOneNewConnection);
      return;
    }
    mcpBusy = t.ui.importingAndCheckingSelectedServices;
    try {
      const res = await post("/api/integrations/import", { sources, room_id: roomId });
      integrations = res.integrations || [];
      importCandidates = [];
      const probs = (res.problems || []).length ? ` ${t.ui.errors} ${res.problems.length})` : "";
      onToast(`${t.ui.importedConnections} ${res.added}${probs}`);
    } catch (err: any) {
      onToast(err?.message || t.ui.importFailed);
    } finally {
      mcpBusy = "";
    }
  }

  async function addMcpPreset(name: string, transport: "stdio" | "http" | "sse", target: string, args: string[] = []) {
    if (!name.trim() || !target.trim()) {
      onToast(t.ui.enterANameAndCommandOr);
      return;
    }
    mcpBusy = `${t.ui.connectingTo} ${name} ${t.ui.andLoadingTools}`;
    try {
      const res = await post("/api/integrations", { name, transport, target, args });
      integrations = res.integrations || [];
      if (name === mcpName) {
        mcpName = "";
        mcpTarget = "";
        mcpArgs = "";
      }
      onToast(`${t.ui.connection}${name}${t.ui.added}`);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotAddService);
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
      onToast(t.ui.ruleSavedToMemory);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotSaveRule);
    }
  }

  async function addReminder() {
    if (!remTitle.trim() || !remWhen) {
      onToast(t.ui.enterAReminderAndTime);
      return;
    }
    try {
      const iso = new Date(remWhen).toISOString();
      reminders = (await post("/api/reminders", { title: remTitle.trim(), remind_at: iso })).reminders || [];
      remTitle = "";
      remWhen = "";
      onToast(t.ui.reminderAdded);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotCreateReminder);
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
            onToast(res.install.detail || t.ui.localSpeechRecognitionModelInstalled);
          } else if (res.install?.error) {
            onToast(`${t.ui.installationError} ${res.install.error}`);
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
      onToast(t.ui.downloadingLocalSpeechRecognition);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotStartDownload);
    }
  }

  async function updateVoice(patchBody: Record<string, unknown>) {
    voice = await put("/api/voice/settings", patchBody);
    onToast(t.ui.voiceSettingsSaved);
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
      remoteState = null;
      states.remote = "error";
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
      onToast(t.ui.remoteAccessStarted);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotStartTunnel);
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
      onToast(t.ui.tunnelStopped);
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
      onToast(err?.message || t.ui.couldNotGenerateQRCode);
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
      onToast(t.ui.telegramSettingsSaved);
    } catch (err: any) {
      onToast(err?.message || t.ui.telegramSettingsError);
    }
  }

  async function toggleTelegramBot(run: boolean) {
    remoteBusy = true;
    try {
      await post(run ? "/api/remote/telegram/start" : "/api/remote/telegram/stop");
      await loadRemote();
      onToast(run ? t.ui.telegramBotStarted : t.ui.telegramBotStopped);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotStartTelegramBot);
    } finally {
      remoteBusy = false;
    }
  }

  async function approveTelegram(code: string) {
    try {
      await post("/api/remote/telegram/approve", { code, allow_write: false });
      await loadRemote();
      onToast(t.ui.telegramDeviceVerified);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotVerify);
    }
  }

  async function rejectTelegram(code: string) {
    await post("/api/remote/telegram/reject", { code });
    await loadRemote();
  }

  async function updateIdleLock() {
    await put("/api/remote/settings", { idle_minutes: Number(idleMinutes) || 60 });
    await loadRemote();
    onToast(t.ui.pcWakeTimerSaved);
  }

  async function signInMcp(it: any) {
    mcpBusy = `${t.ui.openingSignInWindowFor} ${it.name}…`;
    try {
      const res = await post(`/api/integrations/${it.id}/sign-in`);
      integrations = res.integrations || integrations;
      onToast(res.message || `${t.ui.signInFor} ${it.name} ${t.ui.complete}`);
    } catch (err: any) {
      onToast(err?.message || `${t.ui.couldNotSignInTo} ${it.name}`);
    } finally {
      mcpBusy = "";
    }
  }

  async function refreshMcp(it: any) {
    mcpBusy = `${t.ui.checkingToolsFor} ${it.name}…`;
    try {
      const res = await post(`/api/integrations/${it.id}/refresh`);
      integrations = res.integrations || integrations;
      onToast(`${t.ui.toolListFor} ${it.name} ${t.ui.updated}`);
    } catch (err: any) {
      onToast(err?.message || `${t.ui.updateFailed} ${it.name}`);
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
      onToast(t.ui.voiceInputHereUsesYourBrowser);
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
        if (!prefKey.trim()) prefKey = t.ui.preference;
      } else {
        remTitle = remTitle ? `${remTitle} ${raw}` : raw;
      }
    };
    fieldSpeechRec.onend = () => (activeMicField = null);
    fieldSpeechRec.onerror = () => {
      activeMicField = null;
      onToast(t.ui.microphoneAccessFailed);
    };
    activeMicField = target;
    fieldSpeechRec.start();
  }

  async function loadPerms() {
    const [pRes, aRes] = await Promise.all([
      get("/api/permissions"),
      get("/api/assistant/permissions"),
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
      onToast(t.ui.folderAddedWithReadOnlyAccess);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotAddFolder);
    }
  }

  async function changeFolderLevel(path: string, trust_level: number) {
    try {
      const res = await post("/api/permissions", { path, trust_level });
      perms = res.permissions || [];
      await onRefreshApp();
      onToast(trust_level === 2 ? t.ui.accessChangedToReadAndWrite : t.ui.accessChangedToReadOnly);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotUpdateFolderAccess);
    }
  }

  async function saveAssistantPerms(partial: Record<string, unknown>) {
    try {
      const next = { ...assistantPerms, ...partial };
      const res = await put("/api/assistant/permissions", next);
      assistantPerms = res.permissions || next;
      onToast(t.ui.assistantPermissionsUpdated);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotSavePermissions);
    }
  }

  async function loadDoctor() {
    const locale = lang;
    const result = await get(`/api/doctor?lang=${locale}`);
    if (locale === lang) diag = result;
  }

  async function runFix(fixId: string) {
    if (fixId === "open_wizard") {
      onClose();
      onOpenWizard();
      return;
    }
    try {
      const res = await post(`/api/doctor/fix?lang=${lang}`, { fix_id: fixId });
      if (res.diagnostics?.lang === lang) diag = res.diagnostics;
      else await loadDoctor();
      await loadConnections();
      onToast(res.message || t.ui.done);
    } catch (err: any) {
      onToast(err?.message || t.ui.repairFailed);
    }
  }

  async function copyDoctorReport() {
    const res = await get("/api/doctor/report");
    await navigator.clipboard.writeText(res.report || "");
    onToast(t.ui.sanitizedReportCopiedToClipboard);
  }

  async function loadDocs() {
    const locale = lang;
    const res = await get(`/api/docs?lang=${lang}`);
    if (locale !== lang) return;
    docsList = res.docs || [];
    if (docsList.length) {
      await openDoc(docsList[0].slug);
    }
  }

  async function openDoc(slug: string) {
    const locale = lang;
    activeDoc = slug;
    const res = await get(`/api/docs/${slug}?lang=${lang}`);
    if (locale !== lang || activeDoc !== slug) return;
    docContent = res.content || "";
  }

  const loaders: Record<Tab, () => Promise<void>> = {
    connections: loadConnections, character: () => assistantStore.loadCharacter(), memory: loadMemoryAndReminders, voice: loadVoice,
    remote: loadRemote, security: loadPerms, doctor: loadDoctor, help: loadDocs,
  };
  const states = $state<Partial<Record<Tab, "loading" | "ready" | "error">>>({});
  let loadedLang: Lang | undefined;
  const requests: Partial<Record<Tab, number>> = {};
  async function loadTab(key: Tab) {
    const request = requests[key] = (requests[key] ?? 0) + 1;
    states[key] = "loading";
    try {
      await loaders[key]();
      if (requests[key] === request && states[key] === "loading") states[key] = "ready";
    } catch {
      if (requests[key] === request) states[key] = "error";
    }
  }

  $effect(() => {
    const current = tab;
    const locale = lang;
    untrack(() => {
      if (loadedLang !== locale) {
        loadedLang = locale;
        delete states.doctor;
        delete states.help;
      }
      if (!states[current]) void loadTab(current);
    });
  });

  function showDialog(node: HTMLDialogElement) {
    const opener = document.activeElement;
    node.showModal();
    return { destroy() {
      node.close();
      if (opener instanceof HTMLElement) opener.focus();
    }};
  }

  onDestroy(() => {
    if (voicePollTimer) clearInterval(voicePollTimer);
    try { fieldSpeechRec?.stop(); } catch { /* ignore */ }
  });

</script>

<dialog class="settings-dialog" use:showDialog aria-labelledby="settings-title"
  oncancel={(e) => { e.preventDefault(); onClose(); }}
  onclick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
  <div class="modal-card">
    <header class="flex items-center justify-between px-5 py-3.5 border-b shrink-0" style="border-color:var(--line)">
      <div class="flex items-center gap-3 flex-wrap">
        <h2 id="settings-title" style="font:var(--h2)">{t.settings}</h2>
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

    <div class="settings-tabs" role="group" aria-label={t.settings}>
      <button type="button" class="settings-tab-btn" class:active={tab === "connections"} aria-pressed={tab === "connections"} onclick={() => (tab = "connections")}>
        <Plug size={14} /> {t.ui.connections}
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "character"} aria-pressed={tab === "character"} onclick={() => (tab = "character")}>
        <Bot size={14} /> {t.character.tab}
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "memory"} aria-pressed={tab === "memory"} onclick={() => (tab = "memory")}>
        <Brain size={14} /> {t.ui.memoryAndReminders}
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "voice"} aria-pressed={tab === "voice"} onclick={() => (tab = "voice")}>
        <Mic size={14} /> {t.ui.voice}
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "remote"} aria-pressed={tab === "remote"} onclick={() => (tab = "remote")}>
        <Smartphone size={14} /> {t.ui.phoneAndTelegram}
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "security"} aria-pressed={tab === "security"} onclick={() => (tab = "security")}>
        <Shield size={14} /> {t.ui.security}
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "doctor"} aria-pressed={tab === "doctor"} onclick={() => (tab = "doctor")}>
        <Stethoscope size={14} /> {t.ui.diagnostics}
      </button>
      <button type="button" class="settings-tab-btn" class:active={tab === "help"} aria-pressed={tab === "help"} onclick={() => (tab = "help")}>
        <HelpCircle size={14} /> {t.ui.help}
      </button>
    </div>

    {#key tab}
    <div class="settings-body flex-1 overflow-y-auto p-5 flex flex-col gap-5">
      {#if states[tab] === "error"}
        <div role="alert">
          <p>{t.ui.couldNotLoadThisSectionCheck}</p>
          <button type="button" class="btn-sec" onclick={() => loadTab(tab)}>{t.ui.retry}</button>
        </div>
      {:else if states[tab] !== "ready"}
        <p role="status">{t.ui.loading}</p>
      {:else if tab === "connections"}
        <!-- 1. Subscriptions / Installed CLI tools -->
        <section class="flex flex-col gap-2.5">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">{t.ui.subscriptionsInstalledCLITools}</h3>
              <p class="text-xs" style="color:var(--soft)">
                {t.ui.useYourClaudeCodexAndAntigravity}
              </p>
            </div>
            <button type="button" class="btn-sec text-xs" disabled={cliRefreshing} onclick={refreshCliStatus}>
              {cliRefreshing ? t.ui.checking : t.ui.refreshStatus}
            </button>
          </div>
          <div class="grid md:grid-cols-3 gap-2 text-xs">
            {#each Object.values(statusData?.cli || {}) as any[] as c (c.id)}
              <div class="p-3 rounded-xl border flex flex-col gap-2 justify-between" style="background:var(--card);border-color:var(--line)">
                <div>
                  <div class="font-semibold text-sm">{c.name}</div>
                  {#if !c.cli_available}
                    <div style="color:var(--soft)">{t.ui.notInstalledOnThisPC}</div>
                  {:else if c.cli_authenticated}
                    <div class="inline-flex items-center gap-1" style="color:var(--ok)"><CheckCircle2 size={13} /> {t.ui.readySignedIn}</div>
                  {:else}
                    <div class="inline-flex items-center gap-1" style="color:var(--risk-text)"><KeyRound size={13} /> {t.ui.installedSignInRequired}</div>
                  {/if}
                </div>
                {#if c.cli_available}
                  <button
                    type="button"
                    class={c.cli_authenticated ? "ghost text-xs self-start px-2 py-1" : "btn-main text-xs self-start"}
                    onclick={() => launchCliLogin(c.id, c.name)}
                  >
                    {c.cli_authenticated ? t.ui.switchAccount : t.ui.signIn}
                  </button>
                {/if}
              </div>
            {/each}
          </div>
        </section>

        <!-- 2. Cloud APIs & Local Models -->
        <section class="flex flex-col gap-3 pt-3 border-t" style="border-color:var(--line)">
          <div>
            <h3 class="font-semibold text-sm">{t.ui.apiKeysAndLocalModelsOllama}</h3>
            <p class="text-xs" style="color:var(--soft)">
              {t.ui.connectOpenRouterIncludingFreeModelsUse}
            </p>
          </div>
          <div class="grid md:grid-cols-[190px_1fr_auto] gap-2 text-xs">
            <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={apiPreset}>
              <option value="openrouter">{t.ui.openrouterFreeModelsAvailable}</option>
              <option value="anthropic">Anthropic (Claude API)</option>
              <option value="ollama">{t.ui.ollamaLocal}</option>
              <option value="lmstudio">{t.ui.lmStudioLocal}</option>
              <option value="openai">OpenAI</option>
              <option value="deepseek">DeepSeek</option>
              <option value="groq">{t.ui.groqLLMAndFastWhisper}</option>
              <option value="custom">{t.ui.customOpenAICompatibleServer}</option>
            </select>
            {#if apiPreset === "custom"}
              <div class="grid grid-cols-2 gap-2">
                <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={customName} placeholder={t.ui.title} />
                <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={customUrl} placeholder="https://server/v1" />
              </div>
            {:else}
              <input
                type="password"
                class="px-2.5 py-2 rounded-xl border"
                style="background:var(--field);border-color:var(--line)"
                bind:value={apiKey}
                placeholder={apiPreset === "ollama" || apiPreset === "lmstudio" ? t.ui.noKeyNeededClickConnect : t.ui.enterAPIKey}
              />
            {/if}
            <button type="button" class="btn-main text-xs" onclick={connectApi}>{t.ui.connect}</button>
          </div>

          <div class="grid gap-2">
            {#each statusData?.connections?.connected || [] as c}
              <div class="flex items-center justify-between p-3 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <div>
                  <strong>{c.name}</strong> {t.ui.modelsLabel} {c.models} · <span style="color:var(--soft)">{c.base_url}</span>
                  {#if c.error}<div style="color:var(--risk-text)">{c.error}</div>{/if}
                </div>
                <button type="button" class="btn-risk text-xs" onclick={() => disconnectApi(c.app)}>{t.ui.disconnect}</button>
              </div>
            {/each}
          </div>
        </section>

        <!-- 3. External Services (MCP) -->
        <section class="flex flex-col gap-3 pt-3 border-t" style="border-color:var(--line)">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">{t.ui.externalServicesAndToolsMCP}</h3>
              <p class="text-xs" style="color:var(--soft)">
                {t.ui.optionalConnectionsLetModelsWorkWith}
              </p>
            </div>
            <button type="button" class="btn-sec text-xs" disabled={!!mcpBusy} onclick={scanImports}>
              {t.ui.importFromOtherAIApps}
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
              <div class="font-semibold">{t.ui.foundInClaudeCodexAntigravityCursor}{importCandidates.length}):</div>
              {#each importCandidates as item (item.source)}
                <label class="flex items-center gap-2">
                  <input type="checkbox" disabled={item.added} bind:checked={selectedImports[item.source]} />
                  <span>
                    <strong>{item.name}</strong>
                    <span style="color:var(--soft)">({item.app}, {item.transport})</span>
                    {#if item.added}<span class="ml-1" style="color:var(--ok)">{t.ui.alreadyAdded}</span>{/if}
                  </span>
                </label>
              {/each}
              <div class="flex gap-2">
                <button type="button" class="btn-main text-xs" disabled={!!mcpBusy} onclick={doImport}>{t.ui.importSelected}</button>
                <button type="button" class="ghost text-xs" onclick={() => (importCandidates = [])}>{t.ui.hideList}</button>
              </div>
            </div>
          {/if}

          <details class="rounded-xl border p-2.5 text-xs" style="background:var(--field);border-color:var(--line)">
            <summary class="cursor-pointer font-medium inline-flex items-center gap-1.5" style="color:var(--soft)">
              <ChevronDown size={13} /> {t.ui.advancedAddAnMCPServerManually}
            </summary>
            <div class="grid md:grid-cols-[140px_90px_1fr_1fr_auto] gap-1.5 pt-2.5">
              <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpName} placeholder={t.ui.title} />
              <select class="px-2 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpTransport}>
                <option value="stdio">stdio</option>
                <option value="http">http</option>
                <option value="sse">sse</option>
              </select>
              <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpTarget} placeholder={t.ui.commandNpxOrHttps} />
              <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--bg);border-color:var(--line)" bind:value={mcpArgs} placeholder={t.ui.spaceSeparatedArguments} />
              <button
                type="button"
                class="btn-sec text-xs"
                disabled={!!mcpBusy}
                onclick={() => addMcpPreset(mcpName, mcpTransport, mcpTarget, mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [])}
              >
                {t.ui.add}
              </button>
            </div>
            <p class="mt-1.5 text-[11px]" style="color:var(--soft)">
              {t.ui.askYouWonInChatForThe}
            </p>
          </details>

          <div class="grid gap-2">
            {#each integrations as it (it.id)}
              {@const needsAuth = /вход|auth|401|token|oauth|sign/i.test(String(it.error || "")) || (it.transport !== "stdio" && !it.tools?.length)}
              <div class="flex items-center justify-between gap-2 p-3 rounded-xl border text-xs flex-wrap" style="background:var(--card);border-color:var(--line)">
                <div class="min-w-0 flex-1">
                  <strong>{it.name}</strong> ({it.transport}) ·
                  {#if it.tools?.length}
                    <span style="color:var(--ok)">{t.ui.tools} {it.tools.length}</span>
                  {:else if it.error}
                    <span style="color:var(--risk-text)">{t.ui.actionRequired}</span>
                  {:else}
                    <span style="color:var(--soft)">{t.ui.checkingTools}</span>
                  {/if}
                  {#if it.error}<div style="color:var(--risk-text)">{it.error}</div>{/if}
                </div>
                <div class="flex items-center gap-1.5 shrink-0 flex-wrap">
                  {#if needsAuth && it.transport !== "stdio"}
                    <button type="button" class="btn-main text-xs inline-flex items-center gap-1" disabled={!!mcpBusy} onclick={() => signInMcp(it)}>
                      <LogIn size={13} /> {t.ui.signIn}
                    </button>
                  {/if}
                  <button type="button" class="btn-sec text-xs inline-flex items-center gap-1" disabled={!!mcpBusy} onclick={() => refreshMcp(it)} title={t.ui.checkToolsAgain}>
                    <RefreshCw size={12} />
                  </button>
                  <select
                    class="px-2 py-1 rounded-lg border"
                    style="background:var(--field);border-color:var(--line)"
                    value={it.level}
                    onchange={async (e) => { integrations = (await patch(`/api/integrations/${it.id}`, { level: (e.target as HTMLSelectElement).value })).integrations; }}
                  >
                    <option value="read">{t.ui.read}</option>
                    <option value="send">{t.ui.readAndSend}</option>
                  </select>
                  <button type="button" class="btn-risk text-xs inline-flex items-center gap-1" onclick={async () => { integrations = (await del(`/api/integrations/${it.id}`)).integrations; }}>
                    <Trash2 size={12} /> {t.ui.delete}
                  </button>
                </div>
              </div>
            {/each}
          </div>
        </section>

      {:else if tab === "memory"}
        <section class="flex flex-col gap-3">
          <div>
            <h3 class="font-semibold text-sm">{t.ui.whatTheCouncilRemembers}</h3>
            <p class="text-xs" style="color:var(--soft)">
              {t.ui.savePreferencesSuchAsYourStack} <em>{t.ui.rememberThatIUseFastAPI}</em> {t.ui.preferencesAreSavedAutomatically}
            </p>
          </div>
          <div class="grid md:grid-cols-[170px_1fr_auto_auto] gap-2 text-xs items-center">
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={prefKey} placeholder={t.ui.topicEGStack} />
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={prefVal} placeholder="Python 3.12 + FastAPI + Svelte 5" />
            <button
              type="button"
              class="btn-sec px-2.5 py-2 inline-flex items-center justify-center"
              style:background={activeMicField === "pref" ? "var(--main)" : undefined}
              style:color={activeMicField === "pref" ? "var(--on-main)" : undefined}
              title={t.ui.dictateARule}
              onclick={() => dictateIntoField("pref")}
            >
              {#if activeMicField === "pref"}<MicOff size={15} />{:else}<Mic size={15} />{/if}
            </button>
            <button type="button" class="btn-main text-xs" onclick={addPref}>{t.ui.remember}</button>
          </div>
          <div class="grid gap-1.5">
            {#each prefs as p}
              <div class="flex items-center justify-between p-2.5 rounded-xl border text-xs" style="background:var(--card);border-color:var(--line)">
                <span><strong>{p.key}:</strong> {p.value}</span>
                <button type="button" class="ghost text-xs" onclick={async () => { prefs = (await del(`/api/preferences/${encodeURIComponent(p.key)}`)).preferences; }}>✕</button>
              </div>
            {:else}
              <p class="text-xs" style="color:var(--soft)">{t.ui.noRulesYetAddOneAbove}</p>
            {/each}
          </div>
        </section>

        <section class="flex flex-col gap-3 pt-4 border-t" style="border-color:var(--line)">
          <div>
            <h3 class="font-semibold text-sm">{t.ui.reminders}</h3>
            <p class="text-xs" style="color:var(--soft)">
              {t.ui.addRemindersHereOrAskIn} <em>{t.ui.remindMeAboutTheDentistNext}</em> {t.ui.or} <em>{t.ui.remindMeToCallTomorrowAt}</em>{t.ui.aNotificationWillAppearInThe}
            </p>
          </div>
          <div class="grid md:grid-cols-[1fr_auto_190px_auto] gap-2 text-xs items-center">
            <input class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={remTitle} placeholder={t.ui.whatShouldIRemindYouAbout} />
            <button
              type="button"
              class="btn-sec px-2.5 py-2 inline-flex items-center justify-center"
              style:background={activeMicField === "rem" ? "var(--main)" : undefined}
              style:color={activeMicField === "rem" ? "var(--on-main)" : undefined}
              title={t.ui.dictateAReminder}
              onclick={() => dictateIntoField("rem")}
            >
              {#if activeMicField === "rem"}<MicOff size={15} />{:else}<Mic size={15} />{/if}
            </button>
            <input type="datetime-local" class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={remWhen} />
            <button type="button" class="btn-main text-xs" onclick={addReminder}>{t.ui.add}</button>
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
                    {t.ui.done}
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
              <p class="text-xs" style="color:var(--soft)">{t.ui.noActiveReminders}</p>
            {/each}
          </div>
        </section>

      {:else if tab === "voice"}
        {#if voice}
          <section class="flex flex-col gap-3.5 text-xs">
            <div>
              <h3 class="font-semibold text-sm">{t.ui.dictationAndVoiceReplies}</h3>
              <p style="color:var(--soft)">
                {t.ui.useTheBrowserForQuickDictation}
              </p>
            </div>

            <div class="p-3.5 rounded-xl border flex flex-col gap-2" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <div>
                  <div>
                    {t.ui.localWhisper}
                    <strong style:color={voice.local_ready ? "var(--ok)" : "var(--soft)"}>
                      {voice.local_ready ? `${t.ui.installedLabel}${voice.installed_models.join(", ")})` : t.ui.notDownloaded}
                    </strong>
                  </div>
                  <div style="color:var(--soft)">
                    {t.ui.forThisPC}{voice.ram_gb} {t.ui.gbRAMTheRecommendedModelIs} <strong>{voice.recommended_model}</strong>{t.ui.cloudGroq}{voice.cloud_ready.groq ? t.ui.ready : t.ui.noKey}) · OpenAI ({voice.cloud_ready.openai ? t.ui.ready : t.ui.noKey}).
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
                      {t.ui.downloading}{voice.install.progress}%)…
                    {:else if voice.installed_models?.includes(voice.model) && voice.whisper_cli}
                      {t.ui.model}{voice.model}{t.ui.installedLabelText}
                    {:else}
                      {t.ui.downloadAndInstall}{voice.model}» (~{voice.models_catalog[voice.model]?.size_mb || 488} {t.ui.mb}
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
                <span>{t.ui.recognitionEngine}</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.engine} onchange={(e) => updateVoice({ engine: (e.target as HTMLSelectElement).value })}>
                  <option value="auto">{t.ui.automaticLocalCloudBrowser}</option>
                  <option value="local">{t.ui.localWhisperLabel}</option>
                  <option value="groq">{t.ui.groqWhisperCloud}</option>
                  <option value="openai">{t.ui.openaiWhisperCloud}</option>
                  <option value="browser">{t.ui.browserDictation}</option>
                </select>
              </label>
              <label class="flex flex-col gap-1">
                <span>{t.ui.modelToDownloadAndUse}</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.model} onchange={(e) => updateVoice({ model: (e.target as HTMLSelectElement).value })}>
                  {#each Object.entries(voice.models_catalog) as [id, meta]}
                    <option value={id}>
                      {lang === "en" ? id.replaceAll("-", " ") + " (~" + (meta as any).size_mb + " MB)" : (meta as any).label}{voice.installed_models?.includes(id) ? " ✓" : ""}
                    </option>
                  {/each}
                </select>
              </label>
              <label class="flex flex-col gap-1">
                <span>{t.ui.speechLanguage}</span>
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" value={voice.language} onchange={(e) => updateVoice({ language: (e.target as HTMLSelectElement).value })}>
                  <option value="ru">{t.ui.russian}</option>
                  <option value="en">English</option>
                  <option value="auto">{t.ui.detectAutomatically}</option>
                </select>
              </label>
            </div>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={voice.polish_enabled} onchange={(e) => updateVoice({ polish_enabled: (e.target as HTMLInputElement).checked })} />
              <span>{t.ui.correctPunctuationAndTechnicalTermsAfter}</span>
            </label>
            <label class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={voice.tts_enabled} onchange={(e) => updateVoice({ tts_enabled: (e.target as HTMLInputElement).checked })} />
              <span class="inline-flex items-center gap-1.5"><Volume2 size={14} /> {t.ui.readYouWonSRepliesAloudIncludes}</span>
            </label>
          </section>
        {/if}

      {:else if tab === "remote"}
        <section class="flex flex-col gap-4 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">{t.ui.phoneAndTelegramControls}</h3>
              <p style="color:var(--soft)">{t.ui.controlTheCouncilFromYourPhone}</p>
            </div>
            <button type="button" class="btn-sec text-xs" onclick={loadRemote}>{t.ui.refreshStatus}</button>
          </div>

          {#if remoteState}
            <!-- Wake Lock -->
            <div class="p-3 rounded-xl border flex items-center justify-between flex-wrap gap-2" style="background:var(--card);border-color:var(--line)">
              <div>
                <strong>{t.ui.keepPCAwake}</strong>
                {remoteState.wake_lock?.active ? t.ui.enabled : t.ui.turnsOnAutomaticallyWithTheTunnel}
              </div>
              <div class="flex items-center gap-2">
                <span>{t.ui.idleTimeoutMinutes}</span>
                <input type="number" min="5" max="720" class="w-20 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={idleMinutes} />
                <button type="button" class="btn-sec text-xs" onclick={updateIdleLock}>{t.ui.save}</button>
              </div>
            </div>

            <!-- Tunnel & PWA QR -->
            <div class="p-4 rounded-xl border flex flex-col gap-3" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <h4 class="font-semibold">{t.ui.step1FullPhoneInterfaceQRSign}</h4>
                <span class="px-2 py-0.5 rounded-full border" style="border-color:var(--line)">
                  {remoteState.tunnel?.running ? `${t.ui.active} ${remoteState.tunnel.public_url}` : t.ui.stopped}
                </span>
              </div>

              <div class="grid md:grid-cols-3 gap-2">
                <label class="flex flex-col gap-1">
                  <span>{t.ui.connectionMethod}</span>
                  <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={tunnelMode}>
                    <option value="quick">{t.ui.quickCloudflareTunnelNoDomain}</option>
                    <option value="named">{t.ui.cloudflareWithYourDomain}</option>
                    <option value="tailscale">{t.ui.tailscalePrivateNetworkWithoutProxy}</option>
                  </select>
                </label>
                {#if tunnelMode === "named"}
                  <input class="px-2.5 py-2 rounded-xl border self-end" style="background:var(--field);border-color:var(--line)" bind:value={customDomain} placeholder="council.example.com" />
                  <input type="password" class="px-2.5 py-2 rounded-xl border self-end" style="background:var(--field);border-color:var(--line)" bind:value={cfToken} placeholder={remoteState.tunnel?.has_cloudflare_token ? t.ui.tokenSavedLeaveBlank : t.ui.cloudflareTunnelToken} />
                {:else if tunnelMode === "tailscale"}
                  <input class="px-2.5 py-2 rounded-xl border self-end md:col-span-2" style="background:var(--field);border-color:var(--line)" bind:value={tailscaleHost} placeholder={remoteState.tunnel?.tailscale?.dns_name || "pc-name.tailnet.ts.net"} />
                {:else}
                  <div class="md:col-span-2 self-end" style="color:var(--soft)">
                    cloudflared: <strong>{remoteState.tunnel?.cloudflared_installed ? t.ui.installed : t.ui.notInstalledOnPC}</strong> · Tailscale: <strong>{remoteState.tunnel?.tailscale?.running ? remoteState.tunnel.tailscale.dns_name : t.ui.notRunning}</strong>
                  </div>
                {/if}
              </div>

              <div class="flex flex-wrap gap-2 items-center">
                {#if remoteState.tunnel?.running}
                  <button type="button" class="btn-risk text-xs" disabled={remoteBusy} onclick={stopTunnel}>{t.ui.stopConnection}</button>
                {:else}
                  <button type="button" class="btn-main text-xs" disabled={remoteBusy} onclick={startTunnel}>{t.ui.startConnection}</button>
                {/if}
                <input class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={pairDeviceName} placeholder={t.ui.phoneName} />
                <label class="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" bind:checked={pairAllowWrite} />
                  <span>{t.ui.allowFileEditsFromThisPhone}</span>
                </label>
                <button type="button" class="btn-sec text-xs" onclick={generateQr}>{t.ui.showQRCode}</button>
              </div>

              {#if pairResult}
                <div class="p-3 rounded-xl border flex flex-col sm:flex-row items-center gap-4" style="background:var(--bg);border-color:var(--line)">
                  <div class="bg-white p-2 rounded-xl shrink-0">{@html pairResult.qr_svg}</div>
                  <div class="flex flex-col gap-1.5 min-w-0">
                    <div class="font-semibold">{t.ui.scanOnYourPhoneThisSingle}</div>
                    <div>{t.ui.confirmationCode} <code>{pairResult.pin}</code></div>
                    <div class="truncate" style="color:var(--soft)">{pairResult.pair_url}</div>
                    <button type="button" class="btn-sec text-xs self-start" onclick={async () => { await navigator.clipboard.writeText(pairResult!.pair_url); onToast(t.ui.signInLinkCopied); }}>
                      {t.ui.copyLink}
                    </button>
                  </div>
                </div>
              {/if}
            </div>

            <!-- Telegram Bot -->
            <div class="p-4 rounded-xl border flex flex-col gap-3" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <h4 class="font-semibold">{t.ui.step2TelegramBotNoDomainOr}</h4>
                <span class="px-2 py-0.5 rounded-full border" style="border-color:var(--line)">
                  {remoteState.telegram?.running ? `${t.ui.runningLabel}${remoteState.telegram.bot_username || "bot"})` : t.ui.stopped}
                </span>
              </div>

              <div class="grid md:grid-cols-[1fr_230px_auto] gap-2">
                <input type="password" class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={tgToken} placeholder={remoteState.telegram?.has_token ? t.ui.tokenSavedEnterANewOne : t.ui.botTokenFromBotFather} />
                <select class="px-2.5 py-2 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={tgPrivacyMode}>
                  <option value="notifications_only">{t.ui.privateStatusAndButtonsOnly}</option>
                  <option value="full">{t.ui.fullMessagesAndVoice}</option>
                </select>
                <button type="button" class="btn-sec text-xs" onclick={saveTelegramConfig}>{t.ui.save}</button>
              </div>

              {#if tgPrivacyMode === "full"}
                <label class="flex items-center gap-2 cursor-pointer" style="color:var(--risk-text)">
                  <input type="checkbox" bind:checked={tgFullConfirmed} />
                  <span>{t.ui.iUnderstandThatMessagesRepliesAnd}</span>
                </label>
              {/if}

              <div class="flex gap-2 items-center flex-wrap">
                {#if remoteState.telegram?.running}
                  <button type="button" class="btn-risk text-xs" disabled={remoteBusy} onclick={() => toggleTelegramBot(false)}>{t.ui.stopBot}</button>
                {:else}
                  <button type="button" class="btn-main text-xs" disabled={remoteBusy} onclick={() => toggleTelegramBot(true)}>{t.ui.startBot}</button>
                {/if}
                {#if remoteState.telegram?.error}
                  <span style="color:var(--risk-text)">⚠ {remoteState.telegram.error}</span>
                {/if}
              </div>

              {#if remoteState.telegram?.pending_pairings?.length}
                <div class="p-3 rounded-xl border flex flex-col gap-2" style="background:var(--bg);border-color:var(--main)">
                  <strong style="color:var(--main)">{t.ui.waitingForConfirmationOnThisPC}</strong>
                  {#each remoteState.telegram.pending_pairings as p}
                    <div class="flex items-center justify-between gap-2 flex-wrap">
                      <span><strong>{p.label}</strong> {t.ui.code} <code>{p.code}</code> ({p.created_at})</span>
                      <div class="flex gap-1.5">
                        <button type="button" class="btn-main text-xs" onclick={() => approveTelegram(p.code)}>{t.ui.allowThisDevice}</button>
                        <button type="button" class="btn-risk text-xs" onclick={() => rejectTelegram(p.code)}>{t.ui.reject}</button>
                      </div>
                    </div>
                  {/each}
                </div>
              {/if}
            </div>

            <!-- Paired Devices -->
            <div class="p-4 rounded-xl border flex flex-col gap-2" style="background:var(--card);border-color:var(--line)">
              <div class="flex items-center justify-between flex-wrap gap-2">
                <h4 class="font-semibold">{t.ui.pairedDevices}{remoteState.devices?.length || 0})</h4>
                {#if remoteState.devices?.length}
                  <button type="button" class="btn-risk text-xs" onclick={async () => { await post("/api/remote/devices/revoke-all"); await loadRemote(); onToast(t.ui.allDevicesRevoked); }}>
                    {t.ui.revokeAllDevices}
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
                      <span>{t.ui.write}</span>
                    </label>
                    <button type="button" class="btn-risk text-xs" onclick={async () => { await post(`/api/remote/devices/${dev.id}/revoke`); await loadRemote(); onToast(t.ui.deviceRevoked); }}>
                      {t.ui.revoke}
                    </button>
                  </div>
                </div>
              {:else}
                <p style="color:var(--soft)">{t.ui.noPhonesOrTelegramDevicesPaired}</p>
              {/each}
            </div>
          {/if}
        </section>

      {:else if tab === "security"}
        <section class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div>
              <h3 class="font-semibold text-sm">{t.ui.projectFolderPermissions}</h3>
              <p style="color:var(--soft)">{t.ui.addFoldersAndSwitchBetweenRead}</p>
            </div>
            <div class="flex gap-2">
              <button type="button" class="btn-main text-xs inline-flex items-center gap-1.5" onclick={addFolderPermission}>
                <FolderPlus size={14} /> {t.ui.addFolder}
              </button>
              {#if perms.length}
                <button type="button" class="btn-risk text-xs" onclick={async () => { perms = (await post("/api/permissions/revoke-all")).permissions; await onRefreshApp(); onToast(t.ui.allPermissionsRevoked); }}>
                  {t.ui.revokeAll}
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
                  <option value="1">{t.ui.readOnly}</option>
                  <option value="2">{t.ui.readAndWrite}</option>
                </select>
                <button type="button" class="btn-risk text-xs shrink-0" onclick={async () => { perms = (await post("/api/permissions/revoke", { path: p.path })).permissions; await onRefreshApp(); }}>
                  {t.ui.revoke}
                </button>
              </div>
            </div>
          {:else}
            <p style="color:var(--soft)">{t.ui.noFolderPermissionsYetChooseAdd}</p>
          {/each}
        </section>

        <section class="flex flex-col gap-3 pt-4 border-t text-xs" style="border-color:var(--line)">
          <div>
            <h3 class="font-semibold text-sm inline-flex items-center gap-1.5"><Monitor size={15} /> {t.ui.desktopAssistantPermissionsYouWon}</h3>
            <p style="color:var(--soft)">
              {t.ui.chooseWhatTheAssistantCanDo}
            </p>
          </div>
          <div class="grid gap-2 p-3.5 rounded-xl border" style="background:var(--card);border-color:var(--line)">
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.open_links_apps} onchange={(e) => saveAssistantPerms({ open_links_apps: (e.target as HTMLInputElement).checked })} />
              <span><strong>{t.ui.openWebsitesAndApps}</strong> {t.ui.youtubeBrowserTelegramVSCodeLocal}</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.read_screen} onchange={(e) => saveAssistantPerms({ read_screen: (e.target as HTMLInputElement).checked })} />
              <span><strong>{t.ui.readTheScreenAndWindowList}</strong> {t.ui.takeScreenshotsOnRequestAndHelp}</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.input_control} onchange={(e) => saveAssistantPerms({ input_control: (e.target as HTMLInputElement).checked })} />
              <span><strong>{t.ui.volumeMediaAndInput}</strong> {t.ui.adjustVolumeMutePlayOrPause}</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.app_control} onchange={(e) => saveAssistantPerms({ app_control: (e.target as HTMLInputElement).checked })} />
              <span><strong>{t.ui.controlAICouncil}</strong> {t.ui.createCouncilsSendQuestionsAndOpen}</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.overlay_autostart !== false} onchange={(e) => saveAssistantPerms({ overlay_autostart: (e.target as HTMLInputElement).checked })} />
              <span><strong>{t.ui.showYouWonOnTheDesktopWhen}</strong> {t.ui.staysVisibleWhenMinimized}</span>
            </label>

            <label class="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={assistantPerms.shell} onchange={(e) => saveAssistantPerms({ shell: (e.target as HTMLInputElement).checked })} />
              <span><strong>{t.character.shell}</strong> {t.character.shellHint}</span>
            </label>
            <button type="button" class="btn-sec text-xs justify-self-start inline-flex items-center gap-1.5" onclick={() => (tab = "character")}><Bot size={13} /> {t.character.openSettings}</button>
          </div>
        </section>

      {:else if tab === "character"}
        <CharacterSettings {t} {lang} {onToast} />

      {:else if tab === "doctor"}
        <section class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <h3 class="font-semibold text-sm">{t.ui.systemDiagnostics}</h3>
            <div class="flex gap-2">
              <button type="button" class="btn-sec text-xs" onclick={() => loadTab("doctor")}>{t.ui.checkAgain}</button>
              <button type="button" class="btn-sec text-xs" onclick={copyDoctorReport}>{t.ui.copyReportWithoutKeys}</button>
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
                    <button type="button" class="btn-sec text-xs shrink-0" onclick={() => runFix(c.fix)}>{c.fix_label || t.ui.fix}</button>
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
    {/key}
    {#if toastText}<div class="p-2 text-sm" role="status">{toastText}</div>{/if}
  </div>
</dialog>
