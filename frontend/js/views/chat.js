// Chat Studio: streaming thread, source citations and SQL inspector drawer.

import { api } from "../api.js";
import { escapeHtml, formatRelative, renderMarkdown, toast } from "../ui.js";

export const meta = {
  title: "Chat Studio",
  subtitle: "Grounded answers from your local files",
};

const state = {
  sessionId: null,
  messages: [],
  sources: [],
  sql: null,
  inspector: false,
  streaming: false,
  mode: "auto",
  health: null,
};

let host = null;
let destroyed = false;

function tableHtml(columns, rows) {
  if (!columns?.length) return "";
  const head = columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
  const body = rows
    .map(
      (row) =>
        `<tr>${row
          .map((cell) => `<td>${cell === null ? "—" : escapeHtml(String(cell))}</td>`)
          .join("")}</tr>`
    )
    .join("");
  return `<div class="table-wrap"><table class="data"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function messageHtml(message) {
  const isUser = message.role === "user";
  return `
    <article class="msg${isUser ? " msg--user" : ""}">
      <div class="msg__head">
        <span>${isUser ? "You" : "LocalShelf"}</span>
        <span>·</span>
        <span>${formatRelative(message.created_at)}</span>
        ${message.meta?.route ? `<span class="pill">${escapeHtml(message.meta.route)}</span>` : ""}
      </div>
      <div class="msg__bubble">${renderMarkdown(message.content || "")}</div>
    </article>`;
}

function emptyHtml() {
  if (state.health && !state.health.has_model && state.health.engine !== "mock") {
    return `
      <div class="empty">
        <div class="empty__mark" aria-hidden="true">
          <svg viewBox="0 0 24 24"><rect x="6.5" y="6.5" width="11" height="11" rx="2"/><path d="M10 3v3.5M14 3v3.5M10 17.5V21M14 17.5V21M3 10h3.5M3 14h3.5M17.5 10H21M17.5 14H21"/></svg>
        </div>
        <div class="empty__title">No model selected yet</div>
        <p class="empty__body">
          Chat needs a local <code>.gguf</code> model. Open
          <strong>Models &amp; Hardware</strong> to import one, or point LocalShelf at
          a running Ollama instance. File ingestion and table inspection work right now.
        </p>
        <a class="btn btn--primary" href="#models">Open Models &amp; Hardware</a>
      </div>`;
  }
  return `
    <div class="empty">
      <div class="empty__mark" aria-hidden="true">
        <svg viewBox="0 0 24 24"><path d="M21 12a8 8 0 0 1-8 8H7l-4 3v-6.5A8 8 0 0 1 11 4h2a8 8 0 0 1 8 8Z"/><path d="M8.5 11h7M8.5 14.5h4"/></svg>
      </div>
      <div class="empty__title">Ask your shelf</div>
      <p class="empty__body">
        Document questions are answered from retrieved passages with page-level
        citations. Spreadsheet questions are turned into a read-only SQL query you
        can inspect before the answer is summarised.
      </p>
    </div>`;
}

function paintThread(live = false) {
  const inner = host?.querySelector("#thread-inner");
  if (!inner) return;
  if (!state.messages.length && !live) {
    inner.innerHTML = emptyHtml();
    return;
  }
  inner.innerHTML =
    state.messages.map(messageHtml).join("") +
    (live
      ? `<article class="msg">
           <div class="msg__head"><span>LocalShelf</span><span>·</span><span>streaming</span></div>
           <div class="msg__bubble" id="live-bubble"><span class="caret"></span></div>
         </article>`
      : "");
  scrollThread();
}

function scrollThread() {
  const thread = host?.querySelector("#thread");
  if (thread) thread.scrollTop = thread.scrollHeight;
}

function sourceCards() {
  if (!state.sources.length) {
    return `<p class="field__hint">No citations yet. Ask a question about your documents.</p>`;
  }
  return state.sources
    .map(
      (source) => `
      <div class="source-card">
        <div class="source-card__head">
          <span class="source-card__name" title="${escapeHtml(source.file)}">
            [${source.index}] ${escapeHtml(source.file)}${source.page ? ` · p.${source.page}` : ""}
          </span>
          <span class="pill">${source.score}</span>
        </div>
        <p class="source-card__text">${escapeHtml(source.preview)}</p>
      </div>`
    )
    .join("");
}

function sqlCard() {
  if (!state.sql) return "";
  return `
    <div class="source-card">
      <div class="source-card__head">
        <span class="source-card__name">Executed SQL</span>
        <button class="btn btn--ghost btn--sm" data-copy-sql>Copy</button>
      </div>
      <pre class="mono" style="margin:0;overflow:auto"><code>${escapeHtml(state.sql.sql)}</code></pre>
    </div>
    ${tableHtml(state.sql.columns, state.sql.rows)}`;
}

function paintInspector() {
  const chat = host?.querySelector(".chat");
  if (chat) chat.dataset.inspector = state.inspector ? "open" : "closed";
  const body = host?.querySelector("#inspector-body");
  if (!body) return;
  const hasSql = Boolean(state.sql);
  body.innerHTML = `
    <p class="eyebrow">${hasSql ? "Query trace" : "Retrieved context"}</p>
    ${sqlCard()}
    ${hasSql ? '<p class="eyebrow" style="margin-top:12px">Sources</p>' : ""}
    ${sourceCards()}`;
  body.querySelector("[data-copy-sql]")?.addEventListener("click", () => {
    navigator.clipboard?.writeText(state.sql.sql);
    toast("SQL copied", "ok", 1600);
  });
}

function updateSendState() {
  const button = host?.querySelector("#send-btn");
  if (!button) return;
  button.disabled = state.streaming;
  button.textContent = state.streaming ? "Streaming…" : "Send";
}

async function loadSession(id) {
  const payload = await api.get(`/sessions/${id}`);
  state.sessionId = payload.id;
  state.messages = payload.messages;
  const last = [...payload.messages].reverse().find((m) => m.meta?.sources);
  state.sources = last?.meta?.sources || [];
  const lastSql = [...payload.messages].reverse().find((m) => m.meta?.sql);
  state.sql = lastSql ? { sql: lastSql.meta.sql, columns: [], rows: [] } : null;
}

export async function render(container) {
  host = container;
  destroyed = false;

  const params = new URLSearchParams(location.hash.split("?")[1] || "");
  const requested = params.get("session");
  if (requested && requested !== state.sessionId) {
    try {
      await loadSession(requested);
    } catch (error) {
      toast(error.message, "error");
    }
  }
  if (!requested) {
    state.sessionId = null;
    state.messages = [];
    state.sources = [];
    state.sql = null;
  }

  container.innerHTML = `
    <div class="chat" data-inspector="${state.inspector ? "open" : "closed"}">
      <div class="chat__main">
        <div class="thread" id="thread"><div class="thread__inner" id="thread-inner"></div></div>
        <div class="composer">
          <div class="composer__inner">
            <div class="composer__box">
              <textarea class="composer__input" id="composer-input" rows="1"
                placeholder="Ask across your documents and tables…"></textarea>
              <button class="btn btn--primary" id="send-btn">Send</button>
            </div>
            <div class="composer__meta">
              <div class="segmented" id="mode-picker">
                ${[
                  ["auto", "Auto"],
                  ["documents", "Documents"],
                  ["tables", "Tables"],
                ]
                  .map(
                    ([value, label]) =>
                      `<button data-mode="${value}" aria-pressed="${state.mode === value}">${label}</button>`
                  )
                  .join("")}
              </div>
              <span class="spacer"></span>
              <span>Enter sends · Shift+Enter for a new line</span>
              <button class="btn btn--ghost btn--sm" id="toggle-inspector">
                ${state.inspector ? "Hide inspector" : "Inspector"}
              </button>
            </div>
          </div>
        </div>
      </div>
      <aside class="inspector">
        <div class="inspector__head">
          <span class="eyebrow" style="margin:0">Inspector</span>
          <div class="row" style="gap:4px">
            <button class="btn btn--ghost btn--sm" id="new-session">New</button>
            <button class="btn btn--ghost btn--sm" id="close-inspector" title="Close">✕</button>
          </div>
        </div>
        <div class="inspector__body" id="inspector-body"></div>
      </aside>
    </div>`;

  paintThread(false);
  paintInspector();
  updateSendState();

  const input = container.querySelector("#composer-input");
  const grow = () => {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  };
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send();
    }
  });
  container.querySelector("#send-btn").addEventListener("click", send);
  container.querySelector("#toggle-inspector").addEventListener("click", () => {
    state.inspector = !state.inspector;
    paintInspector();
    container.querySelector("#toggle-inspector").textContent = state.inspector
      ? "Hide inspector"
      : "Inspector";
  });
  container.querySelector("#close-inspector").addEventListener("click", () => {
    state.inspector = false;
    paintInspector();
    container.querySelector("#toggle-inspector").textContent = "Inspector";
  });
  container.querySelector("#new-session").addEventListener("click", () => {
    state.sessionId = null;
    state.messages = [];
    state.sources = [];
    state.sql = null;
    paintThread(false);
    paintInspector();
    input.focus();
  });
  container.querySelector("#mode-picker").addEventListener("click", (event) => {
    const button = event.target.closest("[data-mode]");
    if (!button) return;
    state.mode = button.dataset.mode;
    container.querySelectorAll("#mode-picker button").forEach((node) => {
      node.setAttribute("aria-pressed", String(node === button));
    });
  });

  api
    .get("/system/health")
    .then((health) => {
      state.health = health;
      if (!state.messages.length) paintThread(false);
    })
    .catch(() => {});

  input.focus();
}

async function send() {
  if (destroyed || state.streaming || !host) return;
  const input = host.querySelector("#composer-input");
  const text = input.value.trim();
  if (!text) return;

  input.value = "";
  input.style.height = "auto";
  state.messages.push({ role: "user", content: text, created_at: new Date().toISOString() });
  state.sources = [];
  state.sql = null;
  paintThread(true);
  paintInspector();
  state.streaming = true;
  updateSendState();

  let answer = "";
  const bubble = host.querySelector("#live-bubble");
  let frame = 0;
  const flush = () => {
    frame = 0;
    if (!bubble || destroyed) return;
    bubble.innerHTML = `${renderMarkdown(answer)}<span class="caret"></span>`;
    scrollThread();
  };
  const schedule = () => {
    if (!frame) frame = requestAnimationFrame(flush);
  };

  try {
    await api.chat(
      { message: text, session_id: state.sessionId, mode: state.mode },
      {
        meta: (payload) => {
          state.sessionId = payload.session_id;
        },
        token: (payload) => {
          answer += payload.text;
          schedule();
        },
        sources: (payload) => {
          state.sources = payload;
          paintInspector();
        },
        sql: (payload) => {
          state.sql = payload;
          state.inspector = true;
          paintInspector();
        },
        done: (payload) => {
          state.sessionId = payload.session_id;
        },
        error: (payload) => {
          toast(payload.error, "error", 9000);
          answer += `${answer ? "\n\n" : ""}> ${payload.error}`;
          schedule();
        },
      }
    );
  } catch (error) {
    toast(error.message, "error", 9000);
    answer += `${answer ? "\n\n" : ""}> ${error.message}`;
  }

  state.streaming = false;
  if (destroyed) return;
  state.messages.push({
    role: "assistant",
    content: answer,
    created_at: new Date().toISOString(),
    meta: { sources: state.sources, sql: state.sql?.sql, route: state.sql ? "tables" : "documents" },
  });
  paintThread(false);
  paintInspector();
  updateSendState();
  input.focus();
}

export function unmount() {
  destroyed = true;
}
