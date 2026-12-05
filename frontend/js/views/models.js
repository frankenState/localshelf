// Models & Hardware: GGUF scanner/importer, one-click switching, CPU/RAM gauges.

import { api, watchStats } from "../api.js";
import { escapeHtml, pickFiles, toast } from "../ui.js";

export const meta = {
  title: "Models & Hardware",
  subtitle: "Local GGUF models, context tuning and live resource use",
};

let host = null;
let stopStats = null;

const SLIDERS = [
  { key: "n_ctx", label: "Context window", min: 1024, max: 8192, step: 512, unit: " tokens" },
  { key: "temperature", label: "Temperature", min: 0, max: 1.5, step: 0.05, unit: "" },
  { key: "top_k", label: "Retrieved chunks (top-k)", min: 1, max: 10, step: 1, unit: "" },
  { key: "max_tokens", label: "Max answer tokens", min: 128, max: 2048, step: 64, unit: "" },
];

export async function render(container) {
  host = container;
  container.innerHTML = `
    <div class="scroll">
      <div class="stack" style="max-width: 1100px; margin: 0 auto">
        <div class="split-2">
          <div class="stack">
            <div class="card">
              <div class="card__head">
                <div>
                  <h2 class="h-card">Installed models</h2>
                  <p class="field__hint" style="margin:4px 0 0" id="models-dir">Scanning…</p>
                </div>
                <div class="row">
                  <button class="btn btn--ghost btn--sm" id="rescan">Rescan</button>
                  <button class="btn btn--primary btn--sm" id="import">Import .gguf</button>
                </div>
              </div>
              <div id="model-list"><div class="skeleton" style="height:56px"></div></div>
              <div class="card card--inset" id="import-card" hidden style="margin-top: 12px">
                <div class="field">
                  <label class="field__label" for="model-path">Path to a .gguf file</label>
                  <input class="input input--mono" id="model-path"
                    placeholder="D:\\models\\qwen2.5-3b-instruct-q4_k_m.gguf" />
                  <span class="field__hint">
                    Link keeps the file where it is; copy puts a duplicate in the models folder.
                  </span>
                </div>
                <div class="row" style="margin-top: 10px">
                  <button class="btn btn--primary btn--sm" id="import-link">Link</button>
                  <button class="btn btn--sm" id="import-copy">Copy in</button>
                  <button class="btn btn--ghost btn--sm" id="import-cancel">Cancel</button>
                </div>
              </div>
            </div>

            <div class="card">
              <div class="card__head">
                <h2 class="h-card">Inference settings</h2>
                <span class="pill" id="engine-pill">—</span>
              </div>
              <div class="stack" style="gap: 14px">
                ${SLIDERS.map(
                  (slider) => `
                  <div class="field">
                    <div class="row row--between">
                      <label class="field__label" for="slider-${slider.key}">${slider.label}</label>
                      <span class="mono" id="value-${slider.key}">—</span>
                    </div>
                    <input class="range" type="range" id="slider-${slider.key}"
                      min="${slider.min}" max="${slider.max}" step="${slider.step}" value="${slider.min}" />
                  </div>`
                ).join("")}
              </div>
              <div class="row" style="margin-top: 14px">
                <button class="btn btn--primary btn--sm" id="save-sliders">Save</button>
                <span class="field__hint">Loaded models keep their context until reloaded.</span>
              </div>
            </div>
          </div>

          <div class="stack">
            <div class="card card--flat">
              <p class="eyebrow">Live resources</p>
              <div class="stack" style="gap: 14px">
                <div class="gauge">
                  <div class="gauge__row"><span>CPU</span><span class="gauge__value" id="cpu-value">—</span></div>
                  <div class="meter"><div class="meter__fill" id="cpu-bar" style="width:0%"></div></div>
                </div>
                <div class="gauge">
                  <div class="gauge__row"><span>System RAM</span><span class="gauge__value" id="ram-value">—</span></div>
                  <div class="meter"><div class="meter__fill" id="ram-bar" style="width:0%"></div></div>
                </div>
                <div class="gauge">
                  <div class="gauge__row"><span>Engine process</span><span class="gauge__value" id="app-ram">—</span></div>
                  <div class="meter"><div class="meter__fill" id="app-bar" style="width:0%"></div></div>
                </div>
              </div>
              <p class="field__hint" style="margin: 14px 0 0">
                Target budget: model + engine under 6–7 GB on a 16 GB machine.
              </p>
            </div>

            <div class="card">
              <p class="eyebrow">Engine</p>
              <div class="stack" style="gap:10px">
                <div class="row row--between"><span class="muted">Backend</span><span class="mono" id="engine-name">—</span></div>
                <div class="row row--between"><span class="muted">Active model</span><span class="mono truncate" style="max-width:170px" id="engine-model">—</span></div>
                <div class="row row--between"><span class="muted">Ollama fallback</span><span class="mono" id="engine-ollama">—</span></div>
              </div>
              <div class="row" style="margin-top: 14px">
                <button class="btn btn--sm" id="unload">Unload &amp; free RAM</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>`;

  const importCard = container.querySelector("#import-card");
  container.querySelector("#import").addEventListener("click", async () => {
    const picked = await pickFiles({
      multiple: false,
      filters: [{ name: "GGUF model", extensions: ["gguf"] }],
    });
    if (!picked) {
      importCard.hidden = false;
      container.querySelector("#model-path").focus();
      toast("Native picker is only available in the desktop app — paste a path instead.");
      return;
    }
    container.querySelector("#model-path").value = Array.isArray(picked) ? picked[0] : picked;
    await doImport("link");
  });
  container.querySelector("#import-cancel").addEventListener("click", () => (importCard.hidden = true));
  container.querySelector("#import-link").addEventListener("click", () => doImport("link"));
  container.querySelector("#import-copy").addEventListener("click", () => doImport("copy"));
  container.querySelector("#rescan").addEventListener("click", load);
  container.querySelector("#unload").addEventListener("click", async () => {
    try {
      await api.post("/models/unload", {});
      toast("Model unloaded, memory released", "ok");
      await load();
      window.dispatchEvent(new Event("localshelf:refresh-health"));
    } catch (error) {
      toast(error.message, "error");
    }
  });
  container.querySelector("#save-sliders").addEventListener("click", saveSliders);
  SLIDERS.forEach((slider) => {
    container.querySelector(`#slider-${slider.key}`).addEventListener("input", (event) => {
      container.querySelector(`#value-${slider.key}`).textContent = event.target.value + slider.unit;
    });
  });

  await load();
  startStats();
}

