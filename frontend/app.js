/* AI Council Frontend — Council/Live Modes, Smart @Addressing, PASS Badges, Quota Auto-Pause, Agent Handoffs, AI Verdict & Voice Input */

const AGENTS_META = {
  antigravity: { id: "antigravity", name: "Antigravity", short: "AG", color: "#60a5fa" },
  claude: { id: "claude", name: "Claude", short: "CL", color: "#f59e0b" },
  codex: { id: "codex", name: "Codex", short: "CX", color: "#10b981" },
  user: { id: "user", name: "Вы", short: "Я", color: "#818cf8" },
  system: { id: "system", name: "AI Council", short: "⚡", color: "#94a3b8" },
};

const state = {
  rooms: [],
  recentProjects: [],
  activeRoomId: "",
  room: null,
  roundSummary: { round: 0, status: "idle", active_agents: [], paused_agents: {}, responded: [], pending: [], all_responded: false },
  sessions: {},
  messages: [],
  busy: false,
  projectTree: null,
  agentStatus: { cli: {}, quotas: {}, quota_groups: {}, mcp_presence: {}, mcp_setup: { apps: {} } },
  thinkingAgents: {},
  pendingAttachments: [],
  lightboxPath: "",
  previewFilePath: "",
  lastRenderedRound: 0,
  ws: null,
  // Voice
  voiceLang: "ru-RU",
  isRecording: false,
  recognition: null,
  audioCtx: null,
  analyser: null,
  micStream: null,
  waveRaf: null,
};

const $ = (id) => document.getElementById(id);

// ---------- API Helpers ----------

async function api(method, path, body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  }
  return data;
}

let toastTimer = null;
function showToast(text, duration = 3400) {
  const el = $("toast");
  el.textContent = text;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), duration);
}

// ---------- Markdown Renderer (With Tables & Code Copy) ----------

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatInline(str) {
  return str
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
}

function renderMarkdown(md) {
  const blocks = [];
  let text = String(md || "").replace(/\r\n/g, "\n");

  text = text.replace(/```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = blocks.length;
    const safeLang = escapeHtml(lang || "code");
    const safeCode = escapeHtml(code.replace(/\n$/, ""));
    blocks.push(
      `<div class="code-block"><div class="code-block-header"><span>${safeLang}</span><button class="code-copy-btn" data-copy-code="${idx}">Копировать</button></div><pre><code>${safeCode}</code></pre></div>`
    );
    return `@@CODEBLOCK_${idx}@@`;
  });

  text = escapeHtml(text);

  const lines = text.split("\n");
  let html = "";
  let inUl = false;
  let inOl = false;

  const closeLists = () => {
    if (inUl) { html += "</ul>"; inUl = false; }
    if (inOl) { html += "</ol>"; inOl = false; }
  };

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    // Detect Markdown table
    if (
      trimmed.startsWith("|") &&
      trimmed.endsWith("|") &&
      i + 1 < lines.length &&
      /^\|[\s:|-]+\|$/.test(lines[i + 1].trim())
    ) {
      closeLists();
      const splitCells = (row) =>
        row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => formatInline(c.trim()));
      const headers = splitCells(trimmed);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().startsWith("|") && lines[i].trim().endsWith("|")) {
        bodyRows.push(splitCells(lines[i].trim()));
        i++;
      }
      html += `<table><thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>`;
      for (const r of bodyRows) {
        html += `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`;
      }
      html += `</tbody></table>`;
      continue;
    }

    if (/^@@CODEBLOCK_\d+@@$/.test(trimmed)) {
      closeLists();
      html += trimmed;
    } else if (/^---+$/.test(trimmed)) {
      closeLists();
      html += "<hr style='border:none;border-top:1px solid var(--border);margin:10px 0'/>";
    } else if (/^####\s+/.test(trimmed)) {
      closeLists();
      html += `<h4>${formatInline(trimmed.replace(/^####\s+/, ""))}</h4>`;
    } else if (/^###\s+/.test(trimmed)) {
      closeLists();
      html += `<h3>${formatInline(trimmed.replace(/^###\s+/, ""))}</h3>`;
    } else if (/^##\s+/.test(trimmed)) {
      closeLists();
      html += `<h2>${formatInline(trimmed.replace(/^##\s+/, ""))}</h2>`;
    } else if (/^#\s+/.test(trimmed)) {
      closeLists();
      html += `<h1>${formatInline(trimmed.replace(/^#\s+/, ""))}</h1>`;
    } else if (/^[-*•]\s+/.test(trimmed)) {
      if (inOl) { html += "</ol>"; inOl = false; }
      if (!inUl) { html += "<ul>"; inUl = true; }
      html += `<li>${formatInline(trimmed.replace(/^[-*•]\s+/, ""))}</li>`;
    } else if (/^\d+\.\s+/.test(trimmed)) {
      if (inUl) { html += "</ul>"; inUl = false; }
      if (!inOl) { html += "<ol>"; inOl = true; }
      html += `<li>${formatInline(trimmed.replace(/^\d+\.\s+/, ""))}</li>`;
    } else if (!trimmed) {
      closeLists();
    } else {
      closeLists();
      html += `<p>${formatInline(line)}</p>`;
    }
    i++;
  }
  closeLists();

  html = html.replace(/@@CODEBLOCK_(\d+)@@/g, (_, idx) => blocks[Number(idx)] || "");
  return html;
}

// ---------- WebSocket ----------

function connectWs() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  state.ws = ws;

  ws.onopen = () => {
    $("wsStatus").textContent = "🟢 Локальный сервер активен";
  };

  ws.onclose = () => {
    $("wsStatus").textContent = "🟠 Переподключение...";
    setTimeout(connectWs, 2000);
  };

  ws.onmessage = async (ev) => {
    let data;
    try { data = JSON.parse(ev.data); } catch { return; }

    if (data.type === "message_created") {
      if (data.room_id === state.activeRoomId) {
        if (!state.messages.some((m) => m.id === data.message.id)) {
          state.messages.push(data.message);
          appendMessageElement(data.message);
          scrollChatToBottom();
        }
      }
      refreshRoomsList();
    } else if (data.type === "round_started" && data.room_id === state.activeRoomId) {
      state.busy = true;
      updateBusyUI();
      renderRoundBar();
    } else if (data.type === "round_state" && data.room_id === state.activeRoomId) {
      if (data.room) state.room = data.room;
      if (data.round_summary) state.roundSummary = data.round_summary;
      if (data.sessions) state.sessions = data.sessions;
      renderRoomHeader();
      renderRoundBar();
      renderAgentsSidebar();
      updateComposerLabels();
    } else if (data.type === "agent_status" && data.room_id === state.activeRoomId) {
      const before = Object.keys(state.thinkingAgents).join();
      if (data.status === "thinking") {
        state.thinkingAgents[data.agent] = data.label || `${data.agent} думает...`;
      } else if (data.agent === "all") {
        state.thinkingAgents = {};
      } else {
        delete state.thinkingAgents[data.agent];
      }
      updateThinkingUI();
      // Steps arrive several times a second: a full redraw would close a list the user has just opened.
      if (Object.keys(state.thinkingAgents).join() !== before) {
        renderRoundBar();
        renderAgentsSidebar();
      }
    } else if (data.type === "room_idle" && data.room_id === state.activeRoomId) {
      state.busy = false;
      state.thinkingAgents = {};
      updateBusyUI();
      updateThinkingUI();
      renderRoundBar();
      renderAgentsSidebar();
    } else if (data.type === "mcp_waiting" && data.room_id === state.activeRoomId) {
      const names = (data.agents || []).map((a) => AGENTS_META[a]?.name || a).join(", ");
      showToast(`📡 Раунд ${data.round || ""}: ждём ответы по MCP от ${names}`);
    } else if (data.type === "quotas") {
      state.agentStatus.quotas = data.quotas || {};
      renderAgentsSidebar();
    } else if (data.type === "mcp_presence") {
      state.agentStatus.mcp_presence = data.presence || {};
      renderAgentsSidebar();
    } else if (data.type === "room_updated" && data.room) {
      if (data.room.id === state.activeRoomId) {
        const oldDir = state.room?.project_dir;
        state.room = data.room;
        if (data.round_summary) state.roundSummary = data.round_summary;
        renderRoomHeader();
        renderRoundBar();
        renderAgentsSidebar();
        renderPinnedFiles();
        updateComposerLabels();
        if (oldDir !== data.room.project_dir) {
          loadProjectTree();
        }
      }
      refreshRoomsList();
    } else if (data.type === "room_cleared" && data.room_id === state.activeRoomId) {
      state.messages = [];
      if (data.room) state.room = data.room;
      if (data.round_summary) state.roundSummary = data.round_summary;
      if (data.sessions) state.sessions = data.sessions;
      renderMessages();
      renderRoundBar();
      renderAgentsSidebar();
      updateComposerLabels();
    } else if (data.type === "project_files_maybe_changed" && data.room_id === state.activeRoomId) {
      loadProjectTree();
    } else if (data.type === "rooms_updated") {
      refreshRoomsList();
    }
  };
}

// ---------- Data Loading ----------

async function initApp() {
  bindEvents();
  connectWs();
  await Promise.all([refreshRoomsList(), refreshAgentsStatus()]);
  if (state.activeRoomId) {
    await openRoom(state.activeRoomId);
  }
  refreshAgentsLive();
}

async function refreshRoomsList() {
  const data = await api("GET", "/api/rooms");
  state.rooms = data.rooms || [];
  state.recentProjects = data.recent_projects || [];
  if (!state.activeRoomId || !state.rooms.some((r) => r.id === state.activeRoomId)) {
    state.activeRoomId = data.active_room_id || state.rooms[0]?.id || "";
  }
  renderRoomsList();
  renderRecentProjects();
}

async function refreshAgentsStatus() {
  state.agentStatus = await api("GET", "/api/agents/status");
  renderAgentsSidebar();
}

/** Models and limits come from the CLIs themselves and take seconds, so the page opens without waiting for them. */
async function refreshAgentsLive() {
  try {
    state.agentStatus = await api("POST", "/api/agents/refresh");
    renderAgentsSidebar();
  } catch (err) {
    showToast(`Не удалось обновить модели и лимиты: ${err.message}`);
  }
}

async function openRoom(roomId) {
  state.activeRoomId = roomId;
  const data = await api("GET", `/api/rooms/${roomId}`);
  state.room = data.room;
  state.messages = data.messages || [];
  state.roundSummary = data.round_summary || { round: 0, status: "idle", active_agents: [], paused_agents: {}, responded: [], pending: [] };
  state.sessions = data.sessions || {};
  state.busy = Boolean(data.busy);
  state.thinkingAgents = {};
  renderRoomsList();
  renderRoomHeader();
  renderRoundBar();
  renderAgentsSidebar();
  renderMessages();
  updateBusyUI();
  updateThinkingUI();
  updateComposerLabels();
  await loadProjectTree();
}

async function loadProjectTree() {
  if (!state.activeRoomId) return;
  state.projectTree = await api("GET", `/api/rooms/${state.activeRoomId}/project/tree`);
  renderProjectExplorer();
}

// ---------- Rendering ----------

function renderRoomsList() {
  const container = $("roomsList");
  container.innerHTML = "";
  for (const r of state.rooms) {
    const el = document.createElement("div");
    el.className = `room-item ${r.id === state.activeRoomId ? "active" : ""}`;
    const folderName = r.project_dir ? r.project_dir.split(/[\\/]/).filter(Boolean).pop() : "без папки";
    const rLabel = r.current_round ? ` · Р${r.current_round}` : "";
    el.innerHTML = `
      <div class="room-item-main">
        <div class="room-item-title">${escapeHtml(r.title)}</div>
        <div class="room-item-meta">📂 ${escapeHtml(folderName)}${rLabel} · ${r.message_count || 0} сообщ.</div>
      </div>
      ${state.rooms.length > 1 ? `<button class="room-del-btn" title="Удалить чат">✕</button>` : ""}
    `;
    el.addEventListener("click", (e) => {
      if (e.target.closest(".room-del-btn")) return;
      openRoom(r.id);
    });
    const delBtn = el.querySelector(".room-del-btn");
    if (delBtn) {
      delBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!confirm(`Удалить дискуссию «${r.title}»?`)) return;
        const res = await api("DELETE", `/api/rooms/${r.id}`);
        state.activeRoomId = res.active_room_id;
        await refreshRoomsList();
        if (state.activeRoomId) await openRoom(state.activeRoomId);
      });
    }
    container.appendChild(el);
  }
}

