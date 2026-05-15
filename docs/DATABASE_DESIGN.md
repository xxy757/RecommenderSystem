# StockAdvisor 数据库设计文档

## 1. 概述

StockAdvisor 使用 **SQLite** 作为数据存储引擎，数据库文件默认路径为 `data/stock_advisor.db`。所有数据表通过 SQLAlchemy ORM 定义并在启动时自动创建，无需手动执行 DDL。

数据库设计遵循以下原则：
- **幂等写入**：所有写入操作通过 `INSERT ... ON CONFLICT DO UPDATE` 实现幂等，支持重复执行不产生脏数据。
- **无未来信息泄露**：模型训练严格使用历史数据，标签基于 T+1 实际结果构建。
- **最小依赖**：仅使用 SQLite 内建功能，无外部扩展，零配置部署。

---

## 2. 实体关系图（ER 图）

```
┌─────────────────────┐
│   daily_sentiment   │  市场情绪（每日一行）
│─────────────────────│
│ PK  id              │
│ UK  trade_date      │◄──────────────────────────┐
│     up_count        │                           │
│     down_count      │                           │
│     limit_up_count  │                           │
│     ...             │                           │
└──────────┬──────────┘                           │
           │                                       │
           │ 按 trade_date 关联                    │
           │                                       │
┌──────────▼──────────┐     ┌──────────────────┐  │
│   daily_limit_up    │     │  stock_features  │  │
│─────────────────────│     │──────────────────│  │
│ PK  id              │     │ PK  id           │  │
│ UK (trade_date,     │────►│ UK (trade_date,  │  │
│     stock_code)     │     │     stock_code)  │  │
│     limit_up_time   │     │ board_time_min.. │  │
│     seal_amount     │     │ seal_strength    │  │
│     ...             │     │ is_first_board   │  │
└─────────────────────┘     │ ...              │  │
                            │ label            │  │
                            └────────┬─────────┘  │
                                     │            │
                                     │ 按 trade_date
                                     │ stock_code │
                                     │ 关联        │
                  ┌──────────────────┼──────────┐  │
                  │                  │          │  │
       ┌──────────▼────────┐  ┌─────▼──────┐   │  │
       │ model_predictions │  │recommend.. │   │  │
       │───────────────────│  │────────────│   │  │
       │ UK(trade_date,    │  │UK(trade_d..│   │  │
       │    stock_code)    │  │  stock_..) │   │  │
       │ limit_up_prob     │  │ reason     │   │  │
       │ model_version     │  │ risk       │   │  │
       └───────────────────┘  │ model_prob │   │  │
                              │ rank       │   │  │
                              └─────┬──────┘   │  │
                                    │          │  │
                                    │ rec_date │  │
                                    │ stock_.. │  │
                             ┌──────▼──────────┴──┘
                             │   track_results
                             │───────────────────
                             │ UK(rec_date,
                             │    track_date,
                             │    stock_code)
                             │ max_return
                             │ close_return
                             │ is_hit
                             └───────────────────
```

### 表间关系说明

| 方向 | 关系 | 说明 |
|------|------|------|
| `daily_limit_up` → `stock_features` | 1:1 | 每只涨停个股的原始数据经特征工程后生成一条特征记录 |
| `daily_sentiment` → `stock_features` | 1:N | 当日的市场情绪作为所有个股特征的上下文（`prev_*` 字段） |
| `stock_features` → `model_predictions` | 1:1 | 每只个股的特征经 LightGBM 推理后生成一条预测概率 |
| `model_predictions` → `recommendations` | N:1 | LLM 从 top-20 预测中筛选 3~5 只给出推荐 |
| `recommendations` → `track_results` | 1:1 | 每条推荐在 T+1 日生成一条实际表现跟踪记录 |

> **注意**：以上关系为逻辑关联，SQLite 中**未设置外键约束**。约束通过应用层唯一索引和写入逻辑保证。

---

