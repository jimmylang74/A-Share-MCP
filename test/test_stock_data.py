"""数据服务层单元测试: 缓存优先、akshare 补足、单日价查询。"""

import pytest

from modules.stock_data import (
    ensure_daily_history,
    fetch_daily,
    get_stock_list,
    lookup_price,
    norm_date,
)


class TestGetStockList:
    def test_cache_hit_no_akshare(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        stocks = get_stock_list(db)
        assert stocks == [{"code": "000001", "name": "平安银行"}]
        assert fake_ak.list_calls == 0  # 命中缓存, 不调用 akshare

    def test_empty_cache_fetches(self, db, fake_ak):
        stocks = get_stock_list(db)
        assert len(stocks) == 2
        assert fake_ak.list_calls == 1
        # 第二次走缓存
        get_stock_list(db)
        assert fake_ak.list_calls == 1

    def test_force_refresh(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        get_stock_list(db, force_refresh=True)
        assert fake_ak.list_calls == 1


class TestFetchDailyCacheStrategy:
    def test_cache_hit_no_akshare(self, db, fake_ak):
        # 库中数据完整覆盖查询区间末尾 -> 命中缓存, 不调 akshare
        db.upsert_daily(
            "000001",
            [
                {"date": "2024-01-02", "open": 9, "high": 10, "low": 8.5, "close": 9.5, "volume": 1},
                {"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 1},
                {"date": "2024-01-04", "open": 10.0, "high": 11.0, "low": 9.5, "close": 10.5, "volume": 1},
                {"date": "2024-01-05", "open": 10.5, "high": 11.5, "low": 10.0, "close": 11.0, "volume": 1},
            ],
        )
        rows = fetch_daily(db, "000001", "2024-01-01", "2024-01-05")
        assert len(rows) == 4
        assert fake_ak.hist_calls == []  # 库中有数据且覆盖 -> 不调 akshare

    def test_empty_db_fetches_akshare(self, db, fake_ak):
        fetch_daily(db, "000001", "2024-01-01", "2024-01-31")
        assert len(fake_ak.hist_calls) == 1
        got = db.get_daily("000001", "2024-01-01", "2024-01-31")
        assert len(got) == 4  # akshare 数据已入库

    def test_partial_cache_fetches_missing(self, db, fake_ak):
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-02", "open": 9, "high": 10, "low": 8.5, "close": 9.5, "volume": 1}],
        )
        rows = fetch_daily(db, "000001", "2024-01-01", "2024-01-31")
        assert fake_ak.hist_calls == [{"symbol": "sz000001", "start_date": "20240101", "end_date": "20240131"}]
        dates = [str(r["date"]) for r in rows]
        assert "2024-01-02" in dates and "2024-01-05" in dates
        assert dates == sorted(dates)

    def test_merge_dedup(self, db, fake_ak):
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-03", "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1}],
        )
        rows = fetch_daily(db, "000001", "2024-01-01", "2024-01-31")
        dates = [r["date"] for r in rows]
        assert len(dates) == len(set(dates))  # 无重复日期

    def test_invalid_range_raises(self, db, fake_ak):
        with pytest.raises(ValueError):
            fetch_daily(db, "000001", "2024-02-01", "2024-01-01")

    def test_force_refresh_always_fetches(self, db, fake_ak):
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-02", "open": 9, "high": 10, "low": 8.5, "close": 9.5, "volume": 1}],
        )
        fetch_daily(db, "000001", "2024-01-01", "2024-01-31", force_refresh=True)
        assert len(fake_ak.hist_calls) == 1