function renderRoomHeader() {
  if (!state.room) return;
  $("roomTitleInput").value = state.room.title || "Общий совет";
  const dir = state.room.project_dir || "";
  $("projectDirLabel").textContent = dir ? dir.split(/[\\/]/).filter(Boolean).pop() || dir : "Выбрать папку проекта";
  $("btnPickProject").title = dir || "Выбрать папку проекта для всех агентов";

  const imode = state.room.input_mode || "council";
  $("modeCouncil").classList.toggle("active", imode === "council");
  $("modeLive").classList.toggle("active", imode === "live");

  const maxH = state.room.max_handoffs ?? 2;
  $("btnCycleHandoffs").textContent = maxH > 0 ? `↪ Передачи: ${maxH}` : "↪ Передачи: выкл";

  const isFull = state.room.access_mode === "full";
  const accessBtn = $("btnToggleAccess");
  accessBtn.textContent = isFull ? "🔓 Полный доступ" : "🔒 Только чтение";
  accessBtn.classList.toggle("btn-access-full", isFull);
  accessBtn.classList.toggle("btn-access-readonly", !isFull);

  $("consolidateAgentSelect").value = state.room.summary_agent || "antigravity";
  renderExtraDirs();
}

function renderExtraDirs() {
  const list = $("extraDirsList");
  const dirs = state.room?.extra_dirs || [];
  if (!dirs.length) {
    list.innerHTML = `<div style="font-size:11px;color:var(--text-2)">Нет (агенты всё равно могут читать любые пути на ПК по запросу)</div>`;
    return;
  }
  list.innerHTML = "";
  for (const d of dirs) {
    const shortName = d.split(/[\\/]/).filter(Boolean).pop() || d;
    const item = document.createElement("div");
    item.className = "pinned-chip";
    item.innerHTML = `<span title="${escapeHtml(d)}">📂 ${escapeHtml(shortName)}</span><button title="Убрать папку-референс">✕</button>`;
    item.querySelector("button").addEventListener("click", async () => {
      const next = (state.room.extra_dirs || []).filter((x) => x !== d);
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { extra_dirs: next });
    });
    list.appendChild(item);
  }
}

function renderRoundBar() {
  if (!state.room) return;
  const bar = $("roundBar");
  const curRound = Number(state.roundSummary.round || state.room.current_round || 0);
  const status = state.roundSummary.status || state.room.round_status || "idle";
  const activeAll = state.room.active_agents || [];
  const paused = state.room.paused_agents || {};
  const responded = new Set(state.roundSummary.responded || []);
  const modes = state.room.agent_modes || {};

  $("roundBadge").textContent = curRound > 0 ? `Раунд ${curRound}` : "Старт";

  const pWrap = $("roundParticipants");
  pWrap.innerHTML = "";
  for (const aid of activeAll) {
    const meta = AGENTS_META[aid];
    if (!meta) continue;
    const isPaused = Boolean(paused[aid]);
    const isThinking = Boolean(state.thinkingAgents[aid]);
    const isDone = curRound > 0 && responded.has(aid);
    const isMcp = (modes[aid] || "cli") === "mcp";
    let icon = "○";
    let cls = "";
    if (isPaused) {
      icon = "⏸";
      cls = "paused";
    } else if (isThinking) {
      icon = "⏳";
      cls = "thinking";
    } else if (isDone) {
      icon = "✅";
      cls = "done";
    } else if (curRound > 0 && isMcp) {
      icon = "📡";
    }
    const chip = document.createElement("span");
    chip.className = `round-chip ${cls}`;
    chip.title = isPaused ? `На паузе: ${paused[aid].reason || "лимит"}` : "";
    chip.innerHTML = `<span class="agent-dot" style="background:${meta.color}"></span>${meta.name} ${icon}`;
    pWrap.appendChild(chip);
  }

  const nextBtn = $("btnNextRoundGate");
  const hint = $("roundHint");

  if (curRound === 0) {
    bar.classList.remove("gate-ready");
    hint.textContent = "Накидайте мысли в буфер или напишите @имя — затем запустите Раунд 1";
    nextBtn.textContent = "▶ Запустить Раунд 1";
    nextBtn.classList.remove("hidden");
  } else if (state.busy) {
    bar.classList.remove("gate-ready");
    hint.textContent = `Идёт Раунд ${curRound} — агенты формулируют ответы...`;
    nextBtn.classList.add("hidden");
  } else if (state.roundSummary.all_responded || status === "waiting_gate") {
    bar.classList.add("gate-ready");
    hint.textContent = `Раунд ${curRound} завершён — можно обсудить дальше (с текстом или без)`;
    nextBtn.textContent = `▶ Запустить Раунд ${curRound + 1}`;
    nextBtn.classList.remove("hidden");
  } else {
    bar.classList.remove("gate-ready");
    const pendingNames = (state.roundSummary.pending || []).map((a) => AGENTS_META[a]?.name || a).join(", ");
    hint.textContent = pendingNames ? `Ждём в Раунде ${curRound}: ${pendingNames}` : `Раунд ${curRound}`;
    nextBtn.textContent = `▶ Раунд ${curRound + 1}`;
    nextBtn.classList.remove("hidden");
  }
}

