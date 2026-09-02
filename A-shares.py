#!/usr/bin/env python3
"""A股股票价格展示系统 - 主程序。

启动流程:
1. 初始化日志与 SQLite 数据库 (./db/stock.db);
2. 保证股票代码名称列表可用 (有缓存读缓存, 无缓存下载);
3. 默认不预加载历史数据; 历史数据通过 --fetch 参数显式触发:
   - --fetch all   增量拉取所有 A 股历史数据 (已覆盖的跳过, 缺失区间补齐);
   - --fetch 代码  只拉取指定股票 (6 位代码) 历史数据;
4. 同时启动两个服务:
   - Web 服务 (Flask + SSE):   默认端口 7776, 可用 --port 修改;
   - MCP 服务 (Streamable HTTP): 默认端口 8005, 可用 --mcp-port 修改。

用法:
    python A-shares.py                          # 默认端口 7776 / MCP 8005
    python A-shares.py --fetch all              # 启动前增量拉取全部股票历史数据
    python A-shares.py --fetch 600519           # 启动前只拉取贵州茅台历史数据
    python A-shares.py --port 8888 --mcp-port 9000
"""

from __future__ import annotations

import argparse
import logging
import threading

from tqdm import tqdm

from mcp_server.stock_mcp import create_mcp_server
from modules.app import create_app
from modules.db import Database
from modules.logger import get_logger, setup_logging
from modules.stock_data import ensure_daily_history, get_stock_list, norm_date, today

log = get_logger("main")

DEFAULT_WEB_PORT = 7776
DEFAULT_MCP_PORT = 8005


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A股股票价格展示系统 (Web + MCP)")
    parser.add_argument("--port", type=int, default=DEFAULT_WEB_PORT, help=f"Web 前端端口 (默认 {DEFAULT_WEB_PORT})")
    parser.add_argument("--mcp-port", type=int, default=DEFAULT_MCP_PORT, help=f"MCP 服务端口 (默认 {DEFAULT_MCP_PORT})")
    parser.add_argument("--host", default="0.0.0.0", help="Web 服务监听地址 (默认 0.0.0.0)")
    parser.add_argument("--db", default=None, help="SQLite 数据库文件路径 (默认 ./db/stock.db)")
    parser.add_argument(
        "--fetch", default=None,
        help="启动前下载历史数据: all=全部股票, 或 6 位股票代码=单只股票 (默认不下载)",
    )
    return parser.parse_args()


def preload_all(db: Database, end: str | None = None) -> None:
    """增量拉取所有 A 股历史数据, 显示简易进度条。

    已覆盖到 end 的股票跳过; 库中缺失的区间通过 ensure_daily_history 从上市日起补齐。
    """
    log.info("开始拉取全部 A 股股票列表...")
    stocks = get_stock_list(db, force_refresh=True)
    end_norm = norm_date(end or today())
    log.info("共 %d 只股票, 开始增量预加载历史数据至 %s ...", len(stocks), end_norm)

    ok, failed = 0, 0
    for s in tqdm(stocks, desc="增量预加载历史数据", unit="只", ncols=90):
        try:
            ensure_daily_history(db, s["code"], end_norm)
            ok += 1
        except Exception as exc:  # 单只失败不中断整体
            failed += 1
            log.debug("股票 %s 预加载失败: %s", s["code"], exc)
    log.info("预加载完成: 成功 %d 只, 失败 %d 只", ok, failed)


def start_mcp_server(db: Database, port: int) -> threading.Thread:
    mcp = create_mcp_server(db, port=port)
    t = threading.Thread(target=mcp.run, kwargs={"transport": "streamable-http"}, name="mcp-server", daemon=True)
    t.start()
    log.info("MCP 服务已启动: http://0.0.0.0:%d/mcp (Streamable HTTP, Stateless, 纯JSON)", port)
    return t


def main() -> None:
    args = parse_args()
    setup_logging(logging.INFO)

    db = Database(args.db) if args.db else Database()

    get_stock_list(db)  # 保证股票列表可用（有缓存则读缓存）

    if args.fetch:
        if args.fetch == "all":
            preload_all(db)
        elif args.fetch.isdigit() and len(args.fetch) == 6:
            ensure_daily_history(db, args.fetch)
        else:
            log.error("--fetch 参数无效: %r (应为 all 或 6 位股票代码)", args.fetch)

    start_mcp_server(db, port=args.mcp_port)

    app = create_app(db)
    log.info("Web 服务启动: http://%s:%d", args.host, args.port)
    try:
        from werkzeug.serving import make_server

        server = make_server(args.host, args.port, app, threaded=True)
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("收到 Ctrl+C, 正在退出...")
    finally:
        db.close()


if __name__ == "__main__":
    main()