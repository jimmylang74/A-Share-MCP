# A股股票价格展示系统

前后端分离的 A 股（中国大陆）K 线展示系统：

- 后端 Python/Flask，提供 REST API（返回原始 OHLC+成交量 JSON，不渲染图片）；
- 前端 ECharts（本地 `echarts.min.js`）渲染 K 线图与成交量，支持缩放、平移与悬停查看 OHLC；
- 行情数据来自 akshare，SQLite 本地缓存（缓存优先，缺失区间自动补齐）；
- 内置 MCP 服务端：Streamable HTTP（Stateless）Transport、List/Tool 返回纯 JSON，供外部 MCP 客户端查询单日行情。

## 目录结构

```
A-shares.py                 # 主入口：启动 Web + MCP 两个服务
modules/
  logger.py                 # 日志（控制台 + 轮转文件 logs/app.log）
  db.py                     # SQLite 数据层（stocks / stock_daily 两张表）
  stock_data.py             # akshare 拉取、缓存策略、单日价查询 lookup_price
  plot.py                   # matplotlib K 线渲染（保存图片用）
  app.py                    # Flask 应用：REST API + SSE Broadcaster
mcp_server/
  stock_mcp.py              # MCP 服务端：query_stock_price 工具
web/
  index.html                # 前端页面
  static/js/stock.js        # 前端逻辑（ECharts K线/成交量渲染、请求数据）
  static/js/echarts.min.js  # ECharts 库（本地加载，无需联网）
db/                         # 运行时生成：stock.db + charts/*.png
test/                       # pytest 测试
```

## 安装

Python 3.12+，依赖：

```bash
pip install flask akshare matplotlib mcp pandas
```

中文字体：前端 K 线由浏览器 ECharts 渲染，不依赖系统字体。仅当使用 `/api/chart`、`/api/save-chart`（matplotlib）保存 PNG 时，系统需安装 CJK 字体（如 `fonts-wqy-zenhei`），否则图片中文会显示为方框。

## 运行

```bash
python3 A-shares.py
```

默认行为：

1. 启动时保证股票代码名称列表可用（有缓存读缓存，无缓存下载），**不**预加载历史数据；
2. 历史数据通过 `--fetch` 显式下载（增量：已覆盖的跳过，缺失区间补齐到今日）；
3. 启动 Web 服务（默认端口 **7776**）与 MCP 服务（默认端口 **8005**）；
4. Web/MCP 查询时若请求日期数据缺失，才按需通过 akshare 下载补齐。

### 命令行参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | `127.0.0.1` | 监听地址 |
| `--port` | `7776` | Web 前端端口 |
| `--mcp-port` | `8005` | MCP 服务端口 |
| `--db` | `db/stock.db` | SQLite 数据库路径 |
| `--fetch` | 不下载 | 启动前下载历史数据：`all`=全部股票，或 6 位股票代码=单只（默认不下载） |

## 前端操作

1. 股票输入框：输入代码或名称（如 `000001` 或 `平安银行`）可搜索选择，回车加载；
2. 选择开始/结束日期，点击「加载」渲染 K 线图；
3. 前端 ECharts 渲染：K 线红涨绿跌，下方成交量柱随涨跌着色；
4. 鼠标悬停/移动查看当日 OHLC 与涨跌幅（tooltip），滚轮或底部滑块缩放、拖拽平移。

数据缺失时后端自动通过 akshare 补齐并写入缓存，无需手动处理。

## MCP 服务

- Transport：Streamable HTTP（Stateless），端点 `/mcp`，请求/响应均为 JSON；
- 端口：默认 8005（`--mcp-port` 可改）；
- 工具：`query_stock_price(stock, date)`
  - `stock`：6 位股票代码或股票名称；
  - `date`：`YYYY-MM-DD` 或 `YYYYMMDD`；
  - 查询日期超过当天 → 返回错误；该日无交易（周末/节假日/停牌）→ 返回最近一个交易日的价格，`date` 字段为实际返回的日期；该日之前也无数据（尚未上市）→ 返回错误；
  - 当日数据本地缺失时自动通过 akshare 补齐。

手动测试（客户端初始化后调用工具）：

```bash
# initialize
curl -N -X POST http://127.0.0.1:8005/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'

# tools/call
curl -N -X POST http://127.0.0.1:8005/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"query_stock_price","arguments":{"stock":"000001","date":"2024-01-03"}}}'
```

## 测试

```bash
python3 -m pytest test/ -v
```

58 个测试覆盖：SQLite 数据层（含最近日期查询）、缓存策略（命中/补齐/去重）、`lookup_price` 边界（未来日期报错、按名称查询、非交易日返回最近交易日、上市前空结果）、MCP 工具 JSON 契约、Flask 端点（含 SSE 首帧与广播、`/api/kline` 原始数据）。

## 日志

运行日志写入 `logs/app.log`（按大小轮转），同时输出到控制台。级别为 INFO。

## 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 前端页面 |
| GET | `/static/js/<filename>` | 前端脚本（含 ECharts 本地库） |
| GET | `/api/stocks` | 全部股票代码/名称 |
| GET | `/api/kline` | 前端渲染用：返回原始 OHLC+成交量 JSON（query: code/start/end） |
| POST | `/api/chart` | 渲染 K 线 PNG 并 SSE 广播（body: code/start/end/hover） |
| GET | `/api/chart` | 同 POST，参数走 query string |
| POST | `/api/save-chart` | 保存 K 线图 PNG（body: code/start/end） |
| GET | `/api/stream` | SSE 流（订阅 chart 事件，15s 心跳） |
| POST | `/mcp` | MCP Streamable HTTP 端点 |