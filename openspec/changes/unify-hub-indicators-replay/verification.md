# 第三批验收 · XUE-15、XUE-26、XUE-28（骨架，待集成验收填充）

| OpenSpec 需求／场景 | 图文件与节点／路径 | 实现文件与符号 | 测试证据与结果 |
|---|---|---|---|
| H1 全市场股票池缓存重启恢复 | `design.md` · `S_CACHE -> S_L1` | `store/universe.go`, `engine/universe.go`, `scheduler/scheduler.go` | 待验收 |
| H2 `--from-hub` 零 AKShare 复用 | `design.md` · `W_RUN -> W_HUB -> W_PIPE/W_ERR` | `app/repository/hub_source.py`, `data_service.py`, `pipeline_service.py`, `run_pipeline.py`, `python_worker.go` | 待验收 |
| H3 单调度收口 | `design.md` · `W_RUN` | `app/config.py`, `app/main.py`, `scheduler.py` | 待验收 |
| I1 独立情绪公式 v1/v2 缺失与真实零 | `design.md` · `I_EVAL -> I_CHK -> I_OK/I_NULL` | `internal/indicators/sentiment.go`, `app/indicators/sentiment.py`, `model/limit_rules.go` | 待验收 |
| I2 版本化情绪存储与切换回退 | `design.md` · `IND_GO -> DB_IND` | `store/indicators.go`, `engine/collector.go`, `config/config.go` | 待验收 |
| I3 滚动规则跨端默认/非默认一致 | `design.md` · `IND_GO`, `IND_PY` | `internal/indicators/rolling.go`, `app/indicators/rolling.py`, `history_build.py` | 待验收 |
| I4 历史按日情绪回算披露 | `design.md` · `IND_PY -> HIST_OUT` | `app/indicators/sentiment.py`, `history_build.py` | 待验收 |
| R1 历史与 `readonly=true` 零副作用 | `design.md` · `U_MODE -> U_REP`, `API_REP` | `model/replay.go`, `store/replay.go`, `api/router.go` | 待验收 |
| R2 前端四类竞态、缺五档与切回实时 | `design.md` · `UI_CTX` | `client-macos/src/context/HubContext.tsx`, `pages/*`, `services/api.ts`, `utils/format.ts` | 待验收 |
