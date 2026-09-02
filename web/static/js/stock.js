/* A股K线前端: 日期/股票输入 + ECharts 前端渲染 K线图 + 成交量 */
"use strict";

const $ = (id) => document.getElementById(id);

const DEFAULT_CODE = "000001";
const DEFAULT_NAME = "平安银行";

const RED = "#e03e3e";   // 中国习惯: 涨=红
const GREEN = "#1aab6d";  // 跌=绿

const state = {
  code: DEFAULT_CODE,
  name: DEFAULT_NAME,
  start: "",
  end: "",
  dates: [],
  kline: [],
  stockDates: {},   // code -> 上市日(数据最早日期)
  stockNames: {},
};

let chart = null;

function isoDate(d) {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

function setStatus(text, isError) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("error", !!isError);
}

async function loadStocks() {
  try {
    const res = await fetch("/api/stocks");
    const data = await res.json();
    const dl = $("stock-list");
    dl.innerHTML = "";
    const dates = {};
    const names = {};
    for (const s of data.stocks || []) {
      const opt = document.createElement("option");
      opt.value = `${s.code} ${s.name}`;
      dl.appendChild(opt);
      if (s.listing_date) dates[s.code] = s.listing_date;
      names[s.code] = s.name;
    }
    state.stockDates = dates;
    state.stockNames = names;
    applyListingDate(currentCode());
  } catch (e) {
    console.warn("股票列表加载失败:", e);
  }
}

function lookupCode(raw) {
  const text = String(raw || "").trim();
  const m = text.match(/\b(\d{6})\b/);
  if (m) return m[1];
  const hit = Object.keys(state.stockNames).find((c) => state.stockNames[c] === text);
  return hit || text;
}

function currentCode() {
  return lookupCode($("stock-input").value) || state.code;
}

function applyListingDate(code) {
  const ld = state.stockDates[code];
  if (ld) $("start-date").value = ld;
}

function currentRange() {
  let start = $("start-date").value || isoDate(new Date(Date.now() - 365 * 86400e3));
  let end = $("end-date").value || isoDate(new Date());
  if (start > end) { const t = start; start = end; end = t; }
  return { start, end };
}

/* 加载对话框: 显隐 + 进度文本 */
function setLoading(show, detail) {
  const ov = $("loading-overlay");
  if (!ov) return;
  ov.classList.toggle("show", !!show);
  ov.setAttribute("aria-hidden", show ? "false" : "true");
  if (detail != null) $("loading-detail").textContent = detail;
}

/* 请求 K 线数据并渲染 */
async function requestChart() {
  const { start, end } = currentRange();
  const code = currentCode();
  setLoading(true, `${code} ${start} ~ ${end}`);
  setStatus("加载中…");
  try {
    const res = await fetch(
      `/api/kline?code=${encodeURIComponent(code)}&start=${start}&end=${end}`
    );
    setLoading(true, "正在渲染K线图…");
    const data = await res.json();
    if (data.error) { setStatus(data.error, true); setLoading(false); return; }
    state.code = data.code;
    state.name = data.name;
    state.start = data.start;
    state.end = data.end;
    state.dates = data.kline.map((r) => r.date);
    state.kline = data.kline;
    // 首次加载该股且后端未提供上市日时, 用返回数据最早日期回填
    if (data.kline.length && !state.stockDates[data.code]) {
      state.stockDates[data.code] = data.kline[0].date;
    }
    renderChart();
    setStatus(`${data.code} ${data.name}  ${data.count} 个交易日  (${data.start} ~ ${data.end})`);
    setLoading(false);
  } catch (e) {
    setStatus("图表请求失败: " + e.message, true);
    setLoading(false);
  }
}

/* 用 ECharts 渲染 K 线 + 成交量 */
function renderChart() {
  if (state.kline.length === 0) return;
  if (!chart) {
    chart = echarts.init($("chart"));
    window.addEventListener("resize", () => chart && chart.resize());
  }

  // 成交量柱子颜色随涨跌
  const volumeData = state.kline.map((r) => {
    return {
      value: r.volume,
      itemStyle: { color: r.close >= r.open ? RED : GREEN },
    };
  });

  const option = {
    animation: false,
    legend: { data: ["日K", "成交量"], top: 4 },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross" },
      formatter: (params) => {
        const p = params[0];
        const r = state.kline[p.dataIndex];
        if (!r) return "";
        const color = r.close >= r.open ? RED : GREEN;
        const chg = r.open !== 0 ? (((r.close - r.open) / r.open) * 100).toFixed(2) : "0.00";
        const vol = r.volume >= 1e8 ? (r.volume / 1e8).toFixed(2) + "亿" : Math.round(r.volume / 1e4) + "万";
        return (
          `<div style="font-weight:bold">${r.date}</div>` +
          `开盘: ${r.open.toFixed(2)}<br>` +
          `最高: <span style="color:${color}">${r.high.toFixed(2)}</span><br>` +
          `最低: ${r.low.toFixed(2)}<br>` +
          `收盘: <span style="color:${color}">${r.close.toFixed(2)}</span> (${chg}%)<br>` +
          `成交量: ${vol}`
        );
      },
    },
    grid: [
      { left: 60, right: 20, top: 40, height: "55%" },
      { left: 60, right: 20, top: "75%", height: "16%" },
    ],
    xAxis: [
      {
        type: "category",
        data: state.dates,
        boundaryGap: true,
        axisLine: { onZero: false },
        splitLine: { show: false },
        min: "dataMin",
        max: "dataMax",
      },
      {
        type: "category",
        gridIndex: 1,
        data: state.dates,
        boundaryGap: true,
        axisLine: { onZero: false },
        axisLabel: { show: false },
        min: "dataMin",
        max: "dataMax",
      },
    ],
    yAxis: [
      {
        scale: true,
        splitArea: { show: true },
        splitLine: { lineStyle: { color: "#f0f0f0" } },
      },
      {
        scale: true,
        gridIndex: 1,
        splitNumber: 2,
        axisLabel: {
          formatter: (v) => (v >= 1e8 ? (v / 1e8).toFixed(1) + "亿" : Math.round(v / 1e4) + "万"),
        },
        splitLine: { show: false },
      },
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1], start: 50, end: 100 },
      {
        show: true,
        xAxisIndex: [0, 1],
        type: "slider",
        top: "93%",
        start: 50,
        end: 100,
      },
    ],
    series: [
      {
        name: "日K",
        type: "candlestick",
        data: state.kline.map((r) => [r.open, r.close, r.low, r.high]),
        itemStyle: {
          color: RED,          // 阳线填充(涨=红)
          color0: GREEN,       // 阴线填充(跌=绿)
          borderColor: RED,
          borderColor0: GREEN,
        },
      },
      {
        name: "成交量",
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: volumeData,
      },
    ],
  };

  chart.setOption(option, true);
}

function initDates() {
  $("end-date").value = isoDate(new Date());
  $("start-date").value = isoDate(new Date(Date.now() - 365 * 86400e3));
  $("stock-input").value = `${DEFAULT_CODE} ${DEFAULT_NAME}`;
}

window.addEventListener("DOMContentLoaded", () => {
  initDates();
  loadStocks();
  $("load-btn").addEventListener("click", requestChart);
  $("stock-input").addEventListener("change", () => applyListingDate(currentCode()));
  $("stock-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { applyListingDate(currentCode()); requestChart(); }
  });
  requestChart();
});
