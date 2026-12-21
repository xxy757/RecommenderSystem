import { useMemo, useState } from "react";
import { useHub } from "../context/HubContext";
import { fmtPct, fmtYuan, pctClass } from "../utils/format";

export function AlertsRail() {
  const { alerts, focusList, watchlist, jumpToFocusStock } = useHub();
  const [filter, setFilter] = useState<"all" | "focus">("all");

  const focusCodeSet = useMemo(() => {
    const set = new Set<string>(watchlist);
    focusList.forEach((f) => set.add(f.code));
    return set;
  }, [focusList, watchlist]);

  const visibleAlerts = useMemo(() => {
    if (filter === "all") return alerts;
    return alerts.filter((a) => focusCodeSet.has(a.code));
  }, [alerts, filter, focusCodeSet]);

  return (
    <aside className="alerts-rail" aria-label="盘中异动雷达流">
      <div className="alerts-head">
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span className="status-pip pip-up pulse-dot" />
          <strong style={{ fontSize: 12 }}>异动雷达</strong>
        </div>
        <div className="seg-group">
          <button
            type="button"
            className={`seg-btn ${filter === "all" ? "active" : ""}`}
            onClick={() => setFilter("all")}
          >
            全部
          </button>
          <button
            type="button"
            className={`seg-btn ${filter === "focus" ? "active" : ""}`}
            onClick={() => setFilter("focus")}
          >
            仅焦点
          </button>
        </div>
      </div>

      <div className="alerts-scroll">
        {visibleAlerts.length === 0 ? (
          <div className="empty-state">
            <span>暂无盘中异动推送</span>
            <span style={{ fontSize: 10.5 }}>
              交易时段由 Go L1 Delta 与东财流实时推送
            </span>
          </div>
        ) : (
          visibleAlerts.map((a) => {
            const isBroken =
              a.event_type.includes("broken") ||
              a.event_name.includes("炸板") ||
              a.event_name.includes("打开涨停");
            const isSeal =
              a.event_type.includes("limit_up") || a.event_name.includes("封涨停");
            const isDelta = a.source === "delta";
            const pipCls = isSeal
              ? "pip-gold"
              : isBroken
              ? "pip-warn"
              : isDelta
              ? "pip-tech"
              : "pip-up";
            const textCls = isSeal
              ? "gold"
              : isBroken
              ? "warn"
              : isDelta
              ? "tech"
              : "up";

            return (
              <div
                key={a.id}
                className="alert-row"
                onClick={() => jumpToFocusStock(a.code)}
              >
                <div className="alert-top">
                  <span className={`alert-type ${textCls}`}>
                    <span className={`status-pip ${pipCls}`} />
                    {a.event_name}
                  </span>
                  <span className="mono muted" style={{ fontSize: 10 }}>
                    {a.event_time}
                  </span>
                </div>
                <div className="alert-mid">
                  <span style={{ fontWeight: 600 }}>
                    {a.name || a.code}{" "}
                    <span className="mono muted" style={{ fontWeight: 400, fontSize: 10.5 }}>
                      {a.code}
                    </span>
                  </span>
                  <span className={`mono ${pctClass(a.pct_change)}`}>
                    {fmtPct(a.pct_change)}
                  </span>
                </div>
                <div className="alert-detail">
                  {a.detail}
                  {a.amount_yuan > 0 ? ` · ${fmtYuan(a.amount_yuan)}` : ""}
                </div>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
