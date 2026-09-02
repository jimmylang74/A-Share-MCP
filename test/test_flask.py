"""Flask Web 端点测试: stocks、chart、save-chart、SSE stream。"""

import base64
import json

import pytest

from modules.app import _CHARTS_DIR, create_app


@pytest.fixture
def client(db, fake_ak, tmp_path, monkeypatch):
    monkeypatch.setattr("modules.app._CHARTS_DIR", tmp_path)
    app = create_app(db)
    app.testing = True
    return app.test_client()


def test_index_serves_html(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"<html" in resp.data


def test_api_stocks(client, db):
    resp = client.get("/api/stocks")
    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["stocks"]) == 2
    assert body["stocks"][0] == {"code": "000001", "name": "平安银行", "listing_date": None}


def test_api_stocks_includes_listing_date(client, db):
    db.upsert_stocks([("000001", "平安银行")])
    db.upsert_daily(
        "000001",
        [
            {"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5, "close": 9.5, "volume": 100},
            {"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200},
        ],
    )
    resp = client.get("/api/stocks")
    assert resp.status_code == 200
    stocks = {s["code"]: s for s in resp.get_json()["stocks"]}
    assert stocks["000001"]["listing_date"] == "2024-01-02"


class TestChart:
    @pytest.fixture(autouse=True)
    def seed(self, db):
        db.upsert_stocks([("000001", "平安银行")])

    def test_chart_missing_code(self, client):
        resp = client.post("/api/chart", json={"start": "2024-01-01", "end": "2024-01-31"})
        assert resp.status_code == 400
        assert "缺少股票代码" in resp.get_json()["error"]

    def test_chart_invalid_date(self, client):
        resp = client.post(
            "/api/chart", json={"code": "000001", "start": "bad", "end": "2024-01-31"}
        )
        assert resp.status_code == 400

    def test_chart_reversed_range(self, client):
        resp = client.post(
            "/api/chart", json={"code": "000001", "start": "2024-01-31", "end": "2024-01-01"}
        )
        assert resp.status_code == 400
        assert "早于开始日期" in resp.get_json()["error"]

    def test_chart_renders_kline(self, client, db):
        db.upsert_daily(
            "000001",
            [
                {"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5, "close": 9.5, "volume": 100},
                {"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200},
                {"date": "2024-01-04", "open": 10.0, "high": 11.0, "low": 9.5, "close": 10.5, "volume": 200},
                {"date": "2024-01-05", "open": 10.5, "high": 11.5, "low": 10.0, "close": 11.0, "volume": 300},
            ],
        )
        resp = client.post(
            "/api/chart", json={"code": "000001", "start": "2024-01-01", "end": "2024-01-05"}
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["code"] == "000001"
        assert body["name"] == "平安银行"
        assert body["count"] == 4
        assert len(body["dates"]) == 4
        # 纯 base64 (前端自行拼接 data: 前缀), 解码后应为 PNG 魔数
        img = base64.b64decode(body["image"])
        assert img[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(body["image"]) > 500

    def test_chart_no_data(self, client):
        resp = client.post(
            "/api/chart", json={"code": "000001", "start": "2024-06-01", "end": "2024-06-30"}
        )
        assert resp.status_code == 400
        assert "无任何数据" in resp.get_json()["error"]

    def test_chart_get_works_with_query_args(self, client, db):
        db.upsert_daily(
            "000001",
            [
                {"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5, "close": 9.5, "volume": 100},
                {"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200},
                {"date": "2024-01-04", "open": 10.0, "high": 11.0, "low": 9.5, "close": 10.5, "volume": 200},
                {"date": "2024-01-05", "open": 10.5, "high": 11.5, "low": 10.0, "close": 11.0, "volume": 300},
            ],
        )
        resp = client.get("/api/chart?code=000001&start=2024-01-01&end=2024-01-05")
        assert resp.status_code == 200
        assert resp.get_json()["count"] == 4


class TestKline:
    @pytest.fixture(autouse=True)
    def seed(self, db):
        db.upsert_stocks([("000001", "平安银行")])
        db.upsert_daily(
            "000001",
            [
                {"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5, "close": 9.5, "volume": 100},
                {"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200},
                {"date": "2024-01-04", "open": 10.0, "high": 11.0, "low": 9.5, "close": 10.5, "volume": 250},
            ],
        )

    def test_kline_returns_raw_data(self, client):
        resp = client.get("/api/kline?code=000001&start=2024-01-01&end=2024-01-04")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["code"] == "000001"
        assert body["name"] == "平安银行"
        assert body["count"] == 3
        assert "image" not in body
        assert body["kline"][0] == {
            "date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5,
            "close": 9.5, "volume": 100.0,
        }

    def test_kline_missing_code(self, client):
        resp = client.get("/api/kline?start=2024-01-01&end=2024-01-05")
        assert resp.status_code == 400
        assert "缺少股票代码" in resp.get_json()["error"]

    def test_kline_no_data(self, client):
        resp = client.get("/api/kline?code=000001&start=2025-01-01&end=2025-01-31")
        assert resp.status_code == 400
        assert "无任何数据" in resp.get_json()["error"]

    def test_kline_reversed_range(self, client):
        resp = client.get("/api/kline?code=000001&start=2024-01-05&end=2024-01-01")
        assert resp.status_code == 400


class TestSaveChart:
    @pytest.fixture(autouse=True)
    def seed(self, db):
        db.upsert_stocks([("000001", "平安银行")])
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5, "close": 9.5, "volume": 100}],
        )

    def test_save_chart_writes_png(self, client):
        resp = client.post(
            "/api/save-chart",
            json={"code": "000001", "start": "2024-01-01", "end": "2024-01-31"},
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["ok"] is True
        assert body["path"].endswith("000001_2024-01-01_2024-01-31.png")
        import os

        assert os.path.exists(body["path"])

    def test_save_chart_bad_code(self, client):
        resp = client.post("/api/save-chart", json={"start": "2024-01-01", "end": "2024-01-31"})
        assert resp.status_code == 400


class TestSSEStream:
    def test_stream_event_source(self, client):
        resp = client.get("/api/stream", buffered=False)
        assert resp.status_code == 200
        assert resp.mimetype == "text/event-stream"
        assert resp.headers["Cache-Control"] == "no-cache"
        # 首帧是连接注释
        first = next(resp.response)
        assert b": connected" in first
        resp.close()

    def test_stream_receives_broadcast(self, client, db):
        resp = client.get("/api/stream", buffered=False)
        assert b": connected" in next(resp.response)
        # 发布一个 chart 事件
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-02", "open": 9.0, "high": 10.0, "low": 8.5, "close": 9.5, "volume": 100}],
        )
        client.post("/api/chart", json={"code": "000001", "start": "2024-01-01", "end": "2024-01-31"})
        frame = next(resp.response)
        assert b"event: chart" in frame
        resp.close()