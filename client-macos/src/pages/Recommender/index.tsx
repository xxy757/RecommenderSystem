import { rowAction } from "../../components/rowAction";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import { Play, Terminal } from "lucide-react";
import { EChart, getThemeColors } from "../../components/EChart";
import { TwoPaneSplit } from "../../components/SplitPane";
import { useHub } from "../../context/HubContext";
import { DEFAULT_PANEL_LAYOUTS } from "../../services/layout";
import { sendDesktopNotification } from "../../services/native";
import type {
  BacktestStrategyMetrics,
  BacktestSummary,
  PredictionItem,
  RecommendationItem,
  TrackSummary,
  WorkerStatus,
} from "../../types/api";
import { fmtPct, pctClass } from "../../utils/format";

function fmtSignedPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

function fmtRatio(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toFixed(digits);
}

function fmtRatePct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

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
  const [backtest, setBacktest] = useState<BacktestSummary | null>(null);
  const [costBps, setCostBps] = useState<0 | 15>(0);
  const [rightTab, setRightTab] = useState<"top20" | "track">("top20");

  const wasRunningRef = useRef(false);
  const btReqSeqRef = useRef(0);
  const btAbortRef = useRef<AbortController | null>(null);

  const loadBacktest = useCallback(
    async (bps: 0 | 15) => {
      const seq = ++btReqSeqRef.current;
      btAbortRef.current?.abort();
      const ac = new AbortController();
      btAbortRef.current = ac;
      try {
        const res = await api.getBacktestSummary({ costBps: bps, signal: ac.signal });
        if (seq !== btReqSeqRef.current) return;
        setBacktest(res);
      } catch (err) {
        if (ac.signal.aborted) return;
        // Errors surfaced via top-level banner
        void err;
      }
    },
    [api]
  );

  const loadAll = useCallback(async () => {
    try {
      const [ws, dates, today, trk] = await Promise.all([
        api.getWorkerStatus(),
        api.getRecommendationDates(),
        api.getRecommendationsToday(),
        api.getTrackingPerformance(),
      ]);
      const preds = await api.getPredictionsTop(today.trade_date || dates?.[0], 20);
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

  useEffect(() => {
    void loadBacktest(costBps);
    return () => {
      btAbortRef.current?.abort();
    };
  }, [costBps, loadBacktest]);

  // Poll worker status every 4s while running; notify macOS when finished (C-6)
  useEffect(() => {
    if (!worker?.running) {
      if (wasRunningRef.current && worker?.last_status === "success") {
        void loadAll();
        void loadBacktest(costBps);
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
  }, [api, worker?.running, worker?.last_status, worker?.last_run_date, loadAll, loadBacktest, costBps, settings.notifyWorkerDone]);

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

  const strategyMap = useMemo(() => {
    const m = new Map<string, BacktestStrategyMetrics>();
    for (const s of backtest?.strategies ?? []) {
      m.set(s.strategy, s);
    }
    return m;
  }, [backtest?.strategies]);

  const llmMetrics = strategyMap.get("llm") ?? null;
  const modelFilteredMetrics = strategyMap.get("model_top3_filtered") ?? null;
  const abFiltered = backtest?.ab_comparison?.llm_vs_model_top3_filtered ?? null;
  const abRaw = backtest?.ab_comparison?.llm_vs_model_top3_raw ?? null;
  const btPoints = backtest?.points ?? [];

  const navOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    const dates = btPoints.map((p) => p.rec_date);
    const pointByIdx = btPoints;
    const hasRaw = btPoints.some((p) => p.model_top3_raw_nav !== null);

    const series: EChartsOption["series"] = [
      {
        name: "LLM 精选",
        type: "line",
        smooth: true,
        connectNulls: true,
        symbol: "circle",
        symbolSize: 4,
        data: btPoints.map((p) => p.llm_nav),
        lineStyle: { color: c.gold, width: 2.4 },
        itemStyle: { color: c.gold },
        areaStyle: { color: c.gold, opacity: 0.08 },
      },
      {
        name: "纯模型 Top-3 (可买过滤)",
        type: "line",
        smooth: true,
        connectNulls: true,
        symbol: "circle",
        symbolSize: 4,
        data: btPoints.map((p) => p.model_top3_nav),
        lineStyle: { color: c.tech, width: 2.0 },
        itemStyle: { color: c.tech },
      },
      {
        name: "全买涨停池基准",
        type: "line",
        smooth: true,
        connectNulls: true,
        symbol: "none",
        data: btPoints.map((p) => p.limit_up_nav),
        lineStyle: { color: c.warn, width: 1.5, type: "dashed" },
        itemStyle: { color: c.warn },
      },
      {
        name: "沪深 300 基准",
        type: "line",
        smooth: true,
        connectNulls: true,
        symbol: "none",
        data: btPoints.map((p) => p.csi300_nav),
        lineStyle: { color: c.textSecondary, width: 1.5, type: "dotted" },
        itemStyle: { color: c.textSecondary },
      },
    ];

    if (hasRaw) {
      series.push({
        name: "纯模型 Top-3 (原始)",
        type: "line",
        smooth: true,
        connectNulls: true,
        symbol: "none",
        data: btPoints.map((p) => p.model_top3_raw_nav),
        lineStyle: { color: c.down, width: 1.3, type: "dashed" },
        itemStyle: { color: c.down },
      });
    }

    return {
      animationDuration: 220,
      tooltip: {
        trigger: "axis",
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11, fontFamily: "SF Mono, Menlo, monospace" },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [];
          if (list.length === 0) return "";
          const idx = Number((list[0] as { dataIndex?: number }).dataIndex ?? 0);
          const pt = pointByIdx[idx];
          if (!pt) return "";
          const lines = [
            `<div style="font-weight:600;margin-bottom:4px">${pt.rec_date} → T+1 ${pt.track_date}</div>`,
          ];
          const retLookup: Record<string, number | null> = {
            "LLM 精选": pt.llm_return,
            "纯模型 Top-3 (可买过滤)": pt.model_top3_return,
            "纯模型 Top-3 (原始)": pt.model_top3_raw_return,
            "全买涨停池基准": pt.limit_up_return,
            "沪深 300 基准": pt.csi300_return,
          };
          for (const item of list as Array<{ seriesName?: string; value?: number | null; marker?: string }>) {
            const name = item.seriesName ?? "";
            const nav = item.value;
            const ret = retLookup[name];
            const navStr = typeof nav === "number" ? nav.toFixed(4) : "—";
            const retStr = fmtSignedPct(ret, 2);
            lines.push(`${item.marker ?? ""}${name}: <b>${navStr}</b> (${retStr})`);
          }
          if (pt.llm_buyable > 0 || pt.llm_unbuyable > 0) {
            lines.push(
              `<div style="color:${c.textMuted};margin-top:3px;font-size:10px">LLM 可买 ${pt.llm_buyable} · 不可买 ${pt.llm_unbuyable}</div>`
            );
          }
          return lines.join("<br/>");
        },
      },
      legend: {
        type: "scroll",
        top: 0,
        left: 0,
        right: 4,
        itemWidth: 14,
        itemHeight: 8,
        pageIconSize: 10,
        pageIconColor: c.textSecondary,
        pageIconInactiveColor: c.borderStrong,
        pageTextStyle: { color: c.textMuted, fontSize: 10 },
        textStyle: { color: c.textSecondary, fontSize: 10 },
        selected: hasRaw ? { "纯模型 Top-3 (原始)": false } : undefined,
      },
      grid: { left: 46, right: 12, top: 30, bottom: 22 },
      xAxis: {
        type: "category",
        data: dates,
        axisLine: { lineStyle: { color: c.border } },
        axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitLine: { lineStyle: { color: c.border, type: "dashed" } },
        axisLabel: {
          color: c.textMuted,
          fontSize: 10,
          fontFamily: "SF Mono, Menlo, monospace",
          formatter: (val: number) => val.toFixed(3),
        },
      },
      series,
    };
  }, [btPoints, settings.theme]);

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
    ? "只读 · 本地同步"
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
            {worker?.last_status === "disabled"
              ? `推荐由 Mac 生成，最近同步的推荐日为 ${recDates[0] || "暂无"}`
              : worker?.last_run_date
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
            {worker?.last_status === "disabled" ? "请在 Mac 运行推荐" : worker?.running ? "执行中..." : "手动触发盘后推荐"}
          </button>
        </div>
      </div>

      {showLog && (
        <div className="worker-log">
          {workerLog ||
            "暂无步骤执行日志（触发一次盘后 Worker 后将在此展示输出）"}
        </div>
      )}

      <TwoPaneSplit
        storageKey="alpha"
        defaultRatio={DEFAULT_PANEL_LAYOUTS.alpha}
        minLeft={280}
        minRight={340}
        className="alpha-layout"
        handleLabel="调整 AI 精选推荐与模型回测宽度"
        testIdPrefix="alpha"
        left={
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
                  role="button"
                  data-stock-code={r.stock_code} data-stock-name={r.stock_name}
                  {...rowAction(() => jumpToFocusStock(r.stock_code))}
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
        }
        right={
        <div className="alpha-right">
          <div className="panel">
            <div className="panel-head panel-head-wrap">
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
                        <tr key={`${p.trade_date}-${p.stock_code}`}
                          data-stock-code={p.stock_code} data-stock-name={p.stock_name}
                          {...rowAction(() => jumpToFocusStock(p.stock_code))}
                        >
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
                      <th className="num">开盘→收盘</th>
                      <th className="num">T+1 收盘</th>
                      <th className="num">可买 / 命中</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tracking!.details.map((d, idx) => (
                      <tr key={`${d.rec_date}-${d.stock_code}-${idx}`}
                        data-stock-code={d.stock_code} data-stock-name={d.stock_name}
                        {...rowAction(() => jumpToFocusStock(d.stock_code))}
                      >
                        <td className="mono muted">{d.rec_date}</td>
                        <td>
                          <strong>{d.stock_name}</strong>{" "}
                          <span className="mono muted">{d.stock_code}</span>
                        </td>
                        <td className={`num mono ${pctClass(d.open_close_return ?? null)}`}>
                          {d.is_buyable === 0 ? "一字不可买" : fmtPct(d.open_close_return ?? null)}
                        </td>
                        <td className={`num mono ${pctClass(d.close_return)}`}>
                          {fmtPct(d.close_return)}
                        </td>
                        <td className="num">
                          <span className={`badge ${d.is_buyable === 0 ? "warn" : d.is_hit === 1 ? "gold" : ""}`}>
                            {d.is_buyable === 0
                              ? "不可买"
                              : d.is_hit === 1
                              ? "命中"
                              : d.is_hit === 0
                              ? "未封"
                              : "待追踪"}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          <div className="panel" data-testid="backtest-panel">
            <div className="panel-head panel-head-wrap">
              <h2 className="panel-title">组合净值与双基准对照（T+1 开盘可买）</h2>
              <div className="seg-group" role="tablist" aria-label="回测交易成本口径">
                <button
                  type="button"
                  role="tab"
                  aria-selected={costBps === 0}
                  data-testid="bt-cost-0"
                  className={`seg-btn ${costBps === 0 ? "active" : ""}`}
                  onClick={() => setCostBps(0)}
                >
                  0% 无成本
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={costBps === 15}
                  data-testid="bt-cost-15"
                  className={`seg-btn ${costBps === 15 ? "active" : ""}`}
                  onClick={() => setCostBps(15)}
                >
                  0.15% 含费率
                </button>
              </div>
            </div>
            <div className="panel-body bt-panel-body">
              <div className="bt-kpi-strip mono" data-testid="bt-kpi-strip">
                <div className="bt-kpi-item">
                  <span className="bt-kpi-label">LLM 累计收益</span>
                  <span className={`bt-kpi-value ${pctClass(llmMetrics?.cumulative_return_pct ?? null)}`}>
                    {llmMetrics && llmMetrics.trading_days > 0
                      ? fmtSignedPct(llmMetrics.cumulative_return_pct)
                      : "—"}
                  </span>
                  <span className="bt-kpi-sub">
                    {llmMetrics
                      ? `净值 ${llmMetrics.final_nav.toFixed(3)} · ${llmMetrics.trading_days}日`
                      : "待回测"}
                  </span>
                </div>
                <div className="bt-kpi-item">
                  <span className="bt-kpi-label">最大回撤</span>
                  <span className={`bt-kpi-value ${pctClass(llmMetrics?.max_drawdown_pct ?? null)}`}>
                    {llmMetrics && llmMetrics.trading_days > 0
                      ? fmtSignedPct(llmMetrics.max_drawdown_pct)
                      : "—"}
                  </span>
                  <span className="bt-kpi-sub">
                    {modelFilteredMetrics && modelFilteredMetrics.trading_days > 0
                      ? `模型 ${fmtSignedPct(modelFilteredMetrics.max_drawdown_pct)}`
                      : "峰值回撤"}
                  </span>
                </div>
                <div className="bt-kpi-item">
                  <span className="bt-kpi-label">胜率 / 盈亏比</span>
                  <span className="bt-kpi-value">
                    {fmtRatePct(llmMetrics?.win_rate)} / {fmtRatio(llmMetrics?.profit_loss_ratio)}
                  </span>
                  <span className="bt-kpi-sub">
                    连板命中 {fmtRatePct(llmMetrics?.hit_rate)}
                  </span>
                </div>
                <div className="bt-kpi-item">
                  <span className="bt-kpi-label">vs 纯模型 Top-3</span>
                  <span className={`bt-kpi-value ${pctClass(abFiltered?.cumulative_return_diff_pct ?? null)}`}>
                    {abFiltered && abFiltered.overlap_days > 0
                      ? fmtSignedPct(abFiltered.cumulative_return_diff_pct)
                      : "—"}
                  </span>
                  <span className="bt-kpi-sub">
                    {abFiltered && abFiltered.overlap_days > 0
                      ? `重叠 ${abFiltered.overlap_days}日 · 原始 ${fmtSignedPct(abRaw?.cumulative_return_diff_pct)}`
                      : "可买过滤对照"}
                  </span>
                </div>
                <div className="bt-kpi-item">
                  <span className="bt-kpi-label">vs 涨停池 / 沪深300</span>
                  <span className={`bt-kpi-value ${pctClass(llmMetrics?.excess_vs_limit_up_pct ?? null)}`}>
                    {fmtSignedPct(llmMetrics?.excess_vs_limit_up_pct, 1)} / {fmtSignedPct(llmMetrics?.excess_vs_csi300_pct, 1)}
                  </span>
                  <span className="bt-kpi-sub">
                    费率 {costBps === 0 ? "0%" : "0.15%"} · 仅计可买
                  </span>
                </div>
              </div>
              <div className="bt-chart-wrap" data-testid="bt-chart-body">
                {btPoints.length >= 2 ? (
                  <EChart option={navOption} themeKey={settings.theme} style={{ height: "100%", minHeight: 145 }} />
                ) : (
                  <div className="empty-state" style={{ height: "100%", justifyContent: "center" }}>
                    <span>
                      当前组合回测有效交易日 {backtest?.total_days ?? 0} 天（已跟踪样本 {tracking?.evaluated ?? 0} 条）
                    </span>
                    <span style={{ fontSize: 10.5 }}>
                      累积 ≥2 个交易日并运行组合回测后自动绘制 LLM / 纯模型 Top-3 / 涨停池 / 沪深 300 四曲线对照
                    </span>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
        }
      />
    </>
  );
}
