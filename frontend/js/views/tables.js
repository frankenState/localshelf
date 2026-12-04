// Data Explorer: schemas, sample rows and the read-only SQL runner.

import { api } from "../api.js";
import { escapeHtml, toast } from "../ui.js";

export const meta = {
  title: "Data Explorer",
  subtitle: "Inspect ingested tables and run read-only queries",
};

let host = null;

function previewTable(columns, rows) {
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

export async function render(container) {
  host = container;
  container.innerHTML = `
    <div class="scroll">
      <div class="stack" style="max-width: 1100px; margin: 0 auto">
        <div class="card">
          <div class="card__head">
            <div>
              <h2 class="h-card">Read-only SQL</h2>
              <p class="field__hint" style="margin: 4px 0 0">
                DuckDB, single statement, SELECT/WITH only. External file access is disabled.
              </p>
            </div>
            <button class="btn btn--ghost btn--sm" id="clear-out">Clear</button>
          </div>
          <div class="field">
            <textarea class="textarea input--mono" id="sql-input" rows="3"
              placeholder="SELECT * FROM sales LIMIT 20;"></textarea>
          </div>
          <div class="row" style="margin-top: 12px">
            <button class="btn btn--primary" id="run-sql">Run query</button>
            <span class="field__hint" id="sql-status">No query executed yet.</span>
          </div>
          <div id="sql-output" style="margin-top: 14px"></div>
        </div>

        <div>
          <div class="card__head">
            <h2 class="h-card">Tables</h2>
            <button class="btn btn--ghost btn--sm" id="reload">Reload</button>
          </div>
          <div id="table-list"><div class="skeleton" style="height: 60px"></div></div>
        </div>
      </div>
    </div>`;

  const input = container.querySelector("#sql-input");
  const run = async () => {
    const sql = input.value.trim();
    if (!sql) return;
    const status = container.querySelector("#sql-status");
    const output = container.querySelector("#sql-output");
    status.textContent = "Running…";
    try {
      const result = await api.post("/tables/query", { sql });
      status.innerHTML = `<span class="text-ok">${result.rows.length} row(s) · ${result.columns.length} column(s)</span>`;
      output.innerHTML = previewTable(result.columns, result.rows);
    } catch (error) {
      status.innerHTML = `<span class="text-danger">${escapeHtml(error.message)}</span>`;
      output.innerHTML = "";
    }
  };
  container.querySelector("#run-sql").addEventListener("click", run);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) run();
  });
  container.querySelector("#clear-out").addEventListener("click", () => {
    container.querySelector("#sql-output").innerHTML = "";
    container.querySelector("#sql-status").textContent = "No query executed yet.";
    input.value = "";
  });
  container.querySelector("#reload").addEventListener("click", () => loadTables(container, input));

  await loadTables(container, input);
}

async function loadTables(container, input) {
  const list = container.querySelector("#table-list");
  try {
    const payload = await api.get("/tables");
    if (!payload.tables.length) {
      list.innerHTML = `
        <div class="card card--flat">
          <p class="field__hint" style="margin:0">
            No tables indexed yet. Add a CSV or workbook in Knowledge Base — each sheet
            becomes its own table.
          </p>
        </div>`;
      return;
    }
    list.innerHTML = `<div class="grid-cards">${payload.tables
      .map(
        (table) => `
        <div class="card card--flat">
          <div class="card__head">
            <div style="min-width:0">
              <h3 class="h-card truncate" title="${escapeHtml(table.table)}">${escapeHtml(table.table)}</h3>
              <span class="field__hint">${table.rows} rows · ${table.columns.length} columns</span>
            </div>
            <button class="btn btn--ghost btn--sm" data-use="${escapeHtml(table.table)}">Query</button>
          </div>
          <div class="stack" style="gap: 2px; margin-bottom: 10px">
            ${table.columns
              .slice(0, 6)
              .map(
                (column) =>
                  `<div class="row row--between"><span class="muted mono truncate">${escapeHtml(
                    column.name
                  )}</span><span class="field__hint mono">${escapeHtml(column.type)}</span></div>`
              )
              .join("")}
            ${table.columns.length > 6 ? `<span class="field__hint">+${table.columns.length - 6} more columns</span>` : ""}
          </div>
          ${previewTable(
            table.columns.map((c) => c.name),
            table.sample.map((row) => Object.values(row))
          )}
        </div>`
      )
      .join("")}</div>`;

    list.querySelectorAll("[data-use]").forEach((button) => {
      button.addEventListener("click", () => {
        input.value = `SELECT * FROM "${button.dataset.use}" LIMIT 20;`;
        input.focus();
      });
    });
  } catch (error) {
    list.innerHTML = `<div class="card card--flat"><p class="text-danger">${escapeHtml(
      error.message
    )}</p></div>`;
    toast(error.message, "error");
  }
}

export function unmount() {
  host = null;
}