async function doImport(mode) {
  const path = host?.querySelector("#model-path")?.value.trim();
  if (!path) {
    toast("Enter the path to a .gguf file", "error");
    return;
  }
  try {
    const payload = await api.post("/models/import", { path, mode });
    toast(mode === "copy" ? "Model copied into the shelf" : "Model linked in place", "ok");
    host.querySelector("#import-card").hidden = true;
    await load();
    // Adding a model should leave chat ready, not one click short of it.
    await loadModel(payload.path, { afterImport: true });
  } catch (error) {
    toast(error.message, "error", 8000);
  }
}

async function load() {
  const payload = await api.get("/models");
  if (!host) return;
  host.querySelector("#models-dir").textContent = payload.models_dir;
  host.querySelector("#engine-pill").textContent = payload.status.engine;
  host.querySelector("#engine-name").textContent = payload.status.engine;
  host.querySelector("#engine-model").textContent = payload.status.model;
  host.querySelector("#engine-ollama").textContent = payload.status.ollama_available
    ? "available"
    : "not detected";

  SLIDERS.forEach((slider) => {
    const value = payload.config[slider.key];
    const input = host.querySelector(`#slider-${slider.key}`);
    if (input && document.activeElement !== input) {
      input.value = value;
      host.querySelector(`#value-${slider.key}`).textContent = value + slider.unit;
    }
  });

  const list = host.querySelector("#model-list");
  if (!payload.models.length) {
    list.innerHTML = `
      <div class="card card--inset">
        <p class="field__hint" style="margin:0">
          No .gguf files found in <code>${escapeHtml(payload.models_dir)}</code>
          or the storage root. Import one — a 3B Q4_K_M model (Qwen 2.5 or Llama 3.2)
          fits this machine's budget.
        </p>
      </div>`;
    return;
  }

  list.innerHTML = `<div class="list">${payload.models
    .map(
      (model) => `
      <div class="list__row">
        <span class="dot" style="color:${model.active ? "var(--ok)" : "var(--ink-4)"}"></span>
        <div class="list__main">
          <span class="list__title" title="${escapeHtml(model.path)}">${escapeHtml(model.name)}</span>
          <span class="list__sub">${model.size_gb} GB on disk · ~${model.est_ram_gb} GB RAM · ${model.location}</span>
        </div>
        ${
          model.active && payload.status.loaded
            ? `<span class="pill pill--ok">loaded</span>`
            : `<button class="btn btn--sm" data-load="${escapeHtml(model.path)}">Load</button>`
        }
      </div>`
    )
    .join("")}</div>`;

  list.querySelectorAll("[data-load]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      button.textContent = "Loading…";
      const loaded = await loadModel(button.dataset.load);
      if (!loaded && button.isConnected) {
        button.disabled = false;
        button.textContent = "Load";
      }
    });
  });
}

