// Small shared UI helpers: escaping, a deliberately minimal Markdown renderer,
// formatting, toasts and interactive terminal-free confirmations.

export function escapeHtml(value = "") {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function renderMarkdown(source = "") {
  const escaped = escapeHtml(source);
  const blocks = [];

  let text = escaped.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    const index = blocks.length;
    blocks.push(
      `<pre data-lang="${lang || "text"}"><code>${code.replace(/\n$/, "")}</code></pre>`
    );
    return `\u0000${index}\u0000`;
  });

  text = text
    .replace(/^### (.+)$/gm, '<strong class="h">$1</strong>')
    .replace(/^## (.+)$/gm, '<strong class="h">$1</strong>')
    .replace(/^# (.+)$/gm, '<strong class="h">$1</strong>')
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|\s)`([^`]+)`/g, "$1<code>$2</code>")
    .replace(/^\s*[-*] (.+)$/gm, "<li>$1</li>");

  text = text.replace(/(<li>[\s\S]*?<\/li>)(?!\s*<li>)/g, (match) => `<ul>${match}</ul>`);

  const paragraphs = text
    .split(/\n{2,}/)
    .map((part) => {
      const trimmed = part.trim();
      if (!trimmed) return "";
      if (/^(<ul>|<pre|\u0000|<strong class="h">)/.test(trimmed)) return trimmed;
      return `<p>${trimmed.replace(/\n/g, "<br />")}</p>`;
    })
    .filter(Boolean)
    .join("");

  return paragraphs.replace(/\u0000(\d+)\u0000/g, (_, index) => blocks[Number(index)] ?? "");
}

export function formatBytes(bytes = 0) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const power = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / 1024 ** power).toFixed(power === 0 ? 0 : 1)} ${units[power]}`;
}

export function formatRelative(iso) {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return iso;
  const diff = Date.now() - then;
  const minutes = Math.round(diff / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

export function toast(message, kind = "info", timeout = 4200) {
  const host = document.getElementById("toast-host");
  if (!host) return;
  const node = document.createElement("div");
  node.className = `toast${kind === "error" ? " toast--error" : kind === "ok" ? " toast--ok" : ""}`;
  node.textContent = message;
  host.appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    setTimeout(() => node.remove(), 200);
  }, timeout);
}

export function emptyState({ title, body, action = "" }) {
  return `
    <div class="empty">
      <div class="empty__mark" aria-hidden="true">
        <svg viewBox="0 0 24 24"><path d="M4 7.5 12 3l8 4.5-8 4.5-8-4.5Z"/><path d="M4 12.5 12 17l8-4.5"/></svg>
      </div>
      <div class="empty__title">${escapeHtml(title)}</div>
      <p class="empty__body">${escapeHtml(body)}</p>
      ${action}
    </div>`;
}

export function downloadText(filename, text) {
  const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied to clipboard", "ok", 1800);
  } catch {
    toast("Clipboard is unavailable", "error");
  }
}

/** Native pickers only exist inside the Tauri shell. */
export function tauri() {
  return globalThis.__TAURI__ ?? null;
}

export async function pickFiles({ multiple = true, filters = [] } = {}) {
  const shell = tauri();
  if (!shell?.dialog?.open) return null;
  return shell.dialog.open({ multiple, directory: false, filters });
}

export async function pickDirectory() {
  const shell = tauri();
  if (!shell?.dialog?.open) return null;
  return shell.dialog.open({ directory: true, multiple: false });
}
