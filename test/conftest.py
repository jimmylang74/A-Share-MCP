"""pytest 公共 fixture: 独立临时数据库 + akshare mock（不访问网络）。"""

from __future__ import annotations

import requests
import pandas as pd
import pytest

from modules import stock_data
from modules.db import Database


def make_daily_row(code: str, date: str, price: float = 10.0) -> dict[str, object]:
    return {
        "date": date.replace("-", ""),
        "open": price,
        "close": price + 0.5,
        "high": price + 1.0,
        "low": price - 0.5,
        "volume": 10000,
    }


def make_hist_frame(rows: list[dict[str, object]]) -> pd.DataFrame:
    """构造与 ak.stock_zh_a_daily 相同列结构的 DataFrame（新浪字段）。"""
    cols = ["date", "open", "close", "high", "low", "volume"]
    return pd.DataFrame([{c: r.get(c) for c in cols} for r in rows])


class MockAkshare:
    """用内存数据模拟 akshare 接口, 并记录调用次数。"""

    def __init__(self) -> None:
        self.stock_hist: dict[str, list[dict[str, object]]] = {}
        self.code_name: list[tuple[str, str]] = []
        self.hist_calls: list[dict[str, str]] = []
        self.list_calls = 0
        # 前 N 次 stock_zh_a_hist 调用抛网络异常, 用于测试重试逻辑
        self.hist_fail_times = 0

    def stock_zh_a_daily(
        self, symbol: str, start_date: str = "", end_date: str = "", adjust: str = "",
    ) -> pd.DataFrame:
        self.hist_calls.append({"symbol": symbol, "start_date": start_date, "end_date": end_date})
        if self.hist_fail_times > 0:
            self.hist_fail_times -= 1
            raise requests.exceptions.ConnectionError("mock: 数据源连接被拒绝")
        rows = [
            r for r in self.stock_hist.get(symbol[2:], [])  # 去掉 sh/sz 前缀
            if start_date <= str(r["date"]) <= end_date
        ]
        return make_hist_frame(rows)

    def stock_info_a_code_name(self) -> pd.DataFrame:
        self.list_calls += 1
        return pd.DataFrame([{"code": c, "name": n} for c, n in self.code_name])


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "test.db")
    yield d
    d.close()


@pytest.fixture
def fake_ak(monkeypatch):
    fake = MockAkshare()
    fake.code_name = [("000001", "平安银行"), ("600519", "贵州茅台")]
    fake.stock_hist["000001"] = [
        make_daily_row("000001", "2024-01-02", 9.0),
        make_daily_row("000001", "2024-01-03", 9.5),
        make_daily_row("000001", "2024-01-04", 10.0),
        make_daily_row("000001", "2024-01-05", 10.5),
    ]
    monkeypatch.setattr(stock_data.ak, "stock_zh_a_daily", fake.stock_zh_a_daily)
    monkeypatch.setattr(stock_data.ak, "stock_info_a_code_name", fake.stock_info_a_code_name)
    # 测试不等待真实请求间隔
    monkeypatch.setattr(stock_data, "_AKSHARE_REQUEST_INTERVAL", 0)
    return fake