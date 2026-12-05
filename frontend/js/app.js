// Shell controller: hash router, sidebar collapse, engine health, theme.

import { api } from "./api.js";
import { toast } from "./ui.js";
import * as chat from "./views/chat.js";
import * as files from "./views/files.js";
import * as capture from "./views/capture.js";
import * as tables from "./views/tables.js";
import * as history from "./views/history.js";
import * as models from "./views/models.js";
import * as settings from "./views/settings.js";

const VIEWS = { chat, files, capture, tables, history, models, settings };
const COLLAPSE_KEY = "localshelf.collapsed";
const THEME_KEY = "localshelf.theme";

const app = document.getElementById("app");
const root = document.getElementById("view-root");
const stageTitle = document.getElementById("stage-title");
const stageSub = document.getElementById("stage-sub");
const rootPill = document.getElementById("root-pill");
const statusDot = document.getElementById("status-dot");
const statusTitle = document.getElementById("status-title");
const statusDetail = document.getElementById("status-detail");
const offlineBanner = document.getElementById("offline-banner");

document.getElementById("offline-retry").addEventListener("click", () => refreshHealth());

let current = null;
let health = null;

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem(THEME_KEY, theme);
}

function applyCollapse(collapsed) {
  app.dataset.collapsed = String(collapsed);
  localStorage.setItem(COLLAPSE_KEY, String(collapsed));
}

document.getElementById("collapse-btn").addEventListener("click", () => {
  applyCollapse(app.dataset.collapsed !== "true");
});

document.getElementById("nav").addEventListener("click", (event) => {
  const item = event.target.closest("[data-view]");
  if (!item) return;
  const target = `#${item.dataset.view}`;
  if (location.hash === target) render();
  else location.hash = target;
});

applyCollapse(localStorage.getItem(COLLAPSE_KEY) === "true");
applyTheme(localStorage.getItem(THEME_KEY) || "dark");

function routeName() {
  const name = (location.hash || "#chat").replace(/^#\/?/, "").split("?")[0];
  return VIEWS[name] ? name : "chat";
}

async function render() {
  const name = routeName();
  current?.unmount?.();
  const view = VIEWS[name];
  current = view;

  document.querySelectorAll(".nav__item").forEach((item) => {
    const active = item.dataset.view === name;
    if (active) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });

  stageTitle.textContent = view.meta.title;
  stageSub.textContent = view.meta.subtitle;
  root.innerHTML = "";
  try {
    await view.render(root, { navigate: (target) => (location.hash = target) });
  } catch (error) {
    root.innerHTML = `<div class="scroll"><div class="card"><p class="muted">This view could not load: ${String(
      error.message || error
    )}</p></div></div>`;
  }
}

window.addEventListener("hashchange", render);

// ------------------------------------------------------------------ health pill
async function refreshHealth() {
  try {
    health = await api.waitForEngine(5000);
    statusDot.style.color = "var(--ok)";
    statusDot.classList.add("dot--live");
    statusTitle.textContent = "Offline ready";
    const engine = health.engine === "mock" ? "mock engine" : health.engine;
    const model = health.has_model ? health.model : "no model loaded";
    statusDetail.textContent = `${model} · ${engine}`;
    rootPill.textContent = health.root;
    rootPill.title = `Storage root: ${health.root}`;
    document.body.dataset.ready = "true";
    offlineBanner.hidden = true;
  } catch {
    statusDot.style.color = "var(--warn)";
    statusDot.classList.remove("dot--live");
    statusTitle.textContent = "Engine offline";
    statusDetail.textContent = "start it with START.cmd";
    // Only nag when the app never came up; a mid-session restart recovers on
    // its own and should not take over the screen.
    if (document.body.dataset.ready !== "true") offlineBanner.hidden = false;
  }
  return health;
}

window.addEventListener("beforeunload", () => current?.unmount?.());

refreshHealth();
setInterval(() => {
  if (!document.hidden) refreshHealth();
}, 10000);

// Views can announce config changes (e.g. new model, new root).
window.addEventListener("localshelf:refresh-health", refreshHealth);
window.addEventListener("localshelf:toast", (event) => toast(event.detail.message, event.detail.kind));

if (!location.hash) location.hash = "#chat";
render();
