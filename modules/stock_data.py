"""股票数据服务层：akshare 拉取 + SQLite 缓存。

缓存策略（"优先读库，不够再下载"）：
1. 查询数据库 [start, end] 区间数据；
2. 若该股票在库的覆盖范围（最早/最晚日期）完整包含请求区间，直接返回缓存；
3. 否则通过 akshare 下载全区间数据并写库，返回合并去重后的结果。
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Iterable, Mapping

import akshare as ak
import requests

from modules.db import Database
from modules.logger import get_logger

log = get_logger("stock_data")

# 数据源（东财）为外部 HTTP 接口, 瞬态断线/限流常见, 网络层失败重试次数
_AKSHARE_RETRIES = 3

# 每次 akshare 请求成功后的间隔（秒）, 限制行情接口调用频率, 避免被封 IP/限流
_AKSHARE_REQUEST_INTERVAL = 10.0

_COLUMN_MAP = {
    "date": "date",
    "open": "open",
    "close": "close",
    "high": "high",
    "low": "low",
    "volume": "volume",
    "amount": "amount",
}


def to_sina_symbol(code: str) -> str:
    """把 6 位 A 股代码转为新浪行情 symbol（sh/sz 前缀），如 000001 -> sz000001。

    规则: 6 开头(沪市/科创板)用 sh, 其余(深市/创业板)用 sz。
    """
    code = str(code).zfill(6)
    prefix = "sh" if code.startswith("6") else "sz"
    return f"{prefix}{code}"


# ---------- 日期工具 ----------

# 请求起点下限: 早于上市日的请求会被数据源忽略并返回上市日起的数据, 故用此值覆盖一切 A 股
_MIN_HISTORY_START = "1990-01-01"


def as_float(value: object) -> float:
    """SQLite 取出的值转 float；None/空值返回 0.0。"""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        return float(value)
    return 0.0


def norm_date(value: str) -> str:
    """把 'YYYYMMDD' 或 'YYYY-MM-DD' 规范化为 'YYYY-MM-DD'，非法输入抛 ValueError。"""
    s = str(value).strip().replace("-", "")
    if len(s) != 8 or not s.isdigit():
        raise ValueError(f"日期格式不正确: {value!r}，应为 YYYY-MM-DD 或 YYYYMMDD")
    d = dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    return d.isoformat()


def akshare_date(value: str) -> str:
    """转换为 akshare 需要的 YYYYMMDD 格式。"""
    return norm_date(value).replace("-", "")


def today() -> str:
    return dt.date.today().isoformat()


# ---------- 股票代码名称表 ----------

def get_stock_list(db: Database, force_refresh: bool = False) -> list[dict[str, str]]:
    """获取全部 A 股 (code, name)。优先读库，库为空时通过 akshare 下载并缓存。"""
    cached = db.get_stocks()
    if cached and not force_refresh:
        log.info("股票列表命中缓存: %d 只", len(cached))
        return cached

    log.info("通过 akshare 拉取全部 A 股代码名称表...")
    df = ak.stock_info_a_code_name()
    rows = [(str(r["code"]), str(r["name"])) for r in df.to_dict("records")]
    db.upsert_stocks(rows)
    log.info("股票列表已更新: %d 只", len(rows))
    return db.get_stocks()


# ---------- 日线数据 ----------

def _normalize_hist_frame(df) -> list[dict[str, float | str]]:
    """把 akshare stock_zh_a_hist 返回的 DataFrame 转为统一字段的 dict 列表。"""
    out: list[dict[str, float | str]] = []
    for r in df.to_dict("records"):
        item: dict[str, float | str] = {}
        for src, dst in _COLUMN_MAP.items():
            if src in r and r[src] is not None and str(r[src]) not in ("", "nan", "None"):
                item[dst] = float(r[src]) if dst != "date" else norm_date(str(r[src]))
        if "date" in item:
            out.append(item)
    return out


def fetch_daily_from_akshare(db: Database, code: str, start: str, end: str) -> list[dict[str, float | str]]:
    """通过 akshare(新浪源) 下载 [start, end] 日线数据并写入数据库，返回原始下载结果。

    网络层失败（ConnectionError/Timeout）重试 _AKSHARE_RETRIES 次；确定性错误
    （参数/解析）不重试，直接上抛。
    """
    log.info("akshare 下载 %s 日线 %s ~ %s ...", code, start, end)
    df = None
    last_err: requests.exceptions.RequestException | None = None
    for attempt in range(1, _AKSHARE_RETRIES + 1):
        try:
            df = ak.stock_zh_a_daily(
                symbol=to_sina_symbol(code),
                start_date=akshare_date(start),
                end_date=akshare_date(end),
                adjust="",
            )
            break
        except requests.exceptions.RequestException as exc:
            last_err = exc
            if attempt < _AKSHARE_RETRIES:
                log.warning(
                    "akshare 请求失败(第 %d/%d 次): %s, %.1fs 后重试",
                    attempt, _AKSHARE_RETRIES, str(exc)[:100], attempt * 0.5,
                )
                time.sleep(attempt * 0.5)
    if df is None:
        assert last_err is not None
        raise ConnectionError(f"akshare 行情数据源不可用（可能被限流）: {last_err}") from last_err

    time.sleep(_AKSHARE_REQUEST_INTERVAL)
    rows = _normalize_hist_frame(df)
    if not rows:
        log.warning("akshare 未返回 %s 在 %s~%s 的数据（可能停牌或区间非交易日）", code, start, end)
    db.upsert_daily(code, rows)
    return rows


def fetch_daily(
    db: Database, code: str, start: str, end: str, force_refresh: bool = False
) -> list[dict[str, object]]:
    """获取 [start, end] 日线数据：优先缓存，缓存覆盖不完整时 akshare 补足。返回合并去重升序数据。"""
    start, end = norm_date(start), norm_date(end)
    if end < start:
        raise ValueError(f"结束日期 {end} 早于开始日期 {start}")

    if not force_refresh:
        cached = db.get_daily(code, start, end)
        hi = db.get_daily_coverage(code)[1]
        # 覆盖判断: 库中已有该区间数据, 且库内最晚日期 >= 结束日期。
        # 若股票上市晚于 start, 库内数据从上市日开始, 该区间已被完整覆盖;
        # 若上市早于 start 且库内最早日期 <= start, 同样完整覆盖。
        if cached and hi is not None and hi >= end:
            log.info("日线命中缓存: %s %s~%s (%d 条)", code, start, end, len(cached))
            return [{k: v for k, v in r.items()} for r in cached]

    # 缓存不足 -> akshare 补足
    fetched = fetch_daily_from_akshare(db, code, norm_date(start), norm_date(end))
    merged = _merge_dedup([*fetched, *db.get_daily(code, start, end)])
    log.info("日线已通过 akshare 补足: %s %s~%s (%d 条)", code, start, end, len(merged))
    return merged


def ensure_daily_history(db: Database, code: str, end: str | None = None) -> list[dict[str, object]]:
    """确保某股票从上市日起到 end(默认今天) 的日线数据完整入库, 缺失区间增量补齐。

    - 库中无该股数据: 从 _MIN_HISTORY_START 请求, 数据源返回上市日起的全部历史;
    - 库中有数据但未到 end: 只请求「库中最后一天之后 ~ end」的缺失区间;
    - 已覆盖到 end: 不做网络请求, 直接返回库中数据。
    """
    end = norm_date(end or today())
    lo, hi = db.get_daily_coverage(code)
    if hi is not None and hi >= end:
        log.info("股票 %s 日线已是最新(至 %s), 跳过请求", code, hi)
        return [{k: v for k, v in r.items()} for r in db.get_daily(code, _MIN_HISTORY_START, end)]

    if lo is None:
        fetch_start = _MIN_HISTORY_START
    else:
        assert hi is not None  # lo 非 None 时 hi 同源于同一查询, 必非 None
        fetch_start = (dt.date.fromisoformat(hi) + dt.timedelta(days=1)).isoformat()
    log.info("股票 %s 增量请求 %s ~ %s ...", code, fetch_start, end)
    fetched = fetch_daily_from_akshare(db, code, fetch_start, end)
    rows = _merge_dedup([*fetched, *db.get_daily(code, _MIN_HISTORY_START, end)])
    log.info("股票 %s 日线已补齐至 %s (%d 条)", code, end, len(rows))
    return rows


def _merge_dedup(rows: Iterable[Mapping[str, object]]) -> list[dict[str, object]]:
    """按 date 去重合并并升序排序。"""
    seen: dict[str, dict[str, object]] = {}
    for r in rows:
        seen[str(r["date"])] = dict(r)
    return [seen[k] for k in sorted(seen)]


def get_daily_for_chart(db: Database, code: str, start: str, end: str) -> list[dict[str, object]]:
    """画图用数据：与 fetch_daily 相同，但抛 ValueError 解析参数错误。"""
    return fetch_daily(db, code, norm_date(start), norm_date(end))


# ---------- 单日价格（MCP 工具用） ----------

def _fetch_supplement(db: Database, code: str, date: str) -> None:
    """为单个日期补数据：从 [date-400天, date] 拉取以保证覆盖该日（含整年交易日）。"""
    start = (dt.date.fromisoformat(date) - dt.timedelta(days=400)).isoformat()
    fetch_daily_from_akshare(db, code, start, date)


def lookup_price(db: Database, code_or_name: str, date: str) -> dict[str, object]:
    """查询某只股票（代码或名称）在特定日期的 OHLC。

    - 数据库无该日数据时，先通过 akshare 补足再查询；
    - 该日无交易（停牌/周末/节假日）时，返回该日期之前最近的交易日数据
      （date 字段为实际返回的日期）；
    - 该日之前也无任何数据（尚未上市）时，返回空 dict。
    """
    date = norm_date(date)
    if date > today():
        raise ValueError(f"查询日期 {date} 超过当天日期 {today()}，无法查询未来价格")

    stock = db.find_stock(code_or_name)
    if stock is None:
        raise ValueError(f"未找到股票: {code_or_name!r}（请用 6 位代码或准确名称）")
    code = stock["code"]

    cached = db.get_daily_on(code, date)
    if cached:
        cached["stock_code"] = code
        cached["stock_name"] = stock["name"]
        return cached

    log.info("数据库缺少 %s 在 %s 的数据，通过 akshare 补足...", code, date)
    _fetch_supplement(db, code, date)

    row = db.get_daily_on(code, date)
    if row is None:
        row = db.get_daily_before(code, date)
        if row is None:
            log.info("%s 在 %s 及之前均无交易数据（可能尚未上市）", code, date)
            return {}
        log.info("%s 在 %s 无交易数据，返回最近日期 %s", code, date, row["date"])
    row["stock_code"] = code
    row["stock_name"] = stock["name"]
    return row