## 3. 表结构与字段说明

### 3.1 daily_limit_up — 涨停板明细表

**用途**：存储每日涨停个股的原始行情和封板数据，由 AKShare 数据源拉取。

**唯一约束**：`(trade_date, stock_code)`

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | INTEGER | ✓ | 自增主键 |
| `trade_date` | DATE | ✓ | 交易日日期，有索引 |
| `stock_code` | VARCHAR(16) | ✓ | 股票代码，6 位字符串（如 `'000001'`） |
| `stock_name` | VARCHAR(64) | ✓ | 股票名称 |
| `limit_up_time` | VARCHAR(16) | | 首次封板时间（如 `'09:35:12'`） |
| `limit_up_rank` | INTEGER | | 连板数（如 `1`=首板，`2`=二板） |
| `seal_amount` | FLOAT | | 封单金额（万元），反映封板资金强度 |
| `turn_over` | FLOAT | | 换手率（%），反映筹码交换活跃度 |
| `float_market_cap` | FLOAT | | 流通市值（亿元），区分大盘/小盘股 |
| `sector` | VARCHAR(64) | | 所属行业/板块名称 |
| `open_price` | FLOAT | | 当日开盘价 |
| `close_price` | FLOAT | | 当日收盘价 |
| `high_price` | FLOAT | | 当日最高价 |
| `low_price` | FLOAT | | 当日最低价 |
| `pre_close` | FLOAT | | 前一日收盘价 |
| `volume` | FLOAT | | 成交量（手） |
| `amount` | FLOAT | | 成交额（元） |
| `created_at` | DATETIME | | 记录创建时间（UTC） |
| `updated_at` | DATETIME | | 记录更新时间（UTC），upsert 时自动刷新 |

---

### 3.2 daily_sentiment — 市场情绪表

**用途**：记录每日市场整体情绪指标，每天仅一行，为所有个股特征提供宏观上下文。

**唯一约束**：`trade_date`（单独唯一）

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | INTEGER | ✓ | 自增主键 |
| `trade_date` | DATE | ✓ | 交易日日期，唯一索引 |
| `up_count` | INTEGER | | 上涨家数 |
| `down_count` | INTEGER | | 下跌家数 |
| `limit_up_count` | INTEGER | | 涨停家数 |
| `limit_down_count` | INTEGER | | 跌停家数 |
| `blinked_count` | INTEGER | | 炸板家数（封板后打开） |
| `max_board_height` | INTEGER | | 市场最高连板高度（如 7 板） |
| `blink_rate` | FLOAT | | 炸板率：`blinked_count / (blinked_count + limit_up_count)` |
| `market_sent_idx` | FLOAT | | 市场情绪综合指数（预留，当前未使用） |
| `created_at` | DATETIME | | 记录创建时间（UTC） |
| `updated_at` | DATETIME | | 记录更新时间（UTC） |

> **补**：`blink_rate` 为计算字段，由 Repository 层在写入时自动计算，不在原始数据中直接提供。

---

### 3.3 stock_features — 个股特征表

**用途**：存储每只涨停个股的多维特征数据，是模型训练和预测的核心输入表。

**唯一约束**：`(trade_date, stock_code)`

#### 3.3.1 基础标识

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | INTEGER | ✓ | 自增主键 |
| `trade_date` | DATE | ✓ | 交易日日期，有索引 |
| `stock_code` | VARCHAR(16) | ✓ | 股票代码 |
| `stock_name` | VARCHAR(64) | ✓ | 股票名称 |

#### 3.3.2 个股自身特征

