# StockAdvisor MVP 开发文档

> 版本：V1.0 | 目标：最短链路验证全流程闭环，先跑通再迭代精度。

---

## 一、MVP 目标与边界

### 目标

用最短链路验证"**数据 → 特征 → 模型辅助 → DeepSeek 推荐 → 次日跟踪**"全流程闭环，不追求精度极致，先跑起来。

### MVP 明确不做的事

| 不做的 | 原因 |
|--------|------|
| 不接实时行情 | 只用盘后日线/涨停数据，降低复杂度 |
| 不做复杂深度学习（GNN、Transformer） | 样本量几千条，LightGBM 足够 |
| 不做多周期分钟级高频特征 | 基于日线 + 涨停明细即可 |
| 不接龙虎榜、论坛舆情等需爬虫的文本 | 初期只用 AKShare 涨停原因字段 |
| 不回测多年历史 | 先跑最近一段时间观察效果 |

---

## 二、MVP 功能清单

| 编号 | 功能模块 | 说明 |
|------|----------|------|
| 1 | 数据采集 | AKShare 盘后自动拉取涨停池、昨日涨停表现、板块统计、涨跌家数 |
| 2 | 数据存储 | SQLite 落库，表结构简单（涨停表、市场情绪表等） |
| 3 | 特征工程 | 计算封板时间、封单强度、换手率、连板高度、板块强度、情绪因子 |
| 4 | 标签构建 | 基于次日涨停表生成二元标签（涨停/非涨停） |
| 5 | ML 评分 | LightGBM 滚动窗口训练 + 每日盘后推理，输出涨停概率 |
| 6 | LLM 推荐 | DeepSeek API 接收市场概况 + 候选股特征，生成 3~5 只推荐及理由 |
| 7 | 展示看板 | Streamlit 三页：今日推荐 / 历史表现 / 数据监控 |
| 8 | 跟踪回测 | 次日盘后计算推荐股收益并入库，形成闭环 |

---

## 三、MVP 技术栈（极简但完整）

| 层级 | 技术 | 说明 |
|------|------|------|
| 语言 | Python 3.11+ | — |
| 数据库 | SQLite（默认）| MVP 阶段零配置，后续可切 MySQL |
| ORM | SQLAlchemy | — |
| 数据处理 | Pandas / NumPy | — |
| 数据获取 | AKShare | 开源免费，覆盖涨停/情绪/板块 |
| 机器学习 | LightGBM | 强基线分类器，几千条样本完全够用 |
| LLM | DeepSeek Chat API | 生成推荐理由，不直接获取金融数据 |
| 前端 | Streamlit | 轻量看板，三页搞定 |
| 调度 | APScheduler | 每日 15:45 自动触发 |
| 配置 | python-dotenv | .env 管理敏感信息 |
| 依赖管理 | requirements.txt | — |

---

## 四、MVP 数据流与模块实现细节

### 总览

```
[AKShare 盘后数据]
        │
        ▼
[data_fetcher.py] ─── 拉取涨停池、情绪、板块数据
        │
        ▼
[data_saver.py] ───── 清洗去重 → SQLite 入库
        │
        ▼
[features.py] ──────── 计算封板强度、换手率、连板高度等特征
        │
        ├──→ [label_builder.py] ── 生成次日涨停标签
        │            │
        │            ▼
        │    [train_model.py] ──── LightGBM 滚动窗口训练
        │            │
        │            ▼
        │    [predict_model.py] ── 今日涨停池 → 涨停概率分数
        │            │
        │            ▼
        └──→ [prompt_builder.py] ── 市场概况 + 候选股特征 → Prompt
                        │
                        ▼
                [llm_recommend.py] ── DeepSeek API → 推荐列表入库
                        │
                        ▼
                [tracker.py] ──────── 次日盘后计算收益入库
                        │
                        ▼
                [streamlit_app.py] ── 三页看板
```

---

### 4.1 数据采集模块（每日盘后自动跑）

使用 AKShare 的以下接口：

| 接口 | 用途 |
|------|------|
| `ak.stock_zt_pool_em(date)` | 当日涨停板明细（代码、名称、封板时间、炸板次数、流通市值等） |
| `ak.stock_zt_pool_previous_em(date)` | 昨日涨停今日表现（用于计算市场情绪） |
| `ak.stock_sector_detail_em(sector)` | 按行业/概念统计板块内涨停数，识别主流题材 |
| `ak.stock_market_pb_lg(date)` | 涨跌家数等市场情绪指标 |
| `ak.stock_board_concept_name_em()` | 获取概念板块行情（可选） |

