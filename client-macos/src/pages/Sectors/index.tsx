import { useEffect, useMemo, useState } from "react";
import { Star } from "lucide-react";
import { useHub } from "../../context/HubContext";
import type { SectorInfo, SectorKind, StockQuote } from "../../types/api";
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
  const [selectedCode, setSelectedCode] = useState<string>("");
  const [constituents, setConstituents] = useState<StockQuote[]>([]);
  const [loadingConst, setLoadingConst] = useState(false);
  const [rotationDays, setRotationDays] = useState<RotationDay[]>([]);

  // Fetch sectors for active kind/date
  useEffect(() => {
    let cancelled = false;
    api
      .getSectors(kind, 60, selectedDate || undefined)
      .then((res) => {
        if (!cancelled) setFetchedSectors(res.items ?? []);
      })
      .catch(() => {
        if (!cancelled) setFetchedSectors([]);
      });
    return () => {
      cancelled = true;
    };
  }, [api, kind, selectedDate]);

  // Real 5-day rotation matrix loaded from cold SQLite archived dates (zero fake data)
  useEffect(() => {
    let cancelled = false;
    api
      .getSentimentHistory(10)
      .then(async (hist) => {
        const recentDates = (hist.points ?? [])
          .map((p) => p.trade_date)
          .filter(Boolean)
          .slice(-5);
        if (recentDates.length < 2) {
          if (!cancelled) setRotationDays([]);
          return;
        }
        const results = await Promise.all(
          recentDates.map(async (d) => {
            try {
              const r = await api.getSectors(kind, 30, d);
              const m = new Map<string, number>();
              (r.items ?? []).forEach((item) => m.set(item.name, item.pct_change));
              return { date: d, map: m };
            } catch {
              return { date: d, map: new Map<string, number>() };
            }
          })
        );
        if (!cancelled) {
          setRotationDays(results.filter((r) => r.map.size > 0));
        }
      })
      .catch(() => {
        if (!cancelled) setRotationDays([]);
      });
    return () => {
      cancelled = true;
    };
  }, [api, kind]);

  const sectors = useMemo(() => {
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
  }, [selectedDate, kind, liveConceptSectors, liveIndustrySectors, fetchedSectors]);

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

  // Fetch constituents when selected sector changes
  useEffect(() => {
    if (!selectedCode) {
      setConstituents([]);
      return;
    }
    let cancelled = false;
    setLoadingConst(true);
    api
      .getSectorStocks(selectedCode)
      .then((res) => {
        if (!cancelled) {
          const sorted = [...(res.quotes ?? [])].sort((a, b) => b.pct_change - a.pct_change);
          setConstituents(sorted);
        }
      })
      .catch(() => {
        if (!cancelled) setConstituents([]);
      })
      .finally(() => {
        if (!cancelled) setLoadingConst(false);
      });
    return () => {
      cancelled = true;
    };
  }, [api, selectedCode]);

  const toggleSort = (k: SectorSortKey) => {
    if (sortKey === k) setSortDir((d) => (d === -1 ? 1 : -1));
    else {
      setSortKey(k);
      setSortDir(-1);
    }
  };

  const maxFlow = useMemo(
    () => Math.max(...sectors.map((s) => Math.abs(s.main_net_inflow)), 1),
    [sectors]
  );

  const selectedSector = filtered.find((s) => s.code === selectedCode);
  const top5Names = useMemo(() => filtered.slice(0, 5).map((s) => s.name), [filtered]);
  const wlSet = useMemo(() => new Set(watchlist), [watchlist]);

  return (
    <div className="sectors-layout">
      {/* Left: Sector Capital Flow Table */}
      <div className="panel">
        <div className="panel-head">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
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
            style={{ width: 150, height: 25 }}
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
                  <th className="num sortable" onClick={() => toggleSort("pct_change")}>涨幅</th>
                  <th className="num sortable" onClick={() => toggleSort("main_net_inflow")}>主力净流入</th>
                  <th className="num sortable" onClick={() => toggleSort("super_large_inflow")}>超大单</th>
                  <th className="num sortable" onClick={() => toggleSort("limit_up_count")}>涨停</th>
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
                      onClick={() => setSelectedCode(s.code)}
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

      {/* Right: 5-Day Rotation Matrix + Live Constituents */}
      <div className="sectors-right">
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">近 5 日主线轮动热力矩阵</h2>
            <span className="badge mono">
              {rotationDays.length >= 2 ? `${rotationDays.length} 个归档交易日` : "需累积归档"}
            </span>
          </div>
          <div className="panel-body">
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
            <span className="badge gold">星标加入 L3 自选</span>
          </div>
          <div className="panel-body flush table-scroll">
            {constituents.length === 0 ? (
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
                  {constituents.map((q) => {
                    const starred = wlSet.has(q.code);
                    return (
                      <tr key={q.code} onClick={() => jumpToFocusStock(q.code)}>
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
    </div>
  );
}
