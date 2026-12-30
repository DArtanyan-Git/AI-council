<script lang="ts">
  import { onMount, onDestroy } from "svelte";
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
  import MarkdownView from "./MarkdownView.svelte";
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
        onToast(`Папка проекта: ${res.path}`);
      }
    } catch (err: any) {
      onToast(err?.message || "Не удалось выбрать папку");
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
      if (!window.confirm(`В файле «${activeFile}» есть несохранённые изменения. Переключиться без сохранения?`)) {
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
      onToast(err?.message || "Не удалось открыть файл");
    }
  }

  async function saveActiveFile(silent = false) {
    if (!activeFile) return;
    try {
      await post(`/api/rooms/${room.id}/project/save-file`, { path: activeFile, content: fileContent });
      savedContent = fileContent;
      if (!silent) onToast(`Сохранено: ${activeFile}`);
    } catch (err: any) {
      onToast(err?.message || "Не удалось сохранить");
    }
  }

  function revertActiveFile() {
    if (!activeFile) return;
    fileContent = savedContent;
    mountEditor(savedContent, activeFile);
    onToast("Изменения в файле отменены");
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
      activePatch = res.patch || "(нет изменений)";
    } catch (err: any) {
      activePatch = err?.message || "Diff недоступен";
    }
  }

  async function runRollback(merge: boolean) {
    if (!activeSnapId) return;
    const chosen = Object.entries(selectedFiles)
      .filter(([, on]) => on)
      .map(([p]) => p);
    if (!chosen.length) {
      onToast("Отметьте хотя бы один файл");
      return;
    }
    try {
      const res = await post(`/api/rooms/${room.id}/snapshots/${activeSnapId}/rollback`, { files: chosen, merge });
      rollbackReport = res;
      onToast(`Восстановлено: ${res.restored.length + res.deleted.length + res.merged.length}, пропущено ручных правок: ${res.skipped_modified.length}`);
      await loadSnapshots();
    } catch (err: any) {
      onToast(err?.message || "Ошибка отката");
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
      onToast(`Создана карточка из совета «${sourceRoom.title}»`);
    } catch (err: any) {
      onToast(err?.message || "Не удалось создать задание");
    }
  }

  async function createManualTask() {
    if (!newTitle.trim()) {
      onToast("Введите название задачи");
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
      onToast("Задача создана");
    } catch (err: any) {
      onToast(err?.message || "Не удалось создать задачу");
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
      onToast("Карточка задачи обновлена");
    } catch (err: any) {
      onToast(err?.message || "Не удалось сохранить задачу");
    }
  }

  async function approveActiveTask() {
    if (!activeTask) return;
    try {
      const res = await post(`/api/tasks/${activeTask.id}/approve`, { executor_seat_id: editExecId || activeTask.executor_seat_id });
      activeTask = res.task;
      syncEditFields(activeTask);
      await loadTasks();
      onToast("Задание утверждено");
    } catch (err: any) {
      onToast(err?.message || "Ошибка утверждения");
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
      onToast(`Задание: ${res.task.status_label}`);
    } catch (err: any) {
      onToast(err?.message || "Ошибка запуска задания");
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
      onToast(err?.message || "Не удалось отправить сообщение");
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
      writeTermLine(`\x1b[32mAI Council Terminal\x1b[0m  ${termCwd || "(папка проекта не выбрана — используется домашняя)"}`);
      for (const m of messages) {
        for (const tool of m.meta?.tools || []) {
          if (tool.name === "run_command" || tool.name === "shell") {
            writeTermLine(`\x1b[90m[агент]\x1b[0m $ ${tool.detail}  [${tool.ok ? "OK" : "ERR"}]`);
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
      writeTermLine(res.ok ? "\x1b[32m✓ Код выхода: 0\x1b[0m" : `\x1b[31m✕ Код выхода: ${res.returncode}\x1b[0m`);
    } catch (err: any) {
      writeTermLine(`\x1b[31mОшибка: ${err?.message || "не удалось выполнить"}\x1b[0m`);
    } finally {
      termBusy = false;
    }
  }

  onMount(() => {
    loadFiles();
    loadSnapshots();
    loadTasks();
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
    if (autoSaveTimer) clearTimeout(autoSaveTimer);
    editorView?.destroy();
    term?.dispose();
  });

  $effect(() => {
    room.id;
    termCwd = room.project_dir || "";
    loadFiles();
    loadSnapshots();
    loadTasks();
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
  <header class="flex items-center gap-2 px-4 py-2 border-b flex-wrap shrink-0" style="border-color:var(--line);background:var(--side)">
    <div class="flex items-center gap-2 mr-2 min-w-0">
      <strong class="text-sm truncate" style="font-family:var(--display)">{room.title}</strong>
      <button type="button" class="ghost text-xs flex items-center gap-1" onclick={pickProjectDir} title="Выбрать папку проекта">
        <FolderOpen size={14} />
        <span class="max-w-[160px] truncate">{room.project_dir ? room.project_dir.split(/[\\/]/).pop() : "Выбрать папку"}</span>
      </button>
    </div>

    <div class="flex gap-1 flex-wrap flex-1">
      {#each [
        { id: "tasks" as WorkTab, label: "Задачи", Icon: ListTodo },
        { id: "chat" as WorkTab, label: "Чат", Icon: MessageSquare },
        { id: "files" as WorkTab, label: "Файлы", Icon: FileCode2 },
        { id: "changes" as WorkTab, label: "Изменения", Icon: GitCompare },
        { id: "terminal" as WorkTab, label: "Терминал", Icon: TerminalIcon },
        { id: "preview" as WorkTab, label: "Предпросмотр", Icon: Eye },
      ] as item (item.id)}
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

    <button type="button" class="ghost text-xs flex items-center gap-1" onclick={onOpenDrawer}>
      <Settings2 size={14} /> Модели и права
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
              <Plus size={14} /> Новая задача
            </button>
            <button
              type="button"
              class="btn-sec text-xs flex items-center justify-center gap-1"
              onclick={() => { showFromCouncilPicker = !showFromCouncilPicker; showManualCreate = false; }}
            >
              Из совета
            </button>
          </div>

          {#if showFromCouncilPicker}
            <div class="p-2.5 rounded-xl border flex flex-col gap-1.5 text-xs" style="background:var(--card);border-color:var(--main)">
              <div class="font-semibold">Выберите чат совета:</div>
              {#each councilRooms as cr (cr.id)}
                <button
                  type="button"
                  class="text-left p-2 rounded-lg border flex flex-col gap-0.5"
                  style="background:var(--field);border-color:var(--line)"
                  onclick={() => createTaskFromCouncil(cr)}
                >
                  <span class="font-medium truncate">{cr.title}</span>
                  <small>{cr.summary_digest ? "Есть итоговый вердикт" : `Раундов: ${cr.current_round}`}</small>
                </button>
              {:else}
                <p style="color:var(--soft)">Чатов совета пока нет.</p>
              {/each}
            </div>
          {/if}

          {#if showManualCreate}
            <div class="p-3 rounded-xl border flex flex-col gap-2 text-xs" style="background:var(--card);border-color:var(--main)">
              <div class="font-semibold">Создать задачу вручную</div>
              <input class="px-2.5 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newTitle} placeholder="Название задачи" />
              <textarea rows="3" class="px-2.5 py-1.5 rounded-lg border resize-y" style="background:var(--field);border-color:var(--line)" bind:value={newGoal} placeholder="Подробная цель и требования…"></textarea>
              <label class="flex flex-col gap-0.5">
                <span style="color:var(--soft)">Исполнитель</span>
                <select class="px-2 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newExecId}>
                  {#each runnableSeats as s}
                    <option value={s.id}>{s.name} ({s.model || s.app})</option>
                  {/each}
                </select>
              </label>
              <label class="flex flex-col gap-0.5">
                <span style="color:var(--soft)">Проверка после выполнения</span>
                <select class="px-2 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newReviewMode}>
                  <option value="peer">Другой моделью (независимое ревью)</option>
                  <option value="self">Самопроверка + тесты исполнителем</option>
                  <option value="none">Без этапа проверки</option>
                </select>
              </label>
              {#if newReviewMode === "peer"}
                <select class="px-2 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newReviewerId}>
                  <option value="">Все остальные участники</option>
                  {#each runnableSeats.filter((s) => s.id !== newExecId) as s}
                    <option value={s.id}>Проверяет: {s.name}</option>
                  {/each}
                </select>
              {/if}
              <div class="flex items-center justify-between gap-2">
                <label class="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" bind:checked={newUnlimited} />
                  <span>Без лимита (защитный потолок: 50)</span>
                </label>
                {#if !newUnlimited}
                  <input type="number" min="1" max="20" class="w-16 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newMaxIter} />
                {/if}
              </div>
              <input type="number" step="0.1" min="0" class="px-2.5 py-1.5 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={newBudget} placeholder="Бюджет $ (пусто = без лимита)" />
              <div class="flex gap-1.5">
                <button type="button" class="btn-main text-xs flex-1" onclick={createManualTask}>Создать</button>
                <button type="button" class="ghost text-xs" onclick={() => (showManualCreate = false)}>Отмена</button>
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
                {item.status_label} · итерация {item.iteration}/{item.max_iterations === 0 ? "∞" : item.max_iterations}
              </small>
            </button>
          {:else}
            <p class="text-xs p-2" style="color:var(--soft)">
              Создайте задачу вручную или выберите обсуждение из совета выше.
            </p>
          {/each}
        </div>

        <div class="p-5 overflow-y-auto flex flex-col gap-3">
          {#if activeTask}
            <div class="flex items-center justify-between flex-wrap gap-2">
              <div>
                <h3 style="font:var(--h2)">{activeTask.title}</h3>
                <small>
                  {activeTask.status_label} · итерации: {activeTask.iteration}/{activeTask.max_iterations === 0 ? "без лимита" : activeTask.max_iterations}
                  · проверка: {activeTask.review_mode === "self" ? "самопроверка" : activeTask.review_mode === "none" ? "выключена" : "независимая"}
                </small>
              </div>
              <div class="flex gap-2 flex-wrap">
                <button type="button" class="btn-sec text-xs" onclick={() => (editingTask = !editingTask)}>
                  {editingTask ? "Закрыть редактор" : "Редактировать"}
                </button>
                {#if activeTask.status === "draft" || activeTask.status === "error"}
                  <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={approveActiveTask}>
                    <Check size={14} /> Утвердить
                  </button>
                {/if}
                {#if activeTask.status === "approved"}
                  <button
                    type="button"
                    class="btn-main text-xs flex items-center gap-1"
                    disabled={runningTaskId === activeTask.id}
                    onclick={runActiveTask}
                  >
                    <Play size={14} /> {runningTaskId === activeTask.id ? "Выполняется…" : t.runWork}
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
                <input class="px-3 py-2 rounded-xl border font-semibold" style="background:var(--field);border-color:var(--line)" bind:value={editTitle} placeholder="Название" />
                <div class="grid md:grid-cols-3 gap-2">
                  <label class="flex flex-col gap-1">
                    <span style="color:var(--soft)">Исполнитель</span>
                    <select class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={editExecId}>
                      {#each runnableSeats as s}
                        <option value={s.id}>{s.name} ({s.model || s.app})</option>
                      {/each}
                    </select>
                  </label>
                  <label class="flex flex-col gap-1">
                    <span style="color:var(--soft)">Режим проверки</span>
                    <select class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={editReviewMode}>
                      <option value="peer">Независимая (другая модель)</option>
                      <option value="self">Самопроверка + тесты</option>
                      <option value="none">Без проверки</option>
                    </select>
                  </label>
                  {#if editReviewMode === "peer"}
                    <label class="flex flex-col gap-1">
                      <span style="color:var(--soft)">Кто проверяет</span>
                      <select class="px-2.5 py-1.5 rounded-xl border" style="background:var(--field);border-color:var(--line)" bind:value={editReviewerId}>
                        <option value="">Все остальные</option>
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
                    <span>Без лимита (защитный потолок: 50)</span>
                  </label>
                  {#if !editUnlimited}
                    <label class="flex items-center gap-1.5">
                      <span>Лимит итераций:</span>
                      <input type="number" min="1" max="20" class="w-16 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={editMaxIter} />
                    </label>
                  {/if}
                  <label class="flex items-center gap-1.5">
                    <span>Бюджет ($):</span>
                    <input type="number" step="0.1" min="0" class="w-24 px-2 py-1 rounded-lg border" style="background:var(--field);border-color:var(--line)" bind:value={editBudget} placeholder="без лимита" />
                  </label>
                </div>
                <textarea rows="10" class="px-3 py-2 rounded-xl border font-mono text-xs resize-y" style="background:var(--field);border-color:var(--line)" bind:value={editContent}></textarea>
                <div class="flex gap-2">
                  <button type="button" class="btn-main text-xs flex items-center gap-1" onclick={saveEditedTask}>
                    <Save size={14} /> Сохранить изменения
                  </button>
                  <button type="button" class="ghost text-xs" onclick={() => (editingTask = false)}>Отмена</button>
                </div>
              </div>
            {:else}
              <div class="p-4 rounded-2xl border" style="background:var(--card);border-color:var(--line)">
                <MarkdownView content={activeTask.content || ""} roomId={room.id} onOpenFile={(p) => { tab = "files"; openFile(p); }} {onToast} />
              </div>
            {/if}
          {:else}
            <p class="text-sm" style="color:var(--soft)">Выберите задачу слева, создайте новую вручную или возьмите итог из чата совета.</p>
          {/if}
        </div>
      </div>

    <!-- 2. LIVE PROJECT CHAT TAB (right after Tasks!) -->
    {:else if tab === "chat"}
      <div class="flex flex-col h-full min-h-0">
        <div class="flex items-center justify-between gap-2 px-4 py-2 border-b text-xs shrink-0" style="border-color:var(--line);background:var(--field)">
          <div class="flex items-center gap-2 flex-wrap">
            <span style="color:var(--soft)">Собеседник / исполнитель:</span>
            <select class="px-2.5 py-1 rounded-lg border" style="background:var(--card);border-color:var(--line)" bind:value={chatSeatId}>
              {#each runnableSeats as s}
                <option value={s.id}>{s.name} ({s.model || s.app}){s.is_executor ? " ✦" : ""}</option>
              {/each}
            </select>
          </div>
          <span style="color:var(--soft)">
            Доступ к папке: <strong>{room.access_mode === "full" ? "Чтение и изменение" : "Только чтение"}</strong>
          </span>
        </div>

        <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-3 max-w-4xl w-full mx-auto" bind:this={chatScrollEl}>
          {#each messages.filter((m) => m.sender !== "system") as m (m.id)}
            <div
              class="p-3.5 rounded-2xl border text-sm"
              style:align-self={m.sender === "user" ? "flex-end" : "stretch"}
              style:max-width={m.sender === "user" ? "75%" : "100%"}
              style:background={m.sender === "user" ? "var(--active)" : "var(--card)"}
              style="border-color:var(--line)"
            >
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
          {:else}
            <div class="p-8 text-center rounded-2xl border text-sm" style="background:var(--card);border-color:var(--line);color:var(--soft)">
              Напишите задачу исполнителю напрямую — можно обсуждать проект, править файлы, запускать тесты и управлять работой вживую.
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
            placeholder="Напишите задачу, уточнение или правку для исполнителя… (Enter — отправить)"
            onkeydown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendWorkChat();
              }
            }}
          ></textarea>
          <button type="submit" class="btn-main text-xs flex items-center gap-1.5 py-2.5" disabled={chatSending || busy || !chatDraft.trim()}>
            <Send size={14} /> {chatSending || busy ? "Работает…" : "Отправить"}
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
              placeholder="Фильтр файлов…"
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
              <p class="text-xs p-2" style="color:var(--soft)">{room.project_dir ? "Файлы не найдены" : t.folderNone}</p>
            {/each}
          </div>
        </div>
        <div class="flex flex-col h-full min-h-0">
          <div class="flex items-center justify-between gap-2 px-3 py-2 border-b text-xs shrink-0 flex-wrap" style="border-color:var(--line)">
            <div class="flex items-center gap-2 min-w-0">
              <span class="truncate font-medium">{activeFile || "Выберите файл слева"}</span>
              {#if activeFile}
                <span class="px-1.5 py-0.5 rounded-md text-[11px]" style:color={isDirty ? "var(--risk-text)" : "var(--ok)"} style="background:var(--field)">
                  {isDirty ? "• Не сохранено" : "✓ Сохранено"}
                </span>
              {/if}
            </div>
            {#if activeFile}
              <div class="flex items-center gap-2">
                <label class="flex items-center gap-1 cursor-pointer" style="color:var(--soft)">
                  <input type="checkbox" bind:checked={autoSave} />
                  <span>Автосохранение</span>
                </label>
                {#if isDirty}
                  <button type="button" class="btn-sec text-xs flex items-center gap-1" onclick={revertActiveFile}>
                    <RotateCcw size={13} /> Отменить правки
                  </button>
                {/if}
                <button type="button" class="btn-main text-xs flex items-center gap-1" disabled={!isDirty} onclick={() => saveActiveFile(false)}>
                  <Save size={13} /> Сохранить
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
              <span class="text-sm font-semibold">Снимок #{snap.id} · Раунд {snap.round_num}</span>
              <small>{snap.changed_files.length} файлов {snap.rolled_back_at ? "· откатан" : ""}</small>
            </button>
          {:else}
            <p class="text-xs p-2" style="color:var(--soft)">Снимков изменений пока нет.</p>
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
                <div>Восстановлено: {rollbackReport.restored.join(", ") || "—"} | Удалено новых: {rollbackReport.deleted.join(", ") || "—"} | Слито (3-way): {rollbackReport.merged.join(", ") || "—"}</div>
                {#each rollbackReport.skipped_modified || [] as sk}
                  <div style="color:var(--risk-text)">Сохранены ваши ручные правки: {sk.path} ({sk.reason})</div>
                {/each}
              </div>
            {/if}
            <pre class="text-xs p-3 rounded-xl overflow-x-auto border" style="background:var(--field);border-color:var(--line)">{#each activePatch.split("\n") as line}<span class:diff-add={line.startsWith("+") && !line.startsWith("+++")} class:diff-del={line.startsWith("-") && !line.startsWith("---")} class:diff-hunk={line.startsWith("@@")}>{line + "\n"}</span>{/each}</pre>
          {:else}
            <p class="text-sm" style="color:var(--soft)">Выберите снимок слева, чтобы посмотреть diff и безопасно откатить файлы.</p>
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
          <span class="font-mono shrink-0 max-w-[260px] truncate" style:color={room.project_dir ? "var(--main)" : "var(--risk-text)"} title={room.project_dir || "Папка проекта не выбрана"}>
            {room.project_dir ? room.project_dir : "Выберите папку проекта"}&gt;
          </span>
          <input
            class="flex-1 min-w-0 bg-transparent outline-none font-mono"
            bind:value={termInput}
            placeholder="Введите команду (например: git status, pytest, npm run build)…"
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
            {termBusy ? "Выполняется…" : "Выполнить"}
          </button>
        </form>
      </div>

    <!-- 6. PREVIEW TAB -->
    {:else if tab === "preview"}
      <div class="flex flex-col h-full">
        <div class="flex gap-2 p-2.5 border-b" style="border-color:var(--line)">
          <input class="flex-1 px-3 py-1.5 rounded-xl border text-xs" style="background:var(--field);border-color:var(--line)" bind:value={previewUrl} />
        </div>
        <iframe title="Предпросмотр проекта" src={previewUrl} class="flex-1 w-full border-0 bg-white"></iframe>
      </div>
    {/if}
  </div>
</div>
