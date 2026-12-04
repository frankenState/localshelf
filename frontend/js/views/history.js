// Chat History: resume, export and prune local sessions.

import { api } from "../api.js";
import { downloadText, escapeHtml, formatRelative, toast } from "../ui.js";

export const meta = {
  title: "Chat History",
  subtitle: "Every conversation stays in your local database",
};

let host = null;

export async function render(container) {
  host = container;
  container.innerHTML = `
    <div class="scroll">
      <div class="stack" style="max-width: 860px; margin: 0 auto">
        <div class="card__head" style="margin:0">
          <div>
            <h2 class="h-section">Sessions</h2>
            <p class="lede">Stored in <code>workspace.db</code> inside your storage root. Nothing syncs anywhere.</p>
          </div>
          <div class="row">
            <button class="btn" id="refresh">Refresh</button>
            <a class="btn btn--primary" href="#chat">New session</a>
          </div>
        </div>
        <div id="session-list"><div class="skeleton" style="height: 56px"></div></div>
      </div>
    </div>`;

  container.querySelector("#refresh").addEventListener("click", load);
  await load();
}

async function load() {
  const list = host?.querySelector("#session-list");
  if (!list) return;
  try {
    const payload = await api.get("/sessions");
    if (!payload.sessions.length) {
      list.innerHTML = `
        <div class="card card--flat">
          <p class="field__hint" style="margin:0">
            No conversations yet. Start one in Chat Studio and it will appear here.
          </p>
        </div>`;
      return;
    }
    list.innerHTML = `<div class="list">${payload.sessions
      .map(
        (session) => `
        <div class="list__row">
          <div class="list__main">
            <span class="list__title">${escapeHtml(session.title)}</span>
            <span class="list__sub">${session.messages} message(s) · updated ${formatRelative(
          session.updated_at
        )}</span>
          </div>
          <a class="btn btn--sm" href="#chat?session=${session.id}">Resume</a>
          <button class="btn btn--ghost btn--sm" data-export="${session.id}">Export</button>
          <button class="btn btn--ghost btn--sm" data-delete="${session.id}">Delete</button>
        </div>`
      )
      .join("")}</div>`;

    list.querySelectorAll("[data-export]").forEach((button) => {
      button.addEventListener("click", async () => {
        try {
          const payload = await api.get(`/sessions/${button.dataset.export}/export`);
          downloadText(`localshelf-session-${button.dataset.export.slice(0, 8)}.md`, payload.markdown);
          toast("Markdown exported", "ok");
        } catch (error) {
          toast(error.message, "error");
        }
      });
    });

    list.querySelectorAll("[data-delete]").forEach((button) => {
      button.addEventListener("click", async () => {
        try {
          await api.del(`/sessions/${button.dataset.delete}`);
          toast("Session deleted", "ok");
          await load();
        } catch (error) {
          toast(error.message, "error");
        }
      });
    });
  } catch (error) {
    list.innerHTML = `<div class="card card--flat"><p class="text-danger">${escapeHtml(
      error.message
    )}</p></div>`;
  }
}

export function unmount() {
  host = null;
}
