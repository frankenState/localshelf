// Knowledge Base: index, re-sync and remove local files.

import { api } from "../api.js";
import {
  escapeHtml,
  formatBytes,
  formatRelative,
  pickFiles,
  tauri,
  toast,
} from "../ui.js";

export const meta = {
  title: "Knowledge Base",
  subtitle: "Index documents and spreadsheets from this machine",
};

let host = null;
let unlisten = null;

export async function render(container) {
  host = container;
  container.innerHTML = `
    <div class="scroll">
      <div class="stack" style="max-width: 940px; margin: 0 auto">
        <div class="split-2">
          <div class="stack">
            <div class="dropzone" id="dropzone">
              <div class="dropzone__title">Drop files here</div>
              <p class="lede" style="margin: 6px auto 14px">
                PDF, Markdown, CSV and Excel workbooks. Multi-sheet workbooks are
                registered as one table per sheet.
              </p>
              <div class="row" style="justify-content: center">
                <button class="btn btn--primary" id="add-files">Add files…</button>
                <button class="btn" id="add-path">Add by path</button>
              </div>
            </div>
            <div class="card" id="path-card" hidden>
              <div class="field">
                <label class="field__label" for="path-input">Absolute file path</label>
                <input class="input input--mono" id="path-input"
                  placeholder="C:\\Users\\you\\Documents\\report.pdf" />
                <span class="field__hint">The engine reads files by path; nothing leaves this machine.</span>
              </div>
              <div class="row" style="margin-top: 12px">
                <button class="btn btn--primary" id="path-submit">Index path</button>
                <button class="btn btn--ghost" id="path-cancel">Cancel</button>
              </div>
            </div>
          </div>
          <div class="card card--flat">
            <p class="eyebrow">Index status</p>
            <div class="stack" style="gap: 10px" id="stats">
              <div class="skeleton" style="width: 60%"></div>
              <div class="skeleton" style="width: 80%"></div>
              <div class="skeleton" style="width: 45%"></div>
            </div>
          </div>
        </div>

        <div>
          <div class="card__head">
            <h2 class="h-card">Indexed sources</h2>
            <button class="btn btn--ghost btn--sm" id="refresh">Refresh</button>
          </div>
          <div id="file-list"><div class="skeleton" style="height: 44px"></div></div>
        </div>
      </div>
    </div>`;

  container.querySelector("#add-files").addEventListener("click", async () => {
    const picked = await pickFiles({
      filters: [{ name: "Documents", extensions: ["pdf", "md", "markdown", "txt", "csv", "xlsx", "xlsm"] }],
    });
    if (!picked) {
      container.querySelector("#path-card").hidden = false;
      container.querySelector("#path-input").focus();
      toast("Native picker is only available in the desktop app — paste a path instead.");
      return;
    }
    await ingest(Array.isArray(picked) ? picked : [picked]);
  });

  const pathCard = container.querySelector("#path-card");
  container.querySelector("#add-path").addEventListener("click", () => {
    pathCard.hidden = !pathCard.hidden;
    if (!pathCard.hidden) container.querySelector("#path-input").focus();
  });
  container.querySelector("#path-cancel").addEventListener("click", () => (pathCard.hidden = true));
  const submitPath = async () => {
    const value = container.querySelector("#path-input").value.trim();
    if (!value) return;
    await ingest([value]);
    container.querySelector("#path-input").value = "";
  };
  container.querySelector("#path-submit").addEventListener("click", submitPath);
  container.querySelector("#path-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter") submitPath();
  });

  container.querySelector("#refresh").addEventListener("click", () => refresh());

  const zone = container.querySelector("#dropzone");
  ["dragenter", "dragover"].forEach((name) =>
    zone.addEventListener(name, (event) => {
      event.preventDefault();
      zone.classList.add("dropzone--over");
    })
  );
  ["dragleave", "drop"].forEach((name) =>
    zone.addEventListener(name, () => zone.classList.remove("dropzone--over"))
  );
  zone.addEventListener("drop", (event) => event.preventDefault());

  const shell = tauri();
  if (shell?.event?.listen) {
    try {
      unlisten = await shell.event.listen("tauri://drag-drop", (event) => {
        const paths = event.payload?.paths || [];
        if (paths.length) ingest(paths);
      });
    } catch {
      unlisten = null;
    }
  }

  await refresh();
}

async function refresh() {
  const [files, stats] = await Promise.all([
    api.get("/files"),
    api.get("/system/stats"),
  ]);
  if (!host) return;

  const docs = files.files.filter((f) => f.kind === "document");
  const tables = files.files.filter((f) => f.kind === "table");
  host.querySelector("#stats").innerHTML = `
    <div class="row row--between"><span class="muted">Documents</span><span class="mono">${docs.length}</span></div>
    <div class="row row--between"><span class="muted">Tables</span><span class="mono">${tables.length}</span></div>
    <div class="row row--between"><span class="muted">Vector chunks</span><span class="mono">${stats.rag.chunks}</span></div>
    <div class="row row--between"><span class="muted">Storage root</span><span class="mono truncate" style="max-width:160px" title="${escapeHtml(stats.root)}">${escapeHtml(stats.root)}</span></div>`;

  const list = host.querySelector("#file-list");
  if (!files.files.length) {
    list.innerHTML = `
      <div class="card card--flat">
        <p class="field__hint" style="margin:0">
          Nothing indexed yet. Add a PDF or a workbook to start building the shelf.
        </p>
      </div>`;
    return;
  }

  list.innerHTML = `<div class="list">${files.files
    .map(
      (file) => `
      <div class="list__row">
        <span class="pill ${file.kind === "table" ? "pill--accent" : ""}">${
        file.kind === "table" ? "table" : "doc"
      }</span>
        <div class="list__main">
          <span class="list__title" title="${escapeHtml(file.path)}">${escapeHtml(file.name)}</span>
          <span class="list__sub">
            ${file.kind === "table" ? `${file.units} rows` : `${file.units} chunks`}
            · ${formatBytes(file.size)} · ${formatRelative(file.added_at)}
            ${file.meta?.length ? `· ${file.meta.length} sheet(s)` : ""}
          </span>
        </div>
        <button class="btn btn--ghost btn--sm" data-resync="${file.id}" data-path="${escapeHtml(file.path)}">Re-sync</button>
        <button class="btn btn--ghost btn--sm" data-remove="${file.id}">Remove</button>
      </div>`
    )
    .join("")}</div>`;

  list.querySelectorAll("[data-remove]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await api.del(`/files/${button.dataset.remove}`);
        toast("Removed from the shelf", "ok");
        await refresh();
      } catch (error) {
        toast(error.message, "error");
      }
    });
  });
  list.querySelectorAll("[data-resync]").forEach((button) => {
    button.addEventListener("click", () => ingest([button.dataset.path]));
  });
}

async function ingest(paths) {
  if (!paths.length) return;
  toast(`Indexing ${paths.length} file${paths.length > 1 ? "s" : ""}…`, "info", 2200);
  try {
    const payload = await api.post("/ingest", { paths });
    const failed = payload.results.filter((r) => !r.ok);
    const ok = payload.results.length - failed.length;
    if (ok) toast(`Indexed ${ok} file${ok > 1 ? "s" : ""}`, "ok");
    failed.forEach((entry) => toast(`${entry.path}: ${entry.error}`, "error", 9000));
    await refresh();
  } catch (error) {
    toast(error.message, "error", 8000);
  }
}

export function unmount() {
  if (unlisten) unlisten();
  unlisten = null;
  host = null;
}
