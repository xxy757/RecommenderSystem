import { useEffect, useState } from "react";
import { RefreshCw, X } from "lucide-react";
import { useHub } from "../context/HubContext";
import { formatUptime, phaseLabel, providerStatusLabel } from "../utils/format";

interface HealthPopoverProps {
  open: boolean;
  onClose: () => void;
}

export function HealthPopover({ open, onClose }: HealthPopoverProps) {
  const { health, healthLatencyMs, api, refreshHealthAndCore, showToast, connError } = useHub();
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      onClose();
      document.getElementById("health-toggle")?.focus();
    };
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [open, onClose]);

  if (!open) return null;

  const handleManualRefresh = async () => {
    setRefreshing(true);
    try {
      await api.triggerCollectorRefresh();
      await refreshHealthAndCore();
      showToast("已触发服务器行情采集");
      onClose();
    } catch (err) {
      showToast(err instanceof Error ? `刷新失败：${err.message}` : "刷新失败");
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div id="health-details" className="popover" role="dialog" aria-label="数据源健康详情" onClick={(e) => e.stopPropagation()}>
      <div className="panel-head">
        <h3 className="panel-title">行情服务</h3>
        <span className={`badge mono ${health ? "down" : "warn"}`}>
          {health ? `已连接 · ${healthLatencyMs ?? "—"} ms` : "离线"}
        </span>
        <button type="button" className="top-btn icon-only" aria-label="关闭行情服务详情"
          autoFocus onClick={() => {
            onClose();
            document.getElementById("health-toggle")?.focus();
          }}>
          <X size={15} />
        </button>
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
            <span className="secondary">内存 / 协程 / 连接数</span>
            <span className="mono">
              {health.mem_alloc_mb.toFixed(1)} MB · {health.goroutines} · {health.ws_clients}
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
          <span className="warn">{connError || "无法连接行情服务"}</span>
          <span>请在「设置」中检查服务地址和连接状态</span>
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
          手动采集将刷新服务器行情
        </span>
        <button
          className="btn"
          type="button"
          disabled={refreshing || !health}
          onClick={handleManualRefresh}
          style={{ height: 24, fontSize: 11 }}
        >
          <RefreshCw size={11} />
          {refreshing ? "刷新中..." : "立即采集"}
        </button>
      </div>
    </div>
  );
}
