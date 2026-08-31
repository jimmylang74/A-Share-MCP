"""K 线图渲染模块（matplotlib Agg 无头模式）。

支持鼠标悬停：
- 根据悬停索引调用 ax.axvline() 绘制虚线；
- 在鼠标（悬停 K 线）旁绘制带半透明底色的小矩形阴影区域，显示当天 OHLC 价格。

返回内容同时携带绘图区在图片中的横向位置比例 (plot_x_frac)，供前端把
鼠标像素坐标精确换算为 K 线数据索引。
"""

from __future__ import annotations

import base64
import io
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TypedDict

import matplotlib

matplotlib.use("Agg")

import matplotlib.patches
import matplotlib.pyplot as plt
from matplotlib import font_manager

from modules.logger import get_logger
from modules.stock_data import as_float

log = get_logger("plot")

RED = "#e03e3e"      # 中国习惯: 涨=红
GREEN = "#1aab6d"    # 跌=绿
GRID = "#e6e6e6"

_FIG_WIDTH_INCH = 11.0


class ChartResult(TypedDict):
    image_base64: str
    image_png: bytes
    dates: list[str]
    plot_x_frac: list[float]
    width_px: int
    hover: str | None
    count: int


def _setup_cjk_font() -> None:
    candidates = ["WenQuanYi Zen Hei", "Noto Sans CJK SC", "Source Han Sans SC", "SimHei", "Microsoft YaHei"]
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in candidates:
        if name in available:
            plt.rcParams["font.sans-serif"] = [name, "DejaVu Sans"]
            plt.rcParams["axes.unicode_minus"] = False
            log.info("K线图使用中文字体: %s", name)
            return
    log.warning("未找到中文字体，图表中文可能显示为方块。请安装 fonts-wqy-zenhei / noto-cjk")


_setup_cjk_font()


def _draw_candles(ax, df: list[dict[str, float | str]], x: list[int], width: float = 0.62) -> None:
    for i, row in enumerate(df):
        xi = x[i]
        open_ = float(row["open"])
        close = float(row["close"])
        high = float(row["high"])
        low = float(row["low"])
        color = RED if close >= open_ else GREEN
        ax.vlines(xi, low, high, color=color, linewidth=1)
        ax.add_patch(
            matplotlib.patches.Rectangle(
                (xi - width / 2, min(open_, close)), width, max(abs(close - open_), 0.01),
                facecolor=color, edgecolor=color,
            )
        )


def _typed_rows(rows: Iterable[Mapping[str, object]]) -> list[dict[str, float | str]]:
    return [
        {
            "date": str(r["date"]),
            "open": as_float(r["open"]),
            "high": as_float(r["high"]),
            "low": as_float(r["low"]),
            "close": as_float(r["close"]),
            "volume": as_float(r["volume"]),
        }
        for r in rows
    ]


def _format_ohlc(row: dict[str, float | str]) -> str:
    return (
        f"{row['date']}  开 {float(row['open']):.2f}  高 {float(row['high']):.2f} "
        f"低 {float(row['low']):.2f}  收 {float(row['close']):.2f}"
    )


def render_kline(
    rows: list[dict[str, object]],
    code: str,
    name: str,
    start: str,
    end: str,
    hover_index: int | None = None,
    dpi: int = 100,
) -> ChartResult:
    if not rows:
        raise ValueError(f"股票 {code} 在 {start}~{end} 区间无数据")

    df = _typed_rows(rows)
    n = len(df)
    x = list(range(n))

    fig, (ax_price, ax_vol) = plt.subplots(
        2, 1, figsize=(_FIG_WIDTH_INCH, 6.2), dpi=dpi, sharex=True,
        gridspec_kw={"height_ratios": [3, 1], "hspace": 0.06},
    )

    _draw_candles(ax_price, df, x)
    ax_price.set_title(f"{code} {name}  ({start} ~ {end})", fontsize=13, pad=10)
    ax_price.grid(True, color=GRID, linestyle="-", linewidth=0.5, alpha=0.6)
    ax_price.set_ylabel("价格 (元)")

    volumes = [float(r["volume"]) for r in df]
    colors = [RED if float(r["close"]) >= float(r["open"]) else GREEN for r in df]
    ax_vol.bar(x, volumes, color=colors, width=0.62, alpha=0.8)
    ax_vol.grid(True, color=GRID, linestyle="-", linewidth=0.5, alpha=0.6)
    ax_vol.set_ylabel("成交量")

    ticks = x[:: max(1, n // 8)]
    ax_price.set_xticks(ticks)
    ax_price.set_xticklabels([str(df[i]["date"])[5:] for i in ticks], rotation=0, fontsize=9)
    ax_vol.set_xlim(-0.8, n - 0.2)

    hover_text: str | None = None
    if hover_index is not None:
        hover_index = max(0, min(int(hover_index), n - 1))
        row = df[hover_index]
        ax_price.axvline(hover_index, color="#7a7a7a", linestyle="--", linewidth=1.2, alpha=0.9, zorder=4)
        ax_vol.axvline(hover_index, color="#7a7a7a", linestyle="--", linewidth=1.2, alpha=0.9, zorder=4)
        hover_text = _format_ohlc(row)
        high_px = float(row["high"])
        ax_price.annotate(
            hover_text,
            xy=(hover_index, high_px),
            xytext=(hover_index + n * 0.015, high_px),
            fontsize=9,
            color="#333333",
            bbox=dict(boxstyle="round,pad=0.45", facecolor="#fff8d6", edgecolor="#c9a86a", alpha=0.9),
            arrowprops=dict(arrowstyle="->", color="#999999", lw=0.8),
            zorder=6,
        )

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="white")
    plt.close(fig)
    png = buf.getvalue()

    x0, x1 = ax_price.get_position().x0, ax_price.get_position().x1
    return {
        "image_base64": base64.b64encode(png).decode("ascii"),
        "image_png": png,
        "dates": [str(r["date"]) for r in df],
        "plot_x_frac": [float(x0), float(x1)],
        "width_px": int(_FIG_WIDTH_INCH * dpi),
        "hover": hover_text,
        "count": n,
    }


def save_kline_png(
    rows: list[dict[str, object]],
    code: str,
    name: str,
    start: str,
    end: str,
    hover_index: int | None = None,
    path: str | None = None,
) -> str:
    result = render_kline(rows, code, name, start, end, hover_index=hover_index)
    if path is None:
        out_dir = Path(__file__).resolve().parent.parent / "db" / "charts"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = str(out_dir / f"{code}_{start}_{end}.png")
    with open(path, "wb") as f:
        f.write(result["image_png"])
    log.info("K线图已保存: %s", path)
    return path