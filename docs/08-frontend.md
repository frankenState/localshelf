# 08 — Frontend

The UI is plain ES modules, plain CSS and one HTML file. There is **no
bundler, no framework, no build step and no npm runtime dependency**. Tauri ships
`frontend/` as static assets; `scripts/localshelf.py` serves the same folder
through a small Python static server (`http.server`). Editing a file and
refreshing shows the change.

That is a deliberate constraint: the whole interface is ~2,500 lines you can read
in one sitting, and there is no toolchain that can break between releases.

## File map

```
frontend/
├── index.html              shell: sidebar, header, #view-root, CSP meta
├── css/
│   ├── tokens.css          colour/space/type variables, dark + light themes
│   ├── layout.css          app grid, sidebar, stage, chat, inspector geometry
│   └── components.css      buttons, cards, inputs, lists, tables, toasts…
└── js/
    ├── app.js              router, health loop, collapse + theme persistence
    ├── api.js              base URL discovery, JSON requests, SSE reader, stats poll
    ├── ui.js               escaping, markdown, formatting, toasts, Tauri pickers
    └── views/
        ├── chat.js         thread, composer, citations, SQL inspector
        ├── files.js        dropzone, pickers, ingest, re-sync, remove
        ├── capture.js      image upload, OCR queue, editable Markdown draft
        ├── tables.js       SQL runner + table gallery
        ├── history.js      session list, resume, export, delete
        ├── models.js       model list, import, sliders, live gauges
        └── settings.js     root switch, prompt, chunking, theme
```

## The shell and router

`index.html` contains only static chrome. Everything inside
`<section id="view-root">` comes from a view module.

Routing is hash-based, so it works from `file://`-like contexts and needs no
server rewrite rules:

```
#chat                 default
#chat?session=<id>    resume a stored session
#files  #capture  #tables  #history  #models  #settings
```

`app.js::routeName()` takes `location.hash`, strips `#`/`/`, drops the query
string and falls back to `chat` for anything unknown. On `hashchange` (and on
load) it:

1. calls `unmount()` on the previous view,
2. sets the active nav item's `aria-current`,
3. updates the stage title/subtitle from `view.meta`,
4. clears `#view-root` and `await view.render(root, { navigate })`,
5. renders an inline error card if `render` throws.

There is no scroll restoration, no transition animation and no client-side
cache: every navigation re-reads from the engine. That is why a model loaded in
one tab (or by `curl`) shows up when you switch back.

### View contract

```js
export const meta = { title: "Chat Studio", subtitle: "Grounded answers…" };
export async function render(container, { navigate }) { … }
export function unmount() { … }        // optional
```

Rules the existing views follow:

- `render` may await engine calls; the router shows nothing until it resolves.
  Slow calls are preceded by skeleton markup set in the initial `innerHTML`.
- Timers and subscriptions must be stopped in `unmount`. Streaming gauges
  (`watchStats`) and Tauri event listeners (`tauri://drag-drop`) are the only
  long-lived ones.
- Views never touch each other. Cross-view state (a new model, a new root) is
  announced with a window event:

  ```js
  window.dispatchEvent(new Event("localshelf:refresh-health"));
  window.dispatchEvent(new CustomEvent("localshelf:toast",
    { detail: { message: "…", kind: "ok" } }));
  ```

## `api.js`

### Base URL

Resolved once per page load and cached in a module-level promise:

1. `?api=<url>` query parameter,
2. `localStorage["localshelf.api"]`,
3. Tauri `invoke("get_api_base")` — retried 40 times, 250 ms apart, because the
   sidecar binds asynchronously,
4. `http://127.0.0.1:8765`.

`setApiBase(url)` clears the cache and persists the override; it exists for
development, not for the app.

### Requests

```js
api.get(path)            // GET, JSON
api.post(path, body)     // POST, JSON body
api.del(path)            // DELETE
```

Any non-2xx response is turned into an `Error` whose message is
`payload.detail` when the body is JSON, or the raw text otherwise. That is why
the UI can show `Keyword 'drop' is not allowed.` verbatim instead of
`Request failed (400)`.

`api.waitForEngine(timeoutMs = 45000)` polls `/system/health` every 400 ms and
throws `The local engine did not become ready.` on timeout.

### The SSE reader

`fetch` + `ReadableStream` + `TextDecoder`, because `EventSource` cannot send a
POST body:

```js
const reader = response.body.getReader();
buffer += decoder.decode(value, { stream: true });
while ((i = buffer.indexOf("\n\n")) >= 0) {
  dispatch(buffer.slice(0, i));     // parse event:/data: lines, JSON.parse
  buffer = buffer.slice(i + 2);
}
```

`dispatch` hands the parsed payload to `handlers[event]`, so a view passes an
object like `{ meta, token, sources, sql, done, error }`. Unknown events are
ignored; malformed JSON is dropped rather than thrown, so one bad frame cannot
kill a stream.

