<script lang="ts">
  import { onMount, onDestroy, untrack } from "svelte";
  import {
    Check,
    Eye,
    FileCode2,
    FolderOpen,
    GitCompare,
    ListTodo,
    MessageSquare,
    Play,
    Plus,
    RotateCcw,
    Save,
    Search,
    Send,
    Settings2,
    Terminal as TerminalIcon,
  } from "@lucide/svelte";
  import { EditorState } from "@codemirror/state";
  import { EditorView, basicSetup } from "codemirror";
  import { python } from "@codemirror/lang-python";
  import { javascript } from "@codemirror/lang-javascript";
  import { markdown } from "@codemirror/lang-markdown";
  import { json } from "@codemirror/lang-json";
  import { oneDark } from "@codemirror/theme-one-dark";
  import { Terminal } from "@xterm/xterm";
  import { FitAddon } from "@xterm/addon-fit";
  import "@xterm/xterm/css/xterm.css";
  import { get, patch, post } from "../lib/api";
  import DayLine from "./DayLine.svelte";
  import MarkdownView from "./MarkdownView.svelte";
  import MsgFoot from "./MsgFoot.svelte";
  import { dayStarts } from "../lib/time";
  import type { Dict } from "../lib/i18n";
  import type { Message, Room, RoundSnapshot, TaskCard, Theme } from "../lib/types";

  type WorkTab = "tasks" | "chat" | "files" | "changes" | "terminal" | "preview";

  interface Props {
    room: Room;
    allRooms: Room[];
    messages: Message[];
    theme: Theme;
    busy: boolean;
    initialTab?: WorkTab;
    initialFile?: string;
    t: Dict;
    onRoomChanged: (r: Room) => void;
    onRefreshRoom: () => Promise<void>;
    onOpenDrawer: () => void;
    onToast: (msg: string) => void;
  }

  let {
    room,
    allRooms,
    messages,
    theme,
    busy,
    initialTab = "tasks",
    initialFile = "",
    t,
    onRoomChanged,
    onRefreshRoom,
    onOpenDrawer,
    onToast,
  }: Props = $props();
  const talk = $derived(messages.filter((m) => m.sender !== "system"));
  const newDays = $derived(dayStarts(talk));
  let tab = $state<WorkTab>(initialTab);

  // ---------- Tasks (manual creation, council picker, full editing) ----------
  let taskList = $state<TaskCard[]>([]);
  let activeTask = $state<TaskCard | null>(null);
  let runningTaskId = $state<string | null>(null);
  let showFromCouncilPicker = $state(false);
  let showManualCreate = $state(false);
  let editingTask = $state(false);

  // Manual create fields
  let newTitle = $state("");
  let newGoal = $state("");
  let newExecId = $state("");
  let newReviewMode = $state<"peer" | "self" | "none">("peer");
  let newReviewerId = $state("");
  let newMaxIter = $state(3);
  let newUnlimited = $state(false);
  let newBudget = $state("");

  // Edit active task fields
  let editTitle = $state("");
  let editGoal = $state("");
  let editContent = $state("");
  let editExecId = $state("");
  let editReviewMode = $state<"peer" | "self" | "none">("peer");
  let editReviewerId = $state("");
  let editMaxIter = $state(3);
  let editUnlimited = $state(false);
  let editBudget = $state("");

  const councilRooms = $derived(allRooms.filter((r) => (r.room_kind || "council") === "council"));
  const runnableSeats = $derived(room.seats.filter((s) => s.transport !== "mcp"));

  // ---------- Live Project Chat ----------
  let chatDraft = $state("");
  let chatSeatId = $state("");
  let chatSending = $state(false);
  let chatScrollEl: HTMLDivElement | null = null;

  $effect(() => {
    if (!chatSeatId && runnableSeats.length) {
      chatSeatId = runnableSeats.find((s) => s.is_executor)?.id || runnableSeats[0].id;
    }
    if (!newExecId && runnableSeats.length) {
      newExecId = runnableSeats.find((s) => s.is_executor)?.id || runnableSeats[0].id;
    }
  });

  // ---------- Files + CodeMirror 6 (fixed tree + dirty/revert/autosave) ----------
  let files = $state<{ path: string; size: number; binary: boolean }[]>([]);
  let fileFilter = $state("");
  let activeFile = $state(initialFile);
  let savedContent = $state("");
  let fileContent = $state("");
  let autoSave = $state(false);
  let autoSaveTimer: number | null = null;
  let editorHost: HTMLDivElement | null = null;
  let editorView: EditorView | null = null;

  const isDirty = $derived(Boolean(activeFile) && fileContent !== savedContent);
  const filteredFiles = $derived.by(() => {
    const q = fileFilter.trim().toLowerCase();
    return q ? files.filter((f) => f.path.toLowerCase().includes(q)) : files;
  });

  // ---------- Snapshots + Selective Rollback ----------
  let snapshots = $state<RoundSnapshot[]>([]);
  let activeSnapId = $state<number | null>(null);
  let activePatch = $state("");
  let selectedFiles = $state<Record<string, boolean>>({});
  let rollbackReport = $state<any>(null);

  // ---------- Interactive Terminal (xterm.js + real command execution) ----------
  let termHost: HTMLDivElement | null = null;
  let term: Terminal | null = null;
  let fitAddon: FitAddon | null = null;
  let termInput = $state("");
  let termBusy = $state(false);
  let termCwd = $state(room.project_dir || "");
  let termHistory = $state<string[]>([]);
  let termHistIdx = -1;

  // ---------- Preview ----------
  const tabs = $derived([
        { id: "tasks" as WorkTab, label: t.ui.tasks, Icon: ListTodo },
        { id: "chat" as WorkTab, label: t.ui.chat, Icon: MessageSquare },
        { id: "files" as WorkTab, label: t.ui.files, Icon: FileCode2 },
        { id: "changes" as WorkTab, label: t.ui.changes, Icon: GitCompare },
        { id: "terminal" as WorkTab, label: t.ui.terminal, Icon: TerminalIcon },
        { id: "preview" as WorkTab, label: t.ui.preview, Icon: Eye },
      ]);
  let frameUrl = $state("");
  let previewState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let probe: AbortController | undefined;

  async function openPreview() {
    probe?.abort();
    const request = new AbortController();
    probe = request;
    frameUrl = "";
    previewState = "loading";
    const timeout = window.setTimeout(() => request.abort(), 8000);
    try {
      const url = new URL(previewUrl.trim());
      if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.origin === location.origin) throw new Error();
      const response = await fetch(url, { signal: request.signal, mode: "no-cors", credentials: "omit", cache: "no-store", referrerPolicy: "no-referrer" });
      if (response.type !== "opaque" && !response.ok) throw new Error();
      if (probe === request) {
        frameUrl = url.href;
        previewState = "ready";
      }
    } catch {
      if (probe === request) previewState = "error";
    } finally {
      window.clearTimeout(timeout);
    }
  }

  let previewUrl = $state("http://127.0.0.1:5173");

  function syncEditFields(task: TaskCard | null) {
    if (!task) return;
    editTitle = task.title;
    editGoal = task.goal || "";
    editContent = task.content || "";
    editExecId = task.executor_seat_id || "";
    editReviewMode = (task.review_mode || "peer") as "peer" | "self" | "none";
    editReviewerId = task.reviewer_seat_id || "";
    editUnlimited = (task.max_iterations ?? 3) === 0;
    editMaxIter = editUnlimited ? 3 : task.max_iterations || 3;
    editBudget = task.budget_limit_usd !== null && task.budget_limit_usd !== undefined ? String(task.budget_limit_usd) : "";
  }

  function langExt(path: string) {
    if (path.endsWith(".py")) return [python()];
    if (/\.(js|ts|jsx|tsx|svelte)$/.test(path)) return [javascript({ typescript: path.endsWith(".ts") || path.endsWith(".tsx") })];
    if (path.endsWith(".json")) return [json()];
    if (path.endsWith(".md")) return [markdown()];
    return [];
  }

  function mountEditor(content: string, path: string) {
    if (!editorHost) return;
    editorView?.destroy();
    const extensions = [
      basicSetup,
      ...langExt(path),
      ...(theme === "dark" ? [oneDark] : []),
      EditorView.updateListener.of((u) => {
        if (u.docChanged) {
          fileContent = u.state.doc.toString();
          if (autoSave) {
            if (autoSaveTimer) clearTimeout(autoSaveTimer);
            autoSaveTimer = window.setTimeout(() => saveActiveFile(true), 900);
          }
        }
      }),
    ];
    editorView = new EditorView({
      state: EditorState.create({ doc: content, extensions }),
      parent: editorHost,
    });
  }

  async function pickProjectDir() {
    try {
      const res = await post("/api/project/pick-folder", { initial_dir: room.project_dir || "" });
      if (res.path) {
        const updated = await patch(`/api/rooms/${room.id}`, { project_dir: res.path });
        onRoomChanged(updated.room);
        termCwd = res.path;
        await loadFiles();
        onToast(`${t.ui.projectFolder} ${res.path}`);
      }
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotSelectFolder);
    }
  }

  async function loadFiles() {
    if (!room.project_dir) {
      files = [];
      return;
    }
    try {
      const res = await get(`/api/rooms/${room.id}/project/tree?max_files=500`);
      files = (res.files || []).filter((f: any) => !f.binary);
      if (activeFile) await openFile(activeFile, true);
    } catch {
      files = [];
    }
  }

  async function openFile(path: string, force = false) {
    if (!force && isDirty && path !== activeFile) {
      if (!window.confirm(`${t.ui.file}${activeFile}${t.ui.hasUnsavedChangesSwitchWithoutSaving}`)) {
        return;
      }
    }
    activeFile = path;
    try {
      const res = await get(`/api/rooms/${room.id}/project/file?path=${encodeURIComponent(path)}&start_line=1&end_line=2500`);
      fileContent = res.content || "";
      savedContent = fileContent;
      mountEditor(fileContent, path);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotOpenFile);
    }
  }

  async function saveActiveFile(silent = false) {
    if (!activeFile) return;
    try {
      await post(`/api/rooms/${room.id}/project/save-file`, { path: activeFile, content: fileContent });
      savedContent = fileContent;
      if (!silent) onToast(`${t.ui.saved} ${activeFile}`);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotSave);
    }
  }

  function revertActiveFile() {
    if (!activeFile) return;
    fileContent = savedContent;
    mountEditor(savedContent, activeFile);
    onToast(t.ui.fileChangesDiscarded);
  }

  async function loadSnapshots() {
    try {
      const res = await get(`/api/rooms/${room.id}/snapshots`);
      snapshots = res.snapshots || [];
      if (snapshots.length && activeSnapId === null) {
        await selectSnapshot(snapshots[0]);
      }
    } catch {
      snapshots = [];
    }
  }

  async function selectSnapshot(snap: RoundSnapshot) {
    activeSnapId = snap.id;
    rollbackReport = null;
    selectedFiles = Object.fromEntries(snap.changed_files.map((f) => [f.path, true]));
    try {
      const res = await get(`/api/rooms/${room.id}/snapshots/${snap.id}/diff`);
      activePatch = res.patch || t.ui.noChanges;
    } catch (err: any) {
      activePatch = err?.message || t.ui.diffUnavailable;
    }
  }

  async function runRollback(merge: boolean) {
    if (!activeSnapId) return;
    const chosen = Object.entries(selectedFiles)
      .filter(([, on]) => on)
      .map(([p]) => p);
    if (!chosen.length) {
      onToast(t.ui.selectAtLeastOneFile);
      return;
    }
    try {
      const res = await post(`/api/rooms/${room.id}/snapshots/${activeSnapId}/rollback`, { files: chosen, merge });
      rollbackReport = res;
      onToast(`${t.ui.restored} ${res.restored.length + res.deleted.length + res.merged.length}${t.ui.manualChangesSkipped} ${res.skipped_modified.length}`);
      await loadSnapshots();
    } catch (err: any) {
      onToast(err?.message || t.ui.rollbackFailed);
    }
  }

  async function loadTasks() {
    try {
      const res = await get(`/api/rooms/${room.id}/tasks`);
      taskList = res.tasks || [];
      if (taskList.length && !activeTask) {
        const detail = await get(`/api/tasks/${taskList[0].id}`);
        activeTask = detail.task;
        syncEditFields(activeTask);
      }
    } catch {
      taskList = [];
    }
  }

  async function createTaskFromCouncil(sourceRoom: Room) {
    try {
      const res = await post(`/api/rooms/${room.id}/tasks`, {
        title: sourceRoom.title,
        source_room_id: sourceRoom.id,
        executor_seat_id: newExecId || "",
      });
      activeTask = res.task;
      syncEditFields(activeTask);
      showFromCouncilPicker = false;
      editingTask = true;
      await loadTasks();
      onToast(`${t.ui.createdATaskFromCouncil}${sourceRoom.title}»`);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotCreateAssignment);
    }
  }

  async function createManualTask() {
    if (!newTitle.trim()) {
      onToast(t.ui.enterATaskTitle);
      return;
    }
    try {
      const budget = newBudget.trim() ? Number(newBudget) : null;
      const res = await post(`/api/rooms/${room.id}/tasks`, {
        title: newTitle.trim(),
        goal: newGoal.trim(),
        executor_seat_id: newExecId,
        reviewer_seat_id: newReviewMode === "peer" ? newReviewerId : "",
        review_mode: newReviewMode,
        max_iterations: newUnlimited ? 0 : Math.max(1, Number(newMaxIter) || 3),
        budget_limit_usd: budget !== null && !Number.isNaN(budget) ? budget : null,
      });
      activeTask = res.task;
      syncEditFields(activeTask);
      showManualCreate = false;
      newTitle = "";
      newGoal = "";
      await loadTasks();
      onToast(t.ui.taskCreated);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotCreateTask);
    }
  }

  async function saveEditedTask() {
    if (!activeTask) return;
    try {
      const hasBudget = editBudget.trim() !== "";
      const res = await patch(`/api/tasks/${activeTask.id}`, {
        title: editTitle.trim(),
        goal: editGoal.trim(),
        content: editContent,
        executor_seat_id: editExecId,
        reviewer_seat_id: editReviewMode === "peer" ? editReviewerId : "",
        review_mode: editReviewMode,
        max_iterations: editUnlimited ? 0 : Math.max(1, Number(editMaxIter) || 3),
        budget_limit_usd: hasBudget ? Number(editBudget) : undefined,
        clear_budget_limit: !hasBudget,
      });
      activeTask = res.task;
      syncEditFields(activeTask);
      editingTask = false;
      await loadTasks();
      onToast(t.ui.taskUpdated);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotSaveTask);
    }
  }

  async function approveActiveTask() {
    if (!activeTask) return;
    try {
      const res = await post(`/api/tasks/${activeTask.id}/approve`, { executor_seat_id: editExecId || activeTask.executor_seat_id });
      activeTask = res.task;
      syncEditFields(activeTask);
      await loadTasks();
      onToast(t.ui.taskApproved);
    } catch (err: any) {
      onToast(err?.message || t.ui.approvalFailed);
    }
  }

  async function runActiveTask() {
    if (!activeTask) return;
    runningTaskId = activeTask.id;
    try {
      const res = await post(`/api/tasks/${activeTask.id}/run`, {});
      activeTask = res.task;
      syncEditFields(activeTask);
      await loadTasks();
      await onRefreshRoom();
      onToast(`${t.ui.task} ${res.task.status_label}`);
    } catch (err: any) {
      onToast(err?.message || t.ui.couldNotStartTask);
    } finally {
      runningTaskId = null;
    }
  }

  async function sendWorkChat() {
    const text = chatDraft.trim();
    if (!text || chatSending) return;
    chatSending = true;
    chatDraft = "";
    try {
      const targets = chatSeatId ? [chatSeatId] : undefined;
      await post(`/api/rooms/${room.id}/messages`, {
        content: text,
        mode: "round",
        target_seats: targets,
        client_request_id: crypto.randomUUID(),
      });
      await onRefreshRoom();
      setTimeout(() => {
        if (chatScrollEl) chatScrollEl.scrollTop = chatScrollEl.scrollHeight;
      }, 60);
    } catch (err: any) {
      chatDraft = text;
      onToast(err?.message || t.ui.couldNotSendMessage);
    } finally {
      chatSending = false;
    }
  }

  let termMountedEl: HTMLDivElement | null = null;
  let termLines: string[] = [];

  function writeTermLine(line: string) {
    termLines = [...termLines.slice(-400), line];
    term?.writeln(line);
  }

  function initTerminal() {
    if (!termHost) return;
    if (term && termMountedEl === termHost) {
      fitAddon?.fit();
      return;
    }
    if (term) {
      term.dispose();
      term = null;
    }
    term = new Terminal({
      fontSize: 13,
      cursorBlink: true,
      fontFamily: 'ui-monospace, "Cascadia Code", Consolas, monospace',
      theme: theme === "dark" ? { background: "#111315", foreground: "#ece8e1" } : { background: "#ffffff", foreground: "#1a1d20" },
    });
    fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(termHost);
    termMountedEl = termHost;
    fitAddon.fit();
    termCwd = room.project_dir || "";
    if (termLines.length) {
      for (const ln of termLines) term.writeln(ln);
    } else {
      writeTermLine(`\x1b[32mAI Council Terminal\x1b[0m  ${termCwd || t.ui.chooseAProjectFolderToRun}`);
      for (const m of messages) {
        for (const tool of m.meta?.tools || []) {
          if (tool.name === "run_command" || tool.name === "shell") {
            writeTermLine(`${t.ui.terminalAgentPrefix} ${tool.detail}  [${tool.ok ? "OK" : "ERR"}]`);
          }
        }
      }
    }
  }

  async function runTermCommand() {
    const cmd = termInput.trim();
    if (!cmd || termBusy) return;
    initTerminal();
    termBusy = true;
    termHistory = [cmd, ...termHistory.slice(0, 49)];
    termHistIdx = -1;
    termInput = "";
    writeTermLine(`\r\n\x1b[36m${termCwd || "~"}>\x1b[0m ${cmd}`);
    try {
      const res = await post(`/api/rooms/${room.id}/terminal/exec`, { command: cmd });
      termCwd = res.cwd || termCwd;
      if (res.stdout) {
        for (const line of res.stdout.replace(/\r?\n$/, "").split(/\r?\n/)) {
          writeTermLine(line);
        }
      }
      if (res.stderr) {
        for (const line of res.stderr.replace(/\r?\n$/, "").split(/\r?\n/)) {
          writeTermLine(`\x1b[31m${line}\x1b[0m`);
        }
      }
      writeTermLine(res.ok ? t.ui.exitCode0 : `${t.ui.terminalExitPrefix} ${res.returncode}\x1b[0m`);
    } catch (err: any) {
      writeTermLine(`${t.ui.terminalErrorPrefix} ${err?.message || t.ui.couldNotExecute}\x1b[0m`);
    } finally {
      termBusy = false;
    }
  }

  onMount(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && tab === "files" && activeFile) {
        e.preventDefault();
        saveActiveFile();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  onDestroy(() => {
    probe?.abort();
    if (autoSaveTimer) clearTimeout(autoSaveTimer);
    editorView?.destroy();
    term?.dispose();
  });

  $effect(() => {
    room.id;
    termCwd = room.project_dir || "";
    untrack(() => { loadFiles(); loadSnapshots(); loadTasks(); });
  });

  $effect(() => {
    if (tab === "terminal") setTimeout(initTerminal, 25);
    if (tab === "files" && activeFile) {
      setTimeout(() => {
        if (!editorView || (editorHost && editorView.dom.parentElement !== editorHost)) {
          mountEditor(fileContent, activeFile);
        }
      }, 25);
    }
    if (tab === "chat" && chatScrollEl) {
      setTimeout(() => {
        if (chatScrollEl) chatScrollEl.scrollTop = chatScrollEl.scrollHeight;
      }, 30);
    }
  });
</script>

<div class="flex flex-col h-full min-h-0">
  <header class="work-header flex items-center gap-2 px-4 py-2 border-b flex-wrap shrink-0" style="border-color:var(--line);background:var(--side)">
    <div class="flex items-center gap-2 mr-2 min-w-0">
      <strong title={room.title} class="text-sm truncate" style="font-family:var(--display)">{room.title}</strong>
      <button type="button" class="ghost text-xs flex items-center gap-1" onclick={pickProjectDir} title={room.project_dir || t.ui.chooseProjectFolder}>
        <FolderOpen size={14} />
        <span class="max-w-[160px] truncate">{room.project_dir ? room.project_dir.split(/[\\/]/).pop() : t.ui.chooseFolder}</span>
      </button>
    </div>

    <select class="work-select" bind:value={tab} aria-label={t.ui.projectSection}>
      {#each tabs as item}<option value={item.id}>{item.label}</option>{/each}
    </select>
    <div class="work-tabs flex gap-1 flex-wrap flex-1">
      {#each tabs as item (item.id)}
        <button
          type="button"
          class="text-xs px-3 py-1.5 rounded-xl flex items-center gap-1.5"
          style:background={tab === item.id ? "var(--main)" : "transparent"}
          style:color={tab === item.id ? "var(--on-main)" : "var(--soft)"}
          onclick={() => (tab = item.id)}
        >
          <item.Icon size={14} />
          <span>{item.label}</span>
        </button>
      {/each}
    </div>

    <button type="button" class="ghost text-xs flex items-center gap-1" onclick={onOpenDrawer} aria-label={t.ui.modelsAndPermissions} title={t.ui.modelsAndPermissions}>
      <Settings2 size={14} /> <span>{t.ui.modelsAndPermissions}</span>
    </button>
  </header>

  <div class="flex-1 min-h-0 overflow-hidden">
    <!-- 1. TASKS TAB -->
    {#if tab === "tasks"}
      <div class="grid md:grid-cols-[300px_1fr] h-full min-h-0">
        <div class="border-r p-3 overflow-y-auto flex flex-col gap-2" style="border-color:var(--line);background:var(--side)">
          <div class="grid grid-cols-2 gap-1.5">
            <button
              type="button"
              class="btn-main text-xs flex items-center justify-center gap-1"
              onclick={() => { showManualCreate = !showManualCreate; showFromCouncilPicker = false; }}
            >
              <Plus size={14} /> {t.ui.newTask}
            </button>
            <button
              type="button"
              class="btn-sec text-xs flex items-center justify-center gap-1"
              onclick={() => { showFromCouncilPicker = !showFromCouncilPicker; showManualCreate = false; }}
            >
              {t.ui.fromCouncil}
            </button>
          </div>

          {#if showFromCouncilPicker}
            <div class="p-2.5 rounded-xl border flex flex-col gap-1.5 text-xs" style="background:var(--card);border-color:var(--main)">
              <div class="font-semibold">{t.ui.chooseACouncilChat}</div>
              {#each councilRooms as cr (cr.id)}
                <button
                  type="button"
                  class="text-left p-2 rounded-lg border flex flex-col gap-0.5"
                  style="background:var(--field);border-color:var(--line)"
                  onclick={() => createTaskFromCouncil(cr)}
                >
                  <span class="font-medium truncate">{cr.title}</span>
                  <small>{cr.summary_digest ? t.ui.finalVerdictAvailable : `${t.ui.rounds} ${cr.current_round}`}</small>
                </button>
              {:else}
                <p style="color:var(--soft)">{t.ui.noCouncilChatsYet}</p>
              {/each}
            </div>
          {/if}

          {#if showManualCreate}
            <div class="p-3 rounded-xl border flex flex-col gap-2 text-xs" style="background:var(--card);border-color:var(--main)">
              <div class="font-semibold">{t.ui.createTaskManually}</div>
              <input class="px-2.5 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newTitle} placeholder={t.ui.taskTitle} />
              <textarea rows="3" class="px-2.5 py-1.5 rounded-lg border resize-y" style="background:var(--field);border-color:var(--line)" bind:value={newGoal} placeholder={t.ui.detailedGoalAndRequirements}></textarea>
              <label class="flex flex-col gap-0.5">
                <span style="color:var(--soft)">{t.ui.executor}</span>
                <select class="px-2 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newExecId}>
                  {#each runnableSeats as s}
                    <option value={s.id}>{s.name} ({s.model || s.app})</option>
                  {/each}
                </select>
              </label>
              <label class="flex flex-col gap-0.5">
                <span style="color:var(--soft)">{t.ui.reviewAfterCompletion}</span>
                <select class="px-2 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newReviewMode}>
                  <option value="peer">{t.ui.independentReviewByAnotherModel}</option>
                  <option value="self">{t.ui.selfReviewAndTests}</option>
                  <option value="none">{t.ui.skipReview}</option>
                </select>
              </label>
              {#if newReviewMode === "peer"}
                <select class="px-2 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newReviewerId}>
                  <option value="">{t.ui.allOtherMembers}</option>
                  {#each runnableSeats.filter((s) => s.id !== newExecId) as s}
                    <option value={s.id}>{t.ui.reviewer} {s.name}</option>
                  {/each}
                </select>
              {/if}
              <div class="flex items-center justify-between gap-2">
                <label class="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" bind:checked={newUnlimited} />
                  <span>{t.ui.unlimitedSafetyCapOf50}</span>
                </label>
                {#if !newUnlimited}
                  <input type="number" min="1" max="20" class="w-16 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newMaxIter} />
                {/if}
              </div>
              <input type="number" step="0.1" min="0" class="px-2.5 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newBudget} placeholder={t.ui.budgetInUSDLeaveBlankFor} />
              <div class="flex gap-1.5">
                <button type="button" class="btn-main text-xs flex-1" onclick={createManualTask}>{t.ui.create}</button>
                <button type="button" class="ghost text-xs" onclick={() => (showManualCreate = false)}>{t.ui.cancel}</button>
              </div>
            </div>
          {/if}

          {#each taskList as item (item.id)}
            <button
              type="button"
              class="shrink-0 text-left p-2.5 rounded-xl border flex flex-col gap-0.5"
              style:background={activeTask?.id === item.id ? "var(--active)" : "var(--field)"}
              style="border-color:var(--line)"
              onclick={async () => {
                activeTask = (await get(`/api/tasks/${item.id}`)).task;
                syncEditFields(activeTask);
                editingTask = false;
              }}
            >
              <span class="text-sm font-semibold truncate">{item.title}</span>
              <small>
                {item.status_label} {t.ui.iteration} {item.iteration}/{item.max_iterations === 0 ? "∞" : item.max_iterations}
              </small>
            </button>
          {:else}
            <p class="text-xs p-2" style="color:var(--soft)">
              {t.ui.createATaskOrSelectA}
            </p>
          {/each}
        </div>

        <div class="p-5 overflow-y-auto flex flex-col gap-3">
          {#if activeTask}
            <div class="flex items-center justify-between flex-wrap gap-2">
              <div>
                <h3 style="font:var(--h2)">{activeTask.title}</h3>
                <small>
                  {activeTask.status_label} {t.ui.iterations} {activeTask.iteration}/{activeTask.max_iterations === 0 ? t.ui.unlimited : activeTask.max_iterations}
                  {t.ui.review} {activeTask.review_mode === "self" ? t.ui.selfReview : activeTask.review_mode === "none" ? t.ui.off : t.ui.independent}
                </small>
              </div>
              <div class="flex gap-2 flex-wrap">
                <button type="button" class="btn-sec text-xs" onclick={() => (editingTask = !editingTask)}>
                  {editingTask ? t.ui.closeEditor : t.ui.edit}
                </button>
                {#if activeTask.status === "draft" || activeTask.status === "error"}
                  <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={approveActiveTask}>
                    <Check size={14} /> {t.ui.approve}
                  </button>
                {/if}
                {#if activeTask.status === "approved"}
                  <button
                    type="button"
                    class="btn-main text-xs flex items-center gap-1"
                    disabled={runningTaskId === activeTask.id}
                    onclick={runActiveTask}
                  >
                    <Play size={14} /> {runningTaskId === activeTask.id ? t.ui.running : t.runWork}
                  </button>
                {/if}
              </div>
            </div>

            {#if activeTask.error}
              <div class="p-3 rounded-xl text-xs" style="background:color-mix(in srgb, var(--risk) 12%, var(--field));color:var(--risk-text)">
                {activeTask.error}
              </div>
            {/if}

            {#if editingTask}
              <div class="p-4 rounded-2xl border flex flex-col gap-2.5 text-xs" style="background:var(--card);border-color:var(--main)">
                <input class="px-3 py-2 rounded-xl border font-semibold" style="background:var(--field);border-color:var(--line)" bind:value={editTitle} placeholder={t.ui.title} />
                <div class="grid md:grid-cols-3 gap-2">
                  <label class="flex flex-col gap-1">
                    <span style="color:var(--soft)">{t.ui.executor}</span>
                    <select class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={editExecId}>
                      {#each runnableSeats as s}
                        <option value={s.id}>{s.name} ({s.model || s.app})</option>
                      {/each}
                    </select>
                  </label>
                  <label class="flex flex-col gap-1">
                    <span style="color:var(--soft)">{t.ui.reviewMode}</span>
                    <select class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={editReviewMode}>
                      <option value="peer">{t.ui.independentAnotherModel}</option>
                      <option value="self">{t.ui.selfReviewAndTestsLabel}</option>
                      <option value="none">{t.ui.noReview}</option>
                    </select>
                  </label>
                  {#if editReviewMode === "peer"}
                    <label class="flex flex-col gap-1">
                      <span style="color:var(--soft)">{t.ui.reviewerLabel}</span>
                      <select class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={editReviewerId}>
                        <option value="">{t.ui.allOthers}</option>
                        {#each runnableSeats.filter((s) => s.id !== editExecId) as s}
                          <option value={s.id}>{s.name}</option>
                        {/each}
                      </select>
                    </label>
                  {/if}
                </div>
                <div class="flex flex-wrap items-center gap-3">
                  <label class="flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" bind:checked={editUnlimited} />
                    <span>{t.ui.unlimitedSafetyCapOf50}</span>
                  </label>
                  {#if !editUnlimited}
                    <label class="flex items-center gap-1.5">
                      <span>{t.ui.iterationLimit}</span>
                      <input type="number" min="1" max="20" class="w-16 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={editMaxIter} />
                    </label>
                  {/if}
                  <label class="flex items-center gap-1.5">
                    <span>{t.ui.budget}</span>
                    <input type="number" step="0.1" min="0" class="w-24 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={editBudget} placeholder={t.ui.unlimited} />
                  </label>
                </div>
                <textarea rows="10" class="px-3 py-2 rounded-xl border font-mono text-xs resize-y" style="background:var(--field);border-color:var(--line)" bind:value={editContent}></textarea>
                <div class="flex gap-2">
                  <button type="button" class="btn-main text-xs flex items-center gap-1" onclick={saveEditedTask}>
                    <Save size={14} /> {t.ui.saveChanges}
                  </button>
                  <button type="button" class="ghost text-xs" onclick={() => (editingTask = false)}>{t.ui.cancel}</button>
                </div>
              </div>
            {:else}
              <div class="p-4 rounded-2xl border" style="background:var(--card);border-color:var(--line)">
                <MarkdownView content={activeTask.content || ""} roomId={room.id} onOpenFile={(p) => { tab = "files"; openFile(p); }} {onToast} />
              </div>
            {/if}
          {:else}
            <p class="text-sm" style="color:var(--soft)">{t.ui.selectATaskCreateOneOr}</p>
          {/if}
        </div>
      </div>

    <!-- 2. LIVE PROJECT CHAT TAB (right after Tasks!) -->
    {:else if tab === "chat"}
      <div class="flex flex-col h-full min-h-0">
        <div class="flex items-center justify-between gap-2 px-4 py-2 border-b text-xs shrink-0" style="border-color:var(--line);background:var(--field)">
          <div class="flex items-center gap-2 flex-wrap">
            <span style="color:var(--soft)">{t.ui.chatWith}</span>
            <select class="px-2.5 py-1 rounded-lg border" style="background:var(--card);border-color:var(--line)" bind:value={chatSeatId}>
              {#each runnableSeats as s}
                <option value={s.id}>{s.name} ({s.model || s.app}){s.is_executor ? " ✦" : ""}</option>
              {/each}
            </select>
          </div>
          <span style="color:var(--soft)">
            {t.ui.folderAccess} <strong>{room.access_mode === "full" ? t.ui.readAndWrite : t.ui.readOnly}</strong>
          </span>
        </div>

        <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-3 max-w-4xl w-full mx-auto" bind:this={chatScrollEl}>
          {#each talk as m (m.id)}
            {#if newDays.has(m.id)}<DayLine iso={m.created_at} {t} />{/if}
            <div
              class="msg"
              style:align-self={m.sender === "user" ? "flex-end" : "stretch"}
              style:max-width={m.sender === "user" ? "75%" : "100%"}
            >
            <div class="p-3.5 rounded-2xl border text-sm" style:background={m.sender === "user" ? "var(--active)" : "var(--card)"} style="border-color:var(--line)">
              {#if m.sender !== "user"}
                <div class="text-xs font-semibold mb-1.5 flex items-center gap-2" style="color:var(--soft)">
                  <strong style="color:var(--ink)">{m.sender_label}</strong>
                  {#if m.meta?.model}<span>{m.meta.model}</span>{/if}
                </div>
              {/if}
              {#if m.meta?.plan?.length}
                <div class="text-xs mb-2 p-2 rounded-lg" style="background:var(--field)">
                  {#each m.meta.plan as st}<div>{st}</div>{/each}
                </div>
              {/if}
              <MarkdownView content={m.content} roomId={room.id} onOpenFile={(p) => { tab = "files"; openFile(p); }} {onToast} />
            </div>
            <MsgFoot iso={m.created_at} text={m.content} {t} end={m.sender === "user"} {onToast} />
            </div>
          {:else}
            <div class="p-8 text-center rounded-2xl border text-sm" style="background:var(--card);border-color:var(--line);color:var(--soft)">
              {t.ui.sendATaskDirectlyToThe}
            </div>
          {/each}
        </div>

        <form
          class="flex items-end gap-2 p-3 border-t shrink-0 max-w-4xl w-full mx-auto"
          style="border-color:var(--line)"
          onsubmit={(e) => { e.preventDefault(); sendWorkChat(); }}
        >
          <textarea
            rows="2"
            class="flex-1 px-3 py-2 rounded-xl border text-sm resize-none"
            style="background:var(--field);border-color:var(--line)"
            bind:value={chatDraft}
            placeholder={t.ui.describeATaskOrChangeEnter}
            onkeydown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendWorkChat();
              }
            }}
          ></textarea>
          <button type="submit" class="btn-main text-xs flex items-center gap-1.5 py-2.5" disabled={chatSending || busy || !chatDraft.trim()}>
            <Send size={14} /> {chatSending || busy ? t.ui.working : t.ui.send}
          </button>
        </form>
      </div>

    <!-- 3. FILES TAB (fixed flex-shrink, search filter, dirty/revert/autosave) -->
    {:else if tab === "files"}
      <div class="grid md:grid-cols-[280px_1fr] h-full min-h-0">
        <div class="border-r flex flex-col min-h-0" style="border-color:var(--line);background:var(--side)">
          <div class="p-2 border-b flex items-center gap-1.5 shrink-0" style="border-color:var(--line)">
            <Search size={14} class="shrink-0 opacity-60" />
            <input
              class="flex-1 min-w-0 text-xs bg-transparent outline-none"
              bind:value={fileFilter}
              placeholder={t.ui.filterFiles}
            />
          </div>
          <div class="flex-1 min-h-0 overflow-y-auto p-1.5 flex flex-col gap-0.5">
            {#each filteredFiles as f (f.path)}
              <button
                type="button"
                class="shrink-0 w-full text-left text-xs px-2.5 py-1.5 rounded-lg truncate"
                style:background={activeFile === f.path ? "var(--active)" : "transparent"}
                style:color={activeFile === f.path ? "var(--ink)" : "var(--soft)"}
                title={f.path}
                onclick={() => openFile(f.path)}
              >
                {f.path}
              </button>
            {:else}
              <p class="text-xs p-2" style="color:var(--soft)">{room.project_dir ? t.ui.noFilesFound : t.folderNone}</p>
            {/each}
          </div>
        </div>
        <div class="flex flex-col h-full min-h-0">
          <div class="flex items-center justify-between gap-2 px-3 py-2 border-b text-xs shrink-0 flex-wrap" style="border-color:var(--line)">
            <div class="flex items-center gap-2 min-w-0">
              <span class="truncate font-medium">{activeFile || t.ui.selectAFile}</span>
              {#if activeFile}
                <span class="px-1.5 py-0.5 rounded-md text-[11px]" style:color={isDirty ? "var(--risk-text)" : "var(--ok)"} style="background:var(--field)">
                  {isDirty ? t.ui.unsaved : t.ui.savedLabel}
                </span>
              {/if}
            </div>
            {#if activeFile}
              <div class="flex items-center gap-2">
                <label class="flex items-center gap-1 cursor-pointer" style="color:var(--soft)">
                  <input type="checkbox" bind:checked={autoSave} />
                  <span>{t.ui.autosave}</span>
                </label>
                {#if isDirty}
                  <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={revertActiveFile}>
                    <RotateCcw size={13} /> {t.ui.discardChanges}
                  </button>
                {/if}
                <button type="button" class="btn-main text-xs flex items-center gap-1" disabled={!isDirty} onclick={() => saveActiveFile(false)}>
                  <Save size={13} /> {t.ui.save}
                </button>
              </div>
            {/if}
          </div>
          <div class="flex-1 min-h-0 overflow-auto" bind:this={editorHost}></div>
        </div>
      </div>

    <!-- 4. CHANGES TAB -->
    {:else if tab === "changes"}
      <div class="grid md:grid-cols-[280px_1fr] h-full min-h-0">
        <div class="border-r p-3 overflow-y-auto flex flex-col gap-2" style="border-color:var(--line);background:var(--side)">
          {#each snapshots as snap (snap.id)}
            <button
              type="button"
              class="shrink-0 text-left p-2.5 rounded-xl border flex flex-col gap-0.5"
              style:background={activeSnapId === snap.id ? "var(--active)" : "var(--field)"}
              style="border-color:var(--line)"
              onclick={() => selectSnapshot(snap)}
            >
              <span class="text-sm font-semibold">{t.ui.snapshot}{snap.id} {t.ui.round} {snap.round_num}</span>
              <small>{snap.changed_files.length} {t.ui.filesLabel} {snap.rolled_back_at ? t.ui.rolledBack : ""}</small>
            </button>
          {:else}
            <p class="text-xs p-2" style="color:var(--soft)">{t.ui.noSnapshotsYet}</p>
          {/each}
        </div>
        <div class="p-4 overflow-y-auto flex flex-col gap-3">
          {#if activeSnapId}
            {@const cur = snapshots.find((s) => s.id === activeSnapId)}
            <div class="text-xs p-2.5 rounded-xl" style="background:var(--field);color:var(--soft)">
              {t.rollbackWarning}
            </div>
            {#if cur}
              <div class="flex flex-wrap gap-2">
                {#each cur.changed_files as f}
                  <label class="flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-lg border cursor-pointer" style="background:var(--card);border-color:var(--line)">
                    <input type="checkbox" bind:checked={selectedFiles[f.path]} />
                    <span>[{f.status}] {f.path}</span>
                  </label>
                {/each}
              </div>
              <div class="flex gap-2 flex-wrap">
                <button type="button" class="btn-risk text-xs" onclick={() => runRollback(false)}>{t.rollbackSelected}</button>
                <button type="button" class="btn-sec text-xs" onclick={() => runRollback(true)}>{t.rollbackMerge}</button>
              </div>
            {/if}
            {#if rollbackReport}
              <div class="p-3 rounded-xl border text-xs flex flex-col gap-1" style="background:var(--card);border-color:var(--line)">
                <div>{t.ui.restored} {rollbackReport.restored.join(", ") || "—"} {t.ui.newFilesRemoved} {rollbackReport.deleted.join(", ") || "—"} {t.ui.merged3Way} {rollbackReport.merged.join(", ") || "—"}</div>
                {#each rollbackReport.skipped_modified || [] as sk}
                  <div style="color:var(--risk-text)">{t.ui.manualEditsPreserved} {sk.path} ({sk.reason})</div>
                {/each}
              </div>
            {/if}
            <pre class="text-xs p-3 rounded-xl overflow-x-auto border" style="background:var(--field);border-color:var(--line)">{#each activePatch.split("\n") as line}<span class:diff-add={line.startsWith("+") && !line.startsWith("+++")} class:diff-del={line.startsWith("-") && !line.startsWith("---")} class:diff-hunk={line.startsWith("@@")}>{line + "\n"}</span>{/each}</pre>
          {:else}
            <p class="text-sm" style="color:var(--soft)">{t.ui.selectASnapshotToReviewChanges}</p>
          {/if}
        </div>
      </div>

    <!-- 5. INTERACTIVE TERMINAL TAB -->
    {:else if tab === "terminal"}
      <div class="flex flex-col h-full min-h-0 p-2.5 gap-2" style="background:var(--bg)">
        <div class="flex-1 min-h-0 w-full rounded-xl overflow-hidden border" style="border-color:var(--line)" bind:this={termHost}></div>
        <form
          class="flex items-center gap-2 px-3 py-2 rounded-xl border shrink-0 text-xs"
          style="background:var(--field);border-color:var(--line)"
          onsubmit={(e) => { e.preventDefault(); runTermCommand(); }}
        >
          <span class="font-mono shrink-0 max-w-[260px] truncate" style:color={room.project_dir ? "var(--main)" : "var(--risk-text)"} title={room.project_dir || t.ui.noProjectFolderSelected}>
            {room.project_dir ? room.project_dir : t.ui.chooseAProjectFolder}&gt;
          </span>
          <input
            class="flex-1 min-w-0 bg-transparent outline-none font-mono"
            bind:value={termInput}
            placeholder={t.ui.enterACommandGitStatusPytest}
            onkeydown={(e) => {
              if (e.key === "ArrowUp" && termHistory.length) {
                e.preventDefault();
                termHistIdx = Math.min(termHistory.length - 1, termHistIdx + 1);
                termInput = termHistory[termHistIdx];
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                termHistIdx = Math.max(-1, termHistIdx - 1);
                termInput = termHistIdx >= 0 ? termHistory[termHistIdx] : "";
              }
            }}
          />
          <button type="submit" class="btn-main text-xs py-1 px-3" disabled={termBusy || !termInput.trim()}>
            {termBusy ? t.ui.running : t.ui.run}
          </button>
        </form>
      </div>

    <!-- 6. PREVIEW TAB -->
    {:else if tab === "preview"}
      <div class="flex flex-col h-full">
        <form class="flex gap-2 p-2.5 border-b" onsubmit={(e) => { e.preventDefault(); openPreview(); }}>
          <input required type="url" aria-label={t.ui.projectURL} class="min-w-0 flex-1 px-3 py-1.5 rounded-xl border text-xs" style="background:var(--field);border-color:var(--line)" bind:value={previewUrl} />
          <button class="btn-main text-xs" type="submit">{t.ui.open}</button>
        </form>
        <p role="status" class="p-2 text-xs">
          {#if previewState === "loading"}{t.ui.checkingURL}
          {:else if previewState === "error"}{t.ui.serverUnavailableCheckTheURLPort}
          {:else if previewState === "ready"}{t.ui.serverRespondedIfThePageBlocks} <a href={frameUrl} target="_blank" rel="noopener noreferrer" class="underline">{t.ui.openItSeparately}</a>.
          {:else}{t.ui.enterTheURLOfARunning}{/if}
        </p>
        {#if frameUrl}
          <iframe title={t.ui.projectPreview} src={frameUrl} sandbox="allow-scripts allow-forms allow-same-origin" referrerpolicy="no-referrer" class="flex-1 w-full border-0 bg-white"></iframe>
        {/if}
      </div>
    {/if}
  </div>
</div>
