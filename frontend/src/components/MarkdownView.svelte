<script lang="ts">
  import { post } from "../lib/api";
  import { renderMarkdown, tableToCsv, tableToMarkdown } from "../lib/markdown";

  interface Props {
    content: string;
    roomId?: string;
    onOpenFile?: (path: string, line?: number) => void;
    onToast?: (msg: string) => void;
  }

  let { content, roomId = "", onOpenFile, onToast }: Props = $props();
  let rootEl: HTMLDivElement | null = null;
  let html = $derived(renderMarkdown(content));

  // Lazy Mermaid render whenever mermaid blocks exist
  $effect(() => {
    html;
    if (!rootEl) return;
    const boxes = rootEl.querySelectorAll<HTMLElement>(".mermaid-box[data-mermaid]");
    if (!boxes.length) return;
    import("mermaid").then(async ({ default: mermaid }) => {
      const dark = document.documentElement.dataset.theme === "dark";
      mermaid.initialize({ startOnLoad: false, theme: dark ? "dark" : "default", securityLevel: "strict" });
      for (let i = 0; i < boxes.length; i++) {
        const box = boxes[i];
        const src = decodeURIComponent(box.dataset.mermaid || "");
        try {
          const id = `mmd_${Date.now()}_${i}_${Math.random().toString(36).slice(2, 7)}`;
          const { svg } = await mermaid.render(id, src);
          box.innerHTML = svg;
        } catch {
          /* leave readable <pre> fallback */
        }
      }
    });
  });

  async function handleClick(e: MouseEvent) {
    const target = e.target as HTMLElement | null;
    if (!target) return;

    const btn = target.closest<HTMLButtonElement>("button[data-action]");
    if (btn) {
      const action = btn.dataset.action;
      if (action === "copy-code") {
        const code = decodeURIComponent(btn.dataset.code || "");
        await navigator.clipboard.writeText(code);
        const was = btn.textContent;
        btn.textContent = "Скопировано";
        setTimeout(() => (btn.textContent = was), 1400);
        return;
      }
      if (action === "toggle-code") {
        const pre = btn.closest(".code-block, .artifact-card")?.querySelector("pre");
        if (pre) {
          const collapsed = pre.classList.toggle("collapsed");
          btn.textContent = collapsed ? "Развернуть" : "Свернуть";
        }
        return;
      }
      if (action === "save-artifact" && roomId) {
        const code = decodeURIComponent(btn.dataset.code || "");
        const suggested = btn.dataset.path || "artifact.md";
        const path = window.prompt("Путь файла относительно папки проекта:", suggested);
        if (!path) return;
        try {
          const res = await post(`/api/rooms/${roomId}/project/save-file`, { path, content: code });
          onToast?.(`Сохранено: ${res.path}`);
        } catch (err: any) {
          onToast?.(err?.message || "Не удалось сохранить файл");
        }
        return;
      }
      if (action === "copy-table-md" || action === "copy-table-csv") {
        const table = btn.closest(".md-table-wrap")?.querySelector("table");
        if (table) {
          const out = action === "copy-table-md" ? tableToMarkdown(table) : tableToCsv(table);
          await navigator.clipboard.writeText(out);
          onToast?.("Таблица скопирована");
        }
        return;
      }
    }

    const link = target.closest<HTMLAnchorElement>("a[href]");
    if (link) {
      e.preventDefault();
      const href = link.getAttribute("href") || "";
      if (href.startsWith("http://") || href.startsWith("https://")) {
        post("/api/open-link", { url: href }).catch(() => window.open(href, "_blank", "noopener"));
      } else if (href.startsWith("file:///") || !href.includes("://")) {
        const cleaned = decodeURIComponent(href.replace(/^file:\/\/\//i, ""));
        const [filePath, hash] = cleaned.split("#");
        const lineMatch = hash?.match(/L(\d+)/i);
        onOpenFile?.(filePath, lineMatch ? parseInt(lineMatch[1], 10) : 1);
      }
    }
  }
</script>

<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
<div class="md-body" bind:this={rootEl} onclick={handleClick}>
  {@html html}
</div>
