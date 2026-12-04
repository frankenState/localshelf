// FastAPI client + SSE reader. The engine port is discovered once from the
// Tauri shell (or an override) and cached for the session.

let basePromise = null;
let idleTimer = null;

export function apiBase() {
  if (basePromise) return basePromise;
  basePromise = (async () => {
    const override =
      new URLSearchParams(location.search).get("api") ||
      localStorage.getItem("localshelf.api");
    if (override) return override.replace(/\/+$/, "");

    const shell = globalThis.__TAURI__;
    if (shell?.core?.invoke) {
      // The sidecar needs a moment to bind its port; keep asking rather than
      // caching a wrong default.
      for (let attempt = 0; attempt < 40; attempt += 1) {
        try {
          const value = await shell.core.invoke("get_api_base");
          if (value) return String(value).replace(/\/+$/, "");
        } catch {
          /* engine-not-ready */
        }
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
    }
    return "http://127.0.0.1:8765";
  })();
  return basePromise;
}

export function setApiBase(value) {
  basePromise = null;
  if (value) localStorage.setItem("localshelf.api", value);
  else localStorage.removeItem("localshelf.api");
}

async function request(path, { method = "GET", body } = {}) {
  const base = await apiBase();
  const response = await fetch(base + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await response.text();
  let payload = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = { detail: text };
  }
  if (!response.ok) {
    throw new Error(payload?.detail || `Request failed (${response.status})`);
  }
  return payload;
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: "POST", body }),
  del: (path) => request(path, { method: "DELETE" }),

  /** POST multipart/form-data (image uploads); JSON bodies use post(). */
  async upload(path, formData) {
    const base = await apiBase();
    const response = await fetch(base + path, { method: "POST", body: formData });
    const text = await response.text();
    let payload = null;
    try {
      payload = text ? JSON.parse(text) : null;
    } catch {
      payload = { detail: text };
    }
    if (!response.ok) {
      throw new Error(payload?.detail || `Upload failed (${response.status})`);
    }
    return payload;
  },

  /** Poll the engine until it answers, used during sidecar start-up. */
  async waitForEngine(timeoutMs = 45000) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      try {
        return await request("/system/health");
      } catch {
        await new Promise((resolve) => setTimeout(resolve, 400));
      }
    }
    throw new Error("The local engine did not become ready.");
  },

  /** POST /chat and dispatch SSE frames to handlers. */
  async chat(body, handlers = {}) {
    const base = await apiBase();
    const response = await fetch(base + "/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok || !response.body) {
      const detail = await response.text().catch(() => "");
      throw new Error(detail || `Chat failed (${response.status})`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    const dispatch = (raw) => {
      let event = "message";
      const dataLines = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) return;
      let data = null;
      try {
        data = JSON.parse(dataLines.join("\n"));
      } catch {
        return;
      }
      handlers[event]?.(data);
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split;
      while ((split = buffer.indexOf("\n\n")) >= 0) {
        dispatch(buffer.slice(0, split));
        buffer = buffer.slice(split + 2);
      }
    }
    if (buffer.trim()) dispatch(buffer);
  },
};

/** Debounced stats polling for views with live gauges. */
export function watchStats(handler, intervalMs = 2000) {
  let stopped = false;
  const tick = async () => {
    if (stopped) return;
    try {
      handler(await request("/system/stats"));
    } catch {
      /* engine restarting */
    }
  };
  tick();
  const id = setInterval(tick, intervalMs);
  return () => {
    stopped = true;
    clearInterval(id);
    if (idleTimer) clearTimeout(idleTimer);
  };
}

window.addEventListener("beforeunload", () => idleTimer && clearTimeout(idleTimer));
