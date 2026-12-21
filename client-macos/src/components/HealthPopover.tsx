import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { useHub } from "../context/HubContext";
import { formatUptime, phaseLabel, providerStatusLabel } from "../utils/format";

interface HealthPopoverProps {
  open: boolean;
  onClose: () => void;
}

export function HealthPopover({ open, onClose }: HealthPopoverProps) {
  const { health, healthLatencyMs, api, refreshHealthAndCore, showToast, connError } = useHub();
  const [refreshing, setRefreshing] = useState(false);

  if (!open) return null;

  const handleManualRefresh = async () => {
    setRefreshing(true);
    try {
      await api.triggerCollectorRefresh();
      await refreshHealthAndCore();
      showToast("已触发服务端 L1/L2/L3 同步刷新");
      onClose();
    } catch (err) {
      showToast(err instanceof Error ? `刷新失败：${err.message}` : "刷新失败");
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div className="popover" role="dialog" aria-label="数据源健康详情" onClick={(e) => e.stopPropagation()}>
      <div className="panel-head">
        <h3 className="panel-title">Go 数据中台健康状态</h3>
        <span className={`badge mono ${health ? "down" : "warn"}`}>
          {health ? `200 OK · ${healthLatencyMs ?? "—"}ms` : "离线"}
        </span>
      </div>

      {health ? (
        <div>
          <div className="health-row">
            <span className="secondary">服务版本 / 运行时长</span>
            <span className="mono">
              v{health.version} · {formatUptime(health.uptime_sec)}
            </span>
          </div>
          <div className="health-row">
            <span className="secondary">交易日 / 时段</span>
            <span className="mono">
              {health.trade_date} · {phaseLabel(health.phase)}
            </span>
          </div>
          <div className="health-row">
            <span className="secondary">Go RSS / 协程 / WS</span>
            <span className="mono">
              {health.mem_alloc_mb.toFixed(1)} MB · {health.goroutines}g · {health.ws_clients}ws
            </span>
          </div>
          <div className="health-row">
            <span className="secondary">热快照 / L3 焦点池</span>
            <span className="mono">
              {health.hot_quotes_count} 股 · {health.focus_pool_count} 焦点
            </span>
          </div>

          {(health.providers ?? []).map((p) => {
            const pip =
              p.status === "ok"
                ? "pip-ok"
                : p.status === "idle"
                ? "pip-muted"
                : p.status === "degraded"
                ? "pip-warn"
                : "pip-up";
            return (
              <div className="health-row" key={p.name} title={p.last_error || undefined}>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <span className={`status-pip ${pip}`} />
                  {p.name}
                </span>
                <span className="mono secondary">
                  {providerStatusLabel(p.status)}
                  {p.last_latency_ms > 0 ? ` · ${p.last_latency_ms}ms` : ""}
                </span>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="empty-state" style={{ padding: "18px 12px" }}>
          <span className="warn">{connError || "无法连接到 Go 服务端"}</span>
          <span>请检查「设置」页的服务端地址或启动本地 server-go</span>
        </div>
      )}

      <div
        style={{
          padding: "8px 12px",
          borderTop: "1px solid var(--sa-border)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <span className="muted mono" style={{ fontSize: 10.5 }}>
          2C2G 内存预算 &lt; 80 MB
        </span>
        <button
          className="btn"
          type="button"
          disabled={refreshing || !health}
          onClick={handleManualRefresh}
          style={{ height: 24, fontSize: 11 }}
        >
          <RefreshCw size={11} />
          {refreshing ? "刷新中..." : "立即采集刷新"}
        </button>
      </div>
    </div>
  );
}