async function loadModel(path, { afterImport = false } = {}) {
  const name = path.split(/[\\/]/).pop() || path;
  if (afterImport) {
    toast(`${name} added - loading into RAM, this can take a minute for a big model…`, "ok", 15000);
  }
  try {
    await api.post("/models/load", { path });
    toast(`${name} loaded - chat is ready`, "ok");
    await load();
    window.dispatchEvent(new Event("localshelf:refresh-health"));
    return true;
  } catch (error) {
    toast(
      afterImport ? `${name} was added, but loading failed: ${error.message}` : error.message,
      "error",
      12000
    );
    return false;
  }
}

async function saveSliders() {
  if (!host) return;
  const patch = {};
  SLIDERS.forEach((slider) => {
    const value = Number(host.querySelector(`#slider-${slider.key}`).value);
    patch[slider.key] = slider.key === "temperature" ? value : Math.round(value);
  });
  try {
    await api.post("/settings", { patch });
    toast("Inference settings saved", "ok");
    window.dispatchEvent(new Event("localshelf:refresh-health"));
  } catch (error) {
    toast(error.message, "error");
  }
}

function startStats() {
  stopStats?.();
  stopStats = watchStats((stats) => {
    if (!host) return;
    const cpu = Math.round(stats.cpu_percent);
    host.querySelector("#cpu-value").textContent = `${cpu}%`;
    const cpuBar = host.querySelector("#cpu-bar");
    cpuBar.style.width = `${Math.min(cpu, 100)}%`;
    cpuBar.dataset.level = cpu > 85 ? "danger" : cpu > 60 ? "warn" : "";

    const ramPct = Math.round((stats.ram_used_gb / stats.ram_total_gb) * 100);
    host.querySelector("#ram-value").textContent = `${stats.ram_used_gb} / ${stats.ram_total_gb} GB`;
    const ramBar = host.querySelector("#ram-bar");
    ramBar.style.width = `${ramPct}%`;
    ramBar.dataset.level = ramPct > 88 ? "danger" : ramPct > 70 ? "warn" : "";

    const appGb = stats.app_ram_mb / 1024;
    host.querySelector("#app-ram").textContent = `${Math.round(stats.app_ram_mb)} MB`;
    const appBar = host.querySelector("#app-bar");
    appBar.style.width = `${Math.min((appGb / 7) * 100, 100)}%`;
    appBar.dataset.level = appGb > 6 ? "warn" : "";
  });
}

export function unmount() {
  stopStats?.();
  stopStats = null;
  host = null;
}
