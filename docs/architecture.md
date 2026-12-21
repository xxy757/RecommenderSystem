# StockAdvisor 架构图与流程图

> 2026-12-21 · [架构阅读版 D1（待评审）](../openspec/changes/define-stockadvisor-architecture/overview.html) · [现状审查](../openspec/changes/define-stockadvisor-architecture/review.md) · [Linear 项目大纲 XUE-22](https://linear.app/xxxue/issue/XUE-22)。下方保留原阶段记录，实施与验收状态按关联任务核实。

> 基于对 `app/` 全部源码的逐文件阅读整理（与 CLAUDE.md 一致，含实现细节校准）。

## 一、系统架构图（分层）

```mermaid
flowchart TB
    subgraph Entry["入口层"]
        CLI["run_pipeline.py<br/>CLI 一次性运行"]
        SCH["scheduler.py<br/>独立调度进程 15:45"]
        MAIN["app/main.py<br/>FastAPI + 内嵌调度器"]
        PULL["pull_history.py<br/>历史数据回填"]
        UI["streamlit_app.py<br/>三页看板"]
    end

    subgraph API["API 层 app/api/"]
        ROUTER["router.py（/api 前缀）"]
        P1["pipeline.py<br/>POST /pipeline/run"]
        P2["recommendations.py<br/>today / dates / date/"]
        P3["predictions.py<br/>GET /predictions/top"]
        P4["tracking.py<br/>GET /tracking/performance"]
        P5["debug.py<br/>GET /debug/db"]
    end

    subgraph SVC["服务层 app/services/ —— PipelineService 编排 8 步"]
        PS["PipelineService<br/>步骤隔离 + 状态汇总"]
        DS["DataService"]
        FS["FeatureService"]
        LS["LabelService"]
        TS["TrainService"]
        PS5["PredictService"]
        LLS["LLMService"]
        TRS["TrackService"]
    end

    subgraph REPO["仓库层 app/repository/ —— session_scope 事务"]
        R1["LimitUpRepository"]
        R2["SentimentRepository"]
        R3["FeatureRepository"]
        R4["PredictionRepository"]
        R5["RecommendationRepository"]
        R6["TrackRepository"]
    end

    subgraph ML["ML 模块 app/ml/"]
        FEAT["features.py<br/>10 特征定义 + 纯函数计算"]
        TRAINER["trainer.py<br/>LightGBM 训练/评估/持久化"]
        PRED["predictor.py<br/>涨停概率预测"]
    end

    subgraph EXT["外部客户端 app/external/"]
        AK["akshare_client.py<br/>东财接口 + 3 次重试"]
        DP["deepseek_client.py<br/>OpenAI 兼容 + 指数退避"]
    end

    subgraph MODEL["模型层 app/models/"]
        ORM["orm.py —— 6 张表"]
        DB["database.py<br/>engine 单例 / init_db / get_session / upsert"]
    end

    subgraph DATA["存储"]
        SQLITE[("data/stock_advisor.db<br/>SQLite WAL")]
        PKL[("models/model_*.pkl<br/>+ importance_*.csv")]
    end

    CFG["app/config.py<br/>.env 加载 + 默认值"]
    TD["app/utils/trade_date.py<br/>交易日回溯/前瞻/校验"]

    UI -->|"HTTP REST"| API
    CLI & SCH & PULL --> PS
    MAIN --> ROUTER --> P1 & P2 & P3 & P4 & P5
    P1 --> PS
    PS --> DS & FS & LS & TS & PS5 & LLS & TRS
    DS --> AK
    LLS --> DP
    DS & FS & LS & TRS & TS & PS5 & LLS --> REPO
    FS --> FEAT
    TS --> TRAINER
    PS5 --> PRED
    TRAINER --> PKL
    PRED --> TRAINER
    REPO --> DB --> SQLITE
    DB --> ORM
    SVC -.-> CFG
    LS & TRS -.-> TD
```

## 二、每日流水线数据流（PipelineService.run_full_pipeline）

```mermaid
flowchart TD
    S0["Step 0 · init_db<br/>建 6 张表"] --> S1
    S1["Step 1 · DataService.fetch_and_save<br/>AKShare: 涨停池 stock_zt_pool_em<br/>+ 市场广度 stock_zh_a_spot_em<br/>→ daily_limit_up / daily_sentiment<br/>（连板高度/炸板数从涨停池提取）"] --> S2
    S2["Step 2 · FeatureService.compute_and_save<br/>封板时间/封单强度/首板/连板/换手/跳空/振幅<br/>+ 前日情绪（严格无未来信息）<br/>→ stock_features"] --> S3
    S3["Step 3 · LabelService.build_labels_for_pipeline<br/>T+1 涨停则 label=1（回填 10~180 天）"] --> S4
    S4["Step 4 · TrainService.train<br/>滚动窗口 ≤ trade_date-1，后 20% 验证<br/>类别权重平衡 + 早停<br/>→ models/model_YYYYMMDD.pkl"] --> S5
    S5["Step 5 · PredictService.predict_and_save<br/>最新模型预测当日涨停概率<br/>→ model_predictions"] --> S6
    S6["Step 6 · LLMService.recommend<br/>市场概况 + Top20 候选 → 中文 Prompt<br/>→ DeepSeek → 解析 JSON → 关联模型概率<br/>→ recommendations（3~5 只）"] --> S7
    S7["Step 7 · TrackService.track_yesterday<br/>前一日推荐的 T+1 实际表现<br/>max_return / close_return / is_hit(≥9.8%)<br/>→ track_results"]

    S0 & S1 & S2 & S3 & S4 & S5 & S6 & S7 -.->|"单步失败隔离<br/>不影响后续步骤"| SUMMARY["overall_status:<br/>success / partial / error"]
```

## 三、跟踪闭环（验证信号质量）

```mermaid
sequenceDiagram
    participant S as scheduler/app.main
    participant P as PipelineService
    participant T as TrackService
    participant AK as akshare_client
    participant DB as SQLite

    S->>P: run_full_pipeline(today)
    P->>T: Step 7 · track_yesterday(today)
    T->>DB: find_last_trading_day(今日-1)<br/>（最多回溯14天，覆盖长假）
    T->>DB: 查该日 recommendations
    loop 每条推荐
        T->>AK: fetch_stock_daily(code, T+1)
        T->>T: max_return=(high-pre_close)/pre_close<br/>close_return / is_hit(≥9.8%)
    end
    T->>DB: upsert track_results<br/>(rec_date, track_date, stock_code)
```

## 四、关键设计不变量

| 不变量 | 实现位置 |
|---|---|
| 无未来信息：特征只用 ≤T 日数据，标签只用 T+1 已过后的数据 | `feature_service.py`（前日情绪）、`label_service.py` |
| 幂等写入：所有表 `(trade_date, stock_code)` 复合唯一 + `upsert` | `database.py:upsert`（ON CONFLICT DO UPDATE） |
| 分层纪律：Service 只经 Repository 访问 DB | `repository/__init__.py:session_scope` |
| 步骤隔离：单步失败不阻断流水线 | `pipeline_service.py:_run_step` |
| 网络韧性：AKShare 3 次重试 / DeepSeek 指数退避 2^n | `akshare_client.py` / `deepseek_client.py` |
| 交易日健壮性：周末/长假回溯 14 天、前瞻 20 天 | `utils/trade_date.py` |
| 前后端分离：Streamlit 仅经 HTTP 访问 FastAPI | `streamlit_app.py` → `API_BASE=localhost:8000/api` |

## 五、验证状态

- 单元/集成测试：`pytest tests/ -q` → **72 passed**（覆盖 config/models/repositories/features/ml/label/llm/tracking/external 九个面）
- 运行冒烟：uvicorn 启动加载内置数据（969 条涨停记录），`/docs` 200，推荐/跟踪/调试端点返回真实数据
- 未验证：真实 AKShare 拉取与 DeepSeek 调用（需网络与 API key，未在本环境执行）
