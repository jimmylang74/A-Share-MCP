"""Flask Web 应用：REST API + SSE 实时推送。

通信模型：
- 前端通过 GET /api/kline 获取原始 OHLC+成交量 JSON，由 ECharts 在前端渲染 K 线；
- 保留 GET/POST /api/chart 与 GET /api/stream (SSE)：旧式后端 matplotlib 渲染
  PNG 图片（含 ax.axvline 悬停线）并通过 SSE 广播 chart 事件，供其他客户端使用。
"""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_file
from flask.json.provider import DefaultJSONProvider

from modules.db import Database
from modules.logger import get_logger
from modules.plot import render_kline, save_kline_png
from modules.stock_data import as_float, fetch_daily, get_stock_list, norm_date

log = get_logger("app")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
_CHARTS_DIR = Path(__file__).resolve().parent.parent / "db" / "charts"
_HEARTBEAT_INTERVAL = 15.0


class Broadcaster:
    """进程内 SSE 广播器：/api/stream 订阅者通过队列接收事件。"""

    def __init__(self) -> None:
        self._subscribers: dict[str, queue.Queue[str]] = {}
        self._lock = threading.Lock()

    def subscribe(self) -> tuple[str, queue.Queue[str]]:
        sid = uuid.uuid4().hex
        q: queue.Queue[str] = queue.Queue(maxsize=64)
        with self._lock:
            self._subscribers[sid] = q
        log.info("SSE 客户端接入: %s (当前 %d 个)", sid, len(self._subscribers))
        return sid, q

    def unsubscribe(self, sid: str) -> None:
        with self._lock:
            self._subscribers.pop(sid, None)
        log.info("SSE 客户端断开: %s (剩余 %d 个)", sid, len(self._subscribers))

    def publish(self, event: str, data: dict[str, object]) -> int:
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        with self._lock:
            sids = list(self._subscribers)
        for sid in sids:
            try:
                self._subscribers[sid].put_nowait(payload)
            except queue.Full:
                log.warning("SSE 订阅队列已满, 丢弃消息: %s", sid)
        log.info("SSE 广播事件 %s 到 %d 个客户端", event, len(sids))
        return len(sids)


broadcaster = Broadcaster()


def create_app(db: Database) -> Flask:
    app = Flask(__name__)
    # 类型存根只声明 JSONProvider; ensure_ascii 仅在 DefaultJSONProvider 上
    assert isinstance(app.json, DefaultJSONProvider)
    app.json.ensure_ascii = False

    @app.get("/")
    def index():
        return send_file(WEB_DIR / "index.html")

    @app.route("/static/js/<path:filename>")
    def static_js(filename: str):
        return send_file(WEB_DIR / "static" / "js" / filename)

    @app.get("/api/stocks")
    def api_stocks():
        dates = db.get_stock_listing_dates()
        stocks = [
            {"code": s["code"], "name": s["name"], "listing_date": dates.get(s["code"])}
            for s in get_stock_list(db)
        ]
        return jsonify({"stocks": stocks})

    def _kline_payload(code: str, start: str, end: str) -> dict[str, object]:
        rows = fetch_daily(db, code, start, end)
        stock = db.find_stock(code)
        name = stock["name"] if stock else code
        if not rows:
            raise ValueError(f"股票 {code} 在 {start}~{end} 无任何数据")
        return {
            "code": code,
            "name": name,
            "start": start,
            "end": end,
            "count": len(rows),
            "kline": [
                {
                    "date": str(r["date"]),
                    "open": as_float(r.get("open")),
                    "high": as_float(r.get("high")),
                    "low": as_float(r.get("low")),
                    "close": as_float(r.get("close")),
                    "volume": as_float(r.get("volume")),
                }
                for r in rows
            ],
        }

    @app.get("/api/kline")
    def api_kline():
        try:
            code = (request.args.get("code") or "").strip()
            if not code:
                raise ValueError("缺少股票代码 (code)")
            start = norm_date(request.args.get("start") or "")
            end = norm_date(request.args.get("end") or "")
            if end < start:
                raise ValueError(f"结束日期 {end} 早于开始日期 {start}")
            return jsonify(_kline_payload(code, start, end))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    def _parse_chart_request(args) -> tuple[str, str, str, int | None]:
        code = (args.get("code") or "").strip()
        if not code:
            raise ValueError("缺少股票代码 (code)")
        start = norm_date(args.get("start") or "")
        end = norm_date(args.get("end") or "")
        if end < start:
            raise ValueError(f"结束日期 {end} 早于开始日期 {start}")
        hover_raw = args.get("hover")
        hover: int | None = int(hover_raw) if hover_raw not in (None, "", "null") else None
        return code, start, end, hover

    def _chart_payload(code: str, start: str, end: str, hover: int | None) -> dict[str, object]:
        rows = fetch_daily(db, code, start, end)
        stock = db.find_stock(code)
        name = stock["name"] if stock else code
        if not rows:
            raise ValueError(f"股票 {code} 在 {start}~{end} 无任何数据")
        result = render_kline(rows, code, name, start, end, hover_index=hover)
        return {
            "code": code,
            "name": name,
            "start": start,
            "end": end,
            "image": result["image_base64"],
            "dates": result["dates"],
            "plot_x_frac": result["plot_x_frac"],
            "hover": result["hover"],
            "count": result["count"],
        }

    @app.post("/api/chart")
    def api_chart():
        try:
            body = request.get_json(silent=True) or {}
            code, start, end, hover = _parse_chart_request(body)
            payload = _chart_payload(code, start, end, hover)
            broadcaster.publish("chart", payload)
            return jsonify(payload)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/chart")
    def api_chart_get():
        try:
            code, start, end, hover = _parse_chart_request(request.args)
            return jsonify(_chart_payload(code, start, end, hover))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/save-chart")
    def api_save_chart():
        try:
            body = request.get_json(silent=True) or {}
            code, start, end, hover = _parse_chart_request(body)
            rows = fetch_daily(db, code, start, end)
            stock = db.find_stock(code)
            name = stock["name"] if stock else code
            if not rows:
                raise ValueError(f"股票 {code} 在 {start}~{end} 无任何数据")
            _CHARTS_DIR.mkdir(parents=True, exist_ok=True)
            path = save_kline_png(
                rows, code, name, start, end, hover_index=hover,
                path=str(_CHARTS_DIR / f"{code}_{start}_{end}.png"),
            )
            log.info("保存图片请求完成: %s", path)
            return jsonify({"ok": True, "path": path})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/stream")
    def api_stream():
        sid, q = broadcaster.subscribe()

        def generate():
            try:
                yield ": connected\n\n"
                while True:
                    try:
                        msg = q.get(timeout=_HEARTBEAT_INTERVAL)
                        yield msg
                    except queue.Empty:
                        yield ": ping\n\n"
            finally:
                broadcaster.unsubscribe(sid)

        return Response(
            generate(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.errorhandler(Exception)
    def _unexpected(exc: Exception):
        log.exception("未捕获异常: %s", exc)
        return jsonify({"error": f"服务器内部错误: {exc}"}), 500

    return app