# Flowbot Paper Engine (Options Flow × Dealer GEX Heatmap Paper Trading Engine)

一个纯本地、零实盘下单风险的**美股异常期权流（Unusual Options Flow）+ 做市商 Gamma 暴露热力图（Dealer GEX Heatmap）自动化模拟盘决策与归因引擎**。

> ⚠️ **Paper Trading Only**：本仓库严格只做模拟盘（Paper Trading）撮合与事后因子归因，代码中不存在任何券商下单、改单或撤单接口。

---

## ✨ 核心设计架构

散户跟单异常期权流（Options Flow Alerts）最大的痛点是：**「告警均价能赚钱，但散户看到告警去追 Ask 时已经被滑点与宽价差吃光了 Edge」**。

本引擎将每一条异动告警拆解为 **5 层确定性漏斗**，并将所有通过或被拒的决策完整落盘到 `decisions.jsonl`，支持全量归因：

```mermaid
flowchart LR
    A["Unusual Flow Alert<br/>(Ticker / Strike / Expiry / Notional / AVG)"] --> B["1. Hard Filter<br/>(DTE / Notional / Price / Age / Blacklist)"]
    B --> C["2. Dealer GEX Heatmap<br/>(Springboard / Cliff / Wall / Path Density)"]
    C --> D["3. Execution Reality Gate<br/>(Live Bid-Ask Spread <= 10% & Chase <= 10%)"]
    D --> E["4. ANCHOR & F1 Tagging<br/>(Trend / Execution / Spatial Room to GEX Wall)"]
    E --> F["5. Paper Ledger & Exit Engine<br/>(-20% 2-Tick Hard Stop / +50%->20pp Trailing / EOD Flat)"]
```

### 1. 告警硬筛选（`flowbot/strategy.py` -> `hard_filter`）
* **单价门槛**：合约均价 `>= $2.00`（剔除高损耗彩票末日轮）。
* **到期日窗口**：`2 <= DTE <= 120`（默认排除 0–1 DTE 极速衰减合约）。
* **权利金规模**：单笔异动 `>= $200,000`。
* **时效守卫**：告警发出超过 `300 秒`（5 分钟）直接放弃，绝不事后追单。

### 2. 做市商 GEX 热力图三维结构分类（`flowbot/heatmap.py` & `flowbot/hm_labels.py`）
针对合约到期日及更近到期日的净 Gamma Exposure（Net Dealer GEX）聚合剖面，自动提取三个空间几何特征：
* **GEX 结构（Structure）**：
  * `跳板（Springboard）`：最强正 GEX 节点在现价下方 `2.5%` 内，且上方为负 GEX 节点（下有支撑、上有加速）。
  * `悬崖（Cliff）`：最强正 GEX 节点在现价上方 `2.5%` 内，且下方为负 GEX 节点。
  * `无序（Unordered）`：其余分布状态。
* **主导墙（Dominant Wall）**：现价 `±25%` 窗口内 `|GEX|` 最大的行权价节点（标注正负符号 `+`/`-` 与相对现价方位 `上`/`下`）。
* **路径厚薄（Path Density）**：现价到主导墙之间的累计 `|GEX|` 占窗口总量的比例（`>= 40%` 记为 `路径厚`，否则为 `路径薄`）。

### 3. 执行现实性闸门（`flowbot/strategy.py` -> `execution_gate`）
* **禁止以告警 AVG 自欺**：必须拉取实时期权盘口（`bid` / `ask`），**严格按实时 `ask` 模拟建仓**。
* **价差守卫**：`(ask - bid) / mid > 10%` 拒绝开仓。
* **防追高守卫**：实时 `ask` 高于告警 `avg_price` 超过 `+10%` 拒绝开仓。

### 4. ANCHOR 状态拆分与 F1 样本外影子账本（`flowbot/anchor.py` & `flowbot/f1_shadow.py`）
* **ANCHOR 三列正交记录**：每条决策独立记录 `trend_state`（日线 SMA20 与 5 日动量方向）、`exec_state`（`CONFIRMED` / `WAIT` / `INVALIDATED`）与 `permission`（前方最近一道正 GEX 阻力墙是否留有 `>= 1%` 的位移空间）。
* **F1 影子账本（Out-of-Sample Capacity Ledger）**：当一条告警通过了所有信号与执行闸门，仅因**账户容量限制**（持仓满 8 笔 / 当日满 5 笔 / 同标的同方向已有仓）被拒时，自动进入 `f1_shadow` 影子账本开 1 张模拟单，并用同一套出场规则盯市，用于样本外检验因子有效性。

### 5. 出场与风控引擎（`flowbot/strategy.py` & `flowbot/market_days.py`）
* **全部按实时 `bid` 判定出场**（卖出时真实可成交价）。
* **防插针二次确认硬止损（`-20%`）**：亏损触及 `-20%` 时需**连续 2 次独立报价**破线才触发平仓，过滤盘口瞬间闪崩假报价。
* **百分点回吐追踪止盈（`+50% / 20pp`）**：浮动盈利达到 `+50%` 后激活回撤保护，从峰值收益率回吐 `20 个百分点`（至少锁定 `+30%`）平仓。
* **日内强平（EOD Flatten）与半天市自适应**：内置 NYSE 休市与提前收盘日历（`13:00 ET` 半天市自动将强平时间从 `15:50 ET` 提前至 `12:50 ET`）。

---

## 🚀 快速开始

### 1. 运行单元测试

零外部依赖（纯 Python 3.10+ 标准库即可跑通全部核心测试）：

```bash
python3 -m unittest discover -s tests -v
```

### 2. CLI 常用命令

```bash
# 运行单轮：增量拉取告警 -> 多层闸门决策 -> 持仓盯市与止盈止损
python3 -m flowbot run-once

# 查看模拟盘账户净值、当前持仓、胜率、盈亏比与各道闸门拒绝分布统计
python3 -m flowbot report

# 离线回放历史消息 JSON，检验硬筛选漏斗通过率
python3 -m flowbot replay sample_alerts.json

# 查看样本外 F1 影子账本 vs 主账本对比统计
python3 -m flowbot.f1_shadow --since 2026-11-18
```

---

## 📂 目录结构

```text
flowbot/
├── __main__.py      # CLI 入口 (run-once / loop / report / replay)
├── config.py        # 5 层漏斗默认参数与环境变量覆盖
├── engine.py        # 单轮评估流水线 (evaluate) 与盯市出场 (mark)
├── strategy.py      # 纯函数决策层：硬筛选、执行现实性闸门、止盈止损与防插针确认
├── heatmap.py       # Dealer GEX 快照帧对齐缓存与三维结构打分
├── hm_labels.py     # GEX 跳板/悬崖/主导墙/路径厚薄几何分类器
├── anchor.py        # ANCHOR 正交状态拆分 (趋势 / 执行 / GEX 空间许可)
├── f1_shadow.py     # 容量被拒样本外影子账本 (Out-of-Sample Shadow Ledger)
├── ta.py            # 日线逆势/顺势背景打分 (严格只用昨日及以前收盘价，防未来函数)
├── paper.py         # 原子落盘模拟账户账本 (ledger.json & events.jsonl)
├── feed.py          # 异常期权流文本/Embed 正则解析与水位线去重
├── quotes.py        # 只读期权/股票盘口报价适配器 (OCC 编码转换 & Futu OpenD 快照)
└── market_days.py   # NYSE 交易日历、休市日与半天市提前平仓截断
```

## 📄 License

MIT License
