/* AI Council Frontend — Council/Live Modes, Smart @Addressing, PASS Badges, Quota Auto-Pause, Agent Handoffs, AI Verdict & Voice Input */

const AUTHORS = {
  user: { name: "Вы", short: "Я", color: "#818cf8" },
  system: { name: "AI Council", short: "⚡", color: "#94a3b8" },
};
const MAX_SEATS = 5;
const MIN_SEATS = 2;

const state = {
  rooms: [],
  recentProjects: [],
  activeRoomId: "",
  room: null,
  roundSummary: { round: 0, status: "idle", active: [], responded: [], pending: [], all_responded: false },
  sessions: {},
  messages: [],
  busy: false,
  projectTree: null,
  agentStatus: { cli: {}, quotas: {}, quota_groups: {}, mcp_presence: {}, mcp_setup: { apps: {} } },
  models: [],
  modelFilters: new Set(),
  pickingFor: "",
  thinkingSeats: {},
  approvals: [], // commands and sendings that wait for the user
  integrations: [], // servers of tools (MCP)
  renaming: false,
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

const allSeats = () => state.room?.seats || [];
const seatById = (id) => allSeats().find((s) => s.id === id);
const seatNames = (ids) => (ids || []).map((id) => seatById(id)?.name).filter(Boolean).join(", ");
const apiConnections = () => state.agentStatus.connections?.connected || [];
const appName = (app) => state.agentStatus.cli?.[app]?.name || apiConnections().find((c) => c.app === app)?.name || app;
const modelInfo = (providerId, id) => state.models.find((m) => m.provider_id === providerId && m.id === id);

/** Name, letters and colour of whoever wrote the message. A member who has left keeps the name, in grey. */
function authorOf(msg) {
  if (AUTHORS[msg.sender]) return AUTHORS[msg.sender];
  const seat = seatById(msg.sender);
  const name = seat?.name || msg.sender_label;
  return { name, short: name.slice(0, 2), color: seat?.color || "#94a3b8" };
}

/** Change a member. On a refusal the panel is redrawn, so it never shows what was not saved. */
async function patchSeat(seatId, changes, done = "") {
  try {
    await api("PATCH", `/api/rooms/${state.activeRoomId}/seats/${seatId}`, changes);
    if (done) showToast(done);
    return true;
  } catch (err) {
    showToast(err.message, 5000);
    renderAgentsSidebar();
    return false;
  }
}

async function resumeSeat(seatId) {
  await api("POST", `/api/rooms/${state.activeRoomId}/seats/${seatId}/resume`);
  showToast(`▶ ${seatById(seatId)?.name}: снова в совете`);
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
      const before = Object.keys(state.thinkingSeats).join();
      if (data.status === "thinking") {
        state.thinkingSeats[data.seat_id] = data.label;
      } else if (data.seat_id === "all") {
        state.thinkingSeats = {};
      } else {
        delete state.thinkingSeats[data.seat_id];
      }
      updateThinkingUI();
      // Steps arrive several times a second: a full redraw would close a list the user has just opened.
      if (Object.keys(state.thinkingSeats).join() !== before) {
        renderRoundBar();
        renderAgentsSidebar();
      }
    } else if (data.type === "approval_requested" && data.room_id === state.activeRoomId) {
      state.approvals.push(data.approval);
      renderApprovals();
    } else if (data.type === "approval_closed" && data.room_id === state.activeRoomId) {
      state.approvals = state.approvals.filter((a) => a.id !== data.id);
      renderApprovals();
    } else if (data.type === "room_idle" && data.room_id === state.activeRoomId) {
      state.busy = false;
      state.thinkingSeats = {};
      updateBusyUI();
      updateThinkingUI();
      renderRoundBar();
      renderAgentsSidebar();
    } else if (data.type === "mcp_waiting" && data.room_id === state.activeRoomId) {
      showToast(`📡 Раунд ${data.round || ""}: ждём ответы по MCP: ${seatNames(data.seats)}`);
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
        if (data.sessions) state.sessions = data.sessions;
        applySeatNames();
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
  await Promise.all([refreshRoomsList(), refreshAgentsStatus(), loadIntegrations()]);
  await loadModels();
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

/** Catalogues of the connected APIs: hundreds of models, so they travel apart from the status. */
async function loadModels() {
  state.models = apiConnections().length ? (await api("GET", "/api/models")).models : [];
}

async function refreshAgentsStatus() {
  state.agentStatus = await api("GET", "/api/agents/status");
  renderAgentsSidebar();
}

/** Models and limits come from the CLIs themselves and take seconds, so the page opens without waiting for them. */
async function refreshAgentsLive() {
  try {
    state.agentStatus = await api("POST", "/api/agents/refresh");
    await loadModels();
    // The default model of a CLI is known only now, and "same model" depends on it
    if (state.room) state.room = (await api("GET", `/api/rooms/${state.room.id}`)).room;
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
  state.roundSummary = data.round_summary;
  state.sessions = data.sessions || {};
  state.busy = Boolean(data.busy);
  state.thinkingSeats = {};
  state.approvals = data.approvals || [];
  renderApprovals();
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
  $("btnPickProject").title = dir || "Выбрать папку проекта для всего совета";

  const imode = state.room.input_mode || "council";
  $("modeCouncil").classList.toggle("active", imode === "council");
  $("modeLive").classList.toggle("active", imode === "live");

  const maxH = state.room.max_handoffs ?? 2;
  $("btnCycleHandoffs").textContent = maxH > 0 ? `↪ Передачи: ${maxH}` : "↪ Передачи: выкл";

  const isFull = state.room.access_mode === "full";
  const writer = allSeats().find((s) => s.is_executor);
  const accessBtn = $("btnToggleAccess");
  accessBtn.textContent = !isFull ? "🔒 Только чтение" : writer ? `🔓 Пишет: ${writer.name}` : "🔓 Выберите, кто пишет";
  accessBtn.classList.toggle("btn-access-full", isFull);
  accessBtn.classList.toggle("btn-access-readonly", !isFull);

  const webOn = state.room.web_search_enabled;
  $("btnToggleWeb").textContent = `🌐 Поиск в интернете: ${webOn ? "вкл" : "выкл"}`;
  $("btnToggleWeb").setAttribute("aria-pressed", webOn);

  renderSeatPickers();
  renderExtraDirs();
}

/** Everything that offers a choice of members: mentions, summing up, the verdict. */
function renderSeatPickers() {
  $("mentionChips").innerHTML = allSeats()
    .filter((s) => s.enabled)
    .map((s) => `<button class="chip" data-mention="${escapeHtml(s.mention_handle)} ">${escapeHtml(s.mention_handle)}</button>`)
    .join("");
  $("consolidateSeatSelect").innerHTML = allSeats()
    .map((s) => `<option value="${s.id}" ${s.id === state.room.summary_seat_id ? "selected" : ""}>${escapeHtml(s.name)}</option>`)
    .join("");
  // Not while a verdict is being written: its button shows the progress
  if (!document.querySelector("[data-synth-verdict]:disabled")) {
    $("verdictSeats").innerHTML = allSeats()
      .map((s) => `<button class="btn btn-secondary btn-sm" data-synth-verdict="${s.id}"><span class="agent-dot" style="background:${escapeHtml(s.color)}"></span> ${escapeHtml(s.name)}</button>`)
      .join("");
  }
}

function renderExtraDirs() {
  const list = $("extraDirsList");
  const dirs = state.room?.extra_dirs || [];
  if (!dirs.length) {
    list.innerHTML = `<div style="font-size:11px;color:var(--text-2)">Нет (участники всё равно могут читать любые пути на ПК по запросу)</div>`;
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
  const responded = new Set(state.roundSummary.responded || []);

  $("roundBadge").textContent = curRound > 0 ? `Раунд ${curRound}` : "Старт";

  const pWrap = $("roundParticipants");
  pWrap.innerHTML = "";
  for (const seat of allSeats().filter((s) => s.enabled)) {
    const isPaused = Boolean(seat.paused_reason);
    const isThinking = Boolean(state.thinkingSeats[seat.id]);
    const isDone = curRound > 0 && responded.has(seat.id);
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
    } else if (curRound > 0 && seat.transport === "mcp") {
      icon = "📡";
    }
    const chip = document.createElement("span");
    chip.className = `round-chip ${cls}`;
    chip.title = isPaused ? `На паузе: ${seat.paused_reason}` : "";
    chip.innerHTML = `<span class="agent-dot" style="background:${escapeHtml(seat.color)}"></span>${escapeHtml(seat.name)} ${icon}`;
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
    hint.textContent = `Идёт Раунд ${curRound} — совет формулирует ответы...`;
    nextBtn.classList.add("hidden");
  } else if (state.roundSummary.all_responded || status === "waiting_gate") {
    bar.classList.add("gate-ready");
    hint.textContent = `Раунд ${curRound} завершён — можно обсудить дальше (с текстом или без)`;
    nextBtn.textContent = `▶ Запустить Раунд ${curRound + 1}`;
    nextBtn.classList.remove("hidden");
  } else {
    bar.classList.remove("gate-ready");
    const pendingNames = seatNames(state.roundSummary.pending);
    hint.textContent = pendingNames ? `Ждём в Раунде ${curRound}: ${pendingNames}` : `Раунд ${curRound}`;
    nextBtn.textContent = `▶ Раунд ${curRound + 1}`;
    nextBtn.classList.remove("hidden");
  }
}

function detectClientAddressing(text) {
  // The same rule as on the server: a whole handle, not a part of a word or of an address
  const handles = allSeats().map((s) => s.mention_handle.slice(1)).sort((a, b) => b.length - a.length);
  const options = ["all", "все", "совет", ...handles].map((h) => h.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const found = [...(text || "").normalize("NFC").matchAll(new RegExp(`(?:^|[^\\p{L}\\p{N}_.])@(${options.join("|")})(?![\\p{L}\\p{N}_])`, "giu"))]
    .map((m) => m[1].toLowerCase());
  if (found.some((h) => ["all", "все", "совет"].includes(h))) return { kind: "all", label: "всем" };
  const called = allSeats().filter((s) => found.includes(s.mention_handle.slice(1).toLowerCase()));
  if (called.length) return { kind: "mentions", label: called.map((s) => s.name).join(" + ") };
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
      ? "Режим Живой чат: Enter сразу запускает ответы (@имя — точечно, Shift+Enter — перенос)"
      : "Режим Совет: Enter тихо добавит в буфер · @имя — сразу ответит · @all или Ctrl+Enter — Раунд всех";
}

const fmtTokens = (n) => (n >= 1e6 ? `${+(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1)}k` : String(n));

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
      return `<span class="agent-quota ${used >= 90 ? "high" : ""}" title="Общий лимит${escapeHtml(when)}">${escapeHtml(w.label)}: ${used}%</span>`;
    })
    .join("")}</div>`;
}

/** Tokens of one answer: new, from cache, written by the model. */
function usageBadge(usage) {
  if (!usage) return "";
  const input = usage.input_tokens + usage.cache_write_tokens + usage.cache_read_tokens;
  const hit = input ? Math.round((usage.cache_read_tokens / input) * 100) : 0;
  const paid = usage.billing === "api_payg";
  const cost = usage.billing === "free" ? " · бесплатно" : usage.billing === "local" ? " · локально" : usage.cost_usd == null ? "" : paid ? ` · $${usage.cost_usd.toFixed(4)}` : ` · ≈$${usage.cost_usd.toFixed(2)}`;
  const note = usage.cost_usd == null || usage.billing !== "subscription" ? "" : ". Сумма по ценам API, подписка её не списывает";
  const title = `Вход ${input}, из них из кэша ${usage.cache_read_tokens}, ответ ${usage.output_tokens}${note}`;
  return `<span class="msg-badge" title="${escapeHtml(title)}">${fmtTokens(input)} → ${fmtTokens(usage.output_tokens)} · кэш ${hit}%${cost}</span>`;
}

function toolsBadge(tools) {
  if (!tools?.length) return "";
  const title = tools.map((t) => `${t.ok ? "✓" : "✗"} ${t.name}${t.detail ? `: ${t.detail}` : ""}`).join("\n");
  return `<span class="msg-badge" title="${escapeHtml(title)}">🔧 ${tools.length}</span>`;
}

/** Pages behind an answer. They open in the user's browser, see /api/open-link. */
function sourcesHtml(sources) {
  if (!sources?.length) return "";
  const links = sources.map((s) => {
    const host = new URL(s.url).hostname.replace(/^www\./, "");
    return `<a href="${escapeHtml(s.url)}" data-source target="_blank" rel="noopener noreferrer" title="${escapeHtml(s.url)}">${escapeHtml(s.title === s.url ? host : s.title)} <span>${escapeHtml(host)}</span></a>`;
  });
  return `<div class="msg-sources"><span>🌐 Источники:</span>${links.join("")}</div>`;
}

// ---------- The member that writes ----------

/** A command waits here for the user. The answer goes to the server, and the card leaves when the server closes it. */
function renderApprovals() {
  const box = $("approvals");
  const shown = new Set(state.approvals.map((a) => a.id));
  box.querySelectorAll(".approval").forEach((el) => shown.has(el.dataset.id) || el.remove());
  for (const a of state.approvals) {
    if (box.querySelector(`[data-id="${a.id}"]`)) continue;
    const card = document.createElement("section");
    card.className = `approval ${a.reason ? "risky" : ""}`;
    card.dataset.id = a.id;
    card.setAttribute("role", "alertdialog");
    card.setAttribute("aria-label", a.send ? "Отправить?" : "Разрешить команду?");
    const who = `<strong>${escapeHtml(seatById(a.seat_id)?.name || "Участник")}</strong>`;
    const title = a.send
      ? `${who} хочет отправить через «${escapeHtml(a.send.connection)}»: ${escapeHtml(a.send.tool)}`
      : `${who} хочет выполнить команду`;
    const where = !a.send
      ? `Папка: ${escapeHtml(a.folder)}`
      : `${escapeHtml(a.send.about)}${a.send.files.length ? `<br>Файлы: ${a.send.files.map(escapeHtml).join("<br>")}` : ""}`;
    card.innerHTML = `
      <div class="approval-title">${title}</div>
      ${a.reason ? `<div class="approval-reason">⚠️ ${escapeHtml(a.reason)}</div>` : ""}
      <pre class="approval-command">${escapeHtml(a.command)}</pre>
      <div class="approval-folder">${where}</div>
      <div class="approval-actions">
        <button class="btn btn-primary btn-sm" data-verdict="once">${a.send ? "Отправить" : "Разрешить"}</button>
        ${a.reason || a.send ? "" : `<button class="btn btn-secondary btn-sm" data-verdict="turn" title="Отправка наружу, удаление и доступ к секретам всё равно спросят отдельно">Разрешить все до конца хода</button>`}
        <button class="btn btn-danger btn-sm" data-verdict="deny">Запретить</button>
      </div>`;
    card.querySelectorAll("[data-verdict]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        card.querySelectorAll("button").forEach((b) => (b.disabled = true));
        try {
          await api("POST", `/api/rooms/${a.room_id}/approvals/${a.id}`, { verdict: btn.dataset.verdict });
        } catch (err) {
          showToast(err.message);
          card.querySelectorAll("button").forEach((b) => (b.disabled = false));
        }
      })
    );
    box.appendChild(card);
  }
}

function changesHtml(changes, plan) {
  const steps = plan?.length
    ? `<details class="msg-plan"><summary>План: ${plan.filter((s) => s.startsWith("[x]")).length} из ${plan.length}</summary><ul>${plan.map((s) => `<li>${escapeHtml(s.replace(/^\[x\]/i, "✓").replace(/^\[>\]/, "▸").replace(/^\[ \]/, "○"))}</li>`).join("")}</ul></details>`
    : "";
  if (!changes) return steps;
  if (changes.error) return `${steps}<div class="msg-changes">⚠️ ${escapeHtml(changes.error)}</div>`;
  const files = changes.files.map((f) => {
    const mark = { A: "новый", D: "удалён" }[f.status] || "";
    const lines = f.added == null ? "не текст" : `<span class="diff-add">+${f.added}</span> <span class="diff-del">−${f.removed}</span>`;
    return `<li><code>${escapeHtml(f.path)}</code> ${mark} ${lines}</li>`;
  });
  return `${steps}<details class="msg-changes" data-diff><summary>Изменено файлов: ${files.length}</summary><ul>${files.join("")}</ul><pre class="diff">Загружаю…</pre></details>`;
}

async function loadDiff(details, msg) {
  if (!details.open || details.dataset.loaded) return;
  details.dataset.loaded = "1";
  const pre = details.querySelector("pre");
  try {
    const { patch } = await api("GET", `/api/rooms/${msg.room_id}/messages/${msg.id}/diff`);
    const cls = (l) => (/^(diff|index|---|\+\+\+|new file|deleted file)/.test(l) ? "diff-head" : l[0] === "+" ? "diff-add" : l[0] === "-" ? "diff-del" : l.startsWith("@@") ? "diff-at" : "");
    pre.innerHTML = patch.replace(/\r/g, "").trimEnd().split("\n").map((l) => `<span class="${cls(l)}">${escapeHtml(l) || " "}</span>`).join("");
  } catch (err) {
    delete details.dataset.loaded;
    pre.textContent = err.message;
  }
}

/** What the member is doing now, in a few words. */
function seatStatus(seat) {
  if (seat.paused_reason) return { text: "⏸ На паузе (лимит)", cls: "paused", title: seat.paused_reason };
  if (state.thinkingSeats[seat.id]) return { text: "● Думает...", cls: "thinking", title: "" };
  if (seat.transport === "mcp") {
    if (state.agentStatus.mcp_presence?.[seat.app]?.connected) return { text: "🟢 MCP активен", cls: "ok", title: "" };
    return { text: state.agentStatus.mcp_setup?.apps?.[seat.app]?.installed ? "MCP готов" : "Настрой MCP", cls: "", title: "" };
  }
  if (seat.transport === "http") {
    if (!seat.model) return { text: "Выберите модель", cls: "", title: "" };
    const connection = apiConnections().find((c) => c.app === seat.app);
    if (connection?.error) return { text: "Нет связи", cls: "", title: connection.error };
    return { text: connection?.local ? "Локальная модель" : "API готов", cls: "ok", title: "" };
  }
  if (state.sessions?.[seat.id]?.session_id) return { text: "⚡ Сессия в кэше", cls: "ok", title: "Сессия сохранена в кэше" };
  return state.agentStatus.cli?.[seat.app]?.cli_available ? { text: "CLI готов", cls: "ok", title: "" } : { text: "CLI не найден", cls: "", title: "" };
}

const optionsHtml = (items, current) =>
  items.map((o) => `<option value="${escapeHtml(o.value)}" ${o.value === current ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("");

const EFFORT_LABELS = { none: "None", minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra High (xhigh)", max: "Max" };

/** Model and reasoning level. An API has hundreds of models, so it gets a window with search instead of a list. */
function modelControlsHtml(seat) {
  if (seat.transport === "http") {
    const info = modelInfo(seat.provider_id, seat.model);
    const efforts = [{ value: "", label: "По умолчанию" }, ...(info?.efforts || []).map((e) => ({ value: e, label: EFFORT_LABELS[e] || e }))];
    return `
      <button class="agent-select agent-model" data-act="pick-model" title="${escapeHtml(seat.model || "Модель не выбрана")}">${escapeHtml(info?.name || seat.model || "Выбрать модель…")}</button>
      <select class="agent-select" data-act="effort" title="Уровень рассуждения (effort)" ${info?.efforts?.length ? "" : "disabled"}>${optionsHtml(efforts, seat.effort)}</select>`;
  }
  const cli = state.agentStatus.cli?.[seat.app];
  const models = [...(cli?.models || [{ value: "", label: "По умолчанию" }])];
  if (seat.model && !models.some((o) => o.value === seat.model)) models.push({ value: seat.model, label: seat.model });
  models.push({ value: "__custom__", label: "✏️ Своя модель..." });
  const efforts = cli?.efforts || [{ value: "", label: "По умолчанию" }];
  return `
      <select class="agent-select" data-act="model" title="Модель">${optionsHtml(models, seat.model)}</select>
      <select class="agent-select" data-act="effort" title="Уровень рассуждения (effort)">${optionsHtml(efforts, seat.effort)}</select>`;
}

function seatCardHtml(seat) {
  const cli = state.agentStatus.cli || {};
  const name = escapeHtml(seat.name);
  const apps = Object.keys(cli);
  const providers = [
    ...apps.map((app) => ({ value: `cli_${app}`, label: `${appName(app)}: CLI` })),
    ...apps.map((app) => ({ value: `mcp_${app}`, label: `${appName(app)}: приложение (MCP)` })),
    ...apiConnections().map((c) => ({ value: c.id, label: `${c.name}: ${c.local ? "на этом компьютере" : "API"}` })),
    { value: "__connect__", label: "＋ Подключить модель по API…" },
  ];
  const status = seatStatus(seat);
  const hasSession = Boolean(state.sessions?.[seat.id]?.session_id);
  const canWrite = seat.transport !== "mcp";
  const noTools = seat.transport === "http" && modelInfo(seat.provider_id, seat.model)?.tools === false;
  const mine = seat.integrations ?? state.room.integrations;
  const links = state.integrations.filter((i) => i.enabled && mine.includes(i.id)).map((i) => i.name);
  const action = seat.paused_reason
    ? `<button class="agent-mini-action" data-act="resume" title="Снять с паузы и вернуть в совет">▶ Вернуть</button>`
    : seat.transport === "http"
      ? `<button class="agent-mini-action" data-act="connections" title="Подключения и ключи">🔌</button>`
    : seat.transport === "cli"
      ? `<button class="agent-mini-action" data-act="login" title="Открыть окно входа в ${escapeHtml(appName(seat.app))}">🔑</button>`
      : `<button class="agent-mini-action" data-act="ping" title="Скопировать приглашение для приложения">📋</button>`;
  return `
    <div class="agent-card-top">
      <div class="agent-identity">
        <input type="checkbox" ${seat.enabled ? "checked" : ""} data-act="toggle" aria-label="${name}: участвует в раундах" title="Участвует в раундах" />
        <span class="agent-dot" style="background:${escapeHtml(seat.color)}"></span>
        <button class="agent-name" data-act="rename" title="Переименовать">${name}</button>
      </div>
      <div class="agent-bottom-actions">
        ${canWrite ? `<button class="agent-mini-action ${seat.is_executor ? "writer" : ""}" data-act="writer" aria-pressed="${seat.is_executor}" ${noTools && !seat.is_executor ? "disabled" : ""} title="${noTools ? "Эта модель не умеет пользоваться инструментами, поэтому менять файлы не может" : "Право записи в папку проекта. Есть только у одного участника и действует, когда запись включена сверху"}">✍️${seat.is_executor ? " Пишет" : ""}</button>` : ""}
        <button class="agent-mini-action" data-act="remove" ${allSeats().length <= MIN_SEATS ? "disabled" : ""} aria-label="${name}: убрать из совета" title="Убрать из совета">✕</button>
      </div>
    </div>
    <select class="agent-select agent-provider" data-act="provider" title="Через что отвечает участник">${optionsHtml(providers, seat.provider_id)}</select>
    <div class="agent-config-row">
      ${modelControlsHtml(seat)}
    </div>
    ${seat.transport === "mcp" ? "" : quotaHtml(seat.app)}
    <div class="agent-card-bottom">
      <span class="agent-status-pill ${status.cls}" title="${escapeHtml(status.title)}">${status.text}</span>
      <div class="agent-bottom-actions">
        ${canWrite && state.integrations.length ? `<button class="agent-mini-action" data-act="links" aria-label="${name}: сервисы" title="${escapeHtml(links.length ? `Сервисы: ${links.join(", ")}` : "Сервисы не выбраны")}${seat.integrations ? " (свой выбор)" : ""}">🧰 ${links.length}</button>` : ""}
        ${hasSession ? `<button class="agent-mini-action" data-act="reset" title="Сбросить сохранённую сессию">↺</button>` : ""}
        ${action}
      </div>
    </div>`;
}

function renderAgentsSidebar() {
  if (!state.room || state.renaming) return; // a redraw would take the half-typed name away
  const container = $("agentsList");
  container.innerHTML = "";
  for (const seat of allSeats()) {
    const card = document.createElement("div");
    card.className = `agent-card ${seat.enabled ? "" : "disabled"} ${seat.paused_reason ? "paused" : ""}`;
    card.dataset.seat = seat.id;
    card.innerHTML = seatCardHtml(seat);
    container.appendChild(card);
  }
  $("seatCount").textContent = `${allSeats().length} из ${MAX_SEATS}`;
  $("btnAddSeat").disabled = allSeats().length >= MAX_SEATS;
  $("sameModelNote").textContent = (state.room.same_model_groups || [])
    .map((ids) => `${ids.length === 2 ? "У двух участников" : "У нескольких участников"} одна модель, их ошибки могут совпадать: ${seatNames(ids)}.`)
    .join(" ");
}

function startRename(seat, button) {
  const input = document.createElement("input");
  input.className = "agent-name-input";
  input.value = seat.name;
  input.maxLength = 18;
  input.setAttribute("aria-label", "Имя участника");
  button.replaceWith(input);
  state.renaming = true;
  input.focus();
  input.select();
  const finish = async (save) => {
    if (!state.renaming) return;
    state.renaming = false;
    if (save && input.value.trim() !== seat.name) await patchSeat(seat.id, { name: input.value });
    renderAgentsSidebar();
  };
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));
}

/** One handler for the whole list: the cards are redrawn all the time. */
async function onSeatAction(e) {
  const el = e.target.closest("[data-act]");
  const seat = seatById(e.target.closest("[data-seat]")?.dataset.seat);
  if (!el || !seat || (e.type === "click") !== (el.tagName === "BUTTON")) return;
  const act = el.dataset.act;
  try {
    if (act === "toggle") await patchSeat(seat.id, { enabled: el.checked });
    else if (act === "rename") startRename(seat, el);
    else if (act === "writer") {
      const on = !seat.is_executor;
      await patchSeat(seat.id, { is_executor: on }, on ? `✍️ Право записи: ${seat.name}${state.room.access_mode === "full" ? "" : ". Сейчас включено только чтение"}` : "Право записи снято");
    } else if (act === "remove") {
      if (!confirm(`${seat.name}: убрать из совета? Сообщения останутся в комнате.`)) return;
      await api("DELETE", `/api/rooms/${state.activeRoomId}/seats/${seat.id}`);
    } else if (act === "provider") {
      if (el.value === "__connect__") {
        renderAgentsSidebar();
        openMcpModal();
      } else {
        const providerId = el.value; // the card is redrawn while the change is being saved
        await patchSeat(seat.id, { provider_id: providerId });
        if (providerId.startsWith("http_") && !seatById(seat.id)?.model) openModelPicker(seat.id);
      }
    } else if (act === "pick-model") openModelPicker(seat.id);
    else if (act === "connections") openMcpModal();
    else if (act === "links") openSeatLinks(seat);
    else if (act === "effort") await patchSeat(seat.id, { effort: el.value });
    else if (act === "model") {
      const value = el.value === "__custom__" ? prompt(`${seat.name}: точное название модели`, seat.model) : el.value;
      if (value === null) renderAgentsSidebar();
      else await patchSeat(seat.id, { model: value.trim() });
    } else if (act === "resume") await resumeSeat(seat.id);
    else if (act === "reset") {
      await api("POST", `/api/rooms/${state.activeRoomId}/seats/${seat.id}/reset-session`);
      showToast(`${seat.name}: сессия в этом чате сброшена`);
    } else if (act === "login") {
      const res = await api("POST", `/api/agents/${seat.app}/login`);
      showToast(res.message || res.error || "Открыто окно входа");
    } else if (act === "ping") {
      const text = state.agentStatus.mcp_setup?.apps?.[seat.app]?.ping_prompt;
      if (!text) return;
      await navigator.clipboard.writeText(text);
      showToast(`📋 Приглашение для ${appName(seat.app)} скопировано`);
    }
  } catch (err) {
    showToast(err.message, 5000);
  }
}

/** A renamed member is renamed in the whole conversation at once. */
function applySeatNames() {
  let changed = false;
  for (const msg of state.messages) {
    const name = seatById(msg.sender)?.name;
    if (name && name !== msg.sender_label) {
      msg.sender_label = name;
      changed = true;
    }
  }
  if (!changed) return;
  const top = $("chatFeed").scrollTop;
  renderMessages();
  $("chatFeed").scrollTop = top;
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

  const meta = authorOf(msg);
  const seat = seatById(msg.sender);
  const isMember = !AUTHORS[msg.sender];
  const timeStr = msg.created_at
    ? new Date(msg.created_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })
    : "";

  // Compact badge card for [PASS] responses
  if (msg.meta?.is_pass) {
    const card = document.createElement("article");
    card.className = "msg-card is-pass";
    card.style.borderLeft = `3px solid ${meta.color}`;
    card.innerHTML = `
      <div class="pass-row">
        <div class="pass-main">
          <span class="msg-avatar" style="background:${escapeHtml(meta.color)}">${escapeHtml(meta.short)}</span>
          <strong>${escapeHtml(meta.name)}</strong>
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
  card.className = `msg-card ${isMember ? "" : `sender-${msg.sender}`} ${msg.is_error ? "is-error" : ""}`;
  if (isMember) card.style.borderLeft = `3px solid ${meta.color}`;

  const dur = msg.meta?.duration_ms ? `${(msg.meta.duration_ms / 1000).toFixed(1)}с` : "";
  const viaBadge = isMember
    ? `<span class="msg-badge ${msg.via === "mcp" ? "mcp" : ""}">${{ mcp: "MCP Desktop", api: "API" }[msg.via] || "CLI"}</span>`
    : "";
  const modelTag =
    isMember && msg.meta?.model && msg.meta.model !== "default"
      ? `<span class="msg-badge">${escapeHtml(msg.meta.model)}${msg.meta.effort && msg.meta.effort !== "default" ? " · " + escapeHtml(msg.meta.effort) : ""}</span>`
      : isMember && msg.meta?.effort && msg.meta.effort !== "default"
        ? `<span class="msg-badge">${escapeHtml(msg.meta.effort)}</span>`
        : "";
  const cacheBadge = isMember && msg.meta?.resumed ? `<span class="msg-badge cached" title="Продолжение родной сессии с сохранением кэша">⚡ кэш</span>` : "";
  const handoffBadge = msg.meta?.handoff_from
    ? `<span class="msg-badge handoff">↪ слово передаёт ${escapeHtml(seatById(msg.meta.handoff_from)?.name || "коллега")} (${msg.meta.handoff_step}/${msg.meta.max_handoffs})</span>`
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
  if (msg.meta?.needs_auth && seat?.transport === "http") {
    extraActions = `<div class="msg-actions"><button class="btn btn-primary btn-sm" data-inline-connections>🔌 Открыть подключения</button></div>`;
  } else if (msg.meta?.needs_auth && seat) {
    extraActions = `
      <div class="msg-actions">
        <button class="btn btn-primary btn-sm" data-inline-login="${seat.app}">🔑 Войти в ${escapeHtml(appName(seat.app))} CLI</button>
        <button class="btn btn-secondary btn-sm" data-inline-switch-mcp="${seat.id}">🔌 Переключить на MCP</button>
      </div>
    `;
  } else if (msg.meta?.quota_exceeded && seat) {
    extraActions = `
      <div class="msg-actions">
        <span class="status-tag warn">⏸ ${escapeHtml(meta.name)}: пауза из-за лимита</span>
        <button class="btn btn-secondary btn-sm" data-inline-resume="${seat.id}">▶ Вернуть в совет</button>
      </div>
    `;
  }

  card.innerHTML = `
    <div class="msg-header">
      <div class="msg-author">
        <span class="msg-avatar" style="background:${escapeHtml(meta.color)}">${escapeHtml(meta.short)}</span>
        <span class="msg-sender-name">${escapeHtml(meta.name)}</span>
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
    ${changesHtml(msg.meta?.changes, msg.meta?.plan)}
    ${sourcesHtml(msg.meta?.sources)}
    ${extraActions}
  `;
  const diff = card.querySelector("[data-diff]");
  diff?.addEventListener("toggle", () => loadDiff(diff, msg));

  card.querySelector("[data-inline-connections]")?.addEventListener("click", openMcpModal);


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
      const target = seatById(btn.getAttribute("data-inline-switch-mcp"));
      if (target && (await patchSeat(target.id, { provider_id: `mcp_${target.app}` }, `${target.name}: отвечает из приложения по MCP`))) openMcpModal();
    });
  });

  card.querySelectorAll("[data-inline-resume]").forEach((btn) => {
    btn.addEventListener("click", () => resumeSeat(btn.getAttribute("data-inline-resume")));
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
  const entries = Object.values(state.thinkingSeats);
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
        <p>Выберите папку проекта — участники смогут одновременно читать её файлы своими родными инструментами.</p>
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
    input.value = text;
    updateComposerLabels();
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
    input.value = text;
    updateComposerLabels();
    showToast(`Ошибка запуска раунда: ${err.message}`);
  }
}

async function runConsolidateSpec() {
  if (!state.activeRoomId) return;
  if (state.busy) {
    showToast("Дождитесь завершения текущего раунда или нажмите «Стоп»");
    return;
  }
  const seatId = $("consolidateSeatSelect").value;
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
      seat_id: seatId,
      preface,
      attachments,
    });
    showToast(`📋 ${seatById(seatId)?.name} сводит итоги и готовит спецификацию...`);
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

async function synthesizeVerdictWith(seatId, btn) {
  if (!state.activeRoomId) return;
  btn.disabled = true;
  btn.textContent = "⏳ Синтезирую...";
  try {
    const res = await api("POST", `/api/rooms/${state.activeRoomId}/verdict`, { seat_id: seatId });
    $("handoffTextarea").value = res.brief || res.verdict || "";
    showToast(`🧠 Вердикт собран (${seatById(seatId)?.name}) и сохранён как сжатый контекст комнаты!`);
  } catch (err) {
    showToast(`Ошибка синтеза: ${err.message}`, 5000);
  } finally {
    btn.disabled = false;
    renderSeatPickers();
  }
}

async function openMcpModal() {
  $("mcpModal").classList.remove("hidden");
  closeConnectForm();
  await refreshAgentsStatus();
  renderConnections();
  renderWebSearchForm(state.agentStatus.web_search?.engine);
  renderMcpModal();
  await loadIntegrations();
  // Local servers that are already running are offered with one click
  const { found } = await api("POST", "/api/connections/detect").catch(() => ({ found: {} }));
  state.localFound = found;
  renderConnections();
}

/** After any change of the connections: the answer of the server carries the whole new status. */
async function applyConnections(res, message) {
  state.agentStatus = res.status;
  await loadModels();
  renderConnections();
  renderWebSearchForm(state.agentStatus.web_search?.engine);
  renderAgentsSidebar();
  showToast(message, 5000);
}

function renderConnections() {
  const list = apiConnections();
  $("apiConnections").innerHTML = list
    .map(
      (c) => `
      <div class="setup-card" data-connection="${escapeHtml(c.app)}">
        <div class="setup-card-head">
          <div class="setup-card-title">${escapeHtml(c.name)}</div>
          <div class="setup-badges">
            <span class="status-tag ${c.error ? "warn" : "good"}" title="${escapeHtml(c.error)}">${c.error ? "Нет связи" : `Моделей: ${c.models}`}</span>
            <span class="status-tag">${c.has_key ? "Ключ сохранён" : "Без ключа"}</span>
          </div>
        </div>
        <div class="setup-path">${escapeHtml(c.base_url)}${c.error ? `<br>${escapeHtml(c.error)}` : ""}</div>
        <div class="setup-actions">
          <button class="btn btn-secondary btn-sm" data-conn="refresh">Обновить список моделей</button>
          ${c.has_key ? `<button class="btn btn-secondary btn-sm" data-conn="key">Сменить ключ</button>` : ""}
          <button class="btn btn-danger btn-sm" data-conn="remove">Отключить</button>
        </div>
      </div>`
    )
    .join("");
  const presets = state.agentStatus.connections?.presets || [];
  $("apiPresets").innerHTML =
    presets
      .map((p) => {
        const found = state.localFound?.[p.app];
        return `<button class="btn ${found == null ? "btn-secondary" : "btn-primary"} btn-sm" data-preset="${p.app}">＋ ${escapeHtml(p.name)}${found == null ? "" : ` (запущена, моделей: ${found})`}</button>`;
      })
      .join("") + `<button class="btn btn-secondary btn-sm" data-preset="">＋ Другой сервер</button>`;
}

function closeConnectForm() {
  for (const id of ["connectForm", "integrationForm"]) {
    $(id).classList.add("hidden");
    $(id).innerHTML = ""; // the typed key leaves the page together with the form
  }
}

// ---------- Services and tools (MCP) ----------

const SERVICES = {
  notion: { name: "Notion", target: "https://mcp.notion.com/mcp" },
  linear: { name: "Linear", target: "https://mcp.linear.app/mcp" },
  github: { name: "GitHub", target: "https://api.githubcopilot.com/mcp/", keyUrl: "https://github.com/settings/personal-access-tokens" },
  playwright: { name: "Playwright", command: "npx -y @playwright/mcp@latest", note: "Браузер под управлением участников. При первом запуске npx скачает пакет из интернета." },
};

async function loadIntegrations() {
  showIntegrations(await api("GET", "/api/integrations"));
}

function showIntegrations(res) {
  state.integrations = res.integrations;
  renderIntegrations();
  renderAgentsSidebar();
}

function toolRowHtml(t) {
  return `
    <li>
      <div><code>${escapeHtml(t.name)}</code><span>${escapeHtml(t.title || t.description.split("\n")[0].slice(0, 160))}</span></div>
      <select class="agent-select" data-tool="${escapeHtml(t.name)}" aria-label="${escapeHtml(t.name)}: что делает">
        <option value="reads" ${t.reads ? "selected" : ""}>Читает</option>
        <option value="sends" ${t.reads ? "" : "selected"}>Отправляет или меняет</option>
      </select>
    </li>`;
}

function renderIntegrations() {
  const open = new Set([...document.querySelectorAll("#integrations details[open]")].map((d) => d.closest("[data-integration]").dataset.integration));
  const here = state.room?.integrations || [];
  $("integrations").innerHTML = state.integrations
    .map((i) => {
      const sending = i.tools.filter((t) => !t.reads).length;
      const signIn = i.auth_kind === "oauth" && i.error;
      return `
      <div class="setup-card" data-integration="${i.id}">
        <div class="setup-card-head">
          <div class="setup-card-title">${escapeHtml(i.name)}</div>
          <div class="setup-badges">
            <span class="status-tag ${i.error ? "warn" : "good"}">${signIn ? "Нужен вход" : i.error ? "Не работает" : `Инструментов: ${i.tools.length}`}</span>
            ${i.secrets.length ? `<span class="status-tag" title="${escapeHtml(i.secrets.join(", "))}">Ключи сохранены</span>` : ""}
          </div>
        </div>
        <div class="setup-path">${escapeHtml(i.how)}${i.error && !signIn ? `<br>${escapeHtml(i.error)}` : ""}</div>
        <div class="integration-options">
          <label><input type="checkbox" data-int="room" ${here.includes(i.id) ? "checked" : ""} ${state.room ? "" : "disabled"} /> В этой комнате</label>
          <label>Доступ
            <select class="agent-select" data-int="level">
              <option value="read" ${i.level === "read" ? "selected" : ""}>Читать</option>
              <option value="send" ${i.level === "send" ? "selected" : ""}>Читать и отправлять</option>
            </select>
          </label>
        </div>
        ${i.tools.length ? `
        <details class="snippet-details" ${open.has(i.id) ? "open" : ""}>
          <summary>Инструменты: читают ${i.tools.length - sending}, отправляют или меняют ${sending}</summary>
          <p class="modal-subtitle">Если сервер не сообщил, что инструмент только читает, он считается отправляющим. Меняйте, только если уверены.</p>
          <ul class="tool-list">${i.tools.map(toolRowHtml).join("")}</ul>
        </details>` : ""}
        <div class="setup-actions">
          ${signIn ? `<button class="btn btn-primary btn-sm" data-int="sign-in">Войти в браузере</button>` : ""}
          <button class="btn btn-secondary btn-sm" data-int="refresh">Проверить снова</button>
          <button class="btn btn-secondary btn-sm" data-int="toggle">${i.enabled ? "Выключить везде" : "Включить"}</button>
          <button class="btn btn-danger btn-sm" data-int="remove">Удалить</button>
        </div>
      </div>`;
    })
    .join("");
  const have = new Set(state.integrations.map((i) => i.name));
  $("integrationActions").innerHTML =
    `<button class="btn btn-primary btn-sm" data-add="import">Импортировать мои подключения</button>` +
    Object.entries(SERVICES)
      .filter(([, s]) => !have.has(s.name))
      .map(([id, s]) => `<button class="btn btn-secondary btn-sm" data-add="${id}">＋ ${s.name}</button>`)
      .join("") +
    `<button class="btn btn-secondary btn-sm" data-add="own">＋ Свой сервер</button>`;
}

function openIntegrationForm(html, submitText) {
  const form = $("integrationForm");
  form.innerHTML = `${html}
    <div class="setup-actions">
      <button class="btn btn-primary btn-sm" type="submit">${submitText}</button>
      <button class="btn btn-secondary btn-sm" type="button" data-cancel>Отмена</button>
    </div>
    <p class="form-error" role="alert"></p>`;
  form.classList.remove("hidden");
  form.querySelector("input, select, textarea")?.focus();
  form.scrollIntoView({ block: "nearest" });
}

/** `NAME=value` or `Name: value`, one per line. */
function pairsOf(text, separator) {
  const pairs = {};
  for (const line of text.split("\n").map((l) => l.trim()).filter(Boolean)) {
    const at = line.indexOf(separator);
    if (at < 1) throw new Error(`Не понимаю строку «${line.slice(0, 20)}…». Нужно: имя${separator}значение.`);
    pairs[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return pairs;
}

/** A command line into its parts; quotes keep spaces, backslashes of Windows paths stay. */
const splitCommand = (text) => [...text.matchAll(/"([^"]*)"|'([^']*)'|(\S+)/g)].map((m) => m[1] ?? m[2] ?? m[3]);

async function onIntegrationAdd(e) {
  const kind = e.target.closest("[data-add]")?.dataset.add;
  if (!kind) return;
  const form = $("integrationForm");
  form.dataset.kind = kind;
  if (kind === "import") {
    const { found } = await api("GET", `/api/integrations/import?room_id=${encodeURIComponent(state.activeRoomId || "")}`);
    const rows = found.map((f) => `
      <label class="import-row">
        <input type="checkbox" name="source" value="${escapeHtml(f.source)}" ${f.added ? "disabled" : ""} />
        <span><strong>${escapeHtml(f.name)}</strong> из ${escapeHtml(f.app)}${f.added ? ", уже добавлено" : ""}
        <span class="setup-path">${escapeHtml(f.how)}${f.secrets.length ? `<br>Ключи: ${escapeHtml(f.secrets.join(", "))}` : ""}</span></span>
      </label>`);
    return openIntegrationForm(
      `<div class="setup-card-title">Найдено в других программах</div>
       <p class="modal-subtitle">Их настройки только читаются. Ключи переедут в системное хранилище паролей. Отмеченные серверы будут запущены для проверки.</p>
       ${rows.join("") || "<p>Ничего не нашлось: Claude Desktop, Claude Code, Codex, Antigravity и Cursor серверов не знают.</p>"}`,
      "Импортировать отмеченные");
  }
  const s = SERVICES[kind];
  if (s) {
    return openIntegrationForm(
      `<div class="setup-card-title">${s.name}</div>
       <div class="setup-path">${escapeHtml(s.target || s.command)}</div>
       ${s.keyUrl ? `<label>Токен<input class="text-input" name="key" type="password" autocomplete="new-password" required /></label>
         <p class="modal-subtitle">Токен создаётся здесь: <a href="${s.keyUrl}" data-source>${s.keyUrl.replace("https://", "")}</a></p>` : ""}
       <p class="modal-subtitle">${s.note || (s.keyUrl ? "" : "После подключения нажмите «Войти в браузере».")}</p>`,
      "Подключить");
  }
  openIntegrationForm(
    `<div class="setup-card-title">Свой сервер MCP</div>
     <label>Название<input class="text-input" name="name" maxlength="40" required /></label>
     <label>Где работает
       <select class="agent-select" name="transport">
         <option value="http">В интернете или в сети (Streamable HTTP)</option>
         <option value="sse">В интернете или в сети (SSE, старый протокол)</option>
         <option value="stdio">Программа на этом компьютере</option>
       </select></label>
     <label>Адрес или команда<input class="text-input" name="target" placeholder="https://сервер/mcp или npx -y пакет" spellcheck="false" required /></label>
     <label>Ключи, по одному в строке. Для адреса: «Authorization: Bearer …», для программы: «ИМЯ=значение»
       <textarea class="text-input" name="secrets" rows="2" spellcheck="false" autocomplete="off"></textarea></label>
     <p class="modal-subtitle">Программа работает с вашими правами. Подключайте только те, которым доверяете.</p>`,
    "Проверить и подключить");
}

async function submitIntegration(fields, form) {
  const kind = form.dataset.kind;
  let body;
  if (kind === "import") {
    const sources = new FormData(form).getAll("source");
    if (!sources.length) throw new Error("Отметьте хотя бы одно подключение.");
    const res = await api("POST", "/api/integrations/import", { sources, room_id: state.activeRoomId || "" });
    closeConnectForm();
    showIntegrations(res);
    return showToast([`Добавлено: ${res.added}. Включите нужные в комнате.`, ...res.problems].join(" "), 7000);
  }
  const s = SERVICES[kind];
  if (s?.command) {
    const [target, ...args] = splitCommand(s.command);
    body = { name: s.name, transport: "stdio", target, args };
  } else if (s) {
    body = { name: s.name, transport: "http", target: s.target, headers: fields.key ? { Authorization: `Bearer ${fields.key.trim()}` } : {} };
  } else if (fields.transport === "stdio") {
    const [target, ...args] = splitCommand(fields.target);
    body = { name: fields.name, transport: "stdio", target, args, env: pairsOf(fields.secrets, "=") };
  } else {
    body = { name: fields.name, transport: fields.transport, target: fields.target, headers: pairsOf(fields.secrets, ":") };
  }
  const res = await api("POST", "/api/integrations", body);
  closeConnectForm();
  showIntegrations(res);
  if (state.activeRoomId) await chooseLinks([...state.room.integrations, res.id]);
  showToast(`${body.name}: подключено${state.activeRoomId ? " и включено в этой комнате" : ""}`, 5000);
}

async function chooseLinks(ids, seatId = "") {
  const { room } = await api("PUT", `/api/rooms/${state.activeRoomId}/integrations`, { ids, seat_id: seatId });
  state.room = room;
  renderAgentsSidebar();
  renderIntegrations();
}

async function onIntegrationAction(e) {
  const el = e.target.closest("[data-int], [data-tool]");
  const id = e.target.closest("[data-integration]")?.dataset.integration;
  if (!el || !id || (e.type === "click") !== (el.tagName === "BUTTON")) return;
  const item = state.integrations.find((i) => i.id === id);
  const act = el.dataset.int;
  const path = `/api/integrations/${id}`;
  if (act === "remove" && !confirm(`Удалить ${item.name}? Сохранённые ключи тоже удалятся.`)) return;
  el.disabled = true;
  try {
    if (el.dataset.tool) showIntegrations(await api("PUT", `${path}/tool`, { tool: el.dataset.tool, reads: el.value === "reads" }));
    else if (act === "room") await chooseLinks(el.checked ? [...state.room.integrations, id] : state.room.integrations.filter((x) => x !== id));
    else if (act === "level") showIntegrations(await api("PATCH", path, { level: el.value }));
    else if (act === "toggle") showIntegrations(await api("PATCH", path, { enabled: !item.enabled }));
    else if (act === "remove") showIntegrations(await api("DELETE", path));
    else {
      if (act === "sign-in") showToast("Открываю браузер. Войдите там и вернитесь сюда.", 6000);
      showIntegrations(await api("POST", `${path}/${act}`));
      showToast(`${item.name}: работает`);
    }
  } catch (err) {
    showToast(err.message, 7000);
    await loadIntegrations(); // the server has remembered the reason
  } finally {
    el.disabled = false;
  }
}

/** Which services one member may use. By default the same as the room. */
function openSeatLinks(seat) {
  const own = seat.integrations !== null;
  const chosen = seat.integrations ?? state.room.integrations;
  $("linksTitle").textContent = `Сервисы: ${seat.name}`;
  $("linksForm").dataset.seat = seat.id;
  $("linksForm").innerHTML = `
    <label class="import-row"><input type="checkbox" name="same" ${own ? "" : "checked"} /><span>Как в комнате</span></label>
    ${state.integrations.map((i) => `
      <label class="import-row"><input type="checkbox" name="id" value="${i.id}" ${chosen.includes(i.id) ? "checked" : ""} ${own ? "" : "disabled"} />
      <span>${escapeHtml(i.name)}${i.enabled ? "" : ", выключено везде"}</span></label>`).join("")}
    <p class="modal-subtitle">Сами сервисы добавляются в разделе «Подключения».</p>
    <div class="setup-actions"><button class="btn btn-primary btn-sm" type="submit">Сохранить</button></div>
    <p class="form-error" role="alert"></p>`;
  $("linksModal").classList.remove("hidden");
}

/** Form for a preset, for a new key of an existing connection, or for any other server. */
function openConnectForm(app, name, keyUrl = "", custom = false) {
  const form = $("connectForm");
  form.dataset.app = app;
  form.innerHTML = `
    <div class="setup-card-title">${escapeHtml(name)}</div>
    ${custom ? `
      <label>Название<input class="text-input" name="name" maxlength="40" required /></label>
      <label>Адрес, совместимый с OpenAI<input class="text-input" name="base_url" placeholder="https://сервер/v1" required /></label>` : ""}
    <label>Ключ API${custom ? ", если нужен" : ""}<input class="text-input" name="key" type="password" autocomplete="new-password" spellcheck="false" ${custom ? "" : "required"} /></label>
    ${keyUrl ? `<p class="modal-subtitle">Ключ создаётся здесь: <a href="${escapeHtml(keyUrl)}" data-source>${escapeHtml(keyUrl.replace("https://", ""))}</a></p>` : ""}
    <div class="setup-actions">
      <button class="btn btn-primary btn-sm" type="submit">Проверить и подключить</button>
      <button class="btn btn-secondary btn-sm" type="button" data-cancel>Отмена</button>
    </div>
    <p class="form-error" role="alert"></p>`;
  form.classList.remove("hidden");
  form.querySelector("input").focus();
  form.scrollIntoView({ block: "nearest" });
}

/** Shows the refusal inside the form, next to what has to be corrected. */
async function submitForm(form, send) {
  const button = form.querySelector("[type=submit]");
  const error = form.querySelector(".form-error");
  button.disabled = true;
  error.textContent = "";
  try {
    await send(Object.fromEntries(new FormData(form)));
  } catch (err) {
    error.textContent = err.message;
  } finally {
    button.disabled = false;
  }
}

async function onConnectionsClick(e) {
  const preset = e.target.closest("[data-preset]");
  const action = e.target.closest("[data-conn]");
  const button = preset || action;
  if (!button) return;
  const app = preset ? preset.dataset.preset : action.closest("[data-connection]").dataset.connection;
  const connection = apiConnections().find((c) => c.app === app);
  const info = (state.agentStatus.connections?.presets || []).find((p) => p.app === app);
  if (preset && !app) return openConnectForm("", "Другой сервер", "", true);
  if (info?.needs_key) return openConnectForm(app, info.name, info.key_url);
  if (action?.dataset.conn === "key") return openConnectForm(app, `${connection.name}: новый ключ`);
  if (action?.dataset.conn === "remove" && !confirm(`Отключить ${connection.name}? ${connection.has_key ? "Ключ удалится с этого компьютера." : ""}`)) return;
  button.disabled = true;
  try {
    if (action?.dataset.conn === "remove") {
      await applyConnections(await api("DELETE", `/api/connections/${app}`), `${connection.name}: отключено`);
    } else {
      const res = await api("POST", "/api/connections", { app });
      await applyConnections(res, `${info?.name || connection.name}: ${res.message}`);
    }
  } catch (err) {
    showToast(err.message, 7000);
  } finally {
    button.disabled = false;
  }
}

function renderWebSearchForm(engine) {
  const web = state.agentStatus.web_search;
  if (!web) return;
  const needKey = web.need_key.includes(engine);
  const hasKey = web.with_key.includes(engine);
  $("webSearchForm").innerHTML = `
    <label>Через что искать<select class="text-input" name="engine">${optionsHtml(Object.entries(web.engines).map(([value, label]) => ({ value, label })), engine)}</select></label>
    ${engine === "searxng" ? `<label>Адрес SearXNG<input class="text-input" name="searxng_url" value="${escapeHtml(web.searxng_url)}" placeholder="http://localhost:8080" required /></label>` : ""}
    ${needKey ? `<label>Ключ ${escapeHtml(web.engines[engine])}<input class="text-input" name="key" type="password" autocomplete="new-password" spellcheck="false" ${hasKey ? 'placeholder="Сохранён. Введите новый, чтобы заменить"' : "required"} /></label>` : ""}
    <div class="setup-actions">
      <button class="btn btn-primary btn-sm" type="submit">Сохранить</button>
      ${hasKey ? `<button class="btn btn-danger btn-sm" type="button" data-forget="${engine}">Удалить ключ</button>` : ""}
    </div>
    <p class="form-error" role="alert"></p>`;
}

// ---------- Model picker ----------

const MODEL_FILTERS = [
  ["free", "Бесплатные", (m) => m.free && !m.local],
  ["vision", "С картинками", (m) => m.vision],
  ["tools", "С инструментами", (m) => m.tools],
  ["local", "Локальные", (m) => m.local],
  ["favorite", "★ Избранные", (m) => m.favorite],
];
const MODELS_SHOWN = 150;

async function openModelPicker(seatId) {
  const seat = seatById(seatId);
  if (!seat) return;
  state.pickingFor = seatId;
  $("modelModalTitle").textContent = `Модель для участника ${seat.name}`;
  $("modelSearch").value = "";
  $("modelModal").classList.remove("hidden");
  $("modelList").scrollTop = 0;
  renderModelList();
  $("modelSearch").focus();
}

function modelRowHtml(m, seat) {
  const perMillion = (price) => `$${+(price * 1e6).toFixed(2)}`;
  const price = m.local ? "на этом компьютере" : m.free ? "бесплатно" : m.price_in == null ? "цена неизвестна" : `${perMillion(m.price_in)} / ${perMillion(m.price_out)}`;
  const current = m.provider_id === seat?.provider_id && m.id === seat?.model;
  const note = [m.context ? `контекст ${fmtTokens(m.context)}` : "", m.vision ? "🖼 картинки" : "", m.tools ? "🔧 инструменты" : "без инструментов"].filter(Boolean).join(", ");
  const key = `data-provider="${escapeHtml(m.provider_id)}" data-model="${escapeHtml(m.id)}"`;
  return `
    <div class="model-row ${current ? "current" : ""}">
      <button class="model-star" ${key} data-star aria-pressed="${m.favorite}" aria-label="${escapeHtml(m.name)}: в избранное">${m.favorite ? "★" : "☆"}</button>
      <button class="model-pick" ${key} ${current ? 'aria-current="true"' : ""}>
        <span class="model-name">${escapeHtml(m.name)}</span>
        <span class="model-id">${escapeHtml(m.provider)}: ${escapeHtml(m.id)}</span>
        <span class="model-price" ${m.price_in == null || m.free ? "" : 'title="За миллион токенов: вход / ответ"'}>${price}</span>
        <span class="model-note">${note}</span>
      </button>
    </div>`;
}

function renderModelList() {
  const on = state.modelFilters;
  $("modelFilters").innerHTML = MODEL_FILTERS.map(
    ([id, label]) => `<button class="chip ${on.has(id) ? "active" : ""}" data-filter="${id}" aria-pressed="${on.has(id)}">${label}</button>`
  ).join("");
  const words = $("modelSearch").value.toLowerCase().split(/\s+/).filter(Boolean);
  const checks = MODEL_FILTERS.filter(([id]) => on.has(id)).map(([, , check]) => check);
  const seat = seatById(state.pickingFor);
  const found = state.models
    .filter((m) => checks.every((check) => check(m)) && words.every((w) => `${m.name} ${m.id} ${m.provider}`.toLowerCase().includes(w)))
    .sort((a, b) => b.favorite - a.favorite || (b.provider_id === seat?.provider_id) - (a.provider_id === seat?.provider_id));
  $("modelModalCount").textContent = found.length > MODELS_SHOWN ? `Найдено ${found.length}, показаны первые ${MODELS_SHOWN}` : `Найдено ${found.length}`;
  $("modelList").innerHTML = found.length
    ? found.slice(0, MODELS_SHOWN).map((m) => modelRowHtml(m, seat)).join("")
    : `<p class="modal-subtitle">${state.models.length ? "Ничего не нашлось. Уберите фильтр или измените запрос." : "Моделей нет. Проверьте подключение и обновите список в разделе «Подключения»."}</p>`;
}

async function onModelListClick(e) {
  const btn = e.target.closest("[data-model]");
  if (!btn) return;
  const { provider, model } = btn.dataset;
  if ("star" in btn.dataset) {
    const info = modelInfo(provider, model);
    await api("PUT", "/api/models/favorite", { provider_id: provider, model, on: !info.favorite });
    info.favorite = !info.favorite;
    renderModelList();
    return;
  }
  $("modelModal").classList.add("hidden");
  await patchSeat(state.pickingFor, { provider_id: provider, model, effort: "" });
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
    const writer = allSeats().find((s) => s.is_executor);
    showToast(
      next === "readonly"
        ? "🔒 Только чтение: никто не может изменять файлы"
        : writer
          ? writer.transport === "http"
            ? `🔓 ${writer.name} может изменять файлы. Перед командами спросит вас. Остальные только читают`
            : `🔓 ${writer.name} может изменять файлы и запускать все инструменты. Остальные только читают`
          : "🔓 Запись включена. Выберите, кто пишет: кнопка ✍️ у участника",
      5000
    );
  });

  $("btnToggleWeb").addEventListener("click", async () => {
    if (!state.room) return;
    const on = !state.room.web_search_enabled;
    await api("PATCH", `/api/rooms/${state.activeRoomId}`, { web_search_enabled: on });
    showToast(on ? "🌐 Участники могут искать в интернете" : "🌐 Участники отвечают без интернета");
  });

  $("agentsList").addEventListener("click", onSeatAction);
  $("agentsList").addEventListener("change", onSeatAction);
  $("btnAddSeat").addEventListener("click", async () => {
    try {
      const { seat } = await api("POST", `/api/rooms/${state.activeRoomId}/seats`, {});
      showToast(`${seat.name}: новый участник совета. Имя и модель можно сменить`);
    } catch (err) {
      showToast(err.message, 5000);
    }
  });

  $("consolidateSeatSelect").addEventListener("change", (e) => {
    if (!state.activeRoomId) return;
    api("PATCH", `/api/rooms/${state.activeRoomId}`, { summary_seat_id: e.target.value });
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
    showToast(next > 0 ? `↪ Передачи слова между участниками: до ${next} подряд` : "↪ Автопередачи слова между участниками отключены");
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
    if (!confirm("Очистить все сообщения и сбросить сохранённые сессии участников в этом чате?")) return;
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

  document.querySelector(".mention-chips").addEventListener("click", (e) => {
    const m = e.target.closest("[data-mention]")?.getAttribute("data-mention");
    if (!m) return;
    input.value = (input.value ? input.value.trimEnd() + " " : "") + m;
    input.focus();
    autoResizeInput();
    updateComposerLabels();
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
      closeConnections();
      $("modelModal").classList.add("hidden");
      $("fileModal").classList.add("hidden");
      $("handoffModal").classList.add("hidden");
      $("lightboxModal").classList.add("hidden");
    }
  });

  // Modals
  $("btnOpenMcpModal").addEventListener("click", openMcpModal);
  const closeConnections = () => {
    $("mcpModal").classList.add("hidden");
    closeConnectForm();
  };
  $("btnCloseMcpModal").addEventListener("click", closeConnections);
  $("mcpModal").addEventListener("click", (e) => {
    if (e.target.id === "mcpModal") closeConnections();
  });
  $("apiConnections").addEventListener("click", onConnectionsClick);
  $("apiPresets").addEventListener("click", onConnectionsClick);
  $("connectForm").addEventListener("click", (e) => {
    if (e.target.closest("[data-cancel]")) closeConnectForm();
  });
  $("connectForm").addEventListener("submit", (e) => {
    e.preventDefault();
    submitForm(e.target, async (fields) => {
      const res = await api("POST", "/api/connections", { app: e.target.dataset.app, ...fields });
      closeConnectForm();
      await applyConnections(res, res.message);
    });
  });
  $("integrationActions").addEventListener("click", (e) => onIntegrationAdd(e).catch((err) => showToast(err.message, 7000)));
  $("integrations").addEventListener("click", onIntegrationAction);
  $("integrations").addEventListener("change", onIntegrationAction);
  $("integrationForm").addEventListener("click", (e) => {
    if (e.target.closest("[data-cancel]")) closeConnectForm();
  });
  $("integrationForm").addEventListener("submit", (e) => {
    e.preventDefault();
    submitForm(e.target, (fields) => submitIntegration(fields, e.target));
  });
  const closeLinks = () => $("linksModal").classList.add("hidden");
  $("btnCloseLinksModal").addEventListener("click", closeLinks);
  $("linksModal").addEventListener("click", (e) => {
    if (e.target.id === "linksModal") closeLinks();
  });
  $("linksForm").addEventListener("change", (e) => {
    if (e.target.name === "same") $("linksForm").querySelectorAll("[name=id]").forEach((box) => (box.disabled = e.target.checked));
  });
  $("linksForm").addEventListener("submit", (e) => {
    e.preventDefault();
    submitForm(e.target, async (fields) => {
      await chooseLinks(fields.same ? null : new FormData(e.target).getAll("id"), e.target.dataset.seat);
      closeLinks();
    });
  });
  $("webSearchForm").addEventListener("change", (e) => {
    if (e.target.name === "engine") renderWebSearchForm(e.target.value);
  });
  $("webSearchForm").addEventListener("submit", (e) => {
    e.preventDefault();
    submitForm(e.target, async (fields) => applyConnections(await api("PUT", "/api/web-search", fields), "Поиск сохранён"));
  });
  $("webSearchForm").addEventListener("click", async (e) => {
    const engine = e.target.closest("[data-forget]")?.dataset.forget;
    if (engine) applyConnections(await api("DELETE", `/api/web-search/${engine}/key`), "Ключ удалён");
  });

  $("btnCloseModelModal").addEventListener("click", () => $("modelModal").classList.add("hidden"));
  $("modelModal").addEventListener("click", (e) => {
    if (e.target.id === "modelModal") $("modelModal").classList.add("hidden");
  });
  $("modelSearch").addEventListener("input", renderModelList);
  $("modelFilters").addEventListener("click", (e) => {
    const id = e.target.closest("[data-filter]")?.dataset.filter;
    if (!id) return;
    if (!state.modelFilters.delete(id)) state.modelFilters.add(id);
    renderModelList();
  });
  $("modelList").addEventListener("click", onModelListClick);

  document.addEventListener("click", (e) => {
    const link = e.target.closest("a[data-source]");
    if (!link) return;
    e.preventDefault();
    api("POST", "/api/open-link", { url: link.href }).catch((err) => showToast(err.message));
  });

  $("btnCloseHandoffModal").addEventListener("click", () => $("handoffModal").classList.add("hidden"));
  $("handoffModal").addEventListener("click", (e) => {
    if (e.target.id === "handoffModal") $("handoffModal").classList.add("hidden");
  });
  $("verdictSeats").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-synth-verdict]");
    if (btn) synthesizeVerdictWith(btn.getAttribute("data-synth-verdict"), btn);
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