function detectClientAddressing(text) {
  const low = (text || "").toLowerCase();
  if (/@all|@все|@совет/.test(low)) return { kind: "all", label: "всем" };
  const found = [];
  if (/@antigravity|@agy|@антигравити/.test(low)) found.push("Antigravity");
  if (/@claude|@клод/.test(low)) found.push("Claude");
  if (/@codex|@chatgpt|@кодекс|@гпт/.test(low)) found.push("Codex");
  if (found.length) return { kind: "mentions", label: found.join(" + ") };
  return { kind: "none", label: "" };
}

function updateComposerLabels() {
  const curRound = Number(state.roundSummary.round || state.room?.current_round || 0);
  const imode = state.room?.input_mode || "council";
  const text = $("messageInput").value.trim();
  const addr = detectClientAddressing(text);

  $("btnLaunchRoundNow").textContent = `▶ Раунд ${curRound + 1}`;

  if (addr.kind === "all") {
    $("btnSend").textContent = `▶ Раунд ${curRound + 1} ➤`;
  } else if (addr.kind === "mentions") {
    $("btnSend").textContent = `→ ${addr.label} ➤`;
  } else if (imode === "live") {
    $("btnSend").textContent = `Раунд ${curRound + 1} ➤`;
  } else {
    $("btnSend").textContent = "💬 В буфер";
  }

  $("messageInput").placeholder =
    imode === "live"
      ? "Режим Живой чат: Enter сразу запускает ответ агентов (@имя — точечно, Shift+Enter — перенос)"
      : "Режим Совет: Enter тихо добавит в буфер · @claude — сразу ответит · @all или Ctrl+Enter — Раунд всех";
}