| 字段 | 类型 | 说明 |
|------|------|------|
| `board_time_minutes` | INTEGER | 首次封板距开盘的分钟数（越小越强） |
| `seal_strength` | FLOAT | 封板强度 = `seal_amount / float_market_cap`（封单占流通市值比） |
| `is_first_board` | INTEGER | 是否首板（`1`=首板，`0`=连板） |
| `board_height` | INTEGER | 当前连板高度（`1`=首板，`2`=二板...） |
| `turnover_rate` | FLOAT | 换手率（%），直接取自 `daily_limit_up.turn_over` |
| `volume_ratio` | FLOAT | 量比（当日成交量 / 5日均量），反映放量/缩量 |
| `sector_strength` | FLOAT | 板块强度（板块内涨停家数 / 板块总家数） |

#### 3.3.3 价格走势特征

| 字段 | 类型 | 说明 |
|------|------|------|
| `gap_pct` | FLOAT | 开盘跳空幅度 = `(open_price - pre_close) / pre_close * 100` |
| `day_range_pct` | FLOAT | 日内振幅 = `(high_price - low_price) / pre_close * 100` |

#### 3.3.4 前日市场环境特征

| 字段 | 类型 | 说明 |
|------|------|------|
| `prev_limit_up_count` | INTEGER | 前一交易日涨停家数 |
| `prev_blink_rate` | FLOAT | 前一交易日炸板率 |
| `prev_market_sent_idx` | FLOAT | 前一交易日市场情绪指数 |

#### 3.3.5 标签

| 字段 | 类型 | 说明 |
|------|------|------|
| `label` | INTEGER | T+1 标签：`1`=次日涨停，`0`=次日未涨停，`NULL`=尚未标注 |

> **补**：`label` 字段存储模型训练的目标变量。特征工程时该字段为 NULL，在次日收盘后由 Label Building 步骤回填。

#### 3.3.6 审计字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `created_at` | DATETIME | 记录创建时间（UTC） |
| `updated_at` | DATETIME | 记录更新时间（UTC） |

---

### 3.4 model_predictions — 模型预测评分表

**用途**：存储 LightGBM 模型对每只涨停个股的次日涨停概率预测。

**唯一约束**：`(trade_date, stock_code)`

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | INTEGER | ✓ | 自增主键 |
| `trade_date` | DATE | ✓ | 交易日日期，有索引 |
| `stock_code` | VARCHAR(16) | ✓ | 股票代码 |
| `stock_name` | VARCHAR(64) | ✓ | 股票名称 |
| `limit_up_prob` | FLOAT | ✓ | 预测次日涨停的概率（0~1），值越大越可能连板 |
| `model_version` | VARCHAR(32) | | 模型版本标识（如训练日期），用于追溯 |
| `created_at` | DATETIME | | 记录创建时间（UTC） |

> **补**：`model_version` 可用于 A/B 测试或模型回测时区分不同版本的预测结果。

---

### 3.5 recommendations — LLM 推荐结果表

**用途**：存储 DeepSeek 大模型综合分析后给出的最终推荐个股及推荐理由。

**唯一约束**：`(trade_date, stock_code)`

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | INTEGER | ✓ | 自增主键 |
| `trade_date` | DATE | ✓ | 交易日日期，有索引 |
| `stock_code` | VARCHAR(16) | ✓ | 股票代码 |
| `stock_name` | VARCHAR(64) | ✓ | 股票名称 |
| `reason` | TEXT | | 推荐理由（中文），由 DeepSeek 生成的自然语言分析 |
| `risk` | TEXT | | 风险提示（中文），由 DeepSeek 生成的风险因素 |
| `model_prob` | FLOAT | | 关联的 ML 模型预测概率（来自 `model_predictions`） |
| `rank` | INTEGER | | 推荐排名（1~5），1 为最强推荐 |
| `created_at` | DATETIME | | 记录创建时间（UTC） |

---

### 3.6 track_results — 跟踪结果表

**用途**：记录历史推荐在 T+1 日的实际表现，用于评估推荐准确率。

