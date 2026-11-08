# StockAdvisor 整改 TODO 总览

> 生成于 2026-11-08，依据三轮审计（金融缺陷 / 安全发版 / Tauri 迁移裁定）。
> 用法：按编号从小到大逐项过；每项含【位置】【整改】【验收】。裁定不做的项标记 ❌ 并写原因，不删条目。

## 顺序与依赖

```mermaid
graph LR
    S[10 安全 P0] --> M[20 ML/金融整改]
    M --> T[30 Tauri 客户端迁移]
    T --> R[40 发版与推广]
    R -.服务器端.-> T
```

- **10 安全 P0**：与架构无关，任何发版路径的前置硬条件。其中 SEC-1/SEC-2 半小时内可完成。
- **20 ML/金融**：全部动 `app/` Python 代码——必须在打包（30）**之前**修完，否则打完包又得重打。
- **30 Tauri 迁移**：客户端化主体工程，含两个待裁定决策点（T5、T9）。
- **40 发版与推广**：依赖 30 产出；服务端（REL-4）反过来支撑 30 的 T8。

## 状态约定

- `[ ]` 未开始 / `[x]` 已完成并验收 / ❌ 裁定不做（写原因）
- 验收标注 **owner:用户** 的项（如换 API key、买开发者账号）只能你操作，其余我执行。

## 文件清单

| 文件 | 范围 | 项数 |
|---|---|---|
| 10-security-p0.md | 密钥泄露 / 数据出库 / 历史清理 | SEC-1 ~ 5 |
| 20-ml-finance.md | 金融缺陷（致命→中等） | F-1 ~ 9 |
| 30-tauri-client.md | Tauri 壳 + sidecar + 打包 | T-1 ~ 8 |
| 40-release-growth.md | 签名公证 / 更新 / 服务端 / 合规 | REL-1 ~ 6 |

## 证据锚点索引（关键 file:line）

- `.env` 仍在 git 追踪；真实 DeepSeek key（sk-，35 字符）存在于 e402927 / d494e77 / 482806d 三个提交
- `streamlit_app.py:333,352` 直连 SQLite，绕过 API 层
- `app/config.py:31-37` PROJECT_ROOT 相对路径 → PyInstaller frozen 下指向 _MEIPASS（数据丢失）
- `app/ml/trainer.py:151-155` scale_pos_weight；`run_rolling_train` 用 X_val 同时做早停与评估
- `app/services/track_service.py:118` is_hit 阈值硬编码 9.8%
- `app/services/llm_service.py:209-218` Top-20 候选；模型概率只展示不参与排序
- `app/services/feature_service.py:100-101` volume_ratio / sector_strength 恒为 None
