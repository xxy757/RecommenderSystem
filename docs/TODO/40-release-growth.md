# 40 · 云服务器部署与自用运维

> 2026-12-21 裁定更新：`OPS-1` / `OPS-2` 原 2C2G 裸跑 `systemd` 与 Tailscale/Caddy 方案已取消（Linear `XUE-13` 已置为 `Canceled`），实际已在 `voice-screen` 落地并上线 **方案 A 加密容器部署**（`garble` 混淆无 Shell `FROM scratch` 镜像 + LUKS2 加密卷 + fail-closed 配置 + 轮转 JSON 日志 + `127.0.0.1:18080` SSH 隧道，Python ML/LLM 保留在本地 Mac，详见 [deploy/README.md](../../deploy/README.md)）。
> 2026-12-09 裁定更新：当前阶段以**个人自用（macOS 客户端 + 远程云服务器）**为核心目标。原公开发版项（Apple 开发者账号签名公证、自动更新分发、官网下载页）保持暂缓/❌。

---

## 云服务器部署清单（OPS-1 ~ OPS-3）

### ❌ OPS-1 国内 2C2G 服务器基础部署（裸跑 `systemd`，不堆重型 Docker） **已由方案 A 替代**

- 【裁定原因（2026-12-21）】已在 `voice-screen` 上线方案 A（`garble` 无 Shell `FROM scratch` 容器 + LUKS2 加密卷 + 20MB 轮转日志），且 Python ML/LLM 留在本地 Mac，不再需要 2C2G 裸跑 `systemd` 与云端 2G Swap 兜底；详见 [deploy/README.md](../../deploy/README.md)。
- 【原环境】国内 2核 2G 轻量应用服务器（Ubuntu / Debian Linux）
- 【原整改】
  1. 配置 2GB Swap 兜底（防止盘后 Python Worker 跑 LightGBM 瞬时峰值 OOM）
  2. Go 实时服务以单二进制部署 + `systemd` 托管（`MemoryMax=512M`、`Restart=always`），常规盘中占用 `< 80MB`
  3. Python 盘后 Worker 独立 `.venv` 安装（无 Streamlit 等多余包），仅由 Go 调度器在 15:45 触发执行，跑完退出释放全部内存
  4. 日志统一配置 `logrotate` 或 `journald` 上限，避免撑爆 40~60G 系统盘
- 【原验收】连续运行 5 个交易日：盘中 Go RSS `< 100MB`，盘后 Worker 正常完成无 OOM，磁盘日增量符合预期

### ❌ OPS-2 加密传输与安全接入（HTTPS 或 Tailscale） **已由方案 A 替代**

- 【裁定原因（2026-12-21）】方案 A 容器仅绑定远程回环 `127.0.0.1:18080`，公网零端口暴露，客户端通过 SSH 加密隧道（[deploy/tunnel-mac.sh](../../deploy/tunnel-mac.sh)）+ Bearer Token（macOS Keychain）直连，已满足公网零暴露与加密传输要求，无需另搭 Tailscale 或 Caddy。
- 【原位置】服务器反代 / 组网配置
- 【原整改】二选一落地，严禁公网明文 HTTP 裸跑：
  - 方案 a（推荐，最安全免备案）：**Tailscale / WireGuard 私网直连**，Go 网关只监听私网网卡，公网零暴露面，同时保留 Bearer Token 双重校验
  - 方案 b（有域名时）：Caddy / Nginx 反代自动申请 TLS 证书（HTTPS + WSS）+ 防火墙仅开放 443
- 【原验收】公网扫描无法直接访问业务端口或未鉴权触发接口；macOS 客户端通过加密通道稳定收发 WebSocket

### [ ] OPS-3 数据备份与数据源巡检告警

- 【位置】`server-go` 内置巡检 + 每日定时备份脚本
- 【整改】
  1. 每日收盘归档完成后用 SQLite `.backup`（在线安全备份，非直接 `cp`）保留近 14 天压缩备份
  2. 盘中监控数据源健康度：若腾讯/TDX/东财连续失败超阈值，通过客户端通知或 Webhook 提醒
  3. 磁盘水位超 80% 自动告警
- 【验收】验证从备份文件完整恢复一次数据库且校验无损坏

---

## 原公开发版条目状态（自用阶段暂缓 / 已验证）

- ❌ **REL-1 Apple 开发者账号与公证（$99/年）**：当前仅个人 macOS 自用，不上架不分发，暂缓
- [x] **REL-2 本机客户端/服务端构建工具链**：2026-12-09 实测全部就绪（`go 1.26.6`、`node v24.22.1`、`npm 11.19.1`、`rustc/cargo 1.96.0`）
- ❌ **REL-3 自动更新（tauri-plugin-updater）**：个人自用直接本地 `cargo tauri build` 更新，暂缓
- [x] **REL-4 轻量服务端架构裁定**：已升级为核心架构并在 [15-data-hub-go.md](15-data-hub-go.md) 与 `OPS-1` 全面展开
- ❌ **REL-5 官网分发与下载页**：暂缓
- ❌ **REL-6 对外合规免责弹窗**：当前纯个人自用研究系统，若未来开放给他人使用前再补启