const fmtTokens = (n) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1)}k` : String(n));

/** Limits of a subscription. Members with the same quota group show the same numbers. */
function quotaHtml(aid) {
  const group = state.agentStatus.quota_groups?.[aid];
  const windows = Object.values(state.agentStatus.quotas?.[group] || {});
  if (!windows.length) return "";
  const now = Date.now() / 1000;
  return `<div class="agent-quotas">${windows
    .map((w) => {
      const reset = w.reset_at && w.reset_at <= now;
      const used = reset ? 0 : Math.round(w.used_pct);
      const when = w.reset_at && !reset ? `, сброс ${new Date(w.reset_at * 1000).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}` : "";
      return `<span class="agent-quota ${used >= 90 ? "high" : ""}" title="Общий лимит подписки${escapeHtml(when)}">${escapeHtml(w.label)}: ${used}%</span>`;
    })
    .join("")}</div>`;
}

/** Tokens of one answer: new, from cache, written by the model. */
function usageBadge(usage) {
  if (!usage) return "";
  const input = usage.input_tokens + usage.cache_write_tokens + usage.cache_read_tokens;
  const hit = input ? Math.round((usage.cache_read_tokens / input) * 100) : 0;
  const paid = usage.billing === "api_payg";
  const cost = usage.cost_usd == null ? "" : paid ? ` · $${usage.cost_usd.toFixed(4)}` : ` · ≈$${usage.cost_usd.toFixed(2)}`;
  const note = usage.cost_usd == null || paid ? "" : ". Сумма по ценам API, подписка её не списывает";
  const title = `Вход ${input}, из них из кэша ${usage.cache_read_tokens}, ответ ${usage.output_tokens}${note}`;
  return `<span class="msg-badge" title="${escapeHtml(title)}">${fmtTokens(input)} → ${fmtTokens(usage.output_tokens)} · кэш ${hit}%${cost}</span>`;
}

function toolsBadge(tools) {
  if (!tools?.length) return "";
  const title = tools.map((t) => `${t.ok ? "✓" : "✗"} ${t.name}${t.detail ? `: ${t.detail}` : ""}`).join("\n");
  return `<span class="msg-badge" title="${escapeHtml(title)}">🔧 ${tools.length}</span>`;
}

function renderAgentsSidebar() {
  const container = $("agentsList");
  if (!state.room) return;
  const activeAgents = new Set(state.room.active_agents || []);
  const pausedAgents = state.room.paused_agents || {};
  const modes = state.room.agent_modes || {};
  const configs = state.room.agent_configs || {};
  const cliInfo = state.agentStatus.cli || {};
  const presence = state.agentStatus.mcp_presence || {};
  const setupApps = state.agentStatus.mcp_setup?.apps || {};

  container.innerHTML = "";
  for (const aid of ["antigravity", "claude", "codex"]) {
    const meta = AGENTS_META[aid];
    const enabled = activeAgents.has(aid);
    const pauseInfo = pausedAgents[aid] || null;
    const mode = modes[aid] || "cli";
    const cfg = configs[aid] || { model: "", effort: "" };
    const cliMeta = cliInfo[aid] || {};
    const cliOk = Boolean(cliMeta.cli_available);
    const mcpAlive = Boolean(presence[aid]?.connected);
    const mcpInstalled = Boolean(setupApps[aid]?.installed);
    const isThinking = Boolean(state.thinkingAgents[aid]);
    const hasSession = Boolean(state.sessions?.[aid]?.session_id);

    const modelOptions = [...(cliMeta.models || [{ value: "", label: "По умолчанию" }])];
    if (cfg.model && !modelOptions.some((o) => o.value === cfg.model)) {
      modelOptions.push({ value: cfg.model, label: cfg.model });
    }
    modelOptions.push({ value: "__custom__", label: "✏️ Своя модель..." });

    const effortOptions = cliMeta.efforts || [
      { value: "", label: "По умолчанию" },
      { value: "low", label: "Low" },
      { value: "medium", label: "Medium" },
      { value: "high", label: "High" },
      { value: "xhigh", label: "xHigh" },
    ];

    let statusText = "";
    let statusClass = "";
    if (pauseInfo) {
      statusText = "⏸ На паузе (лимит)";
      statusClass = "paused";
    } else if (isThinking) {
      statusText = "● Думает...";
      statusClass = "thinking";
    } else if (mode === "mcp") {
      statusText = mcpAlive ? "🟢 MCP активен" : mcpInstalled ? "MCP готов" : "Настрой MCP";
      statusClass = mcpAlive ? "ok" : "";
    } else if (hasSession) {
      statusText = "⚡ Сессия в кэше";
      statusClass = "ok";
    } else {
      statusText = cliOk ? "CLI готов" : "CLI не найден";
      statusClass = cliOk ? "ok" : "";
    }

    const card = document.createElement("div");
    card.className = `agent-card ${enabled ? "" : "disabled"} ${pauseInfo ? "paused" : ""}`;
    card.innerHTML = `
      <div class="agent-card-top">
        <label class="agent-identity">
          <input type="checkbox" ${enabled ? "checked" : ""} data-toggle-agent="${aid}" />
          <span class="agent-dot" style="background:${meta.color}"></span>
          <span class="agent-name">${meta.name}</span>
        </label>
        <div class="mode-mini">
          <button class="${mode === "cli" ? "active" : ""}" data-agent-mode="${aid}:cli" title="Автовызов локального CLI с кэшем сессии">CLI</button>
          <button class="${mode === "mcp" ? "active" : ""}" data-agent-mode="${aid}:mcp" title="Ответ из открытого десктопного приложения по MCP">MCP</button>
        </div>
      </div>

      <div class="agent-config-row">
        <select class="agent-select" data-model-select="${aid}" title="Модель для ${meta.name} в этом чате">
          ${modelOptions
            .map(
              (o) =>
                `<option value="${escapeHtml(o.value)}" ${cfg.model === o.value ? "selected" : ""}>${escapeHtml(o.label)}</option>`
            )
            .join("")}
        </select>
        <select class="agent-select" data-effort-select="${aid}" title="Уровень рассуждения (effort) для ${meta.name}">
          ${effortOptions
            .map(
              (o) =>
                `<option value="${escapeHtml(o.value)}" ${cfg.effort === o.value ? "selected" : ""}>${escapeHtml(o.label)}</option>`
            )
            .join("")}
        </select>
      </div>
      ${mode === "cli" ? quotaHtml(aid) : ""}

      <div class="agent-card-bottom">
        <span class="agent-status-pill ${statusClass}" title="${escapeHtml(pauseInfo ? pauseInfo.reason || "Авто-пауза из-за лимита" : hasSession ? "Сессия сохранена в кэше" : "")}">${statusText}</span>
        <div class="agent-bottom-actions">
          ${pauseInfo ? `<button class="agent-mini-action" data-resume-agent="${aid}" title="Снять с паузы и вернуть в совет">▶ Вернуть</button>` : ""}
          ${hasSession ? `<button class="agent-mini-action" data-reset-session="${aid}" title="Сбросить сохранённую сессию">↺</button>` : ""}
          ${
            !pauseInfo
              ? mode === "cli"
                ? `<button class="agent-mini-action" data-login-agent="${aid}" title="Открыть окно авторизации CLI">🔑</button>`
                : `<button class="agent-mini-action" data-ping-mcp="${aid}" title="Скопировать приглашение для десктопного приложения">📋</button>`
              : ""
          }
        </div>
      </div>
    `;
    container.appendChild(card);
  }

  // Bind controls
  container.querySelectorAll("[data-toggle-agent]").forEach((cb) => {
    cb.addEventListener("change", async (e) => {
      const aid = e.target.getAttribute("data-toggle-agent");
      const next = new Set(state.room.active_agents || []);
      if (e.target.checked) next.add(aid);
      else next.delete(aid);
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { active_agents: Array.from(next) });
    });
  });

  container.querySelectorAll("[data-agent-mode]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const [aid, mode] = btn.getAttribute("data-agent-mode").split(":");
      const nextModes = { ...(state.room.agent_modes || {}), [aid]: mode };
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { agent_modes: nextModes });
    });
  });

  container.querySelectorAll("[data-model-select]").forEach((sel) => {
    sel.addEventListener("change", async (e) => {
      const aid = e.target.getAttribute("data-model-select");
      let val = e.target.value;
      if (val === "__custom__") {
        const entered = prompt(`Введите точное название модели для ${AGENTS_META[aid].name}:`, state.room.agent_configs?.[aid]?.model || "");
        if (entered === null) {
          renderAgentsSidebar();
          return;
        }
        val = entered.trim();
      }
      const nextConfigs = {
        ...(state.room.agent_configs || {}),
        [aid]: { ...(state.room.agent_configs?.[aid] || {}), model: val },
      };
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { agent_configs: nextConfigs });
      if (state.room.paused_agents?.[aid]) {
        await api("POST", `/api/rooms/${state.activeRoomId}/agents/${aid}/resume`);
      }
      showToast(`${AGENTS_META[aid].name}: модель → ${val || "по умолчанию"}`);
    });
  });

  container.querySelectorAll("[data-effort-select]").forEach((sel) => {
    sel.addEventListener("change", async (e) => {
      const aid = e.target.getAttribute("data-effort-select");
      const val = e.target.value;
      const nextConfigs = {
        ...(state.room.agent_configs || {}),
        [aid]: { ...(state.room.agent_configs?.[aid] || {}), effort: val },
      };
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { agent_configs: nextConfigs });
      showToast(`${AGENTS_META[aid].name}: уровень рассуждения → ${val || "по умолчанию"}`);
    });
  });

  container.querySelectorAll("[data-resume-agent]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.getAttribute("data-resume-agent");
      await api("POST", `/api/rooms/${state.activeRoomId}/agents/${aid}/resume`);
      showToast(`▶ ${AGENTS_META[aid].name} возвращён в совет`);
    });
  });

  container.querySelectorAll("[data-reset-session]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.getAttribute("data-reset-session");
      await api("POST", `/api/rooms/${state.activeRoomId}/sessions/${aid}/reset`);
      showToast(`Сессия ${AGENTS_META[aid].name} в этом чате сброшена`);
    });
  });

  container.querySelectorAll("[data-login-agent]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.getAttribute("data-login-agent");
      const res = await api("POST", `/api/agents/${aid}/login`);
      showToast(res.message || res.error || "Открыто окно входа");
    });
  });

  container.querySelectorAll("[data-ping-mcp]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.getAttribute("data-ping-mcp");
      const promptTxt = state.agentStatus.mcp_setup?.apps?.[aid]?.ping_prompt;
      if (promptTxt) {
        await navigator.clipboard.writeText(promptTxt);
        showToast(`📋 Инструкция для ${AGENTS_META[aid].name} скопирована!`);
      }
    });
  });
}

function renderMessages() {
  const feed = $("chatFeed");
  feed.innerHTML = "";
  state.lastRenderedRound = 0;
  for (const msg of state.messages) {
    appendMessageElement(msg);
  }
  scrollChatToBottom();
}

function appendMessageElement(msg) {
  const feed = $("chatFeed");
  const rnum = Number(msg.round_num || 0);
  if (rnum > 0 && rnum !== state.lastRenderedRound) {
    state.lastRenderedRound = rnum;
    const div = document.createElement("div");
    div.className = "round-divider";
    div.textContent = `Раунд ${rnum}`;
    feed.appendChild(div);
  }

  const meta = AGENTS_META[msg.sender] || AGENTS_META.system;
  const timeStr = msg.created_at
    ? new Date(msg.created_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })
    : "";

  // Compact badge card for [PASS] responses
  if (msg.meta?.is_pass) {
    const card = document.createElement("article");
    card.className = `msg-card sender-${msg.sender} is-pass`;
    card.innerHTML = `
      <div class="pass-row">
        <div class="pass-main">
          <span class="msg-avatar" style="background:${meta.color}">${meta.short}</span>
          <strong>${escapeHtml(msg.sender_label || meta.name)}</strong>
          ${rnum > 0 ? `<span class="msg-badge">Р${rnum}</span>` : ""}
          <span class="msg-badge pass-tag">ПАС</span>
          <span>${escapeHtml(msg.meta.pass_note || msg.content || "Добавить нечего")}</span>
          ${usageBadge(msg.meta.usage)}
        </div>
        <span class="msg-time">${timeStr}</span>
      </div>
    `;
    feed.appendChild(card);
    return;
  }

  const card = document.createElement("article");
  card.className = `msg-card sender-${msg.sender} ${msg.is_error ? "is-error" : ""}`;

  const dur = msg.meta?.duration_ms ? `${(msg.meta.duration_ms / 1000).toFixed(1)}с` : "";
  const isAgent = msg.sender !== "user" && msg.sender !== "system";
  const viaBadge = isAgent
    ? `<span class="msg-badge ${msg.via === "mcp" ? "mcp" : ""}">${msg.via === "mcp" ? "MCP Desktop" : "CLI"}</span>`
    : "";
  const modelTag =
    isAgent && msg.meta?.model && msg.meta.model !== "default"
      ? `<span class="msg-badge">${escapeHtml(msg.meta.model)}${msg.meta.effort && msg.meta.effort !== "default" ? " · " + escapeHtml(msg.meta.effort) : ""}</span>`
      : isAgent && msg.meta?.effort && msg.meta.effort !== "default"
        ? `<span class="msg-badge">${escapeHtml(msg.meta.effort)}</span>`
        : "";
  const cacheBadge = isAgent && msg.meta?.resumed ? `<span class="msg-badge cached" title="Продолжение родной сессии с сохранением кэша">⚡ кэш</span>` : "";
  const handoffBadge = msg.meta?.handoff_from
    ? `<span class="msg-badge handoff">↪ от ${escapeHtml(AGENTS_META[msg.meta.handoff_from]?.name || msg.meta.handoff_from)} (${msg.meta.handoff_step}/${msg.meta.max_handoffs})</span>`
    : "";
  const specBadge = msg.meta?.is_spec ? `<span class="msg-badge spec-tag">📋 Спецификация / Итог</span>` : "";
  const roundBadge = rnum > 0 ? `<span class="msg-badge">Р${rnum}</span>` : "";

  const imgs = Array.isArray(msg.meta?.images) ? msg.meta.images : [];
  const imagesHtml = imgs.length
    ? `<div class="msg-images">${imgs
        .map(
          (im) => `
          <div class="msg-img-card" data-lightbox-url="${escapeHtml(im.url)}" data-lightbox-path="${escapeHtml(im.path || im.name || "")}">
            <img src="${escapeHtml(im.url)}" alt="${escapeHtml(im.name || "image")}" loading="lazy" />
            <div class="msg-img-name">🖼 ${escapeHtml(im.name || "image")}</div>
          </div>`
        )
        .join("")}</div>`
    : "";

  let extraActions = "";
  if (msg.meta?.needs_auth && AGENTS_META[msg.sender]) {
    extraActions = `
      <div class="msg-actions">
        <button class="btn btn-primary btn-sm" data-inline-login="${msg.sender}">🔑 Войти в ${meta.name} CLI</button>
        <button class="btn btn-secondary btn-sm" data-inline-switch-mcp="${msg.sender}">🔌 Переключить на MCP</button>
      </div>
    `;
  } else if (msg.meta?.quota_exceeded && AGENTS_META[msg.sender]) {
    extraActions = `
      <div class="msg-actions">
        <span class="status-tag warn">⏸ ${meta.name} автоматически поставлен на паузу из-за лимита</span>
        <button class="btn btn-secondary btn-sm" data-inline-resume="${msg.sender}">▶ Вернуть в совет</button>
      </div>
    `;
  }

  card.innerHTML = `
    <div class="msg-header">
      <div class="msg-author">
        <span class="msg-avatar" style="background:${meta.color}">${meta.short}</span>
        <span class="msg-sender-name">${escapeHtml(msg.sender_label || meta.name)}</span>
        ${roundBadge}
        ${specBadge}
        ${handoffBadge}
        ${viaBadge}
        ${modelTag}
        ${cacheBadge}
        ${usageBadge(msg.meta?.usage)}
        ${toolsBadge(msg.meta?.tools)}
        ${dur ? `<span class="msg-badge">${dur}</span>` : ""}
      </div>
      <span class="msg-time">${timeStr}</span>
    </div>
    <div class="msg-body">${renderMarkdown(msg.content)}</div>
    ${imagesHtml}
    ${extraActions}
  `;

  card.querySelectorAll("[data-lightbox-url]").forEach((el) => {
    el.addEventListener("click", () => {
      openLightbox(el.getAttribute("data-lightbox-url"), el.getAttribute("data-lightbox-path"));
    });
  });

  card.querySelectorAll(".code-copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const code = btn.closest(".code-block")?.querySelector("code")?.textContent || "";
      await navigator.clipboard.writeText(code);
      btn.textContent = "Скопировано!";
      setTimeout(() => (btn.textContent = "Копировать"), 1500);
    });
  });

  card.querySelectorAll("[data-inline-login]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.getAttribute("data-inline-login");
      const res = await api("POST", `/api/agents/${aid}/login`);
      showToast(res.message || res.error || "Открыто окно авторизации");
    });
  });

  card.querySelectorAll("[data-inline-switch-mcp]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.getAttribute("data-inline-switch-mcp");
      const nextModes = { ...(state.room.agent_modes || {}), [aid]: "mcp" };
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { agent_modes: nextModes });
      showToast(`${AGENTS_META[aid].name} переключён в режим MCP Desktop`);
      openMcpModal();
    });
  });

  card.querySelectorAll("[data-inline-resume]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.getAttribute("data-inline-resume");
      await api("POST", `/api/rooms/${state.activeRoomId}/agents/${aid}/resume`);
      showToast(`▶ ${AGENTS_META[aid].name} возвращён в совет`);
    });
  });

  feed.appendChild(card);
}

function scrollChatToBottom() {
  const feed = $("chatFeed");
  feed.scrollTop = feed.scrollHeight;
}

function updateBusyUI() {
  $("btnCancelRound").classList.toggle("hidden", !state.busy);
  $("btnNextRoundGate").disabled = state.busy;
  $("btnLaunchRoundNow").disabled = state.busy;
  $("btnConsolidateSpec").disabled = state.busy;
}

// ---------- Image Upload, Paste, Drag&Drop & Lightbox ----------

function openLightbox(url, fullPath) {
  state.lightboxPath = fullPath || "";
  $("lightboxImg").src = url;
  $("lightboxCaption").textContent = fullPath || "";
  $("lightboxModal").classList.remove("hidden");
}

function renderAttachmentsStrip() {
  const strip = $("attachmentsStrip");
  if (!state.pendingAttachments.length) {
    strip.classList.add("hidden");
    strip.innerHTML = "";
    return;
  }
  strip.classList.remove("hidden");
  strip.innerHTML = "";
  state.pendingAttachments.forEach((im, idx) => {
    const el = document.createElement("div");
    el.className = "attach-thumb";
    el.innerHTML = `<img src="${escapeHtml(im.url)}" title="${escapeHtml(im.name)}" /><button title="Удалить">✕</button>`;
    el.querySelector("img").addEventListener("click", () => openLightbox(im.url, im.path));
    el.querySelector("button").addEventListener("click", () => {
      state.pendingAttachments.splice(idx, 1);
      renderAttachmentsStrip();
    });
    strip.appendChild(el);
  });
}

async function uploadImageFiles(fileList) {
  if (!state.activeRoomId || !fileList?.length) return;
  for (const file of Array.from(fileList)) {
    if (!file.type || !file.type.startsWith("image/")) continue;
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    try {
      const res = await api("POST", `/api/rooms/${state.activeRoomId}/upload-image`, {
        filename: file.name || "screenshot.png",
        data_url: dataUrl,
      });
      state.pendingAttachments.push({ name: res.name, path: res.path, url: res.url });
      renderAttachmentsStrip();
      showToast(`🖼 Прикреплено: ${res.name}`);
    } catch (err) {
      showToast(`Ошибка загрузки картинки: ${err.message}`);
    }
  }
}

function updateThinkingUI() {
  const entries = Object.values(state.thinkingAgents);
  if (entries.length > 0) {
    $("thinkingText").textContent = entries.join("  ·  ");
    $("thinkingBar").classList.remove("hidden");
  } else {
    $("thinkingBar").classList.add("hidden");
  }
}

// ---------- Project Explorer ----------

function renderRecentProjects() {
  const menu = $("recentProjectsMenu");
  if (!state.recentProjects.length) {
    menu.innerHTML = `<div class="recent-item">Нет недавних папок</div>`;
    return;
  }
  menu.innerHTML = state.recentProjects
    .map((p) => `<div class="recent-item" data-recent-path="${escapeHtml(p)}" title="${escapeHtml(p)}">📂 ${escapeHtml(p)}</div>`)
    .join("");

  menu.querySelectorAll("[data-recent-path]").forEach((el) => {
    el.addEventListener("click", async () => {
      const path = el.getAttribute("data-recent-path");
      menu.classList.add("hidden");
      await setRoomProjectDir(path);
    });
  });
}

function renderProjectExplorer() {
  const tree = state.projectTree;
  const content = $("explorerContent");
  const badges = $("stackBadges");
  badges.innerHTML = "";
  renderPinnedFiles();

  if (!tree || !tree.exists) {
    $("explorerTitle").textContent = "Файлы проекта";
    $("explorerPath").textContent = "Папка не выбрана";
    content.innerHTML = `
      <div class="empty-explorer">
        <div class="empty-icon">📂</div>
        <p>Выберите папку проекта — все три агента смогут одновременно читать её файлы своими родными инструментами.</p>
        <button class="btn btn-secondary" id="btnPickProjectEmptyInner">Выбрать папку</button>
      </div>
    `;
    $("btnPickProjectEmptyInner")?.addEventListener("click", handlePickProject);
    return;
  }

  $("explorerTitle").textContent = `📁 ${tree.name}`;
  $("explorerPath").textContent = tree.project_dir;

  for (const s of tree.stack || []) {
    const b = document.createElement("span");
    b.className = "stack-badge";
    b.textContent = s;
    badges.appendChild(b);
  }

  const filter = $("fileSearchInput").value.trim().toLowerCase();
  const pinnedSet = new Set(state.room?.pinned_files || []);
  content.innerHTML = "";

  if (filter) {
    const matched = (tree.files || []).filter((f) => f.path.toLowerCase().includes(filter));
    if (!matched.length) {
      content.innerHTML = `<div class="empty-explorer"><p>Файлы не найдены. Нажмите <strong>Enter</strong> для поиска внутри кода.</p></div>`;
      return;
    }
    for (const f of matched.slice(0, 120)) {
      content.appendChild(createFileRow(f, 0, pinnedSet));
    }
    return;
  }

  renderNodesInto(tree.tree || [], 0, content, pinnedSet, true);
}

function renderNodesInto(nodes, depth, container, pinnedSet, expandFirstLevel = false) {
  for (const node of nodes) {
    if (node.type === "dir") {
      const dirRow = document.createElement("div");
      dirRow.className = "tree-row";
      dirRow.style.paddingLeft = `${6 + depth * 14}px`;
      dirRow.innerHTML = `<span class="tree-row-label">📁 ${escapeHtml(node.name)}</span>`;
      const childWrap = document.createElement("div");
      if (!(expandFirstLevel && depth === 0)) childWrap.classList.add("hidden");
      dirRow.addEventListener("click", () => childWrap.classList.toggle("hidden"));
      container.appendChild(dirRow);
      container.appendChild(childWrap);
      renderNodesInto(node.children || [], depth + 1, childWrap, pinnedSet, false);
    } else {
      container.appendChild(createFileRow(node, depth, pinnedSet));
    }
  }
}

function createFileRow(node, depth, pinnedSet) {
  const row = document.createElement("div");
  row.className = "tree-row";
  row.style.paddingLeft = `${6 + depth * 14}px`;
  const isPinned = pinnedSet.has(node.path);
  row.innerHTML = `
    <span class="tree-row-label" title="${escapeHtml(node.path)}">📄 ${escapeHtml(node.name)}</span>
    ${!node.binary ? `<button class="tree-pin-btn ${isPinned ? "pinned" : ""}" title="Закрепить файл в общий контекст">📌</button>` : ""}
  `;
  row.addEventListener("click", (e) => {
    if (e.target.closest(".tree-pin-btn")) return;
    if (node.binary) {
      showToast("Бинарный файл нельзя открыть в текстовом предпросмотре");
      return;
    }
    openFilePreview(node.path);
  });
  const pinBtn = row.querySelector(".tree-pin-btn");
  if (pinBtn) {
    pinBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      await togglePinnedFile(node.path);
    });
  }
  return row;
}

function renderPinnedFiles() {
  const pinned = state.room?.pinned_files || [];
  const sec = $("pinnedSection");
  const list = $("pinnedList");
  if (!pinned.length) {
    sec.classList.add("hidden");
    return;
  }
  sec.classList.remove("hidden");
  list.innerHTML = "";
  for (const p of pinned) {
    const item = document.createElement("div");
    item.className = "pinned-chip";
    item.innerHTML = `<span title="${escapeHtml(p)}">${escapeHtml(p)}</span><button title="Открепить">✕</button>`;
    item.querySelector("span").addEventListener("click", () => openFilePreview(p));
    item.querySelector("button").addEventListener("click", () => togglePinnedFile(p));
    list.appendChild(item);
  }
}

async function togglePinnedFile(relPath) {
  if (!state.room) return;
  const set = new Set(state.room.pinned_files || []);
  if (set.has(relPath)) set.delete(relPath);
  else set.add(relPath);
  await api("PATCH", `/api/rooms/${state.activeRoomId}`, { pinned_files: Array.from(set) });
  renderProjectExplorer();
}

async function openFilePreview(relPath) {
  try {
    const data = await api(
      "GET",
      `/api/rooms/${state.activeRoomId}/project/file?path=${encodeURIComponent(relPath)}&start_line=1&end_line=500`
    );
    state.previewFilePath = data.path;
    $("fileModalTitle").textContent = data.path;
    $("fileModalMeta").textContent = `Строки ${data.start_line}–${data.end_line} из ${data.total_lines}${data.truncated ? " (обрезано)" : ""}`;
    $("fileModalContent").textContent = data.content;
    const isPinned = (state.room?.pinned_files || []).includes(data.path);
    $("btnPinFromModal").textContent = isPinned ? "📌 Открепить из контекста" : "📌 Закрепить в контекст";
    $("fileModal").classList.remove("hidden");
  } catch (err) {
    showToast(`Ошибка чтения файла: ${err.message}`);
  }
}

async function runCodeSearch(query) {
  if (!state.activeRoomId || !query.trim()) return;
  const data = await api("GET", `/api/rooms/${state.activeRoomId}/project/search?q=${encodeURIComponent(query)}`);
  const content = $("explorerContent");
  content.innerHTML = "";
  if (!data.matches?.length) {
    content.innerHTML = `<div class="empty-explorer"><p>Совпадений в коде по «${escapeHtml(query)}» не найдено.</p></div>`;
    return;
  }
  for (const m of data.matches) {
    const card = document.createElement("div");
    card.className = "search-match-card";
    card.innerHTML = `
      <div class="search-match-path">${escapeHtml(m.path)}:${m.line}</div>
      <div class="search-match-line">${escapeHtml(m.text)}</div>
    `;
    card.addEventListener("click", () => openFilePreview(m.path));
    content.appendChild(card);
  }
}

// ---------- Actions ----------

async function handlePickProject() {
  try {
    showToast("Открываю системный выбор папки Windows...");
    const res = await api("POST", "/api/project/pick-folder", {
      initial_dir: state.room?.project_dir || "",
    });
    if (res.path) {
      await setRoomProjectDir(res.path);
    }
  } catch (err) {
    showToast(`Не удалось выбрать папку: ${err.message}`);
  }
}

async function setRoomProjectDir(path) {
  await api("PATCH", `/api/rooms/${state.activeRoomId}`, {
    project_dir: path,
    pinned_files: [],
  });
  showToast(`📂 Подключена папка проекта: ${path}`);
  await loadProjectTree();
}

async function sendSmartMessage() {
  const input = $("messageInput");
  const text = input.value.trim();
  const attachments = [...state.pendingAttachments];
  if (!state.activeRoomId) return;

  if (!text && !attachments.length) {
    if (Number(state.room?.current_round || 0) >= 1) {
      await launchFullRound();
    }
    return;
  }

  if (state.isRecording) stopVoiceInput();
  input.value = "";
  state.pendingAttachments = [];
  renderAttachmentsStrip();
  autoResizeInput();
  updateComposerLabels();

  try {
    const res = await api("POST", `/api/rooms/${state.activeRoomId}/messages`, {
      content: text,
      mode: "smart",
      attachments,
    });
    if (res.round?.buffered) {
      showToast("💬 Добавлено в буфер — нажмите «▶ Раунд» или Ctrl+Enter, когда будете готовы", 2400);
    }
  } catch (err) {
    showToast(`Ошибка: ${err.message}`);
  }
}

async function launchFullRound() {
  if (!state.activeRoomId) return;
  if (state.busy) {
    showToast("Текущий раунд ещё идёт — дождитесь ответов или нажмите «Стоп»");
    return;
  }
  const input = $("messageInput");
  const text = input.value.trim();
  const attachments = [...state.pendingAttachments];
  if (state.isRecording) stopVoiceInput();
  input.value = "";
  state.pendingAttachments = [];
  renderAttachmentsStrip();
  autoResizeInput();
  updateComposerLabels();

  try {
    await api("POST", `/api/rooms/${state.activeRoomId}/next-round`, {
      comment: text,
      attachments,
    });
  } catch (err) {
    showToast(`Ошибка запуска раунда: ${err.message}`);
  }
}

async function runConsolidateSpec() {
  if (!state.activeRoomId) return;
  if (state.busy) {
    showToast("Дождитесь завершения текущего раунда или нажмите «Стоп»");
    return;
  }
  const agentId = $("consolidateAgentSelect").value || "antigravity";
  const input = $("messageInput");
  const preface = input.value.trim();
  const attachments = [...state.pendingAttachments];
  if (state.isRecording) stopVoiceInput();
  input.value = "";
  state.pendingAttachments = [];
  renderAttachmentsStrip();
  autoResizeInput();
  updateComposerLabels();

  try {
    await api("POST", `/api/rooms/${state.activeRoomId}/consolidate`, {
      agent_id: agentId,
      preface,
      attachments,
    });
    showToast(`📋 ${AGENTS_META[agentId]?.name} сводит итоги и готовит спецификацию...`);
  } catch (err) {
    showToast(`Ошибка: ${err.message}`);
  }
}

async function openHandoffModal() {
  if (!state.activeRoomId) return;
  try {
    const res = await api("GET", `/api/rooms/${state.activeRoomId}/handoff`);
    $("handoffTextarea").value = res.content || "";
    $("btnSaveHandoffFile").disabled = !res.project_dir;
    $("handoffModal").classList.remove("hidden");
  } catch (err) {
    showToast(`Ошибка генерации итога: ${err.message}`);
  }
}

async function synthesizeVerdictWith(agentId, btn) {
  if (!state.activeRoomId) return;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ Синтезирую...";
  try {
    const res = await api("POST", `/api/rooms/${state.activeRoomId}/verdict`, { agent_id: agentId });
    $("handoffTextarea").value = res.brief || res.verdict || "";
    showToast(`🧠 Вердикт собран (${AGENTS_META[agentId]?.name}) и сохранён как сжатый контекст комнаты!`);
  } catch (err) {
    showToast(`Ошибка синтеза: ${err.message}`, 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

async function openMcpModal() {
  $("mcpModal").classList.remove("hidden");
  $("mcpModalBody").innerHTML = "Загрузка статуса...";
  await refreshAgentsStatus();
  renderMcpModal();
}

function renderMcpModal() {
  const body = $("mcpModalBody");
  const setup = state.agentStatus.mcp_setup || { apps: {} };
  const cli = state.agentStatus.cli || {};
  const presence = state.agentStatus.mcp_presence || {};

  const titles = {
    antigravity: { name: "Antigravity (Google)", color: "#60a5fa" },
    claude: { name: "Claude Desktop / Claude Code", color: "#f59e0b" },
    codex: { name: "OpenAI Codex (ChatGPT)", color: "#10b981" },
  };

  body.innerHTML = "";
  for (const appId of ["antigravity", "claude", "codex"]) {
    const info = setup.apps?.[appId];
    if (!info) continue;
    const t = titles[appId];
    const cliReady = Boolean(cli[appId]?.cli_available);
    const mcpLive = Boolean(presence[appId]?.connected);

    const card = document.createElement("div");
    card.className = "setup-card";
    card.innerHTML = `
      <div class="setup-card-head">
        <div class="setup-card-title">
          <span class="agent-dot" style="background:${t.color}"></span>
          <span>${t.name}</span>
        </div>
        <div class="setup-badges">
          <span class="status-tag ${cliReady ? "good" : "warn"}">${cliReady ? "✅ CLI найден" : "⚠️ CLI не найден"}</span>
          <span class="status-tag ${info.installed ? "good" : ""}">${info.installed ? "✅ MCP в конфиге" : "MCP не прописан"}</span>
          ${mcpLive ? `<span class="status-tag good">🟢 MCP онлайн</span>` : ""}
        </div>
      </div>
      <div class="setup-path">Конфиг (${info.format.toUpperCase()}): ${escapeHtml(info.config_path)}</div>
      <div class="setup-actions">
        ${
          info.installed
            ? `<button class="btn btn-danger btn-sm" data-mcp-uninstall="${appId}">Отключить MCP</button>`
            : `<button class="btn btn-primary btn-sm" data-mcp-install="${appId}">⚡ Подключить MCP автоматически</button>`
        }
        ${cliReady ? `<button class="btn btn-secondary btn-sm" data-modal-login="${appId}">🔑 Войти в CLI</button>` : ""}
        <button class="btn btn-secondary btn-sm" data-copy-ping="${appId}">📋 Скопировать промпт-пинг</button>
      </div>
      <details class="snippet-details">
        <summary>Показать конфиг MCP вручную (${info.format.toUpperCase()})</summary>
        <pre class="snippet-pre">${escapeHtml(info.snippet)}</pre>
      </details>
    `;
    body.appendChild(card);
  }

  body.querySelectorAll("[data-mcp-install]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-mcp-install");
      try {
        const res = await api("POST", `/api/mcp/install/${id}`);
        showToast(res.message || "MCP подключён!");
        await refreshAgentsStatus();
        renderMcpModal();
      } catch (err) {
        showToast(`Ошибка: ${err.message}`);
      }
    });
  });

  body.querySelectorAll("[data-mcp-uninstall]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-mcp-uninstall");
      try {
        const res = await api("POST", `/api/mcp/uninstall/${id}`);
        showToast(res.message || "MCP отключён");
        await refreshAgentsStatus();
        renderMcpModal();
      } catch (err) {
        showToast(`Ошибка: ${err.message}`);
      }
    });
  });

  body.querySelectorAll("[data-modal-login]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-modal-login");
      const res = await api("POST", `/api/agents/${id}/login`);
      showToast(res.message || res.error || "Открыто окно авторизации");
    });
  });

  body.querySelectorAll("[data-copy-ping]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-copy-ping");
      const txt = setup.apps?.[id]?.ping_prompt || "";
      await navigator.clipboard.writeText(txt);
      showToast("📋 Инструкция скопирована! Вставьте её в чат приложения.");
    });
  });
}

// ---------- Voice Input ----------

function toggleVoiceInput() {
  if (state.isRecording) stopVoiceInput();
  else startVoiceInput();
}

async function startVoiceInput() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    showToast("Голосовой API недоступен. Используйте встроенную диктовку Windows: Win + H", 5000);
    return;
  }

  const recognition = new SpeechRecognition();
  recognition.lang = state.voiceLang;
  recognition.continuous = true;
  recognition.interimResults = true;

  const input = $("messageInput");
  const baseText = input.value;
  let committed = "";

  recognition.onstart = () => {
    state.isRecording = true;
    $("btnMic").classList.add("recording");
    $("voiceBanner").classList.remove("hidden");
    $("voiceInterimText").textContent = `Слушаю (${state.voiceLang === "ru-RU" ? "Русский" : "English"})...`;
    startMicVisualizer();
  };

  recognition.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const transcript = event.results[i][0].transcript;
      if (event.results[i].isFinal) {
        committed += (committed ? " " : "") + transcript.trim();
      } else {
        interim += transcript;
      }
    }
    const prefix = baseText ? baseText.trimEnd() + " " : "";
    input.value = (prefix + committed + (interim ? (committed ? " " : "") + interim : "")).trimStart();
    autoResizeInput();
    updateComposerLabels();
    $("voiceInterimText").textContent = interim || committed || "Слушаю...";
  };

  recognition.onerror = (event) => {
    if (event.error === "not-allowed") {
      showToast("Нет доступа к микрофону. Разрешите микрофон или используйте Win + H.", 5000);
    } else if (event.error === "network") {
      showToast("Сетевая ошибка распознавания речи. Попробуйте Win + H (диктовка Windows).", 5000);
    } else if (event.error !== "no-speech" && event.error !== "aborted") {
      showToast(`Ошибка голосового ввода: ${event.error}`, 4000);
    }
    stopVoiceInput();
  };

  recognition.onend = () => {
    if (state.isRecording) stopVoiceInput();
  };

  state.recognition = recognition;
  try {
    recognition.start();
  } catch (err) {
    showToast(`Не удалось запустить микрофон: ${err.message}`);
    stopVoiceInput();
  }
}

function stopVoiceInput() {
  state.isRecording = false;
  $("btnMic").classList.remove("recording");
  $("voiceBanner").classList.add("hidden");
  if (state.recognition) {
    try { state.recognition.stop(); } catch {}
    state.recognition = null;
  }
  stopMicVisualizer();
  $("messageInput").focus();
}

async function startMicVisualizer() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.micStream = stream;
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    state.audioCtx = ctx;
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 32;
    src.connect(analyser);
    state.analyser = analyser;

    const bars = Array.from($("voiceWaves").querySelectorAll("span"));
    const data = new Uint8Array(analyser.frequencyBinCount);

    const draw = () => {
      if (!state.isRecording || !state.analyser) return;
      state.analyser.getByteFrequencyData(data);
      bars.forEach((bar, i) => {
        const val = data[i + 1] || 0;
        const h = Math.max(4, Math.min(20, Math.round((val / 255) * 20) + 4));
        bar.style.height = `${h}px`;
      });
      state.waveRaf = requestAnimationFrame(draw);
    };
    draw();
  } catch {}
}

function stopMicVisualizer() {
  if (state.waveRaf) cancelAnimationFrame(state.waveRaf);
  state.waveRaf = null;
  if (state.micStream) {
    state.micStream.getTracks().forEach((t) => t.stop());
    state.micStream = null;
  }
  if (state.audioCtx) {
    state.audioCtx.close().catch(() => {});
    state.audioCtx = null;
  }
  state.analyser = null;
}

// ---------- Event Wiring ----------

function autoResizeInput() {
  const el = $("messageInput");
  el.style.height = "auto";
  el.style.height = `${Math.min(180, Math.max(24, el.scrollHeight))}px`;
}

function bindEvents() {
  $("btnNewRoom").addEventListener("click", async () => {
    const title = prompt("Название новой дискуссии:", "Новая задача");
    if (title === null) return;
    const res = await api("POST", "/api/rooms", {
      title: title.trim() || "Новая дискуссия",
      project_dir: state.room?.project_dir || "",
    });
    await refreshRoomsList();
    await openRoom(res.room.id);
  });

  $("roomTitleInput").addEventListener("change", async (e) => {
    const val = e.target.value.trim();
    if (val && state.activeRoomId) {
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { title: val });
    }
  });

  $("btnPickProject").addEventListener("click", handlePickProject);
  $("btnPickProjectEmpty")?.addEventListener("click", handlePickProject);

  $("btnRecentProjects").addEventListener("click", (e) => {
    e.stopPropagation();
    $("recentProjectsMenu").classList.toggle("hidden");
  });
  document.addEventListener("click", () => $("recentProjectsMenu").classList.add("hidden"));

  $("modeCouncil").addEventListener("click", () => {
    api("PATCH", `/api/rooms/${state.activeRoomId}`, { input_mode: "council" });
  });
  $("modeLive").addEventListener("click", () => {
    api("PATCH", `/api/rooms/${state.activeRoomId}`, { input_mode: "live" });
  });

  $("btnToggleAccess").addEventListener("click", async () => {
    if (!state.room) return;
    const next = state.room.access_mode === "full" ? "readonly" : "full";
    await api("PATCH", `/api/rooms/${state.activeRoomId}`, { access_mode: next });
    showToast(
      next === "full"
        ? "🔓 Полный доступ: агенты могут создавать/редактировать файлы, читать весь ПК и запускать все инструменты"
        : "🔒 Только чтение: агенты не могут изменять файлы"
    );
  });

  $("consolidateAgentSelect").addEventListener("change", (e) => {
    if (!state.activeRoomId) return;
    api("PATCH", `/api/rooms/${state.activeRoomId}`, { summary_agent: e.target.value });
  });
  $("btnConsolidateSpec").addEventListener("click", runConsolidateSpec);

  $("btnAddExtraDir").addEventListener("click", async () => {
    if (!state.activeRoomId) return;
    showToast("Выберите папку другого проекта для референса...");
    const res = await api("POST", "/api/project/pick-folder", { initial_dir: state.room?.project_dir || "" });
    if (res.path) {
      const next = Array.from(new Set([...(state.room?.extra_dirs || []), res.path]));
      await api("PATCH", `/api/rooms/${state.activeRoomId}`, { extra_dirs: next });
      showToast(`🔗 Добавлена папка-референс: ${res.path}`);
    }
  });

  // Image attach button, Ctrl+V paste, and Drag & Drop
  $("btnAttachImage").addEventListener("click", () => $("imageFileInput").click());
  $("imageFileInput").addEventListener("change", async (e) => {
    await uploadImageFiles(e.target.files);
    e.target.value = "";
  });

  $("messageInput").addEventListener("paste", async (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const files = [];
    for (const item of items) {
      if (item.type && item.type.startsWith("image/")) {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
    if (files.length) {
      e.preventDefault();
      await uploadImageFiles(files);
    }
  });

  const dropZone = $("composerDropZone");
  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("drag-over");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag-over"));
  dropZone.addEventListener("drop", async (e) => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    if (e.dataTransfer?.files?.length) {
      await uploadImageFiles(e.dataTransfer.files);
    }
  });

  // Lightbox
  $("btnCloseLightbox").addEventListener("click", () => $("lightboxModal").classList.add("hidden"));
  $("lightboxModal").addEventListener("click", (e) => {
    if (e.target.id === "lightboxModal") $("lightboxModal").classList.add("hidden");
  });
  $("btnCopyImagePath").addEventListener("click", async () => {
    if (state.lightboxPath) {
      await navigator.clipboard.writeText(state.lightboxPath);
      showToast("📋 Путь к изображению скопирован!");
    }
  });

  $("btnCycleHandoffs").addEventListener("click", async () => {
    if (!state.room) return;
    const cur = state.room.max_handoffs ?? 2;
    const next = cur >= 2 ? 0 : cur + 1;
    await api("PATCH", `/api/rooms/${state.activeRoomId}`, { max_handoffs: next });
    showToast(next > 0 ? `↪ Передачи слова между агентами: до ${next} подряд` : "↪ Автопередачи слова между агентами отключены");
  });

  $("btnNextRoundGate").addEventListener("click", launchFullRound);
  $("btnLaunchRoundNow").addEventListener("click", launchFullRound);
  $("btnOpenHandoff").addEventListener("click", openHandoffModal);

  $("btnCancelRound").addEventListener("click", async () => {
    if (!state.activeRoomId) return;
    await api("POST", `/api/rooms/${state.activeRoomId}/cancel`);
    showToast("Текущий раунд остановлен");
  });

  $("btnClearRoom").addEventListener("click", async () => {
    if (!state.activeRoomId) return;
    if (!confirm("Очистить все сообщения и сбросить сохранённые сессии агентов в этом чате?")) return;
    await api("POST", `/api/rooms/${state.activeRoomId}/clear`);
  });

  $("btnToggleFiles").addEventListener("click", () => {
    document.querySelector(".app-shell").classList.toggle("files-collapsed");
    $("btnToggleFiles").classList.toggle("active");
  });

  $("btnRefreshTree").addEventListener("click", loadProjectTree);

  $("fileSearchInput").addEventListener("input", () => renderProjectExplorer());
  $("fileSearchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runCodeSearch(e.target.value);
    }
  });

  // Composer & Mentions
  const input = $("messageInput");
  input.addEventListener("input", () => {
    autoResizeInput();
    updateComposerLabels();
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.ctrlKey) {
      e.preventDefault();
      launchFullRound();
    } else if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendSmartMessage();
    }
  });
  $("btnSend").addEventListener("click", sendSmartMessage);

  document.querySelectorAll("[data-mention]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const m = chip.getAttribute("data-mention");
      input.value = (input.value ? input.value.trimEnd() + " " : "") + m;
      input.focus();
      autoResizeInput();
      updateComposerLabels();
    });
  });

  // Voice
  $("btnMic").addEventListener("click", toggleVoiceInput);
  $("btnStopVoiceInline").addEventListener("click", stopVoiceInput);
  $("btnVoiceLang").addEventListener("click", () => {
    state.voiceLang = state.voiceLang === "ru-RU" ? "en-US" : "ru-RU";
    $("btnVoiceLang").textContent = state.voiceLang === "ru-RU" ? "🇷🇺 RU" : "🇺🇸 EN";
    if (state.isRecording) {
      stopVoiceInput();
      startVoiceInput();
    }
  });

  window.addEventListener("keydown", (e) => {
    if (e.altKey && (e.key.toLowerCase() === "m" || e.key.toLowerCase() === "ь")) {
      e.preventDefault();
      toggleVoiceInput();
    } else if (e.key === "Escape") {
      $("mcpModal").classList.add("hidden");
      $("fileModal").classList.add("hidden");
      $("handoffModal").classList.add("hidden");
      $("lightboxModal").classList.add("hidden");
    }
  });

  // Modals
  $("btnOpenMcpModal").addEventListener("click", openMcpModal);
  $("btnCloseMcpModal").addEventListener("click", () => $("mcpModal").classList.add("hidden"));
  $("mcpModal").addEventListener("click", (e) => {
    if (e.target.id === "mcpModal") $("mcpModal").classList.add("hidden");
  });

  $("btnCloseHandoffModal").addEventListener("click", () => $("handoffModal").classList.add("hidden"));
  $("handoffModal").addEventListener("click", (e) => {
    if (e.target.id === "handoffModal") $("handoffModal").classList.add("hidden");
  });
  document.querySelectorAll("[data-synth-verdict]").forEach((btn) => {
    btn.addEventListener("click", () => synthesizeVerdictWith(btn.getAttribute("data-synth-verdict"), btn));
  });
  $("btnCopyHandoff").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("handoffTextarea").value);
    showToast("📋 Итоговый промпт скопирован! Вставьте его в выбранное приложение для работы.");
  });
  $("btnSaveHandoffFile").addEventListener("click", async () => {
    try {
      const res = await api("POST", `/api/rooms/${state.activeRoomId}/handoff/save`, {
        filename: "COUNCIL_DECISION.md",
        content: $("handoffTextarea").value,
      });
      showToast(`💾 Сохранено: ${res.path}`);
      await loadProjectTree();
    } catch (err) {
      showToast(`Ошибка сохранения: ${err.message}`);
    }
  });

  $("btnCloseFileModal").addEventListener("click", () => $("fileModal").classList.add("hidden"));
  $("fileModal").addEventListener("click", (e) => {
    if (e.target.id === "fileModal") $("fileModal").classList.add("hidden");
  });
  $("btnPinFromModal").addEventListener("click", async () => {
    if (!state.previewFilePath) return;
    await togglePinnedFile(state.previewFilePath);
    const isPinned = (state.room?.pinned_files || []).includes(state.previewFilePath);
    $("btnPinFromModal").textContent = isPinned ? "📌 Открепить из контекста" : "📌 Закрепить в контекст";
  });
}

initApp();
