// Scan & Import: photo of printed text -> OCR -> editable Markdown -> shelf.

import { api } from "../api.js";
import { escapeHtml, pickFiles, tauri, toast } from "../ui.js";

export const meta = {
  title: "Scan & Import",
  subtitle: "Read photos of printed text into Markdown and file them",
};

const EXTENSIONS = ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"];

let host = null;
let unlisten = null;
let navigate = (target) => (location.hash = target);
let queue = [];
let selected = null;
let status = null;
let busy = false;

export async function render(container, ctx) {
  host = container;
  navigate = ctx?.navigate ?? navigate;
  queue = [];
  selected = null;

  status = await api.get("/ocr/status").catch(() => null);

  container.innerHTML = `
    <div class="scroll">
      <div class="stack" style="max-width: 980px; margin: 0 auto">
        <div class="split-2">
          <div class="stack">
            <div class="dropzone" id="dropzone">
              <div class="dropzone__title">Drop a receipt or a screenshot</div>
              <p class="lede" style="margin: 6px auto 14px">
                PNG, JPEG, WebP, BMP or TIFF up to ${25} MB. The text is read on this
                machine by a small bundled OCR model — no chat model required.
              </p>
              <div class="row" style="justify-content: center">
                <button class="btn btn--primary" id="pick">Choose images…</button>
              </div>
              <input type="file" id="file-input" accept="image/*" multiple hidden />
            </div>
            <div class="card card--flat">
              <p class="eyebrow">OCR engine</p>
              <div class="stack" style="gap: 6px" id="ocr-status">
                <div class="skeleton" style="width: 70%"></div>
              </div>
            </div>
          </div>

          <div class="card">
            <div class="card__head">
              <h2 class="h-card">Queue</h2>
              <span class="pill" id="queue-count">0</span>
            </div>
            <div id="queue-body"></div>
          </div>
        </div>

        <div class="card" id="editor-card" hidden>
          <div class="card__head">
            <div>
              <h2 class="h-card" id="editor-title">Draft</h2>
              <p class="field__hint" style="margin: 4px 0 0" id="editor-sub"></p>
            </div>
            <span class="pill" id="editor-confidence">—</span>
          </div>
          <div class="field">
            <label class="field__label" for="md-input">Markdown to file</label>
            <textarea class="textarea input--mono" id="md-input" rows="16" spellcheck="false"></textarea>
            <span class="field__hint">
              The extracted text is verbatim. Fix names, totals or line breaks before
              it is indexed; the image stays in the captures folder either way.
            </span>
          </div>
          <div class="row" style="margin-top: 12px">
            <button class="btn btn--primary" id="commit">Add to Knowledge Base</button>
            <button class="btn btn--ghost" id="discard">Discard</button>
            <span class="field__hint" id="commit-note"></span>
          </div>
        </div>

        <div class="card card--flat" id="empty-card">
          <p class="field__hint" style="margin: 0">
            Nothing scanned yet. A photographed page becomes one Markdown chunk set in
            the Knowledge Base, so Chat Studio can cite it like any other document.
          </p>
        </div>
      </div>
    </div>`;

  const zone = container.querySelector("#dropzone");
  const input = container.querySelector("#file-input");

  container.querySelector("#pick").addEventListener("click", async () => {
    const shell = tauri();
    if (shell?.dialog?.open) {
      const picked = await pickFiles({
        filters: [{ name: "Images", extensions: EXTENSIONS }],
      });
      const paths = picked ? (Array.isArray(picked) ? picked : [picked]) : [];
      if (paths.length) await addPaths(paths);
      return;
    }
    input.click();
  });

  input.addEventListener("change", async () => {
    await addFiles([...input.files]);
    input.value = "";
  });

  ["dragenter", "dragover"].forEach((name) =>
    zone.addEventListener(name, (event) => {
      event.preventDefault();
      zone.classList.add("dropzone--over");
    })
  );
  ["dragleave", "drop"].forEach((name) =>
    zone.addEventListener(name, () => zone.classList.remove("dropzone--over"))
  );
  zone.addEventListener("drop", async (event) => {
    event.preventDefault();
    const files = [...(event.dataTransfer?.files || [])];
    if (files.length) await addFiles(files);
  });

  const shell = tauri();
  if (shell?.event?.listen) {
    try {
      unlisten = await shell.event.listen("tauri://drag-drop", (event) => {
        const paths = event.payload?.paths || [];
        if (paths.length) addPaths(paths);
      });
    } catch {
      unlisten = null;
    }
  }

  container.querySelector("#commit").addEventListener("click", commit);
  container.querySelector("#discard").addEventListener("click", () => {
    if (!selected) return;
    queue = queue.filter((item) => item.capture_id !== selected.capture_id);
    selected = queue[0] ?? null;
    toast("Draft discarded — nothing was indexed", "info", 2200);
    paint();
  });

  paint();
  renderStatus();
  paintQueue();
  paintEditor();
}

