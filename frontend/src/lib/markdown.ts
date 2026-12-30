import MarkdownIt from "markdown-it";
import DOMPurify from "dompurify";
import hljs from "highlight.js";

const md = new MarkdownIt({
  html: false,
  linkify: true,
  typographer: false,
  breaks: true,
});

function escapeHtml(s: string): string {
  return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c] || c));
}

function encodeData(s: string): string {
  return encodeURIComponent(s);
}

// Custom fence renderer: supports mermaid, Artifact Cards (lang:filename or long docs), syntax highlight, copy, collapse (>30 lines)
md.renderer.rules.fence = (tokens, idx) => {
  const token = tokens[idx];
  const info = (token.info || "").trim();
  const content = token.content || "";
  const lines = content.split("\n");
  const lineCount = content.endsWith("\n") ? lines.length - 1 : lines.length;

  if (info.toLowerCase() === "mermaid") {
    return `<div class="mermaid-box" data-mermaid="${encodeData(content)}"><pre>${escapeHtml(content)}</pre></div>`;
  }

  // Detect artifact title: e.g. `python:backend/app.py` or `md title="SPEC.md"`
  let lang = info.split(/\s+/)[0] || "text";
  let artifactPath = "";
  if (lang.includes(":")) {
    const [l, ...rest] = lang.split(":");
    lang = l || "text";
    artifactPath = rest.join(":").trim();
  }
  const titleMatch = info.match(/(?:title|file)=["']([^"']+)["']/i);
  if (titleMatch) artifactPath = titleMatch[1];

  const isArtifact = Boolean(artifactPath) || (["markdown", "md", "spec", "prompt"].includes(lang.toLowerCase()) && lineCount >= 12);
  const canCollapse = lineCount > 30;

  let highlighted = escapeHtml(content);
  try {
    if (lang && hljs.getLanguage(lang)) {
      highlighted = hljs.highlight(content, { language: lang, ignoreIllegals: true }).value;
    }
  } catch {
    /* keep escaped plain text */
  }

  const enc = encodeData(content);
  const cls = isArtifact ? "artifact-card" : "code-block";
  const label = artifactPath ? `📄 ${escapeHtml(artifactPath)} (${escapeHtml(lang)}, ${lineCount} стр.)` : `${escapeHtml(lang)} · ${lineCount} стр.`;
  const saveBtn = isArtifact
    ? `<button type="button" class="ghost text-xs" data-action="save-artifact" data-code="${enc}" data-path="${escapeHtml(artifactPath || "artifact.md")}">Сохранить в проект</button>`
    : "";
  const foldBtn = canCollapse
    ? `<button type="button" class="ghost text-xs" data-action="toggle-code">Развернуть</button>`
    : "";

  return (
    `<div class="${cls}">` +
    `<div class="code-head"><span>${label}</span><div class="flex items-center gap-1">` +
    `${foldBtn}${saveBtn}` +
    `<button type="button" class="ghost text-xs" data-action="copy-code" data-code="${enc}">Копировать</button>` +
    `</div></div>` +
    `<pre class="${canCollapse ? "collapsed" : ""}"><code class="hljs language-${escapeHtml(lang)}">${highlighted}</code></pre>` +
    `</div>`
  );
};

// Wrap GFM tables for horizontal scrolling + Copy Markdown / CSV buttons (SPEC §10.4)
const origTableOpen = md.renderer.rules.table_open || ((t, i, o, _e, s) => s.renderToken(t, i, o));
const origTableClose = md.renderer.rules.table_close || ((t, i, o, _e, s) => s.renderToken(t, i, o));
md.renderer.rules.table_open = (t, i, o, e, s) =>
  `<div class="md-table-wrap"><div class="md-table-bar">` +
  `<button type="button" class="ghost text-xs" data-action="copy-table-md">Копировать Markdown</button>` +
  `<button type="button" class="ghost text-xs" data-action="copy-table-csv">CSV</button>` +
  `</div>` +
  origTableOpen(t, i, o, e, s);
md.renderer.rules.table_close = (t, i, o, e, s) => origTableClose(t, i, o, e, s) + `</div>`;

export function renderMarkdown(source: string): string {
  // Strip any residual <stance>...</stance> tags from display
  const cleaned = (source || "").replace(/<stance>[\s\S]*?<\/stance>/gi, "").trim();
  const rawHtml = md.render(cleaned);
  return DOMPurify.sanitize(rawHtml, {
    ADD_ATTR: ["data-action", "data-code", "data-path", "data-mermaid", "class"],
    ALLOWED_URI_REGEXP: /^(?:https?|file|mailto):/i,
  });
}

export function tableToMarkdown(table: HTMLTableElement): string {
  const rows = [...table.querySelectorAll("tr")].map((tr) =>
    [...tr.querySelectorAll("th,td")].map((c) => (c.textContent || "").trim().replace(/\|/g, "\\|"))
  );
  if (!rows.length) return "";
  const head = `| ${rows[0].join(" | ")} |`;
  const sep = `| ${rows[0].map(() => "---").join(" | ")} |`;
  const body = rows.slice(1).map((r) => `| ${r.join(" | ")} |`);
  return [head, sep, ...body].join("\n");
}

export function tableToCsv(table: HTMLTableElement): string {
  return [...table.querySelectorAll("tr")]
    .map((tr) =>
      [...tr.querySelectorAll("th,td")]
        .map((c) => `"${(c.textContent || "").trim().replace(/"/g, '""')}"`)
        .join(",")
    )
    .join("\n");
}
