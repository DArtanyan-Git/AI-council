<script lang="ts">
  import { onMount, onDestroy } from "svelte";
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
  import { get, post } from "../lib/api";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Dict } from "../lib/i18n";
  import type { Message, Room, RoundSnapshot, TaskCard, Theme } from "../lib/types";

  type WorkTab = "chat" | "files" | "changes" | "terminal" | "tasks" | "preview";

  interface Props {
    room: Room;
    messages: Message[];
    theme: Theme;
    initialTab?: WorkTab;
    initialFile?: string;
    t: Dict;
    onBack: () => void;
    onToast: (msg: string) => void;
  }

  let { room, messages, theme, initialTab = "tasks", initialFile = "", t, onBack, onToast }: Props = $props();
  let tab = $state<WorkTab>(initialTab);

  // Files + CodeMirror 6
  let files = $state<{ path: string; size: number; binary: boolean }[]>([]);
  let activeFile = $state(initialFile);
  let fileContent = $state("");
  let editorHost: HTMLDivElement | null = null;
  let editorView: EditorView | null = null;

  // Snapshots + Selective Rollback
  let snapshots = $state<RoundSnapshot[]>([]);
  let activeSnapId = $state<number | null>(null);
  let activePatch = $state("");
  let selectedFiles = $state<Record<string, boolean>>({});
  let rollbackReport = $state<any>(null);

  // Tasks
  let taskList = $state<TaskCard[]>([]);
  let activeTask = $state<TaskCard | null>(null);
  let runningTaskId = $state<string | null>(null);

  // Terminal (xterm.js)
  let termHost: HTMLDivElement | null = null;
  let term: Terminal | null = null;
  let fitAddon: FitAddon | null = null;

  // Preview
  let previewUrl = $state("http://127.0.0.1:5173");

  const executorMessages = $derived(
    messages.filter((m) => m.sender_type === "seat" && (m.meta?.changes?.files?.length || m.meta?.plan?.length || m.phase?.startsWith("task_")))
  );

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
        if (u.docChanged) fileContent = u.state.doc.toString();
      }),
    ];
    editorView = new EditorView({
      state: EditorState.create({ doc: content, extensions }),
      parent: editorHost,
    });
  }

  async function loadFiles() {
    if (!room.project_dir) return;
    try {
      const res = await get(`/api/rooms/${room.id}/project/tree`);
      files = (res.files || []).filter((f: any) => !f.binary);
      if (activeFile) await openFile(activeFile);
    } catch {
      files = [];
    }
  }

  async function openFile(path: string) {
    activeFile = path;
    try {
      const res = await get(`/api/rooms/${room.id}/project/file?path=${encodeURIComponent(path)}&start_line=1&end_line=2000`);
      fileContent = res.content || "";
      mountEditor(fileContent, path);
    } catch (err: any) {
      onToast(err?.message || "Не удалось открыть файл");
    }
  }

  async function saveActiveFile() {
    if (!activeFile) return;
    try {
      await post(`/api/rooms/${room.id}/project/save-file`, { path: activeFile, content: fileContent });
      onToast(`Сохранено: ${activeFile}`);
    } catch (err: any) {
      onToast(err?.message || "Не удалось сохранить");
    }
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
      }
    } catch {
      taskList = [];
    }
  }

  async function createTaskFromRoom() {
    try {
      const res = await post(`/api/rooms/${room.id}/tasks`, { title: room.title });
      activeTask = res.task;
      await loadTasks();
      onToast("Создан черновик задания (.council/tasks/)");
    } catch (err: any) {
      onToast(err?.message || "Не удалось создать задание");
    }
  }

  async function approveActiveTask() {
    if (!activeTask) return;
    try {
      const res = await post(`/api/tasks/${activeTask.id}/approve`, {});
      activeTask = res.task;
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
      await loadTasks();
      onToast(`Задание: ${res.task.status_label}`);
    } catch (err: any) {
      onToast(err?.message || "Ошибка запуска задания");
    } finally {
      runningTaskId = null;
    }
  }

  function initTerminal() {
    if (!termHost || term) return;
    term = new Terminal({
      fontSize: 13,
      fontFamily: 'ui-monospace, "Cascadia Code", Consolas, monospace',
      theme: theme === "dark" ? { background: "#111315", foreground: "#ece8e1" } : { background: "#ffffff", foreground: "#1a1d20" },
    });
    fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(termHost);
    fitAddon.fit();
    term.writeln("\x1b[32mAI Council Terminal\x1b[0m — журнал команд исполнителя");
    for (const m of messages) {
      for (const tool of m.meta?.tools || []) {
        if (tool.name === "run_command" || tool.name === "shell") {
          term.writeln(`$ ${tool.detail}  [${tool.ok ? "OK" : "ERR"}]`);
        }
      }
    }
  }

  onMount(() => {
    loadFiles();
    loadSnapshots();
    loadTasks();
  });

  onDestroy(() => {
    editorView?.destroy();
    term?.dispose();
  });

  $effect(() => {
    if (tab === "terminal") {
      setTimeout(initTerminal, 20);
    }
    if (tab === "files" && activeFile && !editorView) {
      setTimeout(() => mountEditor(fileContent, activeFile), 20);
    }
  });