**数据落库策略**：每天一张涨停明细表 + 一张市场情绪表，SQLite 零配置。

---

### 4.2 特征工程模块

对涨停池中每只股票，计算以下特征（全部在当日 15:00 后可获取，无未来信息）：

**单票特征：**

| 特征 | 说明 |
|------|------|
| 封板时间 | 首次封板距离 09:30 的分钟数（越小越强） |
| 首次封板到收盘是否开板 | 0/1 |
| 回封次数 | 炸板后再次封板的次数 |
| 封单金额 / 流通市值 | 封板强度比率 |
| 换手率 | 当日换手率 |
| 成交额 | 当日成交金额 |
| 流通市值 | — |
| 连板高度 | 当前是第几个连板 |
| 是否最高连板 | 0/1 |
| 所属板块涨停家数 | — |
| 所属板块当日涨幅 | — |

**情绪特征（当日维度，与个股同日可获取）：**

| 特征 | 说明 |
|------|------|
| 昨日涨停今日表现 | 昨日涨停股今天的平均涨幅 / 涨停占比 |
| 昨日连板今日晋级率 | 炸板率等，反映当日接力情绪 |
| 全市场涨停家数 / 跌停家数 | — |
| 涨跌家数比 | — |

**标签（Label）：**

- 正样本：次日涨停（或次日最高涨幅 ≥ 9%）
- 负样本：次未涨停

**样本量**：A 股每天涨停股约 30~100 只，取 200 个交易日约几千条样本，LightGBM 完全够用，甚至可跑逻辑回归。

---

### 4.3 ML 评分模块

- **模型**：`LightGBMClassifier`，目标为次日涨停概率（二分类）
- **训练流程**：滚动时间窗口，例如用过去 60 个交易日训练，预测下一个交易日。严格避免未来信息。
- **每日推理**：盘后对当日涨停池每只票跑推理，输出涨停概率分数（0~1），写入数据库。
- **可选输出**：特征重要性排名，方便排查和解释模型。

> 小技巧：即使样本少，也可以用样本权重或数据增强（给一些非涨停但动过涨停边缘的票做负样本）来提高稳定性，但 MVP 阶段先简单跑。

---

### 4.4 LLM 推荐模块

**Prompt 模板：**

```
你是一个A股短线交易研究员。以下是今日市场环境与候选强势股数据。

【市场概况】
上涨家数：2100，下跌家数：3100，涨停家数：45，炸板率：28%
最高连板：4板（XX股份）
主流题材：机器人概念（板块涨停12只），汽车零部件（涨停8只）

【候选强势股】（取模型分数前20）
1. 000xxx XX智能，连板高度：3板，封板时间：09:33，换手率：12%，封单占比：4.2%，模型涨停概率：0.72
2. 600xxx XX装备，首板，题材：机器人，封板时间：09:45，封单占比：3.8%，模型涨停概率：0.65
...

请根据以上信息，精选3~5只你认为次日最有可能继续走强的股票，要求：
- 给出推荐逻辑，包括题材持续性、梯队位置、筹码结构等理由。
- 每只票说明一个风险点。
- 输出格式：股票代码 股票名称 | 推荐理由 | 风险提示
```

**流程**：`prompt_builder.py` 构造 Prompt → `llm_recommend.py` 调用 DeepSeek Chat API → 解析结构化推荐结果 → 存入推荐表。

---

### 4.5 展示与跟踪

**Streamlit 看板（三页）：**

| 页面 | 内容 |
|------|------|
| **今日推荐** | 推荐列表（含模型评分 + LLM 理由 + 风险提示） |
| **历史表现** | 推荐股次日实际收益曲线、胜率统计（涨停命中率） |
| **数据监控** | 今日数据抓取状态、样本量、模型最后训练时间 |

**跟踪引擎（`tracker.py`）**：

次日盘后自动计算前一日推荐的每只股票的最高收益 / 收盘收益，写入跟踪结果表，形成反馈闭环。

---

## 五、MVP 配置文件与数据库