**唯一约束**：`(rec_date, track_date, stock_code)`

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `id` | INTEGER | ✓ | 自增主键 |
| `rec_date` | DATE | ✓ | 推荐日期（即推荐生成时的交易日），有索引 |
| `track_date` | DATE | ✓ | 跟踪日期（T+1 实际交易日） |
| `stock_code` | VARCHAR(16) | ✓ | 股票代码 |
| `stock_name` | VARCHAR(64) | ✓ | 股票名称 |
| `open_price` | FLOAT | | T+1 日开盘价 |
| `high_price` | FLOAT | | T+1 日最高价 |
| `close_price` | FLOAT | | T+1 日收盘价 |
| `max_return` | FLOAT | | T+1 日最大收益（%）= `(high - open) / open * 100` |
| `close_return` | FLOAT | | T+1 日收盘收益（%）= `(close - open) / open * 100` |
| `is_hit` | INTEGER | | 是否命中涨停：`1`=涨停，`0`=未涨停 |
| `rec_rank` | INTEGER | | 对应的推荐排名（来自 `recommendations.rank`） |
| `created_at` | DATETIME | | 记录创建时间（UTC） |

> **补**：`max_return` 反映日内最大盈利机会（以开盘价为买入基准），`close_return` 反映持有至收盘的收益。两者配合使用可评估策略的日内择时能力。

---

## 4. 数据流向（Pipeline 视角）

```
Step 1: Init DB ──► 创建上述 6 张表（如不存在）

Step 2: Fetch ────► daily_limit_up  ← AKShare 涨停池
                    daily_sentiment  ← AKShare 市场情绪

Step 3: Features ─► stock_features   ← daily_limit_up + daily_sentiment
                    （计算 10 维特征，特征工程）

Step 4: Label ────► stock_features.label ← T+1 涨停数据回填
                    （向后回填最多 180 天标签）

Step 5: Train ────► 读取 stock_features（有 label 的历史数据）
                    训练 LightGBM 模型 → models/*.pkl

Step 6: Predict ───► model_predictions ← stock_features + 训练好的模型
                    （对当日特征输出概率评分）

Step 7: LLM ──────► recommendations ← model_predictions(top-20) + market_overview
                    （DeepSeek 综合打分，输出 3~5 只精选+理由）

Step 8: Track ─────► track_results ← recommendations + T+1 实际行情
                    （计算最大收益、收盘收益、是否连板）
```

---

## 5. 设计要点

### 5.1 幂等性

所有数据写入操作均可安全重复执行。依赖 SQLite 的 `INSERT ... ON CONFLICT DO UPDATE` 机制（通过 `app/models/database.py` 的 `upsert()` 函数实现），确保同一交易日多次运行 pipeline 不会产生重复数据。

唯一例外是 `daily_sentiment`，由于每天仅一行，采用手动 check-then-update-or-insert 策略实现幂等。

### 5.2 时间边界

- 特征工程和标签构建严格按交易日边界处理。
- 模型训练使用 `trade_date - 1` 之前的数据，确保不包含任何未来信息。
- `label` 字段仅在对应 T+1 日已过去后才回填。

### 5.3 性能优化

- SQLite 启用 WAL 模式（Write-Ahead Logging），提升并发读写性能。
- `synchronous=NORMAL`，在写入安全性和性能之间取平衡。
- 高频查询字段（`trade_date`）均建有索引。
- `check_same_thread=False`，适配 FastAPI 多线程请求。

### 5.4 扩展性

- 新增特征只需在 `stock_features` 表中添加字段 + 更新 `FeatureRepository`。
- 切换预测模型无需改表结构，仅需更新 `model_version` 字段。
- `market_sent_idx` 字段预留，可在后续版本中引入复合情绪计算逻辑。

---

## 6. 附录：配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `SQLITE_PATH` | `data/stock_advisor.db` | 数据库文件路径 |
| `TRAIN_WINDOW_DAYS` | 180 | 模型训练窗口（天） |
| `MIN_TRAIN_SAMPLES` | 10 | 最少训练样本数 |
| `EARLY_STOPPING_ROUNDS` | 50 | LightGBM 早停轮数 |
