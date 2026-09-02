"""数据库层单元测试。"""

import pytest

from modules.db import Database
from modules.stock_data import norm_date


@pytest.fixture
def d(db: Database) -> Database:
    return db


def test_schema_tables_created(d: Database):
    with d._connect() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"stocks", "stock_daily"} <= tables


def test_upsert_and_get_stocks(d: Database):
    d.upsert_stocks([("000001", "平安银行"), ("600519", "贵州茅台")])
    stocks = d.get_stocks()
    assert len(stocks) == 2
    assert stocks[0] == {"code": "000001", "name": "平安银行"}


def test_upsert_stocks_idempotent(d: Database):
    d.upsert_stocks([("000001", "旧名")])
    d.upsert_stocks([("000001", "平安银行")])
    assert d.get_stock_count() == 1
    found = d.find_stock("000001")
    assert found is not None and found["name"] == "平安银行"


def test_find_stock_by_name(d: Database):
    d.upsert_stocks([("000001", "平安银行")])
    assert d.find_stock("平安银行") == {"code": "000001", "name": "平安银行"}
    assert d.find_stock("不存在的股票") is None


def test_upsert_and_query_daily(d: Database):
    code = "000001"
    rows = [
        {"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5, "close": 9.5, "volume": 100},
        {"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200},
    ]
    d.upsert_daily(code, rows)

    got = d.get_daily(code, "2024-01-01", "2024-01-31")
    assert len(got) == 2
    assert got[0]["date"] == "2024-01-02"
    assert got[0]["close"] == 9.5

    # 区间过滤
    assert len(d.get_daily(code, "2024-01-03", "2024-01-03")) == 1
    assert d.get_daily(code, "2024-01-04", "2024-01-31") == []


def test_upsert_daily_dedup(d: Database):
    code = "000001"
    d.upsert_daily(code, [{"date": "2024-01-02", "open": 9.0, "high": 9.9, "low": 8.8, "close": 9.5, "volume": 1}])
    d.upsert_daily(code, [{"date": "2024-01-02", "open": 9.1, "high": 9.9, "low": 8.8, "close": 9.6, "volume": 1}])
    got = d.get_daily(code, "2024-01-01", "2024-01-31")
    assert len(got) == 1
    assert got[0]["close"] == 9.6  # 后写入覆盖


def test_daily_coverage(d: Database):
    assert d.get_daily_coverage("000001") == (None, None)
    d.upsert_daily("000001", [{"date": "2024-01-02", "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1}])
    d.upsert_daily("000001", [{"date": "2024-01-05", "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1}])
    assert d.get_daily_coverage("000001") == ("2024-01-02", "2024-01-05")


def test_get_daily_on(d: Database):
    d.upsert_daily("000001", [{"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.9, "close": 9.7, "volume": 3}])
    row = d.get_daily_on("000001", "2024-01-02")
    assert row is not None and row["close"] == 9.7
    assert d.get_daily_on("000001", "2024-06-01") is None


def test_get_daily_before(d: Database):
    d.upsert_daily("000001", [
        {"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.9, "close": 9.7, "volume": 3},
        {"date": "2024-01-05", "open": 9.0, "high": 10.0, "low": 8.9, "close": 9.8, "volume": 3},
    ])
    row = d.get_daily_before("000001", "2024-01-05")
    assert row is not None and row["date"] == "2024-01-02"  # 不含该日
    row = d.get_daily_before("000001", "2024-01-06")
    assert row is not None and row["date"] == "2024-01-05"  # 最近一条
    assert d.get_daily_before("000001", "2024-01-02") is None  # 之前无数据
    assert d.get_daily_before("000001", "2024-01-01") is None


def test_norm_date_formats():
    assert norm_date("20240102") == "2024-01-02"
    assert norm_date("2024-01-02") == "2024-01-02"
    with pytest.raises(ValueError):
        norm_date("2024-13-99")
    with pytest.raises(ValueError):
        norm_date("abc")