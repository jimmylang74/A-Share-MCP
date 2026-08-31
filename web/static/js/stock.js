/* A股K线前端: 日期/股票输入 + SSE 实时接收图表 + 鼠标移动悬停定位 */
"use strict";

const $ = (id) => document.getElementById(id);

const DEFAULT_CODE = "000001";
const DEFAULT_NAME = "平安银行";
const HOVER_DEBOUNCE_MS = 50;

const state = {
  code: DEFAULT_CODE,
  start: "",
  end: "",
  dates: [],
  plotX0: 0,          // 绘图区在图片中的左边界比例
  plotX1: 1,          // 绘图区在图片中的右边界比例
  count: 0,
  hoverTimer: null,
  lastHoverIndex: null,
};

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
    for (const s of data.stocks || []) {
      const opt = document.createElement("option");
      opt.value = `${s.code} ${s.name}`;
      dl.appendChild(opt);
    }
  } catch (e) {
    console.warn("股票列表加载失败:", e);
  }
}

/* 解析用户输入: "代码 名称" 或 "000001" 或 "平安银行" -> 6位代码 */
function resolveCode(raw) {
  const text = String(raw || "").trim();
  const m = text.match(/\b(\d{6})\b/);
  return m ? m[1] : text;
}

function currentCode() {
  return resolveCode($("stock-input").value) || state.code;
}

function currentRange() {
  let start = $("start-date").value || isoDate(new Date(Date.now() - 365 * 86400e3));
  let end = $("end-date").value || isoDate(new Date());
  if (start > end) { const t = start; start = end; end = t; }
  return { start, end };
}

function applyChartPayload(p) {
  if (!p || p.error) { setStatus((p && p.error) || "加载失败", true); return; }
  state.code = p.code;
  state.start = p.start;
  state.end = p.end;
  state.dates = p.dates || [];
  state.count = p.count || 0;
  state.plotX0 = (p.plot_x_frac && p.plot_x_frac[0]) || 0;
  state.plotX1 = (p.plot_x_frac && p.plot_x_frac[1]) || 1;
  $("chart-img").src = "data:image/png;base64," + p.image;
  setStatus(`${p.code} ${p.name}  ${p.count} 个交易日  (${p.start} ~ ${p.end})`);
}

/* 请求图表: hover 为 null 表示不画悬停线 (通过 SSE 广播接收) */
async function requestChart(hover) {
  const { start, end } = currentRange();
  try {
    const res = await fetch("/api/chart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        code: currentCode(),
        start,
        end,
        hover: hover === null || hover === undefined ? null : hover,
      }),
    });
    const data = await res.json();
    applyChartPayload(data);
  } catch (e) {
    setStatus("图表请求失败: " + e.message, true);
  }
}

/* 鼠标像素 -> K线索引 (依据服务端返回的绘图区比例精确定位) */
function pixelToIndex(clientX) {
  const img = $("chart-img");
  const rect = img.getBoundingClientRect();
  if (!state.count || rect.width === 0) return null;
  const frac = (clientX - rect.left) / rect.width;
  const plotSpan = state.plotX1 - state.plotX0;
  if (frac < state.plotX0 || frac > state.plotX1 || plotSpan <= 0) return null;
  const idx = Math.round(((frac - state.plotX0) / plotSpan) * (state.count - 1));
  return Math.max(0, Math.min(state.count - 1, idx));
}

function onMouseMove(e) {
  if (!state.count) return;
  const idx = pixelToIndex(e.clientX);
  if (idx === null) return;
  if (idx === state.lastHoverIndex) return;
  clearTimeout(state.hoverTimer);
  state.hoverTimer = setTimeout(() => {
    state.lastHoverIndex = idx;
    requestChart(idx).catch(() => {});
  }, HOVER_DEBOUNCE_MS);
}

function setupSSE() {
  const es = new EventSource("/api/stream");
  es.addEventListener("chart", (ev) => {
    try {
      applyChartPayload(JSON.parse(ev.data));
    } catch (err) {
      console.error("SSE chart 解析失败:", err);
    }
  });
  es.onopen = () => setStatus("SSE 已连接");
  es.onerror = () => setStatus("SSE 断开，重连中…", true);
}

async function saveImage() {
  setStatus("保存中…");
  try {
    const res = await fetch("/api/save-chart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        code: currentCode(),
        start: currentRange().start,
        end: currentRange().end,
        hover: state.lastHoverIndex,
      }),
    });
    const data = await res.json();
    if (data.error) { setStatus("保存失败: " + data.error, true); return; }
    setStatus("图片已保存: " + data.path);
  } catch (e) {
    setStatus("保存失败: " + e.message, true);
  }
}

function initDates() {
  $("end-date").value = isoDate(new Date());
  $("start-date").value = isoDate(new Date(Date.now() - 365 * 86400e3));
  $("stock-input").value = `${DEFAULT_CODE} ${DEFAULT_NAME}`;
}

window.addEventListener("DOMContentLoaded", () => {
  initDates();
  loadStocks();
  setupSSE();
  $("load-btn").addEventListener("click", () => {
    state.lastHoverIndex = null;
    requestChart(null);
  });
  $("save-btn").addEventListener("click", saveImage);
  const wrap = $("chart-wrap");
  wrap.addEventListener("mousemove", onMouseMove);
  wrap.addEventListener("mouseleave", () => {
    state.lastHoverIndex = null;
  });
  $("stock-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { state.lastHoverIndex = null; requestChart(null); }
  });

  /* RequestAnimationFrame 让图表先显示占位, 再发起首次加载 */
  requestAnimationFrame(() => requestChart(null));
});