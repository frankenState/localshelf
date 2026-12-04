// Settings: storage root, prompt engineering, chunking and theme.

import { api } from "../api.js";
import { escapeHtml, pickDirectory, tauri, toast } from "../ui.js";

export const meta = {
  title: "Settings",
  subtitle: "Storage root, chunking and studio appearance",
};

let host = null;

export async function render(container) {
  host = container;
  const settings = await api.get("/settings");
  const cfg = settings.config;

  container.innerHTML = `
    <div class="scroll">
      <div class="stack" style="max-width: 860px; margin: 0 auto">
        <div class="card">
          <div class="card__head">
            <div>
              <h2 class="h-card">Storage root</h2>
              <p class="field__hint" style="margin:4px 0 0">
                Every database, model and embedding cache lives here. Switching roots copies
                the existing data across before the pointer is updated.
              </p>
            </div>
          </div>
          <div class="field">
            <label class="field__label" for="root-input">Active root</label>
            <div class="row" style="gap:8px; flex-wrap:nowrap">
              <input class="input input--mono" id="root-input" value="${escapeHtml(settings.root)}" />
              <button class="btn" id="browse-root">Browse…</button>
            </div>
            <span class="field__hint" id="root-note">
              A small pointer file in <code>%LOCALAPPDATA%\\LocalShelf</code> remembers this path.
            </span>
          </div>
          <div class="row" style="margin-top:12px">
            <button class="btn btn--primary" id="apply-root">Switch root</button>
            <label class="row" style="gap:6px; font-size: var(--fs-xs); color: var(--ink-3)">
              <input type="checkbox" id="copy-data" checked /> copy existing data
            </label>
          </div>
          <div id="root-result" style="margin-top:10px"></div>
        </div>

        <div class="card">
          <div class="card__head">
            <h2 class="h-card">Answer behaviour</h2>
            <span class="pill">local only</span>
          </div>
          <div class="field">
            <label class="field__label" for="prompt-input">System prompt</label>
            <textarea class="textarea" id="prompt-input" rows="5">${escapeHtml(
              cfg.system_prompt
            )}</textarea>
            <span class="field__hint">Applied to document questions. Spreadsheet questions use a dedicated SQL prompt.</span>
          </div>
        </div>

        <div class="split-2">
          <div class="card">
            <div class="card__head"><h2 class="h-card">Chunking</h2></div>
            <div class="field">
              <div class="row row--between">
                <label class="field__label" for="chunk-size">Chunk size</label>
                <span class="mono" id="chunk-size-value">${cfg.chunk_size} chars</span>
              </div>
              <input class="range" id="chunk-size" type="range" min="400" max="4000" step="100" value="${cfg.chunk_size}" />
            </div>
            <div class="field" style="margin-top:12px">
              <div class="row row--between">
                <label class="field__label" for="chunk-overlap">Overlap</label>
                <span class="mono" id="chunk-overlap-value">${cfg.chunk_overlap} chars</span>
              </div>
              <input class="range" id="chunk-overlap" type="range" min="0" max="600" step="20" value="${cfg.chunk_overlap}" />
            </div>
            <p class="field__hint" style="margin:12px 0 0">Applies to files indexed after saving. Re-sync a file to apply.</p>
          </div>

          <div class="card">
            <div class="card__head"><h2 class="h-card">Appearance</h2></div>
            <div class="segmented" id="theme-picker">
              <button data-theme="dark" aria-pressed="${cfg.theme !== "light"}">Dark</button>
              <button data-theme="light" aria-pressed="${cfg.theme === "light"}">Light</button>
            </div>
            <p class="field__hint" style="margin:12px 0 0">
              Theme is stored locally in this window, not in the workspace database.
            </p>
          </div>
        </div>

        <div class="card">
          <div class="card__head">
            <h2 class="h-card">Scan &amp; Import</h2>
            <span class="pill">local OCR</span>
          </div>
          <div class="row" style="gap:8px">
            <input type="checkbox" id="ocr-enabled" ${cfg.ocr_enabled ? "checked" : ""} />
            <label class="field__label" for="ocr-enabled" style="margin:0">
              Read images in Scan &amp; Import
            </label>
          </div>
          <div class="split-2" style="margin-top:14px">
            <div class="field">
              <label class="field__label" for="ocr-language">Script</label>
              <select class="input" id="ocr-language">
                ${["en", "latin", "ch"]
                  .map(
                    (code) =>
                      `<option value="${code}" ${cfg.ocr_language === code ? "selected" : ""}>${
                        code === "en" ? "English" : code === "latin" ? "Latin script" : "Chinese"
                      }</option>`
                  )
                  .join("")}
              </select>
              <span class="field__hint">One bundled PP-OCRv6 small model covers these.</span>
            </div>
            <div class="field">
              <div class="row row--between">
                <label class="field__label" for="ocr-dimension">Max image edge</label>
                <span class="mono" id="ocr-dimension-value">${cfg.ocr_max_dimension} px</span>
              </div>
              <input class="range" id="ocr-dimension" type="range" min="800" max="3000" step="100" value="${cfg.ocr_max_dimension}" />
              <span class="field__hint">Larger reads small print; smaller is faster.</span>
            </div>
          </div>
          <div class="field" style="margin-top:12px">
            <div class="row row--between">
              <label class="field__label" for="ocr-confidence">Minimum line confidence</label>
              <span class="mono" id="ocr-confidence-value">${Number(cfg.ocr_min_confidence).toFixed(2)}</span>
            </div>
            <input class="range" id="ocr-confidence" type="range" min="0" max="0.9" step="0.05" value="${cfg.ocr_min_confidence}" />
            <span class="field__hint">Lines below this are left out of the draft. Nothing is indexed without your review.</span>
          </div>
          <div class="row" style="gap:8px; margin-top:12px">
            <input type="checkbox" id="ocr-structure" ${cfg.ocr_structure_with_llm ? "checked" : ""} />
            <label class="field__label" for="ocr-structure" style="margin:0">
              Add a line-items table when a model is loaded
            </label>
          </div>
        </div>

        <div class="card card--flat">
          <div class="card__head">
            <h2 class="h-card">Workspace files</h2>
            <span class="pill" id="root-pill-settings">${escapeHtml(settings.root)}</span>
          </div>
          <div class="stack" style="gap:6px" id="footprint">
            <div class="row row--between"><span class="muted mono">workspace.db</span><span class="field__hint">chat history, files, vectors</span></div>
            <div class="row row--between"><span class="muted mono">tables.duckdb</span><span class="field__hint">queryable tables</span></div>
            <div class="row row--between"><span class="muted mono">embedding_cache\\</span><span class="field__hint">ONNX weights, no C: cache</span></div>
            <div class="row row--between"><span class="muted mono">models\\</span><span class="field__hint">your .gguf files</span></div>
            <div class="row row--between"><span class="muted mono">captures\\</span><span class="field__hint">scanned images and their Markdown</span></div>
            <div class="row row--between"><span class="muted mono">ocr_cache\\</span><span class="field__hint">bundled OCR weights</span></div>
          </div>
        </div>

        <div class="row" style="justify-content: flex-end">
          <button class="btn btn--primary" id="save-settings">Save settings</button>
        </div>
      </div>
    </div>`;

  const rootInput = container.querySelector("#root-input");
  container.querySelector("#browse-root").addEventListener("click", async () => {
    const picked = await pickDirectory();
    if (!picked) {
      toast("Native picker is only available in the desktop app — type the path instead.");
      rootInput.focus();
      return;
    }
    rootInput.value = String(picked);
  });

  container.querySelector("#apply-root").addEventListener("click", async () => {
    const path = rootInput.value.trim();
    if (!path) return;
    const result = container.querySelector("#root-result");
    result.innerHTML = `<span class="field__hint">Copying workspace data…</span>`;
    try {
      const payload = await api.post("/settings/root", {
        path,
        copy_data: container.querySelector("#copy-data").checked,
      });
      if (payload.unchanged) {
        result.innerHTML = `<span class="text-ok">Already using this root.</span>`;
        return;
      }
      result.innerHTML = `<span class="text-ok">Now writing to <code>${escapeHtml(
        payload.storage_root
      )}</code>${payload.copied?.length ? ` · copied ${escapeHtml(payload.copied.join(", "))}` : ""}</span>`;
      container.querySelector("#root-pill-settings").textContent = payload.storage_root;
      window.dispatchEvent(new Event("localshelf:refresh-health"));
      toast("Storage root switched", "ok");
    } catch (error) {
      result.innerHTML = `<span class="text-danger">${escapeHtml(error.message)}</span>`;
    }
  });

  const chunkSize = container.querySelector("#chunk-size");
  const chunkOverlap = container.querySelector("#chunk-overlap");
  chunkSize.addEventListener("input", () => {
    container.querySelector("#chunk-size-value").textContent = `${chunkSize.value} chars`;
  });
  chunkOverlap.addEventListener("input", () => {
    container.querySelector("#chunk-overlap-value").textContent = `${chunkOverlap.value} chars`;
  });

  const ocrDimension = container.querySelector("#ocr-dimension");
  const ocrConfidence = container.querySelector("#ocr-confidence");
  ocrDimension.addEventListener("input", () => {
    container.querySelector("#ocr-dimension-value").textContent = `${ocrDimension.value} px`;
  });
  ocrConfidence.addEventListener("input", () => {
    container.querySelector("#ocr-confidence-value").textContent = Number(
      ocrConfidence.value
    ).toFixed(2);
  });

  container.querySelector("#theme-picker").addEventListener("click", (event) => {
    const button = event.target.closest("[data-theme]");
    if (!button) return;
    const theme = button.dataset.theme;
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("localshelf.theme", theme);
    container.querySelectorAll("#theme-picker button").forEach((node) => {
      node.setAttribute("aria-pressed", String(node === button));
    });
  });

  container.querySelector("#save-settings").addEventListener("click", async () => {
    try {
      await api.post("/settings", {
        patch: {
          system_prompt: container.querySelector("#prompt-input").value,
          chunk_size: Number(chunkSize.value),
          chunk_overlap: Number(chunkOverlap.value),
          ocr_enabled: container.querySelector("#ocr-enabled").checked,
          ocr_language: container.querySelector("#ocr-language").value,
          ocr_max_dimension: Number(ocrDimension.value),
          ocr_min_confidence: Number(ocrConfidence.value),
          ocr_structure_with_llm: container.querySelector("#ocr-structure").checked,
          theme: document.documentElement.dataset.theme || "dark",
        },
      });
      toast("Settings saved", "ok");
    } catch (error) {
      toast(error.message, "error");
    }
  });

  if (!tauri()) {
    container.querySelector("#browse-root").title = "Available in the desktop build";
  }
}

export function unmount() {
  host = null;
}
