import { rowAction, sortHeader } from "../../components/rowAction";
import { useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import { Info } from "lucide-react";
import { EChart, getThemeColors } from "../../components/EChart";
import { TwoPaneSplit } from "../../components/SplitPane";
import { useHub } from "../../context/HubContext";
import { DEFAULT_PANEL_LAYOUTS } from "../../services/layout";
import type { LimitPoolItem, PoolType } from "../../types/api";
import {
  fmtPct,
  fmtPrice,
  fmtRatioPct,
  fmtYi,
  fmtYuan,
  formatBoardTime,
  pctClass,
  SENTIMENT_FORMULA_TIP,
  sentimentCycleLabel,
} from "../../utils/format";

type PoolSortKey =
  | "price"
  | "pct_change"
  | "board_height"
  | "seal_amount_yuan"
  | "open_count"
  | "turnover_rate";

const POOL_TABS: Array<{ id: PoolType; label: string }> = [
  { id: "limit_up", label: "涨停池" },
  { id: "broken", label: "炸板池" },
  { id: "limit_down", label: "跌停池" },
  { id: "prev_limit_up", label: "昨涨停表现" },
];

export function MarketOverviewPage() {
  const { api, tokenLoaded, overview, selectedDate, isReplayMode, settings, jumpToFocusStock, health } = useHub();

  const [limitUpPool, setLimitUpPool] = useState<LimitPoolItem[]>([]);
  const [activePoolTab, setActivePoolTab] = useState<PoolType>("limit_up");
  const [poolItems, setPoolItems] = useState<LimitPoolItem[]>([]);
  const [loadingPool, setLoadingPool] = useState(false);
  const [sortKey, setSortKey] = useState<PoolSortKey>("board_height");
  const [sortDir, setSortDir] = useState<1 | -1>(-1);

  const reqDate = selectedDate || undefined;
  // Replay mode must never depend on live hot overview counts to trigger refetch loops.
  const poolRefreshKey = isReplayMode
    ? ""
    : `${overview?.limit_up_count ?? 0}:${overview?.broken_count ?? 0}`;
  const limitUpSeqRef = useRef(0);
  const poolSeqRef = useRef(0);

  // Fetch limit-up pool for Board Ladder
  useEffect(() => {
    if (!tokenLoaded) return;
    const seq = ++limitUpSeqRef.current;
    const controller = new AbortController();
    setLimitUpPool([]);
    api
      .getPool("limit_up", reqDate, controller.signal)
      .then((res) => {
        if (controller.signal.aborted || seq !== limitUpSeqRef.current) return;
        setLimitUpPool(res.items ?? []);
      })
      .catch(() => {
        if (controller.signal.aborted || seq !== limitUpSeqRef.current) return;
        setLimitUpPool([]);
      });
    return () => {
      controller.abort();
    };
  }, [api, tokenLoaded, reqDate, poolRefreshKey]);

  // Fetch active pool tab
  useEffect(() => {
    if (!tokenLoaded) return;
    const seq = ++poolSeqRef.current;
    const controller = new AbortController();
    setPoolItems([]);
    setLoadingPool(true);
    api
      .getPool(activePoolTab, reqDate, controller.signal)
      .then((res) => {
        if (controller.signal.aborted || seq !== poolSeqRef.current) return;
        setPoolItems(res.items ?? []);
      })
      .catch(() => {
        if (controller.signal.aborted || seq !== poolSeqRef.current) return;
        setPoolItems([]);
      })
      .finally(() => {
        if (controller.signal.aborted || seq !== poolSeqRef.current) return;
        setLoadingPool(false);
      });
    return () => {
      controller.abort();
    };
  }, [api, tokenLoaded, activePoolTab, reqDate, poolRefreshKey]);

  // Distribution histogram ECharts option
  const distOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    const dist = overview?.distribution ?? [];
    return {
      animationDuration: 220,
      grid: { left: 36, right: 12, top: 24, bottom: 26 },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11.5 },
      },
      xAxis: {
        type: "category",
        data: dist.map((d) => d.label),
        axisLine: { lineStyle: { color: c.border } },
        axisTick: { show: false },
        axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: c.border, type: "dashed" } },
        axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
      },
      series: [
        {
          type: "bar",
          barMaxWidth: 26,
          data: dist.map((d) => {
            let color = c.textMuted;
            if (d.label === "涨停") color = c.gold;
            else if (d.label === "跌停" || d.label.includes("-")) color = c.down;
            else if (d.label.includes(">") || d.label.includes("~")) color = c.up;
            return {
              value: d.count,
              itemStyle: { color, borderRadius: [2, 2, 0, 0] },
            };
          }),
          label: {
            show: true,
            position: "top",
            color: c.textMuted,
            fontSize: 10,
            fontFamily: "SF Mono, Menlo, monospace",
          },
        },
      ],
    };
  }, [overview?.distribution, settings.theme]);

  // Board Height Ladder grouped by board_height descending
  const ladderTiers = useMemo(() => {
    const map = new Map<number, LimitPoolItem[]>();
    for (const item of limitUpPool) {
      const h = item.board_height > 0 ? item.board_height : 1;
      const arr = map.get(h) ?? [];
      arr.push(item);
      map.set(h, arr);
    }
    return Array.from(map.entries())
      .sort((a, b) => b[0] - a[0])
      .map(([height, items]) => ({
        height,
        items: [...items].sort((a, b) => b.seal_amount_yuan - a.seal_amount_yuan),
      }));
  }, [limitUpPool]);

  const sortedPool = useMemo(() => {
    return [...poolItems].sort((a, b) => ((a[sortKey] ?? 0) - (b[sortKey] ?? 0)) * sortDir);
  }, [poolItems, sortKey, sortDir]);

  const toggleSort = (key: PoolSortKey) => {
    if (sortKey === key) setSortDir((d) => (d === -1 ? 1 : -1));
    else {
      setSortKey(key);
      setSortDir(-1);
    }
  };
  const header = sortHeader(sortKey, sortDir, toggleSort);

  const totalStocks = overview?.total_stocks ?? 0;
  const sentimentScore = overview?.sentiment_score;
  const hasSentimentScore =
    overview !== null &&
    sentimentScore !== null &&
    sentimentScore !== undefined &&
    !Number.isNaN(sentimentScore);
  const sentimentStage = overview
    ? sentimentCycleLabel(overview.sentiment_score, overview.sentiment_stage_label)
    : "—";
  const upPct = totalStocks > 0 ? ((overview!.up_count / totalStocks) * 100).toFixed(1) : "0";
  const flatPct = totalStocks > 0 ? ((overview!.flat_count / totalStocks) * 100).toFixed(1) : "0";
  const downPct =
    totalStocks > 0
      ? Math.max(0, 100 - parseFloat(upPct) - parseFloat(flatPct)).toFixed(1)
      : "0";

  return (
    <>
      {isReplayMode && (
        <div className="status-banner gold-banner">
          <span>
            历史复盘模式 · 当前展示 <strong className="mono">{selectedDate}</strong> 冷库归档切片；实时行情、五档与涨跌分布缺失将明确标注，不触发采集或写入
          </span>
          <span className="badge gold mono">REPLAY</span>
        </div>
      )}

      {/* Six Core A-Share Indices Strip (C-3) */}
      {(overview?.indices?.length ?? 0) > 0 && (
        <div className="indices-strip">
          {overview!.indices.slice(0, 6).map((idx) => (
            <div className="index-card" key={idx.symbol || idx.code}>
              <div className="index-card-top">
                <span style={{ fontWeight: 500 }}>{idx.name}</span>
                <span className="mono muted" style={{ fontSize: 10 }}>
                  {fmtYuan(idx.amount_yuan)}
                </span>
              </div>
              <div className="index-card-mid mono">
                <span className={`index-price ${pctClass(idx.pct_change)}`}>
                  {idx.price > 0
                    ? idx.price.toLocaleString("en-US", {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })
                    : "—"}
                </span>
                <span className={pctClass(idx.pct_change)} style={{ fontSize: 11.5, fontWeight: 500 }}>
                  {fmtPct(idx.pct_change)}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Top 4 KPI Cards */}
      <div className="kpi-strip">
        <div className="kpi-box gold-accent" title={SENTIMENT_FORMULA_TIP}>
          <div className="kpi-top">
            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              综合情绪指数 <Info size={11} className="muted" />
            </span>
            <span className="badge gold" data-testid="sentiment-stage-label">
              {sentimentStage}
            </span>
          </div>
          <div className="kpi-main mono gold" data-testid="sentiment-score">
            {hasSentimentScore ? sentimentScore.toFixed(1) : "—"}
          </div>
          <div className="kpi-meta">
            <span title={overview?.formula_version}>四因子 · 0–100</span>
            <span className="mono">{overview?.trade_date || health?.trade_date || "—"}</span>
          </div>
          {overview && !hasSentimentScore && (
            <div
              className="kpi-meta warn"
              data-testid="sentiment-missing-notice"
              style={{ marginTop: 4, fontSize: 10.5 }}
            >
              <span>
                {overview.sentiment_missing_reasons && overview.sentiment_missing_reasons.length > 0
                  ? `缺失分项：${overview.sentiment_missing_reasons.join("、")}`
                  : "缺少关键分项，暂无数据"}
              </span>
            </div>
          )}
          {overview?.sentiment_missing_reasons && overview.sentiment_missing_reasons.length > 0 && hasSentimentScore && (
            <div className="kpi-meta warn" style={{ marginTop: 4, fontSize: 10.5 }}>
              <span>缺失说明：{overview.sentiment_missing_reasons.join("、")}</span>
            </div>
          )}
        </div>

        <div className="kpi-box">
          <div className="kpi-top">
            <span>全市场涨跌分布</span>
            <span className="mono muted">{totalStocks > 0 ? `${totalStocks} 只` : "待采集"}</span>
          </div>
          <div className="kpi-main mono">
            <span className="up">{overview?.up_count ?? 0}</span>{" "}
            <span className="muted" style={{ fontSize: 13 }}>/</span>{" "}
            <span className="down">{overview?.down_count ?? 0}</span>
          </div>
          <div className="breadth-bar">
            <div style={{ width: `${upPct}%`, background: "var(--sa-up)" }} />
            <div style={{ width: `${flatPct}%`, background: "var(--sa-text-muted)" }} />
            <div style={{ width: `${downPct}%`, background: "var(--sa-down)" }} />
          </div>
        </div>

        <div className="kpi-box">
          <div className="kpi-top">
            <span>真实涨停 / 炸板</span>
            <span className="warn mono">
              炸板率 {overview ? fmtRatioPct(overview.blink_rate) : "—"}
            </span>
          </div>
          <div className="kpi-main mono">
            <span className="up">{overview?.limit_up_count ?? 0}</span>{" "}
            <span className="muted" style={{ fontSize: 13 }}>/</span>{" "}
            <span className="warn">{overview?.broken_count ?? 0}</span>
          </div>
          <div className="kpi-meta">
            <span>真实跌停 {overview?.limit_down_count ?? 0} 家</span>
            <span className="mono muted">板块精准阈值</span>
          </div>
        </div>

        <div className="kpi-box">
          <div className="kpi-top">
            <span>连板高度 · 昨涨停溢价</span>
            <span className="badge gold mono">
              {overview && overview.max_board_height > 0 ? `${overview.max_board_height} 板` : "—"}
            </span>
          </div>
          <div className={`kpi-main mono ${pctClass(overview?.prev_zt_avg_pct)}`}>
            {overview ? fmtPct(overview.prev_zt_avg_pct) : "—"}
          </div>
          <div className="kpi-meta">
            <span>两市成交额</span>
            <span className="mono">{fmtYi(overview?.total_amount_yi)}</span>
          </div>
        </div>
      </div>

      {/* Middle Split: Distribution Histogram + Board Height Ladder */}
      <TwoPaneSplit
        storageKey="marketMid"
        defaultRatio={DEFAULT_PANEL_LAYOUTS.marketMid}
        minLeft={290}
        minRight={280}
        className="market-mid"
        handleLabel="调整涨跌分布图与连板梯队宽度"
        testIdPrefix="market-mid"
        left={
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">全市场涨跌分布直方图</h2>
            <span className="badge mono">{isReplayMode ? "历史归档" : "L1 实时快照"}</span>
          </div>
          <div className="panel-body">
            {(overview?.distribution?.length ?? 0) > 0 && totalStocks > 0 ? (
              <EChart option={distOption} themeKey={settings.theme} style={{ minHeight: 195 }} />
            ) : (
              <div className="empty-state" style={{ height: 195, justifyContent: "center" }}>
                <span>
                  {isReplayMode
                    ? `历史复盘日 ${selectedDate} 暂无全市场涨跌分布归档`
                    : "暂无全市场 L1 快照分布"}
                </span>
                <span>
                  {isReplayMode
                    ? "复盘仅读取冷库切片，不回落实时热态、不触发采集刷新"
                    : "点击顶栏健康灯中的「立即采集刷新」或等待开盘自动采集"}
                </span>
              </div>
            )}
          </div>
        </div>
        }
        right={
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">连板梯队全景</h2>
            <span className="badge gold">点击标的直达 L3 盘口</span>
          </div>
          <div className="panel-body flush table-scroll">
            {ladderTiers.length === 0 ? (
              <div className="empty-state">
                <span>暂无涨停连板梯队数据</span>
                <span>当前日期 ({selectedDate || health?.trade_date || "—"}) 涨停池为空</span>
              </div>
            ) : (
              ladderTiers.map(({ height, items }) => (
                <div className="ladder-row" key={height}>
                  <span className={`ladder-tier mono ${height >= 4 ? "high" : ""}`}>
                    {height === 1 ? "首板" : `${height} 板`}
                  </span>
                  <div className="ladder-chips">
                    {items.slice(0, height === 1 ? 12 : 20).map((s) => (
                      <button
                        key={s.code}
                        type="button"
                        className="stock-chip"
                        data-stock-code={s.code} data-stock-name={s.name}
                        onClick={() => jumpToFocusStock(s.code)}
                        title={`${s.name} (${s.code}) · ${s.industry || "—"}`}
                      >
                        <strong>{s.name}</strong>
                        <small className="mono">
                          {formatBoardTime(s.first_board_time).slice(0, 5)}
                          {s.seal_amount_yuan > 0 ? ` · ${fmtYuan(s.seal_amount_yuan)}` : ""}
                        </small>
                      </button>
                    ))}
                    {height === 1 && items.length > 12 && (
                      <span className="badge muted mono">+{items.length - 12} 只</span>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
        }
      />

      {/* Bottom 4-Tab Authoritative Pools Table */}
      <div className="panel" style={{ flex: 1, minHeight: 220 }}>
        <div className="panel-head">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <h2 className="panel-title">权威特征股池</h2>
            <div className="seg-group">
              {POOL_TABS.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className={`seg-btn ${activePoolTab === t.id ? "active" : ""}`}
                  onClick={() => setActivePoolTab(t.id)}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>
          <span className="muted mono">
            {loadingPool ? "加载中..." : `共 ${sortedPool.length} 只`}
          </span>
        </div>

        <div className="panel-body flush table-scroll">
          {sortedPool.length === 0 ? (
            <div className="empty-state">
              <span>{loadingPool ? "正在拉取股池数据..." : "当前股池暂无记录"}</span>
            </div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>股票</th>
                  <th {...header("price", "现价")} />
                  <th {...header("pct_change", "涨跌幅")} />
                  <th {...header("board_height", "连板")} />
                  <th {...header("seal_amount_yuan", "封单金额")} />
                  <th className="num">首次封板</th>
                  <th {...header("open_count", "炸板次")} />
                  <th {...header("turnover_rate", "换手率")} />
                  <th>所属行业</th>
                </tr>
              </thead>
              <tbody>
                {sortedPool.map((r) => (
                  <tr key={`${r.pool_type}-${r.code}`}
                    data-stock-code={r.code} data-stock-name={r.name}
                    {...rowAction(() => jumpToFocusStock(r.code))}
                  >
                    <td>
                      <strong>{r.name}</strong>{" "}
                      <span className="mono muted">{r.code}</span>
                    </td>
                    <td className="num mono">{fmtPrice(r.price)}</td>
                    <td className={`num mono ${pctClass(r.pct_change)}`}>{fmtPct(r.pct_change)}</td>
                    <td className={`num mono ${r.board_height >= 4 ? "gold" : ""}`}>
                      {r.board_height > 0 ? `${r.board_height}板` : "—"}
                    </td>
                    <td className={`num mono ${r.seal_amount_yuan > 0 ? "gold" : "muted"}`}>
                      {fmtYuan(r.seal_amount_yuan)}
                    </td>
                    <td className="num mono secondary">{formatBoardTime(r.first_board_time)}</td>
                    <td className={`num mono ${r.open_count > 0 ? "warn" : "muted"}`}>
                      {r.open_count}
                    </td>
                    <td className="num mono secondary">
                      {r.turnover_rate > 0 ? `${r.turnover_rate.toFixed(1)}%` : "—"}
                    </td>
                    <td>
                      <span className="badge">{r.industry || "—"}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