### .env 配置

```ini
# 数据库 - MVP 默认 SQLite
SQLITE_PATH=stock_data.db

# DeepSeek API Key
DEEPSEEK_API_KEY=sk-xxxxx

# 调度时间（交易日下午）
SCHEDULE_TIME=15:45

# 其他可选
AKSHARE_RETRY_COUNT=3
LOG_LEVEL=INFO
```

### 核心表结构（简化版）

**每日涨停明细表 (`daily_limit_up`)**

| 字段 | 类型 | 说明 |
|------|------|------|
| id | integer | 主键 |
| trade_date | date | 交易日期 |
| stock_code | string(6) | 股票代码 |
| stock_name | string | 股票名称 |
| limit_up_time | string | 首次封板时间 |
| open_count | integer | 炸板次数 |
| turnover_rate | float | 换手率 |
| float_market_cap | float | 流通市值 |
| sector | string | 所属板块 |
| ... | | 其他原始字段 |

**每日市场情绪表 (`daily_sentiment`)**

| 字段 | 类型 | 说明 |
|------|------|------|
| id | integer | 主键 |
| trade_date | date | 交易日期 |
| up_count | integer | 上涨家数 |
| down_count | integer | 下跌家数 |
| limit_up_count | integer | 涨停家数 |
| max_board_height | integer | 最高连板高度 |
| fail_rate | float | 炸板率 |
| ... | | 其他情绪指标 |

**个股特征表 (`stock_features`)**

| 字段 | 类型 | 说明 |
|------|------|------|
| id | integer | 主键 |
| trade_date | date | 交易日期 |
| stock_code | string(6) | 股票代码 |
| board_time_minutes | integer | 封板耗时（分钟） |
| seal_strength | float | 封单占比 |
| turnover_rate | float | 换手率 |
| board_height | integer | 连板高度 |
| sector_limit_up_count | integer | 板块涨停数 |
| ... | | 其他特征字段 |

**模型预测表 (`model_predictions`)**

| 字段 | 类型 | 说明 |
|------|------|------|
| id | integer | 主键 |
| trade_date | date | 交易日期 |
| stock_code | string(6) | 股票代码 |
| limit_up_prob | float | 涨停概率（0~1） |
| model_version | string | 模型版本标识 |

**推荐结果表 (`recommendations`)**

| 字段 | 类型 | 说明 |
|------|------|------|
| id | integer | 主键 |
| trade_date | date | 推荐日期 |
| stock_code | string(6) | 股票代码 |
| stock_name | string | 股票名称 |
| reason | text | LLM 推荐理由 |
| risk | text | 风险提示 |
| model_prob | float | ML 模型概率 |
| rank | integer | 推荐排序 |

**跟踪结果表 (`track_results`)**

| 字段 | 类型 | 说明 |
|------|------|------|
| id | integer | 主键 |
| rec_date | date | 推荐日期 |
| track_date | date | 跟踪日期（T+1） |
| stock_code | string(6) | 股票代码 |
| max_return | float | 次日最高收益率 |
| close_return | float | 次日收盘收益率 |
| is_hit | integer | 是否涨停（1/0） |

---

## 六、MVP 开发顺序

| 阶段 | 模块 | 产出 | 验证标准 |
|------|------|------|----------|
| 1. 环境搭建 | `config.py`, `db.py` | 数据库初始化成功 | 能创建所有表 |
| 2. 数据管道 | `data_fetcher.py`, `data_saver.py` | 首份涨停数据入库 | 数据量 > 0，字段完整 |
| 3. 特征与标签 | `features.py`, `label_builder.py` | 特征表 + 标签表 | 至少 200 条有效样本 |
| 4. 基础模型 | `train_model.py`, `predict_model.py` | 第一版概率分数 | AUC > 0.55（优于随机） |
| 5. LLM 集成 | `prompt_builder.py`, `llm_recommend.py` | 带理由的推荐列表 | 输出 3~5 只股票 + 理由 |
| 6. 跟踪展示 | `tracker.py`, `streamlit_app.py` | 可视化闭环 | 看板能展示推荐+历史收益 |
| 7. 自动化 | `scheduler.py` | 每日无人值守运行 | 连续 3 天自动执行无报错 |

> 七个阶段可顺序推进，也可根据 AI 能力并行开发独立模块。
