"""A股股票价格展示系统 - 主程序。

启动流程:
1. 初始化日志与 SQLite 数据库 (./db/stock.db);
2. 通过 akshare 拉取全部 A 股代码/名称, 随后拉取所有股票历史数据 (tqdm 进度条);
3. 同时启动两个服务:
   - Web 服务 (Flask + SSE):   默认端口 7776, 可用 --port 修改;
   - MCP 服务 (Streamable HTTP): 默认端口 8005, 可用 --mcp-port 修改。

用法:
    python A-shares.py                          # 默认端口 7776 / MCP 8005
    python A-shares.py --port 8888 --mcp-port 9000
    python A-shares.py --no-preload             # 跳过全量历史预加载（离线/演示）
"""

from __future__ import annotations

import argparse
import logging
import threading
from datetime import date, timedelta

from tqdm import tqdm

from mcp_server.stock_mcp import create_mcp_server
from modules.app import create_app
from modules.db import Database
from modules.logger import get_logger, setup_logging
from modules.stock_data import fetch_daily, get_stock_list, norm_date

log = get_logger("main")

DEFAULT_WEB_PORT = 7776
DEFAULT_MCP_PORT = 8005
PRELOAD_DEFAULT_YEARS = 3


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A股股票价格展示系统 (Web + MCP)")
    parser.add_argument("--port", type=int, default=DEFAULT_WEB_PORT, help=f"Web 前端端口 (默认 {DEFAULT_WEB_PORT})")
    parser.add_argument("--mcp-port", type=int, default=DEFAULT_MCP_PORT, help=f"MCP 服务端口 (默认 {DEFAULT_MCP_PORT})")
    parser.add_argument("--host", default="127.0.0.1", help="Web 服务监听地址 (默认 127.0.0.1)")
    parser.add_argument("--db", default=None, help="SQLite 数据库文件路径 (默认 ./db/stock.db)")
    parser.add_argument("--preload-start", default=None, help="预加载开始日期 YYYY-MM-DD (默认近3年)")
    parser.add_argument("--preload-end", default=None, help="预加载结束日期 YYYY-MM-DD (默认今天)")
    parser.add_argument("--no-preload", action="store_true", help="跳过 akshare 全量历史预加载")
    return parser.parse_args()


def preload_all(db: Database, start: str, end: str) -> None:
    """拉取所有 A 股历史数据并写入缓存, 显示简易进度条。"""
    log.info("开始拉取全部 A 股股票列表...")
    stocks = get_stock_list(db, force_refresh=True)
    log.info("共 %d 只股票, 开始预加载 %s ~ %s 历史数据...", len(stocks), start, end)

    ok, failed = 0, 0
    for s in tqdm(stocks, desc="预加载历史数据", unit="只", ncols=90):
        try:
            fetch_daily(db, s["code"], norm_date(start), norm_date(end), force_refresh=True)
            ok += 1
        except Exception as exc:  # 单只失败不中断整体
            failed += 1
            log.debug("股票 %s 预加载失败: %s", s["code"], exc)
    log.info("预加载完成: 成功 %d 只, 失败 %d 只", ok, failed)


def start_mcp_server(db: Database, port: int) -> threading.Thread:
    mcp = create_mcp_server(db, port=port)
    t = threading.Thread(target=mcp.run, kwargs={"transport": "streamable-http"}, name="mcp-server", daemon=True)
    t.start()
    log.info("MCP 服务已启动: http://127.0.0.1:%d/mcp (Streamable HTTP, Stateless, 纯JSON)", port)
    return t


def main() -> None:
    args = parse_args()
    setup_logging(logging.INFO)

    db = Database(args.db) if args.db else Database()

    if not args.no_preload:
        end = norm_date(args.preload_end or date.today().isoformat())
        start = norm_date(args.preload_start or (date.today() - timedelta(days=365 * PRELOAD_DEFAULT_YEARS)).isoformat())
        preload_all(db, start, end)
    else:
        get_stock_list(db)  # 仍保证股票列表可用（有缓存则读缓存）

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