class TestLookupPrice:
    def test_future_date_raises(self, db, fake_ak):
        today = "2999-01-01"
        with pytest.raises(ValueError, match="超过当天"):
            lookup_price(db, "000001", today)

    def test_unknown_stock_raises(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        with pytest.raises(ValueError, match="未找到股票"):
            lookup_price(db, "999999", "2024-01-03")

    def test_cached_day_returns(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-03", "open": 9.5, "high": 10.5, "low": 9.0, "close": 10.0, "volume": 200}],
        )
        price = lookup_price(db, "000001", "2024-01-03")
        assert price["close"] == 10.0
        assert price["stock_code"] == "000001"
        assert price["stock_name"] == "平安银行"
        assert fake_ak.hist_calls == []  # 命中缓存, 不触发 akshare

    def test_missing_day_fetches_akshare(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        price = lookup_price(db, "000001", "2024-01-04")
        assert len(fake_ak.hist_calls) == 1  # 缺数据 -> akshare 补足
        assert price["date"] == "2024-01-04"
        assert price["open"] == 10.0 and price["close"] == 10.5

    def test_lookup_by_name(self, db, fake_ak):
        db.upsert_stocks([("600519", "贵州茅台")])
        db.upsert_daily(
            "600519",
            [{"date": "2024-01-03", "open": 1700, "high": 1710, "low": 1690, "close": 1705, "volume": 100}],
        )
        price = lookup_price(db, "贵州茅台", "2024-01-03")
        assert price["stock_code"] == "600519"
        assert price["close"] == 1705

    def test_non_trading_day_returns_previous_close(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        price = lookup_price(db, "000001", "2024-06-01")  # 周六, 无交易
        assert len(fake_ak.hist_calls) == 1  # 缺数据 -> akshare 补足
        # 该日无交易 -> 返回最近一个交易日的价格, date 为实际日期
        assert price["date"] == "2024-01-05"
        assert price["close"] == 11.0

    def test_before_listing_returns_empty(self, db, fake_ak):
        db.upsert_stocks([("000001", "平安银行")])
        # 模拟: 补足后查询日及其之前均无数据（mock 无该区间数据）
        price = lookup_price(db, "000001", "1999-01-01")
        assert price == {}


class TestAkshareRetry:
    def test_transient_failure_retries_until_success(self, db, fake_ak):
        fake_ak.hist_fail_times = 2  # 前两次网络失败, 第三次成功
        rows = fetch_daily(db, "000001", "2024-01-01", "2024-01-31")
        assert len(fake_ak.hist_calls) == 3
        assert len(rows) == 4

    def test_persistent_failure_raises_after_retries(self, db, fake_ak):
        fake_ak.hist_fail_times = 99  # 持续失败
        with pytest.raises(ConnectionError, match="akshare 行情数据源不可用"):
            fetch_daily(db, "000001", "2024-01-01", "2024-01-31")
        assert len(fake_ak.hist_calls) == 3  # 3 次尝试后放弃


class TestEnsureDailyHistory:
    """ensure_daily_history: 库空拉全量、有数据只补缺失、已最新不请求。"""

    def test_no_data_fetches_from_min_start(self, db, fake_ak):
        rows = ensure_daily_history(db, "000001", "2024-01-31")
        assert fake_ak.hist_calls == [
            {"symbol": "sz000001", "start_date": "19900101", "end_date": "20240131"}
        ]
        assert len(rows) == 4  # mock 中 2024-01-02~05 全量返回

    def test_partial_data_fetches_only_missing(self, db, fake_ak):
        db.upsert_daily(
            "000001",
            [{"date": "2024-01-02", "open": 9, "high": 10, "low": 8.5, "close": 9.5, "volume": 1}],
        )
        rows = ensure_daily_history(db, "000001", "2024-01-31")
        # 只从库中最后一天(01-02)的下一天开始请求
        assert fake_ak.hist_calls == [
            {"symbol": "sz000001", "start_date": "20240103", "end_date": "20240131"}
        ]
        assert len(rows) == 4  # 库中 1 条 + 补齐 3 条, 去重合并

    def test_up_to_date_no_request(self, db, fake_ak):
        for d in ("2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"):
            db.upsert_daily(
                "000001",
                [{"date": d, "open": 9, "high": 10, "low": 8.5, "close": 9.5, "volume": 1}],
            )
        rows = ensure_daily_history(db, "000001", "2024-01-05")
        assert fake_ak.hist_calls == []  # 已覆盖到 end, 不做网络请求
        assert len(rows) == 4