function renderStatus() {
  const box = host?.querySelector("#ocr-status");
  if (!box) return;
  if (!status) {
    box.innerHTML = `<span class="field__hint">The engine did not answer; OCR is unavailable.</span>`;
    return;
  }
  const ready = status.available && status.enabled;
  box.innerHTML = `
    <div class="row row--between">
      <span class="muted">Engine</span>
      <span class="mono truncate" style="max-width:200px" title="${escapeHtml(status.engine)}">${escapeHtml(status.engine)}</span>
    </div>
    <div class="row row--between"><span class="muted">Models</span><span class="mono">${
      status.bundled ? "bundled" : "missing"
    }${status.seeded ? " · seeded" : ""}</span></div>
    <div class="row row--between"><span class="muted">Languages</span><span class="mono">${escapeHtml(
      (status.languages || []).join(", ")
    )}</span></div>
    <div class="row row--between"><span class="muted">Ready</span><span class="mono">${
      ready ? "yes" : "no"
    }</span></div>
    <p class="field__hint" style="margin: 6px 0 0">
      ${status.enabled ? "Runs locally in this app; no network, no model download." : "Disabled in Settings."}
    </p>`;
}

function paint() {
  const empty = host?.querySelector("#empty-card");
  if (empty) empty.hidden = queue.length > 0;
}

function paintQueue() {
  const box = host?.querySelector("#queue-body");
  if (!box) return;
  host.querySelector("#queue-count").textContent = String(queue.length);

  if (!queue.length) {
    box.innerHTML = `<p class="field__hint" style="margin:0">Drop an image to start.</p>`;
    return;
  }

  box.innerHTML = `<div class="list">${queue
    .map(
      (item) => `
      <div class="list__row" data-select="${item.capture_id}" role="button" tabindex="0">
        <img src="${item.thumbnail}" alt="" width="46" height="46"
          style="border-radius:8px; object-fit:cover; flex:none" />
        <div class="list__main">
          <span class="list__title" title="${escapeHtml(item.source_name)}">${escapeHtml(
        item.title || item.source_name
      )}</span>
          <span class="list__sub">${item.lines} lines · ${(item.elapsed_ms / 1000).toFixed(
        1
      )}s · ${item.width}×${item.height}</span>
        </div>
        <span class="pill ${
          item.confidence >= 0.8 ? "pill--accent" : ""
        }">${Math.round(item.confidence * 100)}%</span>
      </div>`
    )
    .join("")}</div>`;

  box.querySelectorAll("[data-select]").forEach((row) => {
    const pick = () => {
      selected = queue.find((item) => item.capture_id === row.dataset.select) ?? null;
      paintQueue();
      paintEditor();
    };
    row.addEventListener("click", pick);
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        pick();
      }
    });
  });
}

function paintEditor() {
  const card = host?.querySelector("#editor-card");
  const area = host?.querySelector("#md-input");
  if (!card || !area) return;
  if (!selected) {
    card.hidden = true;
    area.value = "";
    return;
  }
  card.hidden = false;
  host.querySelector("#editor-title").textContent = selected.source_name;
  host.querySelector("#editor-sub").textContent = selected.warnings?.length
    ? selected.warnings.join(" ")
    : `${selected.lines} lines read · ${(selected.elapsed_ms / 1000).toFixed(1)}s · saved to captures\\${selected.image_name}`;
  host.querySelector("#editor-confidence").textContent = `${Math.round(
    selected.confidence * 100
  )}% confidence`;
  host.querySelector("#commit-note").textContent = "";
  area.value = selected.markdown;
}

async function addFiles(files) {
  if (busy || !files.length) return;
  busy = true;
  try {
    for (const file of files) {
      const body = new FormData();
      body.append("file", file);
      await extract(body, file.name);
    }
  } finally {
    busy = false;
  }
}

async function addPaths(paths) {
  if (busy || !paths.length) return;
  busy = true;
  try {
    for (const path of paths) {
      await extract({ path }, String(path).split(/[\\/]/).pop() || "capture");
    }
  } finally {
    busy = false;
  }
}

async function extract(payload, label) {
  toast(`Reading ${label}…`, "info", 2400);
  try {
    const result =
      payload instanceof FormData
        ? await api.upload("/ocr/extract", payload)
        : await api.post("/ocr/extract", payload);
    result.title = result.markdown.match(/^# (.+)$/m)?.[1] ?? result.source_name;
    queue = [result, ...queue.filter((item) => item.capture_id !== result.capture_id)];
    selected = result;
    paint();
    paintQueue();
    paintEditor();
    if (result.warnings?.length) toast(result.warnings[0], "info", 6000);
  } catch (error) {
    toast(`${label}: ${error.message}`, "error", 9000);
  }
}

async function commit() {
  if (!selected || !host) return;
  const markdown = host.querySelector("#md-input").value;
  const note = host.querySelector("#commit-note");
  note.textContent = "Indexing…";
  try {
    const result = await api.post("/ocr/commit", {
      capture_id: selected.capture_id,
      markdown,
      confidence: selected.confidence,
    });
    queue = queue.filter((item) => item.capture_id !== selected.capture_id);
    selected = queue[0] ?? null;
    paint();
    paintQueue();
    paintEditor();
    toast(`Indexed ${result.chunks} chunk${result.chunks === 1 ? "" : "s"}`, "ok");
    window.dispatchEvent(new Event("localshelf:refresh-health"));
    navigate("#files");
  } catch (error) {
    note.textContent = "";
    toast(error.message, "error", 9000);
  }
}

export function unmount() {
  if (unlisten) unlisten();
  unlisten = null;
  host = null;
  queue = [];
  selected = null;
}
