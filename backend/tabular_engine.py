"""Structured pipeline: CSV/XLSX -> DuckDB tables -> read-only Text-to-SQL."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from config_manager import config, get_conn

TABLE_KINDS = {".csv", ".xlsx", ".xlsm", ".tsv", ".sheet", ".sheets"}
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|pragma|install|"
    r"load|export|import|truncate|replace|vacuum|set|call|grant|revoke)\b",
    re.IGNORECASE,
)


class QueryRejected(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z_]+", "_", value).strip("_").lower()
    if not cleaned:
        cleaned = "table"
    if cleaned[0].isdigit():
        cleaned = f"t_{cleaned}"
    return cleaned[:56]


def connect() -> duckdb.DuckDBPyConnection:
    config.duck_path.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(config.duck_path))
    # No filesystem or network access from SQL, only the loaded tables.
    conn.execute("SET enable_external_access=false")
    return conn


class TabularEngine:
    # -------------------------------------------------------------------- ingest
    def ingest(self, raw_path: str) -> dict[str, Any]:
        path = Path(raw_path)
        if not path.exists():
            raise FileNotFoundError(raw_path)
        suffix = path.suffix.lower()
        if suffix not in TABLE_KINDS:
            raise ValueError(f"Unsupported table type: {suffix}")

        if suffix in {".csv", ".tsv"}:
            sep = "\t" if suffix == ".tsv" else ","
            # A flat file is one table named after the file, not file_file.
            frames = [("", pd.read_csv(path, sep=sep))]
        elif suffix in {".xlsx", ".xlsm", ".sheet", ".sheets"}:
            frames = list(pd.read_excel(path, sheet_name=None).items())
        else:  # pragma: no cover - guarded above
            raise ValueError(suffix)

        conn = connect()
        schemas: list[dict[str, Any]] = []
        total_rows = 0
        try:
            for sheet_name, frame in frames:
                if frame.empty and not len(frame.columns):
                    continue
                frame = frame.rename(
                    columns={c: _slug(str(c)) for c in frame.columns}
                )
                table = _slug(f"{path.stem}_{sheet_name}" if sheet_name else path.stem)
                conn.register("_frame", frame)
                conn.execute(f'CREATE OR REPLACE TABLE "{table}" AS SELECT * FROM _frame')
                conn.unregister("_frame")
                schemas.append(
                    {
                        "table": table,
                        "sheet": str(sheet_name),
                        "rows": int(len(frame)),
                        "columns": [
                            {"name": str(col), "type": str(frame[col].dtype)}
                            for col in frame.columns
                        ],
                    }
                )
                total_rows += len(frame)
        finally:
            conn.close()

        if not schemas:
            raise ValueError("No rows found in this spreadsheet.")

        file_id = uuid.uuid4().hex
        conn_sql = get_conn()
        try:
            conn_sql.execute(
                """INSERT INTO files (id, path, name, kind, size, status, chunks, error, meta_json, added_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    file_id,
                    str(path),
                    path.name,
                    "table",
                    path.stat().st_size,
                    "indexed",
                    total_rows,
                    None,
                    _json_dumps(schemas),
                    _now(),
                ),
            )
            conn_sql.commit()
        finally:
            conn_sql.close()
        return {"id": file_id, "name": path.name, "kind": "table", "tables": schemas}

    # --------------------------------------------------------------------- introspect
    def list_tables(self) -> list[dict[str, Any]]:
        conn = connect()
        try:
            names = [
                row[0]
                for row in conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'main' ORDER BY table_name"
                ).fetchall()
            ]
            out: list[dict[str, Any]] = []
            for name in names:
                count = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                columns = conn.execute(f'PRAGMA table_info("{name}")').fetchall()
                sample = conn.execute(f'SELECT * FROM "{name}" LIMIT 3').fetchdf()
                out.append(
                    {
                        "table": name,
                        "rows": int(count),
                        "columns": [
                            {"name": c[1], "type": c[2]} for c in columns
                        ],
                        "sample": sample.fillna("").astype(str).to_dict("records"),
                    }
                )
            return out
        finally:
            conn.close()

    def schema_prompt(self, limit_tables: int = 8) -> str:
        tables = self.list_tables()[:limit_tables]
        if not tables:
            return ""
        lines = []
        for table in tables:
            cols = ", ".join(f"{c['name']} {c['type']}" for c in table["columns"])
            lines.append(f"TABLE {table['table']} ({cols}) -- {table['rows']} rows")
            if table["sample"]:
                lines.append(f"  sample: {table['sample'][:2]}")
        return "\n".join(lines)

    # ---------------------------------------------------------------------- query
    @staticmethod
    def validate(sql: str) -> str:
        statement = sql.strip().rstrip(";").strip()
        if not statement:
            raise QueryRejected("Empty SQL statement.")
        if ";" in statement:
            raise QueryRejected("Only a single statement is allowed.")
        if not re.match(r"^(select|with)\b", statement, re.IGNORECASE):
            raise QueryRejected("Only read-only SELECT queries are allowed.")
        match = FORBIDDEN.search(statement)
        if match:
            raise QueryRejected(f"Keyword '{match.group(1)}' is not allowed.")
        return statement

    def run_query(self, sql: str, max_rows: int = 200) -> dict[str, Any]:
        statement = self.validate(sql)
        conn = connect()
        try:
            result = conn.execute(statement)
            columns = [d[0] for d in result.description or []]
            rows = result.fetchmany(max_rows)
            payload = [
                [_clean(value) for value in row] for row in rows
            ]
            return {"sql": statement, "columns": columns, "rows": payload}
        finally:
            conn.close()

    def drop_table(self, name: str) -> None:
        conn = connect()
        try:
            conn.execute(f'DROP TABLE IF EXISTS "{name}"')
        finally:
            conn.close()


def _clean(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def _json_dumps(value: Any) -> str:
    import json

    return json.dumps(value)


tabular = TabularEngine()
