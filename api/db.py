"""Read-only DuckDB access and JSON sanitization for the CreaseCheck API.

One read-only connection is opened lazily and shared; every query runs on its
own ``cursor()``. DuckDB cursors are independent connections to the same
database instance, so FastAPI's threadpool can run requests concurrently
without sharing a cursor's result state, and read-only mode never takes a
write lock on the file (other processes, such as model training, can keep
reading it).
"""

from __future__ import annotations

import datetime as dt
import decimal
import json
import math
import os
import threading
from pathlib import Path
from typing import Any, Iterable, Sequence

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "unified" / "ipl.duckdb"
MANIFEST_PATH = ROOT / "data" / "unified" / "manifest.json"
MODEL_DIR = ROOT / "data" / "models"
METRICS_PATH = MODEL_DIR / "metrics.json"

_conn: duckdb.DuckDBPyConnection | None = None
_conn_lock = threading.RLock()


class DatabaseUnavailable(RuntimeError):
    """Raised when ipl.duckdb is missing or cannot be opened."""


def connect_read_only(db_path: str | Path) -> duckdb.DuckDBPyConnection:
    """Open and configure a read-only connection for the API and models."""
    memory_limit = os.environ.get("CREASECHECK_DUCKDB_MEM")
    temp_directory = os.environ.get("CREASECHECK_DUCKDB_TEMP_DIR")
    if temp_directory is None and memory_limit is not None:
        temp_directory = str(Path(db_path).resolve().parent / ".duckdb_tmp")

    # DuckDB shares these settings across connections to the same database.
    with _conn_lock:
        connection = duckdb.connect(str(db_path), read_only=True)
        try:
            connection.execute("SET memory_limit = ?", [memory_limit if memory_limit is not None else "256MB"])
            connection.execute("SET threads = 2")
            if temp_directory is not None:
                if temp_directory:
                    Path(temp_directory).mkdir(parents=True, exist_ok=True)
                with connection.cursor() as cursor:
                    current_directory = cursor.execute("SELECT current_setting('temp_directory')").fetchone()[0]
                # DuckDB rejects even the same path once it has started spilling.
                if current_directory != temp_directory:
                    connection.execute("SET temp_directory = ?", [temp_directory])
        except Exception:
            connection.close()
            raise
    return connection


def _connection() -> duckdb.DuckDBPyConnection:
    global _conn
    if _conn is None:
        with _conn_lock:
            if _conn is None:
                if not DB_PATH.exists():
                    raise DatabaseUnavailable(
                        f"{DB_PATH} not found. Run `uv run python -m pipeline.ingest` first."
                    )
                try:
                    _conn = connect_read_only(DB_PATH)
                except (duckdb.Error, OSError) as exc:  # e.g. locked by a writer on Windows
                    raise DatabaseUnavailable(f"Could not open {DB_PATH}: {exc}") from exc
    return _conn


def read_cursor(db_path: str | Path) -> duckdb.DuckDBPyConnection:
    """Reuse the serving database's page cache or open a separate training database."""
    if Path(db_path).resolve() == DB_PATH.resolve():
        return _connection().cursor()
    return connect_read_only(db_path)


def query(sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    """Run ``sql`` on a fresh cursor and return rows as sanitized dicts."""
    cur = _connection().cursor()
    try:
        cur.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [{c: clean(v) for c, v in zip(cols, row)} for row in cur.fetchall()]
    finally:
        cur.close()


def query_one(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def scalar_list(sql: str, params: Sequence[Any] | None = None) -> list[Any]:
    return [next(iter(r.values())) for r in query(sql, params)]


# --------------------------------------------------------------------------- sanitizing


def rnd(value: Any, digits: int = 2) -> float | None:
    """Round to ``digits``, mapping None/NaN/Inf to None."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, digits)


def clean(value: Any) -> Any:
    """Recursively convert a value into strict-JSON-safe Python.

    numpy scalars/arrays, pandas timestamps, Decimals and dates become plain
    Python; NaN and +/-Inf become None, because the browser's JSON.parse
    rejects them.
    """
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [clean(v) for v in value]
    if isinstance(value, decimal.Decimal):
        return clean(float(value)) if value != value.to_integral_value() else int(value)
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()[:10] if isinstance(value, dt.datetime) and value.time() == dt.time() else value.isoformat()
    # numpy / pandas without importing them eagerly
    item = getattr(value, "item", None)
    if callable(item) and getattr(value, "shape", None) == ():
        return clean(item())
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return clean(tolist())
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return isoformat()
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return clean(to_dict(orient="records"))
        except TypeError:
            return clean(to_dict())
    if hasattr(value, "model_dump"):
        return clean(value.model_dump())
    return str(value)


def dumps(value: Any) -> bytes:
    return json.dumps(clean(value), allow_nan=False, separators=(",", ":")).encode("utf-8")


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return clean(json.load(fh))


def placeholders(items: Iterable[Any]) -> str:
    return ", ".join("?" for _ in items)
