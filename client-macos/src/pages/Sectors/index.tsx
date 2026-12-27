import { rowAction, sortHeader } from "../../components/rowAction";
import { useEffect, useMemo, useRef, useState } from "react";
import { Star } from "lucide-react";
import { SectorsDesk } from "../../components/InsightDesk";
import { TwoPaneSplit } from "../../components/SplitPane";
import { useHub } from "../../context/HubContext";
import { ApiError } from "../../services/api";
import { DEFAULT_PANEL_LAYOUTS } from "../../services/layout";
import type { DailyBar, SectorInfo, SectorKind, StockQuote } from "../../types/api";
import { fmtPct, fmtPrice, fmtYuan, pctClass } from "../../utils/format";

type SectorSortKey = "pct_change" | "main_net_inflow" | "super_large_inflow" | "limit_up_count";

interface RotationDay {
  date: string;
  map: Map<string, number>;
}

export function SectorsPage() {
  const {
    api,
    selectedDate,
    isReplayMode,
    sectorTab,
    setSectorTab,
    health,
    wsStatus,
    liveConceptSectors,
    liveIndustrySectors,
    watchlist,
    toggleWatchlist,
    jumpToFocusStock,
  } = useHub();

  const [kind, setKind] = useState<SectorKind>("concept");
  const [search, setSearch] = useState("");
  const [sortKey, setSortKey] = useState<SectorSortKey>("main_net_inflow");
  const [sortDir, setSortDir] = useState<1 | -1>(-1);
  const [fetchedSectors, setFetchedSectors] = useState<SectorInfo[]>([]);
  const [sectorsBoundKey, setSectorsBoundKey] = useState<string>("");
  const [selectedCode, setSelectedCode] = useState<string>("");
  const [constituents, setConstituents] = useState<StockQuote[]>([]);
  const [constituentBars, setConstituentBars] = useState<DailyBar[]>([]);
  const [constituentMissing, setConstituentMissing] = useState<string[]>([]);
  const [constituentsBoundKey, setConstituentsBoundKey] = useState<string>("");
  const [loadingConst, setLoadingConst] = useState(false);
  const [rotationDays, setRotationDays] = useState<RotationDay[]>([]);
  const sectorsSeqRef = useRef(0);
  const rotationSeqRef = useRef(0);
  const constSeqRef = useRef(0);
  const activeSectorCodeRef = useRef(selectedCode);
  activeSectorCodeRef.current = selectedCode;
  const activeDateRef = useRef(selectedDate);
  activeDateRef.current = selectedDate;
  const inReplay = isReplayMode || Boolean(selectedDate);
  const sectorsKey = `${kind}|${selectedDate || ""}`;
  const constituentsKey = `${selectedCode}|${selectedDate || ""}|${inReplay ? "replay" : "live"}`;

  // Fetch sectors for active kind/date with seq + AbortController guard
  useEffect(() => {
    const seq = ++sectorsSeqRef.current;
    const controller = new AbortController();
    setSectorsBoundKey(sectorsKey);
    setFetchedSectors([]);
    api
      .getSectors(kind, 60, selectedDate || undefined, controller.signal)
      .then((res) => {
        if (controller.signal.aborted || seq !== sectorsSeqRef.current) return;
        if (selectedDate) {
          if (res.mode && res.mode !== "replay") {
            setFetchedSectors([]);
            return;
          }
          if (res.trade_date && res.trade_date !== selectedDate) {
            setFetchedSectors([]);
            return;
          }
        }
        setFetchedSectors(res.items ?? []);
      })
      .catch((err) => {
        if (controller.signal.aborted || seq !== sectorsSeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        setFetchedSectors([]);
      });
    return () => {
      controller.abort();
    };
  }, [api, kind, selectedDate, sectorsKey]);

  // Real 5-day rotation matrix loaded from cold SQLite archived dates (zero fake data)
  useEffect(() => {
    const seq = ++rotationSeqRef.current;
    const controller = new AbortController();
    setRotationDays([]);
    api
      .getSentimentHistory(10, {
        endDate: selectedDate || undefined,
        signal: controller.signal,
      })
      .then(async (hist) => {
        if (controller.signal.aborted || seq !== rotationSeqRef.current) return;
        const recentDates = (hist.points ?? [])
          .map((p) => p.trade_date)
          .filter(Boolean)
          .slice(-5);
        if (recentDates.length < 2) {
          return;
        }
        const results = await Promise.all(
          recentDates.map(async (d) => {
            try {
              const r = await api.getSectors(kind, 30, d, controller.signal);
              const m = new Map<string, number>();
              (r.items ?? []).forEach((item) => m.set(item.name, item.pct_change));
              return { date: d, map: m };
            } catch {
              return { date: d, map: new Map<string, number>() };
            }
          })
        );
        if (controller.signal.aborted || seq !== rotationSeqRef.current) return;
        setRotationDays(results.filter((r) => r.map.size > 0));
      })
      .catch((err) => {
        if (controller.signal.aborted || seq !== rotationSeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        setRotationDays([]);
      });
    return () => {
      controller.abort();
    };
  }, [api, kind, selectedDate]);

  const sectors = useMemo(() => {
    if (sectorsBoundKey !== sectorsKey) return [];
    // Replay mode must never merge or fall back to live WebSocket sector slots.
    if (inReplay) return fetchedSectors;
    if (!selectedDate) {
      const live = kind === "concept" ? liveConceptSectors : liveIndustrySectors;
      if (live.length > 0 && fetchedSectors.length === 0) return live;
      if (live.length > 0) {
        // Merge live WS top-30 updates into full list
        const liveByCode = new Map(live.map((s) => [s.code, s]));
        return fetchedSectors.map((s) => liveByCode.get(s.code) ?? s);
      }
    }
    return fetchedSectors;
  }, [
    selectedDate,
    inReplay,
    kind,
    liveConceptSectors,
    liveIndustrySectors,
    fetchedSectors,
    sectorsBoundKey,
    sectorsKey,
  ]);

  const filtered = useMemo(() => {
    const q = search.trim();
    const list = q ? sectors.filter((s) => s.name.includes(q) || s.leader_name.includes(q)) : sectors;
    return [...list].sort((a, b) => ((a[sortKey] ?? 0) - (b[sortKey] ?? 0)) * sortDir);
  }, [sectors, search, sortKey, sortDir]);

  // Keep a valid selected sector
  useEffect(() => {
    if (filtered.length > 0 && !filtered.some((s) => s.code === selectedCode)) {
      setSelectedCode(filtered[0].code);
    }
  }, [filtered, selectedCode]);

  // Fetch constituents when selected sector/date/kind changes with seq + AbortController guard
  useEffect(() => {
    const seq = ++constSeqRef.current;
    const controller = new AbortController();
    setConstituents([]);
    setConstituentBars([]);
    setConstituentMissing([]);
    setConstituentsBoundKey(constituentsKey);
    if (!selectedCode) {
      setLoadingConst(false);
      return;
    }
    const reqReplay = inReplay;
    setLoadingConst(true);
    api
      .getSectorStocks(selectedCode, {
        date: selectedDate || undefined,
        readonly: reqReplay || undefined,
        signal: controller.signal,
      })
      .then((res) => {
        if (controller.signal.aborted || seq !== constSeqRef.current) return;
        if (selectedCode !== activeSectorCodeRef.current) return;
        if ((selectedDate || "") !== activeDateRef.current) return;
        const respReplay = reqReplay || res.mode === "replay";
        if (respReplay) {
          if (res.mode && res.mode !== "replay") {
            setConstituents([]);
            setConstituentBars([]);
            return;
          }
          if (res.trade_date && res.trade_date !== selectedDate) {
            setConstituents([]);
            setConstituentBars([]);
            return;
          }
          // Historical mode never displays live constituents quotes.
          setConstituents([]);
          setConstituentBars(res.daily_bars ?? []);
          setConstituentMissing(res.missing_fields ?? []);
        } else {
          setConstituents(
            [...(res.quotes ?? [])].sort((a, b) => b.pct_change - a.pct_change)
          );
          setConstituentBars(res.daily_bars ?? []);
          setConstituentMissing(res.missing_fields ?? []);
        }
      })
      .catch((err) => {
        if (controller.signal.aborted || seq !== constSeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        setConstituents([]);
        setConstituentBars([]);
        setConstituentMissing([]);
      })
      .finally(() => {
        if (controller.signal.aborted || seq !== constSeqRef.current) return;
        setLoadingConst(false);
      });
    return () => {
      controller.abort();
    };
  }, [api, selectedCode, selectedDate, inReplay, constituentsKey]);

  const toggleSort = (k: SectorSortKey) => {
    if (sortKey === k) setSortDir((d) => (d === -1 ? 1 : -1));
    else {
      setSortKey(k);
      setSortDir(-1);
    }
  };
  const header = sortHeader(sortKey, sortDir, toggleSort);

  const maxFlow = useMemo(
    () => Math.max(...sectors.map((s) => Math.abs(s.main_net_inflow)), 1),
    [sectors]
  );

  const selectedSector = filtered.find((s) => s.code === selectedCode);
  const activeConstituents =
    constituentsBoundKey === constituentsKey ? constituents : [];
  const activeConstituentBars =
    constituentsBoundKey === constituentsKey ? constituentBars : [];
  const activeConstituentMissing =
    constituentsBoundKey === constituentsKey ? constituentMissing : [];
  const top5Names = useMemo(() => filtered.slice(0, 5).map((s) => s.name), [filtered]);
  const wlSet = useMemo(() => new Set(watchlist), [watchlist]);

  return (
    <div className="workbench-shell" data-testid="sectors-workbench">
      <div className="workbench-bar">
        <div className="seg-group" role="tablist" aria-label="板块视角">
          <button
            type="button"
            role="tab"
            aria-selected={sectorTab === "linkage"}
            className={`seg-btn ${sectorTab === "linkage" ? "active" : ""}`}
            onClick={() => setSectorTab("linkage")}
          >
            板块联动
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={sectorTab === "flow"}
            className={`seg-btn ${sectorTab === "flow" ? "active" : ""}`}
            onClick={() => setSectorTab("flow")}
          >
            主力资金流
          </button>
        </div>
        <span className="muted mono" style={{ fontSize: 11 }}>
          {sectorTab === "linkage"
            ? `同花顺 617 板块 · ${selectedDate || health?.trade_date || ""} · ${selectedDate ? "历史复盘" : wsStatus === "connected" ? "自动更新" : "离线"}`
            : `东方财富板块资金与 5 日轮动 · ${selectedDate || health?.trade_date || ""}`}
        </span>
      </div>

      {sectorTab === "linkage" ? (
        <SectorsDesk />
      ) : (
        <TwoPaneSplit
          storageKey="sectors"
          defaultRatio={DEFAULT_PANEL_LAYOUTS.sectors}
          minLeft={340}
          minRight={300}
          className="sectors-layout"
          handleLabel="调整板块排行与成分股栏宽度"
          testIdPrefix="sectors"
          left={
          <div className="panel">
            <div className="panel-head panel-head-wrap">
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", minWidth: 0 }}>
                <h2 className="panel-title">板块主力资金流排行</h2>
                <div className="seg-group">
              <button
                type="button"
                className={`seg-btn ${kind === "concept" ? "active" : ""}`}
                onClick={() => setKind("concept")}
              >
                概念题材 1:N
              </button>
              <button
                type="button"
                className={`seg-btn ${kind === "industry" ? "active" : ""}`}
                onClick={() => setKind("industry")}
              >
                行业板块
              </button>
            </div>
          </div>
          <input
            className="input"
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="筛选板块或龙头..."
            style={{ flex: "0 1 150px", minWidth: 112, height: 25 }}
          />
        </div>

        <div className="panel-body flush table-scroll">
          {filtered.length === 0 ? (
            <div className="empty-state">
              <span>暂无板块资金数据</span>
              <span>请确认 Go 中台已执行 L2 采集或选择已有归档日期</span>
            </div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>板块名称</th>
                  <th {...header("pct_change", "涨幅")} />
                  <th {...header("main_net_inflow", "主力净流入")} />
                  <th {...header("super_large_inflow", "超大单")} />
                  <th {...header("limit_up_count", "涨停")} />
                  <th>领涨前排</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((s) => {
                  const w = Math.min(100, (Math.abs(s.main_net_inflow) / maxFlow) * 100);
                  const isPos = s.main_net_inflow >= 0;
                  return (
                    <tr
                      key={s.code}
                      className={s.code === selectedCode ? "selected" : ""}
                      {...rowAction(() => setSelectedCode(s.code), s.code === selectedCode)}
                    >
                      <td>
                        <strong>{s.name}</strong>
                      </td>
                      <td className={`num mono ${pctClass(s.pct_change)}`}>
                        {fmtPct(s.pct_change)}
                      </td>
                      <td className="num mono">
                        <div className="flow-cell">
                          <div className="flow-track">
                            <div
                              className="flow-fill"
                              style={{
                                width: `${w}%`,
                                background: isPos ? "var(--sa-up)" : "var(--sa-down)",
                              }}
                            />
                          </div>
                          <span className={pctClass(s.main_net_inflow)}>
                            {fmtYuan(s.main_net_inflow, true)}
                          </span>
                        </div>
                      </td>
                      <td className={`num mono ${pctClass(s.super_large_inflow)}`}>
                        {fmtYuan(s.super_large_inflow, true)}
                      </td>
                      <td className={`num mono ${s.limit_up_count >= 5 ? "gold" : ""}`}>
                        {s.limit_up_count}
                      </td>
                      <td>
                        {s.leader_name ? (
                          <>
                            {s.leader_name}{" "}
                            <span className={`mono ${pctClass(s.leader_pct)}`}>
                              {fmtPct(s.leader_pct)}
                            </span>
                          </>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>
      }
      right={
      <div className="sectors-right">
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">近 5 日主线轮动热力矩阵</h2>
            <span className="badge mono">
              {rotationDays.length >= 2 ? `${rotationDays.length} 个归档交易日` : "需累积归档"}
            </span>
          </div>
          <div className="panel-body" style={{ overflowX: "auto" }}>
            {rotationDays.length >= 2 && top5Names.length > 0 ? (
              <table className="heatmap-table">
                <thead>
                  <tr>
                    <th>前排板块</th>
                    {rotationDays.map((d) => (
                      <th className="mono" key={d.date}>
                        {d.date.slice(5)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {top5Names.map((name) => (
                    <tr key={name}>
                      <td className="hm-name">{name}</td>
                      {rotationDays.map((d) => {
                        const v = d.map.get(name);
                        if (v === undefined) {
                          return (
                            <td key={d.date}>
                              <div className="hm-cell muted">—</div>
                            </td>
                          );
                        }
                        const alpha = Math.min(0.42, 0.08 + Math.abs(v) * 0.07).toFixed(2);
                        const bg =
                          v >= 0
                            ? `rgba(229, 72, 77, ${alpha})`
                            : `rgba(46, 184, 138, ${alpha})`;
                        return (
                          <td key={d.date}>
                            <div className={`hm-cell ${pctClass(v)}`} style={{ background: bg }}>
                              {v > 0 ? "+" : ""}
                              {v.toFixed(1)}
                            </div>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="empty-state" style={{ padding: "14px 8px" }}>
                <span>冷库尚不足 2 个交易日的板块归档，待盘后归档累积后自动呈现真实 5 日轮动热力</span>
              </div>
            )}
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">
              {selectedSector ? `${selectedSector.name} · 成分股` : "成分股与涨停前排"}
            </h2>
            <span className="badge gold">{inReplay ? "历史归档只读" : "星标加入 L3 自选"}</span>
          </div>
          <div className="panel-body flush table-scroll">
            {inReplay ? (
              <div style={{ padding: 10 }}>
                <div
                  className="status-banner gold-banner"
                  data-testid="sector-quotes-unavailable"
                  style={{ marginBottom: 8 }}
                >
                  <span>
                    历史复盘模式不展示实时成分股报价；缺失盘中报价已明确标注，仅展示冷库归档日线。
                  </span>
                </div>
                {activeConstituentBars.length === 0 ? (
                  <div className="empty-state">
                    <span>
                      {loadingConst
                        ? "正在加载历史成分股归档..."
                        : "历史复盘暂无成分股实时报价与归档日线"}
                    </span>
                    <span>复盘模式绝不回落实时行情或触发上游成分股刷新与写库</span>
                    {activeConstituentMissing.length > 0 && (
                      <span className="mono muted">
                        missing_fields: {activeConstituentMissing.join(", ")}
                      </span>
                    )}
                  </div>
                ) : (
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>股票代码</th>
                        <th className="num">开盘</th>
                        <th className="num">最高</th>
                        <th className="num">最低</th>
                        <th className="num">收盘</th>
                        <th className="num">成交量(手)</th>
                        <th className="num">成交额</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeConstituentBars.map((b) => (
                        <tr key={b.code}
                          data-stock-code={b.code}
                          {...rowAction(() => jumpToFocusStock(b.code))}
                        >
                          <td>
                            <strong>{b.code}</strong>
                          </td>
                          <td className="num mono">{fmtPrice(b.open)}</td>
                          <td className="num mono up">{fmtPrice(b.high)}</td>
                          <td className="num mono down">{fmtPrice(b.low)}</td>
                          <td className="num mono">{fmtPrice(b.close)}</td>
                          <td className="num mono">{(b.volume_shares / 100).toLocaleString()}</td>
                          <td className="num mono">{fmtYuan(b.amount_yuan)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            ) : constituents.length === 0 ? (
              <div className="empty-state">
                <span>{loadingConst ? "正在拉取板块成分股..." : "点击左侧任意板块下钻成分股"}</span>
              </div>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th>股票</th>
                    <th className="num">现价</th>
                    <th className="num">涨幅</th>
                    <th className="num">主力净额</th>
                    <th className="num">换手</th>
                    <th className="num">自选</th>
                  </tr>
                </thead>
                <tbody>
                  {activeConstituents.map((q) => {
                    const starred = wlSet.has(q.code);
                    return (
                      <tr key={q.code}
                        data-stock-code={q.code} data-stock-name={q.name}
                        {...rowAction(() => jumpToFocusStock(q.code))}
                      >
                        <td>
                          <strong>{q.name || q.code}</strong>{" "}
                          <span className="mono muted">{q.code}</span>
                        </td>
                        <td className="num mono">{fmtPrice(q.price)}</td>
                        <td className={`num mono ${pctClass(q.pct_change)}`}>
                          {fmtPct(q.pct_change)}
                        </td>
                        <td className={`num mono ${pctClass(q.main_net_inflow)}`}>
                          {fmtYuan(q.main_net_inflow, true)}
                        </td>
                        <td className="num mono secondary">
                          {q.turnover_rate > 0 ? `${q.turnover_rate.toFixed(1)}%` : "—"}
                        </td>
                        <td className="num">
                          <button
                            type="button"
                            className={`star-btn ${starred ? "starred" : ""}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              void toggleWatchlist(q.code);
                            }}
                            title={starred ? "移出 L3 自选关注池" : "加入 L3 自选关注池"}
                          >
                            <Star size={13} fill={starred ? "currentColor" : "none"} />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>
      }
    />
      )}
    </div>
  );
}
