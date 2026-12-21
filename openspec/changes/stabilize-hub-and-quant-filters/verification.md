# 验收记录 · XUE-16 / XUE-27 / XUE-18 / XUE-19

> 骨架建于设计阶段，实现与测试证据待四路并行开发集成后补齐。

| OpenSpec 需求／场景 | 图文件与节点／路径 | 预期实现锚点 | 测试证据与结果 |
| --- | --- | --- | --- |
| T1 协议编解码与五档分笔解析 | [design.md](design.md) `Q_TDX` | `server-go/internal/provider/tdx_codec.go`, `tdx.go` | 待验收 |
| T2 测速择优与断线自动切换 | [design.md](design.md) `Q_TDX` | `server-go/internal/provider/tdx.go:SelectFastestHost` | 待验收 |
| T3/T4 自动 Failover 与模式控制 | [design.md](design.md) `Q_MODE -> Q_TRY -> Q_TDX` | `server-go/internal/provider/failover.go`, `config.go`, `cmd/server/main.go` | 待验收 |
| C1 三档离线容量压测 | [design.md](design.md) `C_RUN -> C_SIM -> C_REP` | `server-go/cmd/capbench/main.go` | 待验收 |
| C2 覆盖率遥测与只读接口 | [design.md](design.md) `Q_COV -> API_COV` | `server-go/internal/model/capacity.go`, `store/capacity.go`, `engine/collector.go`, `api/router.go` | 待验收 |
| K1 T+1 开盘收益与一字板不可买 | [design.md](design.md) `T_REC -> T_ONE -> T_NO/T_YES` | `app/services/track_service.py`, `repository/track_repo.py`, `api/tracking.py` | 待验收 |
| K2 涨停阈值配置化与存量库迁移 | [design.md](design.md) `CFG -> TRK_SVC -> TRK_DB` | `app/config.py`, `app/models/database.py`, `app/models/orm.py` | 待验收 |
| F1 可成交性硬过滤与防幻觉 | [design.md](design.md) `F_FLT -> F_REJ/F_LLM` | `app/services/tradability_filter.py`, `app/services/llm_service.py` | 待验收 |
| F2 早停段概率重校准与兼容预测 | [design.md](design.md) `M_TR -> M_CAL -> M_HOLD -> F_PRE` | `app/ml/calibrator.py`, `trainer.py`, `predictor.py`, `repository/prediction_repo.py` | 待验收 |
