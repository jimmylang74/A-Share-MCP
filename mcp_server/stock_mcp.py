"""MCP 服务端: A股股票价格查询工具。

- 基于官方 mcp 包 (FastMCP), Streamable HTTP Transport (Stateless, stateless_http=True);
- List/Tool 返回纯 JSON (json_response=True);
- 默认端口 8005, 支持 --port 参数指定;
- 工具 query_stock_price(stock, date):
  * 返回 JSON: 日期 / 最高价 / 最低价 / 开盘价 / 收盘价 等;
  * 数据库缺该日数据时先通过 akshare 补足;
  * 该日无交易(周末/节假日/停牌)时返回最近一个交易日的价格, date 字段为实际日期;
  * 查询日期超过当天 -> 返回错误信息。

运行: python -m mcp_server.stock_mcp            # 默认 8005
   或 python mcp_server/stock_mcp.py --port 9000
"""

from __future__ import annotations

import argparse
import json

from mcp.server.fastmcp import FastMCP

from modules.db import Database
from modules.logger import get_logger
from modules.stock_data import as_float, lookup_price, norm_date, today

log = get_logger("mcp")

DEFAULT_PORT = 8005


def query_stock_price(db: Database, stock: str, date: str) -> str:
    """查询某只股票（代码或名称）在特定日期的价格，返回 JSON 字符串。

    - 日期超过当天 -> 返回 {"error": ...};
    - 数据库无该日数据 -> 先通过 akshare 补足再查询;
    - 该日无交易(周末/节假日/停牌) -> 返回最近一个交易日的价格,
      date 字段为实际返回的日期; 该日之前也无数据(尚未上市) -> 返回 {"error": ...}。
    """
    try:
        if norm_date(date) > today():
            detail = f"查询日期 {norm_date(date)} 超过当天日期 {today()}，无法查询未来价格"
            log.warning("MCP 查询日期超限: %s", detail)
            return json.dumps({"error": detail}, ensure_ascii=False)

        price = lookup_price(db, stock, date)
        if not price:
            detail = f"股票 {stock} 在 {norm_date(date)} 无交易数据（周末/节假日/停牌或尚未上市）"
            log.info("MCP 查询无数据: %s", detail)
            return json.dumps({"error": detail}, ensure_ascii=False)

        result = {
            "stock_code": price["stock_code"],
            "stock_name": price["stock_name"],
            "date": str(price["date"]),
            "open": as_float(price["open"]),
            "high": as_float(price["high"]),
            "low": as_float(price["low"]),
            "close": as_float(price["close"]),
            "volume": as_float(price.get("volume")),
        }
        log.info("MCP 查询成功: %s %s -> 收盘 %.2f", result["stock_code"], result["date"], result["close"])
        return json.dumps(result, ensure_ascii=False)
    except ValueError as exc:
        log.warning("MCP 查询参数错误: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


def create_mcp_server(db: Database, port: int = DEFAULT_PORT) -> FastMCP:
    """创建 FastMCP 实例（Streamable HTTP, Stateless, 纯 JSON）。"""
    mcp = FastMCP(
        "A股股票价格查询",
        host="0.0.0.0",
        port=port,
        stateless_http=True,
        json_response=True,
        log_level="INFO",
    )

    @mcp.tool(name="query_stock_price")
    def query_stock_price_tool(stock: str, date: str) -> str:
        """查询中国大陆 A 股某只股票在特定日期的价格。

        Args:
            stock: 股票代码(6位)或股票名称, 如 "000001" 或 "平安银行"
            date: 查询日期, 格式 YYYY-MM-DD (或 YYYYMMDD), 不能超过当天

        Returns:
            JSON 字符串, 包含: stock_code, stock_name, date,
            open(开盘价), high(最高价), low(最低价), close(收盘价), volume(成交量)
        """
        return query_stock_price(db, stock, date)

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="A股股票价格查询 MCP 服务 (Streamable HTTP, Stateless)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"MCP 服务端口 (默认 {DEFAULT_PORT})")
    parser.add_argument("--db", default=None, help="SQLite 数据库文件路径 (默认 ./db/stock.db)")
    args = parser.parse_args()

    db = Database(args.db) if args.db else Database()
    mcp = create_mcp_server(db, port=args.port)
    log.info("MCP 服务启动: Streamable HTTP (Stateless, 纯JSON) http://0.0.0.0:%d/mcp", args.port)
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()