</script>

<div class="flex flex-col h-full min-h-0">
  <header class="flex items-center gap-2 px-4 py-2.5 border-b flex-wrap" style="border-color:var(--line);background:var(--side)">
    <button type="button" class="btn-sec text-xs" onclick={onBack}>← {t.councilMode}</button>
    <h2 class="text-sm font-semibold mr-2" style="font-family:var(--display)">{t.workMode}</h2>
    <div class="flex gap-1 flex-wrap">
      {#each [["tasks", "Задачи"], ["files", "Файлы"], ["changes", "Изменения"], ["chat", "Чат"], ["terminal", "Терминал"], ["preview", "Предпросмотр"]] as [id, label]}
        <button
          type="button"
          class="text-xs px-3 py-1.5 rounded-xl"
          style:background={tab === id ? "var(--main)" : "transparent"}
          style:color={tab === id ? "var(--on-main)" : "var(--soft)"}
          onclick={() => (tab = id as WorkTab)}
        >
          {label}
        </button>
      {/each}
    </div>
  </header>

  <div class="flex-1 min-h-0 overflow-hidden">
    {#if tab === "tasks"}
      <div class="grid md:grid-cols-[280px_1fr] h-full min-h-0">
        <div class="border-r p-3 overflow-y-auto flex flex-col gap-2" style="border-color:var(--line);background:var(--side)">
          <button type="button" class="btn-main text-xs w-full" onclick={createTaskFromRoom}>+ Создать карточку из совета</button>
          {#each taskList as item (item.id)}
            <button
              type="button"
              class="text-left p-2.5 rounded-xl border flex flex-col gap-0.5"
              style:background={activeTask?.id === item.id ? "var(--active)" : "var(--field)"}
              style="border-color:var(--line)"
              onclick={async () => { activeTask = (await get(`/api/tasks/${item.id}`)).task; }}
            >
              <span class="text-sm font-semibold truncate">{item.title}</span>
              <small>{item.status_label} · итерация {item.iteration}/{item.max_iterations}</small>
            </button>
          {:else}
            <p class="text-xs p-2" style="color:var(--soft)">Карточек заданий (.council/tasks/) пока нет.</p>
          {/each}
        </div>
        <div class="p-5 overflow-y-auto flex flex-col gap-3">
          {#if activeTask}
            <div class="flex items-center justify-between flex-wrap gap-2">
              <div>
                <h3 style="font:var(--h2)">{activeTask.title}</h3>
                <small>{activeTask.id} · {activeTask.status_label} · {activeTask.file_path || "в БД"}</small>
              </div>
              <div class="flex gap-2">
                {#if activeTask.status === "draft" || activeTask.status === "error"}
                  <button type="button" class="btn-sec text-xs" onclick={approveActiveTask}>Утвердить</button>
                {/if}
                {#if activeTask.status === "approved"}
                  <button type="button" class="btn-main text-xs" disabled={runningTaskId === activeTask.id} onclick={runActiveTask}>
                    {runningTaskId === activeTask.id ? "Выполняется…" : t.runWork}
                  </button>
                {/if}
              </div>
            </div>
            {#if activeTask.error}
              <div class="p-3 rounded-xl text-xs" style="background:color-mix(in srgb, var(--risk) 12%, var(--field));color:var(--risk-text)">
                {activeTask.error}
              </div>
            {/if}
            <div class="p-4 rounded-2xl border" style="background:var(--card);border-color:var(--line)">
              <MarkdownView content={activeTask.content || ""} roomId={room.id} {onToast} />
            </div>
          {:else}
            <p class="text-sm" style="color:var(--soft)">Выберите или создайте карточку задания.</p>
          {/if}
        </div>
      </div>

    {:else if tab === "files"}
      <div class="grid md:grid-cols-[260px_1fr] h-full min-h-0">
        <div class="border-r p-2.5 overflow-y-auto flex flex-col gap-1" style="border-color:var(--line);background:var(--side)">
          {#each files as f}
            <button
              type="button"
              class="text-left text-xs px-2 py-1 rounded-lg truncate"
              style:background={activeFile === f.path ? "var(--active)" : "transparent"}
              onclick={() => openFile(f.path)}
            >
              {f.path}
            </button>
          {:else}
            <p class="text-xs p-2" style="color:var(--soft)">{room.project_dir ? "Файлы не найдены" : t.folderNone}</p>
          {/each}
        </div>
        <div class="flex flex-col h-full min-h-0">
          <div class="flex items-center justify-between px-3 py-2 border-b text-xs" style="border-color:var(--line)">
            <span class="truncate" style="color:var(--soft)">{activeFile || "Выберите файл слева"}</span>
            {#if activeFile}
              <button type="button" class="btn-main text-xs" onclick={saveActiveFile}>Сохранить</button>
            {/if}
          </div>
          <div class="flex-1 min-h-0 overflow-auto" bind:this={editorHost}></div>
        </div>
      </div>

    {:else if tab === "changes"}
      <div class="grid md:grid-cols-[280px_1fr] h-full min-h-0">
        <div class="border-r p-3 overflow-y-auto flex flex-col gap-2" style="border-color:var(--line);background:var(--side)">
          {#each snapshots as snap (snap.id)}
            <button
              type="button"
              class="text-left p-2.5 rounded-xl border flex flex-col gap-0.5"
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
              ℹ {t.rollbackWarning}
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
                  <div style="color:var(--risk-text)">⚠ Сохранены ваши ручные правки: {sk.path} ({sk.reason})</div>
                {/each}
              </div>
            {/if}
            <pre class="text-xs p-3 rounded-xl overflow-x-auto border" style="background:var(--field);border-color:var(--line)">{#each activePatch.split("\n") as line}<span class:diff-add={line.startsWith("+") && !line.startsWith("+++")} class:diff-del={line.startsWith("-") && !line.startsWith("---")} class:diff-hunk={line.startsWith("@@")}>{line + "\n"}</span>{/each}</pre>
          {:else}
            <p class="text-sm" style="color:var(--soft)">Выберите снимок слева, чтобы посмотреть diff и безопасно откатить файлы.</p>
          {/if}
        </div>
      </div>

    {:else if tab === "chat"}
      <div class="p-4 overflow-y-auto h-full flex flex-col gap-3 max-w-3xl">
        {#each executorMessages as m}
          <div class="p-3.5 rounded-2xl border" style="background:var(--card);border-color:var(--line)">
            <div class="text-xs font-semibold mb-1">{m.sender_label} · Раунд {m.round_num}</div>
            {#if m.meta?.plan?.length}
              <div class="text-xs mb-2 p-2 rounded-lg" style="background:var(--field)">
                {#each m.meta.plan as st}<div>{st}</div>{/each}
              </div>
            {/if}
            <MarkdownView content={m.content} roomId={room.id} {onToast} />
          </div>
        {:else}
          <p class="text-sm" style="color:var(--soft)">Здесь появятся шаги, план и отчёты исполнителя.</p>
        {/each}
      </div>

    {:else if tab === "terminal"}
      <div class="h-full p-2" style="background:var(--bg)">
        <div class="h-full w-full rounded-xl overflow-hidden border" style="border-color:var(--line)" bind:this={termHost}></div>
      </div>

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
