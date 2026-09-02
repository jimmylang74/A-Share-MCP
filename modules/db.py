"""SQLite 数据层。

数据库文件位于 ./db/stock.db，包含两张表：

- stocks       股票代码名称表 (code, name, updated_at)
- stock_daily  股票日线数据表 (code, date, open, high, low, close, volume)

所有日期统一使用 "YYYY-MM-DD" 字符串。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from collections.abc import Iterable

from modules.logger import get_logger

log = get_logger("db")

_DEFAULT_DB = Path(__file__).resolve().parent.parent / "db" / "stock.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS stocks (
    code       TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS stock_daily (
    code   TEXT NOT NULL,
    date   TEXT NOT NULL,
    open   REAL,
    high   REAL,
    low    REAL,
    close  REAL,
    volume REAL,
    PRIMARY KEY (code, date)
);

CREATE INDEX IF NOT EXISTS idx_stock_daily_code_date ON stock_daily (code, date);
"""


class Database:
    """SQLite 数据库封装（线程安全：每个方法内使用独立连接）。"""

    def __init__(self, db_path: str | Path = _DEFAULT_DB) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
        log.info("数据库就绪: %s", self.db_path)

    # ---------- 内部工具 ----------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    # ---------- 股票代码名称表 ----------

    def upsert_stocks(self, rows: Iterable[tuple[str, str]]) -> int:
        """批量写入 (code, name)，已存在则更新名称。返回写入条数。"""
        data = list(rows)
        if not data:
            return 0
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO stocks (code, name, updated_at) VALUES (?, ?, datetime('now','localtime')) "
                "ON CONFLICT(code) DO UPDATE SET name = excluded.name, "
                "updated_at = datetime('now','localtime')",
                data,
            )
        log.info("股票代码名称表 upsert %d 条", len(data))
        return len(data)

    def get_stocks(self) -> list[dict[str, str]]:
        """返回全部股票 [(code, name)]，按代码排序。"""
        with self._connect() as conn:
            rows = conn.execute("SELECT code, name FROM stocks ORDER BY code").fetchall()
        return [{"code": r["code"], "name": r["name"]} for r in rows]

    def get_stock_count(self) -> int:
        with self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]

    def get_stock_listing_dates(self) -> dict[str, str]:
        """返回每只股票在库中的数据最早日期（近似上市日）{code: date}。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT code, MIN(date) AS mn FROM stock_daily GROUP BY code"
            ).fetchall()
        return {r["code"]: r["mn"] for r in rows}

    def find_stock(self, code_or_name: str) -> dict[str, str] | None:
        """按代码精确或名称精确查询股票，返回 {"code","name"} 或 None。"""
        key = code_or_name.strip()
        with self._connect() as conn:
            if key.isdigit():
                row = conn.execute("SELECT code, name FROM stocks WHERE code = ?", (key,)).fetchone()
            else:
                row = conn.execute("SELECT code, name FROM stocks WHERE name = ?", (key,)).fetchone()
        if row is None:
            return None
        return {"code": row["code"], "name": row["name"]}

    # ---------- 日线数据表 ----------

    def upsert_daily(self, code: str, rows: Iterable[dict[str, float | str]]) -> int:
        """批量写入日线数据（按 code+date 去重合并）。"""
        data = [
            (
                code,
                str(r["date"]),
                float(r.get("open") or 0),
                float(r.get("high") or 0),
                float(r.get("low") or 0),
                float(r.get("close") or 0),
                float(r.get("volume") or 0),
            )
            for r in rows
        ]
        if not data:
            return 0
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO stock_daily (code, date, open, high, low, close, volume) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(code, date) DO UPDATE SET "
                "open = excluded.open, high = excluded.high, low = excluded.low, "
                "close = excluded.close, volume = excluded.volume",
                data,
            )
        log.info("股票 %s 日线 upsert %d 条", code, len(data))
        return len(data)

    def get_daily(self, code: str, start: str, end: str) -> list[dict[str, str]]:
        """查询 [start, end] 区间内的日线数据，按日期升序。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT date, open, high, low, close, volume FROM stock_daily "
                "WHERE code = ? AND date BETWEEN ? AND ? ORDER BY date",
                (code, start, end),
            ).fetchall()
        return [
        {
            "date": r["date"],
            "open": r["open"],
            "high": r["high"],
            "low": r["low"],
            "close": r["close"],
            "volume": r["volume"],
        }
        for r in rows
    ]

    def get_daily_coverage(self, code: str) -> tuple[str | None, str | None]:
        """返回该股票在库中的 (最早日期, 最晚日期)；无数据返回 (None, None)。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MIN(date) AS mn, MAX(date) AS mx FROM stock_daily WHERE code = ?", (code,)
            ).fetchone()
        return (row["mn"], row["mx"]) if row and row["mn"] else (None, None)

    def get_daily_on(self, code: str, date: str) -> dict[str, object] | None:
        """查询某股票某一天的数据，无则返回 None。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT date, open, high, low, close, volume FROM stock_daily "
                "WHERE code = ? AND date = ?",
                (code, date),
            ).fetchone()
        if row is None:
            return None
        return {
            "date": row["date"],
            "open": row["open"],
            "high": row["high"],
            "low": row["low"],
            "close": row["close"],
            "volume": row["volume"],
        }

    def get_daily_before(self, code: str, date: str) -> dict[str, object] | None:
        """查询某股票在 date 之前（不含 date）最近一条数据，无则返回 None。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT date, open, high, low, close, volume FROM stock_daily "
                "WHERE code = ? AND date < ? ORDER BY date DESC LIMIT 1",
                (code, date),
            ).fetchone()
        if row is None:
            return None
        return {
            "date": row["date"],
            "open": row["open"],
            "high": row["high"],
            "low": row["low"],
            "close": row["close"],
            "volume": row["volume"],
        }

    def close(self) -> None:
        log.info("数据库连接已关闭: %s", self.db_path)