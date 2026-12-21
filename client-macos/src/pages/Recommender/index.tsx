import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import { Play, Terminal } from "lucide-react";
import { EChart, getThemeColors } from "../../components/EChart";
import { useHub } from "../../context/HubContext";
import { sendDesktopNotification } from "../../services/native";
import type {
  PredictionItem,
  RecommendationItem,
  TrackSummary,
  WorkerStatus,
} from "../../types/api";
import { fmtPct, pctClass } from "../../utils/format";

export function RecommenderPage() {
  const { api, settings, jumpToFocusStock, showToast } = useHub();

  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [showLog, setShowLog] = useState(false);
  const [triggering, setTriggering] = useState(false);

  const [recDates, setRecDates] = useState<string[]>([]);
  const [activeRecDate, setActiveRecDate] = useState<string>("");
  const [recs, setRecs] = useState<RecommendationItem[]>([]);
  const [predictions, setPredictions] = useState<PredictionItem[]>([]);
  const [tracking, setTracking] = useState<TrackSummary | null>(null);
  const [rightTab, setRightTab] = useState<"top20" | "track">("top20");

  const wasRunningRef = useRef(false);

  const loadAll = useCallback(async () => {
    try {
      const [ws, dates, today, preds, trk] = await Promise.all([
        api.getWorkerStatus(),
        api.getRecommendationDates(),
        api.getRecommendationsToday(),
        api.getPredictionsTop(undefined, 20),
        api.getTrackingPerformance(),
      ]);
      setWorker(ws);
      setRecDates(dates ?? []);
      setActiveRecDate(today.trade_date || dates?.[0] || "");
      setRecs(today.recommendations ?? []);
      setPredictions(preds.top_predictions ?? []);
      setTracking(trk);
    } catch {
      // Errors surfaced via top-level banner
    }
  }, [api]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  // Poll worker status every 4s while running; notify macOS when finished (C-6)
  useEffect(() => {
    if (!worker?.running) {
      if (wasRunningRef.current && worker?.last_status === "success") {
        void loadAll();
        if (settings.notifyWorkerDone) {
          void sendDesktopNotification(
            "盘后 AI 选股推荐已就绪",
            `交易日 ${worker.last_run_date || ""} 流水线执行完成`
          );
        }
      }
      wasRunningRef.current = false;
      return;
    }
    wasRunningRef.current = true;
    const timer = setInterval(() => {
      api
        .getWorkerStatus()
        .then((s) => setWorker(s))
        .catch(() => {});
    }, 4000);
    return () => clearInterval(timer);
  }, [api, worker?.running, worker?.last_status, worker?.last_run_date, loadAll, settings.notifyWorkerDone]);

  const handleDateChange = async (d: string) => {
    setActiveRecDate(d);
    try {
      const [recItems, predResp] = await Promise.all([
        api.getRecommendationsByDate(d),
        api.getPredictionsTop(d, 20),
      ]);
      setRecs(recItems ?? []);
      setPredictions(predResp.top_predictions ?? []);
    } catch (err) {
      showToast(err instanceof Error ? `读取 ${d} 失败：${err.message}` : "读取历史推荐失败");
    }
  };

  const handleRunWorker = async () => {
    setTriggering(true);
    try {
      const res = await api.triggerWorkerRun();
      showToast(`已拉起 Python 盘后 Worker（${res.trade_date}）`);
      setShowLog(true);
      const st = await api.getWorkerStatus();
      setWorker(st);
    } catch (err) {
      showToast(err instanceof Error ? `触发失败：${err.message}` : "触发失败");
    } finally {
      setTriggering(false);
    }
  };

  // Compute real equal-weight cumulative NAV directly from SQLite track_results (no fake series)
  const realNavSeries = useMemo(() => {
    const details = tracking?.details ?? [];
    const byDate = new Map<string, number[]>();
    for (const d of details) {
      if (d.close_return !== null && d.close_return !== undefined) {
        const arr = byDate.get(d.rec_date) ?? [];
        arr.push(d.close_return);
        byDate.set(d.rec_date, arr);
      }
    }
    const dates = Array.from(byDate.keys()).sort();
    let nav = 1.0;
    const values: number[] = [];
    for (const dt of dates) {
      const rets = byDate.get(dt)!;
      const avgRet = rets.reduce((a, b) => a + b, 0) / rets.length;
      nav = nav * (1 + avgRet / 100);
      values.push(Number(nav.toFixed(4)));
    }
    return { dates, values };
  }, [tracking?.details]);

  const navOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    return {
      animationDuration: 220,
      tooltip: {
        trigger: "axis",
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11, fontFamily: "SF Mono, Menlo, monospace" },
      },
      legend: { top: 0, right: 4, textStyle: { color: c.textSecondary, fontSize: 10.5 } },
      grid: { left: 42, right: 12, top: 26, bottom: 22 },
      xAxis: {
        type: "category",
        data: realNavSeries.dates,
        axisLine: { lineStyle: { color: c.border } },
        axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitLine: { lineStyle: { color: c.border, type: "dashed" } },
        axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
      },
      series: [
        {
          name: "历史推荐等权净值 (基于 track_results)",
          type: "line",
          smooth: true,
          symbol: "circle",
          symbolSize: 4,
          data: realNavSeries.values,
          lineStyle: { color: c.gold, width: 2.2 },
          itemStyle: { color: c.gold },
          areaStyle: { color: c.gold, opacity: 0.1 },
        },
      ],
    };
  }, [realNavSeries, settings.theme]);

  const workerBadgeClass = worker?.running
    ? "gold"
    : worker?.last_status === "error" ||
      worker?.last_status === "partial" ||
      worker?.last_status === "blocked"
    ? "warn"
    : "tech";

  const workerBadgeText = worker?.running
    ? "Python Worker · 运行中"
    : worker?.last_status === "error"
    ? "Python Worker · 上次异常"
    : worker?.last_status === "partial"
    ? "Python Worker · 部分完成"
    : worker?.last_status === "blocked"
    ? "Python Worker · 输入不足"
    : worker?.last_status === "disabled"
    ? "Python Worker · 已禁用"
    : "Python Worker · 空闲 (0 MB)";

  const workerStatusLabel =
    worker?.last_status === "success"
      ? "成功"
      : worker?.last_status === "partial"
      ? "部分完成"
      : worker?.last_status === "blocked"
      ? "输入不足"
      : worker?.last_status === "error"
      ? "异常"
      : worker?.last_status === "running"
      ? "运行中"
      : worker?.last_status === "disabled"
      ? "已禁用"
      : "idle";

  const workerReason = worker?.last_error
    ? worker.last_error.split("\n")[0].trim().slice(0, 80)
    : "";

  const workerLog = [
    worker?.last_error ? `ERROR: ${worker.last_error}` : "",
    worker?.last_output || "",
    worker?.last_result ? `RESULT: ${worker.last_result}` : "",
  ]
    .filter(Boolean)
    .join("\n");

  return (
    <>
      <div className="worker-bar">
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <span className={`badge ${workerBadgeClass}`}>{workerBadgeText}</span>
          <span className="secondary">
            {worker?.last_run_date
              ? `最近执行：${worker.last_run_date} · 状态 ${workerStatusLabel}${
                  workerReason ? ` · ${workerReason}` : ""
                }`
              : "盘中零驻留内存，每日 15:45 归档后由 Go 调度器按需拉起"}
          </span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <button
            type="button"
            className="btn"
            onClick={() => setShowLog((v) => !v)}
          >
            <Terminal size={12} />
            步骤日志
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={triggering || worker?.running || worker?.last_status === "disabled"}
            onClick={() => void handleRunWorker()}
          >
            <Play size={12} />
            {worker?.running ? "执行中..." : "手动触发盘后推荐"}
          </button>
        </div>
      </div>

      {showLog && (
        <div className="worker-log">
          {workerLog ||
            "暂无步骤执行日志（触发一次盘后 Worker 后将在此展示输出）"}
        </div>
      )}

      <div className="alpha-layout">
        {/* Left: DeepSeek AI Recommendations */}
        <div className="panel featured">
          <div className="panel-head">
            <h2 className="panel-title">DeepSeek AI 精选推荐</h2>
            <select
              className="top-date-input"
              value={activeRecDate}
              onChange={(e) => void handleDateChange(e.target.value)}
              disabled={recDates.length === 0}
              aria-label="选择历史推荐日期"
            >
              {recDates.length === 0 ? (
                <option value="">暂无推荐日期</option>
              ) : (
                recDates.map((d) => (
                  <option key={d} value={d}>
                    {d} 盘后
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="panel-body flush table-scroll">
            {recs.length === 0 ? (
              <div className="empty-state">
                <span>暂无 AI 推荐记录</span>
                <span>请先执行盘后流水线或切换已有历史日期</span>
              </div>
            ) : (
              recs.map((r, i) => (
                <div
                  className="rec-item"
                  key={`${r.trade_date}-${r.stock_code}-${i}`}
                  onClick={() => jumpToFocusStock(r.stock_code)}
                >
                  <div className="rec-head">
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span className="badge gold mono">#{r.rank ?? i + 1}</span>
                      <strong style={{ fontSize: 13 }}>{r.stock_name}</strong>
                      <span className="mono muted">{r.stock_code}</span>
                    </div>
                    {r.model_prob !== null && (
                      <span className="badge tech mono">
                        ML 排序分 {r.model_prob.toFixed(3)}
                      </span>
                    )}
                  </div>
                  <p className="rec-reason">{r.reason || "暂无推荐理由"}</p>
                  {r.risk && <div className="rec-risk">风险提示：{r.risk}</div>}
                </div>
              ))
            )}
          </div>
        </div>

        {/* Right: Top-20 / Tracking Table + Net Value Chart */}
        <div className="alpha-right">
          <div className="panel">
            <div className="panel-head">
              <div className="seg-group">
                <button
                  type="button"
                  className={`seg-btn ${rightTab === "top20" ? "active" : ""}`}
                  onClick={() => setRightTab("top20")}
                >
                  LightGBM Top-20 ({predictions.length})
                </button>
                <button
                  type="button"
                  className={`seg-btn ${rightTab === "track" ? "active" : ""}`}
                  onClick={() => setRightTab("track")}
                >
                  T+1 跟踪明细 ({tracking?.details?.length ?? 0})
                </button>
              </div>
              <span className="badge mono">{activeRecDate || "最新"}</span>
            </div>

            <div className="panel-body flush table-scroll">
              {rightTab === "top20" ? (
                predictions.length === 0 ? (
                  <div className="empty-state">暂无 LightGBM 预测候选</div>
                ) : (
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>股票</th>
                        <th className="num">模型排序分</th>
                        <th>模型版本</th>
                      </tr>
                    </thead>
                    <tbody>
                      {predictions.map((p) => (
                        <tr key={`${p.trade_date}-${p.stock_code}`} onClick={() => jumpToFocusStock(p.stock_code)}>
                          <td className="mono muted">{p.rank}</td>
                          <td>
                            <strong>{p.stock_name}</strong>{" "}
                            <span className="mono muted">{p.stock_code}</span>
                          </td>
                          <td className="num mono gold">{p.limit_up_prob.toFixed(4)}</td>
                          <td className="mono secondary">{p.model_version || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )
              ) : (tracking?.details?.length ?? 0) === 0 ? (
                <div className="empty-state">暂无 T+1 跟踪表现记录</div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>推荐日</th>
                      <th>股票</th>
                      <th className="num">T+1 最高</th>
                      <th className="num">T+1 收盘</th>
                      <th className="num">连板命中</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tracking!.details.map((d, idx) => (
                      <tr key={`${d.rec_date}-${d.stock_code}-${idx}`} onClick={() => jumpToFocusStock(d.stock_code)}>
                        <td className="mono muted">{d.rec_date}</td>
                        <td>
                          <strong>{d.stock_name}</strong>{" "}
                          <span className="mono muted">{d.stock_code}</span>
                        </td>
                        <td className={`num mono ${pctClass(d.max_return)}`}>
                          {fmtPct(d.max_return)}
                        </td>
                        <td className={`num mono ${pctClass(d.close_return)}`}>
                          {fmtPct(d.close_return)}
                        </td>
                        <td className="num">
                          <span className={`badge ${d.is_hit === 1 ? "gold" : ""}`}>
                            {d.is_hit === 1 ? "命中" : d.is_hit === 0 ? "未封" : "待追踪"}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          <div className="panel">
            <div className="panel-head">
              <h2 className="panel-title">T+1 跟踪汇总与等权净值</h2>
              <div style={{ display: "flex", gap: 6 }} className="mono">
                <span className="badge gold">
                  命中率 {tracking ? `${(tracking.hit_rate * 100).toFixed(1)}%` : "—"}
                </span>
                <span className="badge up">
                  均冲高 {tracking ? fmtPct(tracking.avg_max_return) : "—"}
                </span>
                <span className="badge">
                  均收盘 {tracking ? fmtPct(tracking.avg_close_return) : "—"}
                </span>
              </div>
            </div>
            <div className="panel-body">
              {realNavSeries.dates.length >= 2 ? (
                <EChart option={navOption} themeKey={settings.theme} style={{ minHeight: 155 }} />
              ) : (
                <div className="empty-state" style={{ height: "100%", justifyContent: "center" }}>
                  <span>当前已评估样本 {tracking?.evaluated ?? 0} 条，累积 ≥2 个交易日跟踪后自动绘制净值曲线</span>
                  <span style={{ fontSize: 10.5 }}>
                    后续完成 F-6 / F-7 后将同图叠加纯模型 Top-3 与沪深 300 基准对照
                  </span>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