The final unterminated buffer is dispatched after the loop, which covers a
server that closes immediately after its last frame.

### Stats polling

`watchStats(handler, 2000)` calls the handler immediately, then every 2 s, and
returns a stop function. Errors are swallowed (the engine may be restarting).

## `ui.js`

| Helper | Behaviour |
| --- | --- |
| `escapeHtml(v)` | escapes `& < > " '` — **every** interpolation of engine data goes through it |
| `renderMarkdown(src)` | escapes first, then applies a deliberately small subset: fenced code, `#`/`##`/`###` headings, `**bold**`, inline `` `code` ``, `-`/`*` lists, paragraphs and `<br />` |
| `formatBytes(n)` | `0 B`, `1.4 MB`, … |
| `formatRelative(iso)` | `just now`, `12m ago`, `3h ago`, `5d ago`, else a locale date |
| `toast(message, kind, timeout)` | stacked toasts in `#toast-host`, `info`/`ok`/`error` |
| `emptyState({title, body, action})` | the illustrated empty card |
| `downloadText(name, text)` | Blob + object URL + synthetic click (used by export) |
| `copyText(text)` | clipboard with a graceful failure toast |
| `pickFiles({multiple, filters})` | Tauri dialog; returns `null` in a browser tab |
| `pickDirectory()` | same, directory mode |

The Markdown renderer is intentionally not a Markdown library: model output is
untrusted, and a regex subset that escapes first cannot inject HTML. It does not
support tables, links, images or nested lists. Code blocks are preserved and
labelled with their language.

`pickFiles` returning `null` is the signal views use to fall back to a typed path
with an explanatory toast — that is why the app is usable in a plain browser.

## Styling

- `tokens.css` defines the palette and scale as CSS custom properties on
  `:root` and `[data-theme="light"]`, plus spacing, radii, font sizes and the
  `--ok` / `--warn` / `--danger` semantic colours.
- `layout.css` owns the two-column app grid (sidebar `--sidebar-w`, stage), the
  chat split (`chat__main` + `inspector`), the composer, and the collapsed
  icon-rail state via `[data-collapsed="true"]`.
- `components.css` owns reusable pieces: `.btn` variants, `.card`, `.input`,
  `.range`, `.segmented`, `.list`, `.data` tables, `.meter`, `.toast`,
  `.skeleton`, `.dropzone`.
- Theme is applied by setting `document.documentElement.dataset.theme` and is
  remembered in `localStorage["localshelf.theme"]`.
- Sidebar collapse is remembered in `localStorage["localshelf.collapsed"]`.

`localStorage` keys used by the app:

| Key | Value |
| --- | --- |
| `localshelf.theme` | `dark` / `light` |
| `localshelf.collapsed` | `true` / `false` |
| `localshelf.api` | optional engine base URL override |

No tokens, credentials or document content are ever stored there.

## Content Security Policy

Both the meta tag in `index.html` and `tauri.conf.json` set:

```
default-src 'self';
connect-src 'self' http://127.0.0.1:* http://localhost:*;
style-src 'self' 'unsafe-inline';
img-src 'self' data:;
script-src 'self'
```

Meaning: no remote scripts, no remote styles, no CDN fonts, no external images;
network access is limited to loopback. `'unsafe-inline'` for styles is required
because views set inline `style` attributes for gauges and widths. Scripts may
only be same-origin files — there is no `unsafe-eval`.

## Accessibility and keyboard

- Nav items are `<button>` elements with `aria-current="page"` on the active one.
- The sidebar's status pill is `aria-live`-friendly text; the toast host uses
  `aria-live="polite"`.
- Focus is moved to the composer on entering *Chat Studio* and to the path field
  when a fallback card opens.
- Live regions are limited to toasts; streaming text is not announced per token
  (that would be unusable with a screen reader).
- There are no focus traps and no custom widgets beyond the segmented controls,
  which are buttons with `aria-pressed`.

## The development server

`scripts/dev-server.mjs`:

- serves `frontend/` from a fixed root, refusing paths that escape it (403),
- maps extensions to MIME types, falls back to `application/octet-stream`,
- sends `Cache-Control: no-store` so a refresh always shows current files,
- binds `127.0.0.1`, port `LOCALSHELF_PORT` → `PORT` → `1420`,
- ignores an inherited `PORT=0` (which would bind an ephemeral port the Tauri
  `devUrl` could never find).

It is not a proxy: the page talks to the engine directly at the URL resolved by
`api.js`.

## Adding a view

1. Create `frontend/js/views/thing.js` exporting `meta`, `render`, `unmount`.
2. Import it in `app.js` and add it to the `VIEWS` map.
3. Add a nav button in `index.html` with `data-view="thing"`.
4. Style with existing components; add tokens rather than hard-coded colours.

That is the whole registration mechanism — no routes file, no manifest, no
build.
