import {
  PanelRight,
  Search,
  Sun,
  Moon,
  TrendingUp,
} from "lucide-react";
import { useHub } from "../context/HubContext";
import { isTauriEnv } from "../services/native";
import { fmtPct, fmtYi, pctClass, phaseLabel } from "../utils/format";

interface TopBarProps {
  onOpenCmdK: () => void;
  onToggleHealth: () => void;
  healthOpen: boolean;
}

export function TopBar({ onOpenCmdK, onToggleHealth, healthOpen }: TopBarProps) {
  const {
    settings,
    updateSettings,
    overview,
    health,
    healthLatencyMs,
    wsStatus,
    wsReconnectAttempt,
    selectedDate,
    setSelectedDate,
    isReplayMode,
  } = useHub();

  const indices = overview?.indices?.slice(0, 3) ?? [];
  const effectiveDate = health?.trade_date || overview?.trade_date || "";

  const wsBadge = (() => {
    if (wsStatus === "connected") {
      return {
        pip: "pip-ok pulse-dot",
        label: healthLatencyMs !== null ? `WS ${healthLatencyMs}ms` : "WS 在线",
      };
    }
    if (wsStatus === "reconnecting") {
      return { pip: "pip-warn pulse-dot", label: `重连中 (#${wsReconnectAttempt})` };
    }
    if (wsStatus === "connecting") {
      return { pip: "pip-tech pulse-dot", label: "连接中..." };
    }
    return { pip: "pip-muted", label: "未连接" };
  })();

  const hasDegradedProvider = (health?.providers ?? []).some(
    (p) => p.status === "degraded" || p.status === "circuit_open"
  );

  return (
    <header
      className={`topbar ${isTauriEnv() ? "is-tauri" : ""} ${isReplayMode ? "is-replay" : ""}`}
      data-tauri-drag-region
    >
      <div className="topbar-left" data-tauri-drag-region>
        <div className="brand" data-tauri-drag-region>
          <div className="brand-mark" aria-hidden="true">
            <TrendingUp size={12} strokeWidth={2} />
          </div>
          <span className="brand-text">STOCKADVISOR</span>
        </div>

        <div className="ticker-strip">
          {indices.length > 0 ? (
            indices.map((idx) => (
              <div className="ticker-item" key={idx.symbol || idx.code}>
                <span className="t-name">
                  {idx.name.replace("指数", "").replace("成指", "")}
                </span>
                <span className="t-val mono">
                  {idx.price > 0
                    ? idx.price.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
                    : "—"}
                </span>
                <span className={`mono ${pctClass(idx.pct_change)}`}>
                  {fmtPct(idx.pct_change)}
                </span>
              </div>
            ))
          ) : (
            <span className="muted mono" style={{ fontSize: 11 }}>
              {health ? `${phaseLabel(health.phase)} · 等待行情快照` : "等待连接 Go 数据中台"}
            </span>
          )}
          {overview && overview.total_amount_yi > 0 && (
            <div className="ticker-item">
              <span className="t-name">两市成交</span>
              <span className="t-val mono">{fmtYi(overview.total_amount_yi)}</span>
            </div>
          )}
        </div>
      </div>

      <div className="topbar-right">
        <button
          className="cmdk-trigger"
          type="button"
          onClick={onOpenCmdK}
          title="全局跳股、板块或切换工作台 (⌘K)"
        >
          <Search size={12} />
          <span>跳股 / 工作台</span>
          <span className="kbd">⌘K</span>
        </button>

        <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
          <input
            type="date"
            className={`top-date-input ${isReplayMode ? "is-replay" : ""}`}
            value={selectedDate || effectiveDate}
            max={effectiveDate || undefined}
            onChange={(e) => {
              const v = e.target.value;
              setSelectedDate(v === effectiveDate ? "" : v);
            }}
            title="选择日期进入历史复盘模式，切回当日恢复实时监控"
          />
          {isReplayMode && (
            <button
              type="button"
              className="top-btn active"
              onClick={() => setSelectedDate("")}
              title="退出历史复盘，返回实时态"
            >
              回实时
            </button>
          )}
        </div>

        {health && !isReplayMode && (
          <span className="badge mono" title={`当前交易日 ${health.trade_date}`}>
            {phaseLabel(health.phase)}
          </span>
        )}

        <button
          className={`top-btn ${healthOpen ? "active" : ""}`}
          type="button"
          onClick={onToggleHealth}
          title="查看 Go 数据中台 /health 与各源延迟"
        >
          <span className={`status-pip ${hasDegradedProvider ? "pip-warn" : wsBadge.pip}`} />
          <span className="mono">{wsBadge.label}</span>
        </button>

        <button
          className="top-btn icon-only"
          type="button"
          onClick={() =>
            updateSettings((s) => ({ ...s, theme: s.theme === "dark" ? "light" : "dark" }))
          }
          title={settings.theme === "dark" ? "切换为研报日间版 (Light)" : "切换为黑曜石终端 (Dark)"}
          aria-label="切换深浅色主题"
        >
          {settings.theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
        </button>

        <button
          className={`top-btn icon-only ${settings.alertsRailOpen ? "active" : ""}`}
          type="button"
          onClick={() =>
            updateSettings((s) => ({ ...s, alertsRailOpen: !s.alertsRailOpen }))
          }
          title="展开/收起右侧盘中异动雷达 (⌘\)"
          aria-label="切换异动雷达"
        >
          <PanelRight size={14} />
        </button>
      </div>
    </header>
  );
}
