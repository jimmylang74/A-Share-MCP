"""MCP 工具 (query_stock_price) 单元测试: 返回 JSON, 缺数据补足, 超当日报错。"""

import asyncio
import json
from typing import Any, cast

from mcp_server.stock_mcp import create_mcp_server, query_stock_price


class TestQueryStockPrice:
    def test_future_date_returns_error_json(self, db, fake_ak):
        result = query_stock_price(db, "000001", "2999-12-31")
        data = json.loads(result)
        assert "error" in data
        assert "超过当天" in data["error"]
        assert fake_ak.hist_calls == []

    def test_unknown_stock_returns_error_json(self, db):
        db.upsert_stocks([("000001", "平安银行")])
        data = json.loads(query_stock_price(db, "不存在的股票", "2024-01-03"))
        assert "error" in data and "未找到股票" in data["error"]

    def test_valid_query_from_cache(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200}],
        )
        data = json.loads(query_stock_price(db, "000001", "2024-01-03"))
        assert data["stock_code"] == "000001"
        assert data["stock_name"] == "平安银行"
        assert data["date"] == "2024-01-03"
        assert data["open"] == 9.5
        assert data["high"] == 10.5
        assert data["low"] == 9.0
        assert data["close"] == 10.0
        assert data["volume"] == 200

    def test_missing_data_supplements_via_akshare(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        data = json.loads(query_stock_price(db, "000001", "2024-01-04"))
        assert len(fake_ak.hist_calls) == 1  # 缺数据 -> akshare 补足
        assert data["close"] == 10.5
        assert data["date"] == "2024-01-04"

    def test_supplemented_data_cached(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        query_stock_price(db, "000001", "2024-01-04")
        query_stock_price(db, "000001", "2024-01-04")
        assert len(fake_ak.hist_calls) == 1  # 第二次命中缓存

    def test_query_by_name(self, db, fake_ak):
        db.upsert_stocks([("600519", "贵州茅台")])
        db.upsert_daily(
            "600519",
            [{"date": "2024-01-03", "open": 1700, "high": 1710, "low": 1690, "close": 1705, "volume": 100}],
        )
        data = json.loads(query_stock_price(db, "贵州茅台", "2024-01-03"))
        assert data["stock_code"] == "600519"

    def test_input_date_compact_format(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200}],
        )
        data = json.loads(query_stock_price(db, "000001", "20240103"))
        assert data["date"] == "2024-01-03"

    def test_bad_stock_input_returns_error(self, db):
        db.upsert_stocks([("000001", "平安银行")])
        data = json.loads(query_stock_price(db, "12", "2024-01-03"))
        assert "error" in data

    def test_non_trading_day_returns_previous_date(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        data = json.loads(query_stock_price(db, "000001", "2024-06-01"))  # 周六
        assert data["date"] == "2024-01-05"  # 返回最近交易日, 并带实际日期
        assert data["close"] == 11.0


class TestToolRegistration:
    """走真实 SDK 调用路径 (FastMCP.call_tool), 防闭包遮蔽类回归。"""

    @staticmethod
    def _call(mcp, name: str, arguments: dict[str, str]) -> dict[str, object]:
        async def invoke() -> Any:
            return cast(Any, await mcp.call_tool(name, arguments))

        result = asyncio.run(invoke())
        # mcp 1.26 的 call_tool 实际返回 (ContentBlocks, tool_result_dict) 二元组, 与类型签名不符
        blocks = result[0] if isinstance(result, tuple) else result
        if isinstance(blocks, dict):
            text = json.dumps(blocks, ensure_ascii=False)
        else:
            text = "".join(getattr(b, "text", "") for b in blocks)
        return json.loads(text)

    def test_sdk_call_tool_returns_price_json(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200}],
        )
        mcp = create_mcp_server(db)
        data = self._call(mcp, "query_stock_price", {"stock": "000001", "date": "2024-01-03"})
        assert data["stock_code"] == "000001"
        assert data["close"] == 10.0

    def test_sdk_call_tool_registered_name(self, db):
        mcp = create_mcp_server(db)
        data = self._call(mcp, "query_stock_price", {"stock": "000001", "date": "2999-01-01"})
        assert "error" in data and "超过当天" in str(data["error"])