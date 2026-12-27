import { rowAction } from "./rowAction";
import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { AuctionRail } from "./InsightDesk";
import { useHub } from "../context/HubContext";
import { fmtPct, formatAlertDetail, pctClass } from "../utils/format";

const RAW_NUMERIC_DETAIL_RE = /^-?\d+(\.\d+)?(,-?\d+(\.\d+)?){2,}$/;

function effectiveAlertPct(detail: string, pctChange: number): number {
  if (Number.isFinite(pctChange) && Math.abs(pctChange) > 0.0001) return pctChange;
  const raw = (detail || "").trim();
  if (!RAW_NUMERIC_DETAIL_RE.test(raw)) return pctChange;
  const nums = raw.split(",").map((s) => Number(s));
  if (!nums.every((n) => Number.isFinite(n))) return pctChange;
  if (nums.length === 3) return Number((nums[0] * 100).toFixed(2));
  for (const idx of [3, 2]) {
    const v = nums[idx];
    if (v !== undefined && Math.abs(v) > 0.0001 && Math.abs(v) <= 1.2) {
      return Number((v * 100).toFixed(2));
    }
  }
  return pctChange;
}

export function AlertsRail() {
  const {
    alerts,
    focusList,
    watchlist,
    jumpToFocusStock,
    activeView,
    setActiveView,
    selectedDate,
    health,
  } = useHub();
  const [filter, setFilter] = useState<"all" | "focus">("all");
  const isMorningAuction =
    !selectedDate &&
    health?.phase === "morning" &&
    /^0?9:(1[5-9]|2[0-9])/.test(
      new Date().toLocaleTimeString("en-GB", { timeZone: "Asia/Shanghai" })
    );
  const [mode, setMode] = useState<"intraday" | "auction">(() =>
    isMorningAuction ? "auction" : "intraday"
  );

  useEffect(() => {
    if (activeView === "auction" || isMorningAuction) {
      setMode("auction");
    }
  }, [activeView, isMorningAuction]);

  const auction = mode === "auction";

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
      <div className="alerts-head" style={{ flexWrap: "wrap", rowGap: 6 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span className={`status-pip ${auction ? "pip-gold" : "pip-up"} pulse-dot`} />
          <div className="seg-group" role="tablist" aria-label="雷达模式">
            <button
              type="button"
              role="tab"
              aria-selected={!auction}
              className={`seg-btn ${!auction ? "active" : ""}`}
              onClick={() => setMode("intraday")}
            >
              盘中
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={auction}
              className={`seg-btn ${auction ? "active" : ""}`}
              onClick={() => setMode("auction")}
            >
              竞价
            </button>
          </div>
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

      {auction && activeView !== "auction" && (
        <div className="alerts-subbar">
          <span className="muted">同花顺集合竞价异动</span>
          <button
            type="button"
            className="btn-link"
            onClick={() => setActiveView("auction")}
          >
            完整竞价台 <ArrowUpRight size={11} />
          </button>
        </div>
      )}

      <div className="alerts-scroll">
        {auction ? <AuctionRail focusOnly={filter === "focus"} /> : selectedDate ? <div className="empty-state">复盘模式 · 实时异动已隐藏</div> : visibleAlerts.length === 0 ? (
          <div className="empty-state">
            <span>暂无盘中异动推送</span>
            <span style={{ fontSize: 10.5 }}>
              交易时段自动更新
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

            const alertPct = effectiveAlertPct(a.detail, a.pct_change);
            const alertDetail = formatAlertDetail(a.detail, a.amount_yuan, a.pct_change);
            return (
              <div
                key={a.id}
                className="alert-row"
                role="button"
                data-stock-code={a.code} data-stock-name={a.name}
                {...rowAction(() => jumpToFocusStock(a.code))}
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
                  <span className={`mono ${pctClass(alertPct)}`}>
                    {fmtPct(alertPct)}
                  </span>
                </div>
                <div className="alert-detail">{alertDetail}</div>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
