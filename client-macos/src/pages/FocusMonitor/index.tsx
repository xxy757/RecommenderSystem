import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import { RefreshCw, Star } from "lucide-react";
import { EChart, getThemeColors } from "../../components/EChart";
import { useHub } from "../../context/HubContext";
import { ApiError } from "../../services/api";
import type { FocusArchiveResp, FocusStockState, OrderLevel } from "../../types/api";
import { fmtPct, fmtPrice, fmtRatioPct, fmtYuan, pctClass } from "../../utils/format";

type FocusFilter = "all" | "limit_up" | "broken" | "watchlist";

function isArchiveResp(x: FocusStockState | FocusArchiveResp): x is FocusArchiveResp {
  return "ticks" in x && !("recent_ticks" in x) && !("bid1_seal_yuan" in x);
}

export function FocusMonitorPage() {
  const {
    api,
    ws,
    focusList,
    watchlist,
    selectedFocusCode,
    setSelectedFocusCode,
    selectedDate,
    isReplayMode,
    replayLoading,
    settings,
    toggleWatchlist,
    showToast,
  } = useHub();

  const [filter, setFilter] = useState<FocusFilter>("all");
  const [searchCode, setSearchCode] = useState("");
  const [largeOnly, setLargeOnly] = useState(false);
  const [detail, setDetail] = useState<FocusStockState | null>(null);
  const [archiveDetail, setArchiveDetail] = useState<FocusArchiveResp | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [flashDir, setFlashDir] = useState<"up" | "down" | null>(null);

  const prevSealRef = useRef<number>(0);
  const detailSeqRef = useRef(0);
  const detailAbortRef = useRef<AbortController | null>(null);
  const activeCodeRef = useRef(selectedFocusCode);
  activeCodeRef.current = selectedFocusCode;
  const activeDateRef = useRef(selectedDate);
  activeDateRef.current = selectedDate;
  const isReplayModeRef = useRef(isReplayMode);
  isReplayModeRef.current = isReplayMode;

  const wlSet = useMemo(() => new Set(watchlist), [watchlist]);

  const filteredList = useMemo(() => {
    const q = searchCode.trim().toLowerCase();
    return focusList.filter((item) => {
      if (filter === "watchlist") {
        if (!wlSet.has(item.code) && !item.tags.includes("watchlist")) return false;
      } else if (filter !== "all") {
        if (!item.tags.includes(filter)) return false;
      }
      if (q) {
        return item.code.includes(q) || (item.name || "").toLowerCase().includes(q);
      }
      return true;
    });
  }, [focusList, filter, searchCode, wlSet]);

  // Auto-select first focus stock if nothing selected yet
  useEffect(() => {
    if (!selectedFocusCode && filteredList.length > 0) {
      setSelectedFocusCode(filteredList[0].code);
    }
  }, [filteredList, selectedFocusCode, setSelectedFocusCode]);

  const loadDetail = useCallback(
    async (code: string, forceRefresh = false) => {
      if (!code) return;
      detailAbortRef.current?.abort();
      const controller = new AbortController();
      detailAbortRef.current = controller;
      const seq = ++detailSeqRef.current;
      const reqDate = selectedDate || "";
      const reqReplay = isReplayMode || Boolean(selectedDate);

      if (forceRefresh && !reqReplay) setRefreshing(true);
      else setLoadingDetail(true);

      try {
        const res = await api.getFocusDetail(code, {
          date: reqDate || undefined,
          // Historical replay always ignores refresh; server also enforces this.
          refresh: forceRefresh && !reqReplay,
          largeOnly: false,
          readonly: reqReplay || undefined,
          signal: controller.signal,
        });
        if (seq !== detailSeqRef.current) return;
        if (code !== activeCodeRef.current) return;
        if (reqDate !== (activeDateRef.current || "")) return;
        if ((selectedDate || "") !== activeDateRef.current) return;

        if (isArchiveResp(res)) {
          setArchiveDetail(res);
          setDetail(null);
        } else if (!reqReplay && !isReplayModeRef.current) {
          setArchiveDetail(null);
          setDetail(res);
          prevSealRef.current = res.bid1_seal_yuan;
        } else {
          // Never let a live-shaped response populate replay detail.
          setDetail(null);
        }
      } catch (err) {
        if (seq !== detailSeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        if (code !== activeCodeRef.current) return;
        if ((selectedDate || "") !== activeDateRef.current) return;
        setDetail(null);
        setArchiveDetail(null);
        if (forceRefresh && !reqReplay) {
          showToast(err instanceof Error ? `强刷失败：${err.message}` : "强刷失败");
        }
      } finally {
        if (seq === detailSeqRef.current) {
          setLoadingDetail(false);
          setRefreshing(false);
        }
      }
    },
    [api, selectedDate, isReplayMode, showToast]
  );

  // Whenever stock/date/mode changes, immediately clear old detail and refetch.
  useEffect(() => {
    detailAbortRef.current?.abort();
    detailAbortRef.current = null;
    detailSeqRef.current += 1;
    setDetail(null);
    setArchiveDetail(null);
    setRefreshing(false);
    if (!selectedFocusCode) {
      setLoadingDetail(false);
      return;
    }
    void loadDetail(selectedFocusCode, false);
    return () => {
      detailAbortRef.current?.abort();
    };
  }, [selectedFocusCode, selectedDate, isReplayMode, loadDetail]);

  // Dynamic WebSocket subscription for the selected L3 focus stock (live mode only).
  const noLiveSubscription = Boolean(selectedDate) || isReplayMode;
  useEffect(() => {
    if (!selectedFocusCode || noLiveSubscription) return;
    const channel = `focus:${selectedFocusCode}`;
    ws.subscribe([channel]);
    const off = ws.onMessage((env) => {
      if (env.channel !== channel || !env.data) return;
      const incoming = env.data as FocusStockState;
      if (isReplayModeRef.current || incoming.code !== activeCodeRef.current) return;
      const delta = incoming.bid1_seal_yuan - prevSealRef.current;
      if (Math.abs(delta) > 1000) {
        setFlashDir(delta > 0 ? "up" : "down");
        setTimeout(() => setFlashDir(null), 200);
      }
      prevSealRef.current = incoming.bid1_seal_yuan;
      setDetail(incoming);
    });
    return () => {
      off();
      ws.unsubscribe([channel]);
    };
  }, [selectedFocusCode, noLiveSubscription, ws]);

  // Keyboard navigation: ↑ / ↓ fast stock switch, Space toggle large orders only
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (document.activeElement as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if ((e.key === "ArrowDown" || e.key === "ArrowUp") && filteredList.length > 0) {
        e.preventDefault();
        const idx = filteredList.findIndex((s) => s.code === selectedFocusCode);
        const nextIdx =
          e.key === "ArrowDown"
            ? (idx + 1) % filteredList.length
            : (idx - 1 + filteredList.length) % filteredList.length;
        setSelectedFocusCode(filteredList[nextIdx].code);
      } else if (e.code === "Space") {
        e.preventDefault();
        setLargeOnly((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [filteredList, selectedFocusCode, setSelectedFocusCode]);

  // In replay mode only the replay item bound to (selectedDate, selectedFocusCode)
  // is eligible; never fall back to a live summary or live quote.
  const activeDetail =
    !isReplayMode && detail && detail.code === selectedFocusCode ? detail : null;
  const activeArchive =
    isReplayMode &&
    archiveDetail &&
    archiveDetail.code === selectedFocusCode &&
    (archiveDetail.trade_date || "") === (selectedDate || "")
      ? archiveDetail
      : null;
  const liveSummary = !isReplayMode
    ? focusList.find((f) => f.code === selectedFocusCode) ?? null
    : null;
  const replaySummary = isReplayMode
    ? focusList.find((f) => f.code === selectedFocusCode) ?? null
    : null;
  const merged = isReplayMode ? replaySummary : activeDetail ?? liveSummary ?? null;
  const quote = isReplayMode ? undefined : merged?.quote;
  const displayName = isReplayMode
    ? activeArchive?.name || replaySummary?.name || selectedFocusCode
    : merged?.name || selectedFocusCode;

  const dailyBar = isReplayMode ? activeArchive?.daily_bar ?? null : null;
  const missingFields = activeArchive?.missing_fields ?? [];
  const sealHistory = isReplayMode
    ? activeArchive?.seal_history ?? []
    : activeDetail?.seal_history ?? [];
  const orderbookUnavailable =
    Boolean(selectedDate) || isReplayMode || activeArchive?.orderbook_available === false;
  const isSealed =
    !isReplayMode &&
    (merged?.bid1_seal_yuan ?? 0) > 0 &&
    (quote?.asks?.[0]?.volume_lots ?? 0) === 0;

  const headerPrice = isReplayMode
    ? dailyBar
      ? fmtPrice(dailyBar.close)
      : "—"
    : fmtPrice(quote?.price);
  const headerPct = isReplayMode ? replaySummary?.quote?.pct_change : quote?.pct_change;

  // Dual-axis Seal Amount & Intraday PctChange chart
  const sealOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    const pts = sealHistory;
    return {
      animationDuration: 180,
      tooltip: {
        trigger: "axis",
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11.5, fontFamily: "SF Mono, Menlo, monospace" },
      },
      grid: { left: 46, right: 46, top: 22, bottom: 24 },
      xAxis: {
        type: "category",
        data: pts.map((p) => p.time),
        axisLine: { lineStyle: { color: c.border } },
        axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
      },
      yAxis: [
        {
          type: "value",
          name: "封单(亿)",
          nameTextStyle: { color: c.textMuted, fontSize: 10 },
          splitLine: { lineStyle: { color: c.border, type: "dashed" } },
          axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
        },
        {
          type: "value",
          name: "涨幅%",
          nameTextStyle: { color: c.textMuted, fontSize: 10 },
          splitLine: { show: false },
          axisLabel: { color: c.textMuted, fontSize: 10, fontFamily: "SF Mono, Menlo, monospace" },
        },
      ],
      series: [
        {
          name: "买一封单(亿)",
          type: "line",
          smooth: 0.2,
          symbol: "circle",
          symbolSize: 4,
          data: pts.map((p) => Number((p.bid1_amount_yuan / 1e8).toFixed(2))),
          lineStyle: { color: c.gold, width: 2.2 },
          itemStyle: { color: c.gold },
          areaStyle: { color: c.gold, opacity: 0.14 },
        },
        {
          name: "分时涨幅%",
          type: "line",
          yAxisIndex: 1,
          symbol: "none",
          data: pts.map((p) => p.pct_change),
          lineStyle: { color: c.up, width: 1.5, type: "dashed" },
          itemStyle: { color: c.up },
        },
      ],
    };
  }, [sealHistory, settings.theme]);

  // Prepare 5-level order book (asks 5->1, bids 1->5)
  const asks: OrderLevel[] = useMemo(() => {
    const raw = quote?.asks ?? [];
    const padded = Array.from({ length: 5 }, (_, i) => raw[i] ?? { price: 0, volume_lots: 0 });
    return [...padded].reverse(); // 卖五 -> 卖一
  }, [quote?.asks]);

  const bids: OrderLevel[] = useMemo(() => {
    const raw = quote?.bids ?? [];
    return Array.from({ length: 5 }, (_, i) => raw[i] ?? { price: 0, volume_lots: 0 });
  }, [quote?.bids]);

  const maxBookVol = useMemo(
    () => Math.max(...asks.map((a) => a.volume_lots), ...bids.map((b) => b.volume_lots), 1),
    [asks, bids]
  );

  // Ticks (live detail or historical cold archive only)
  const rawTicks = isReplayMode
    ? activeArchive?.ticks ?? []
    : activeDetail?.recent_ticks ?? [];
  const visibleTicks = useMemo(() => {
    const base = largeOnly ? rawTicks.filter((t) => t.is_large_order) : rawTicks;
    return [...base].reverse(); // newest on top
  }, [rawTicks, largeOnly]);

  const largeSummary = useMemo(() => {
    if (isReplayMode) {
      const ticks = activeArchive?.ticks ?? [];
      let buy = 0;
      let sell = 0;
      let count = 0;
      for (const tk of ticks) {
        if (tk.is_large_order) {
          count++;
          if (tk.side === "B") buy += tk.amount_yuan;
          else if (tk.side === "S") sell += tk.amount_yuan;
        }
      }
      return { buy, sell, net: buy - sell, count };
    }
    return {
      buy: merged?.large_buy_yuan ?? 0,
      sell: merged?.large_sell_yuan ?? 0,
      net: merged?.net_large_yuan ?? 0,
      count: merged?.large_order_count ?? 0,
    };
  }, [isReplayMode, activeArchive?.ticks, merged]);

  const isStarred = selectedFocusCode ? wlSet.has(selectedFocusCode) : false;
  const replayPending = isReplayMode && !activeArchive && (loadingDetail || replayLoading);

  const handleQuickLookup = (e: React.FormEvent) => {
    e.preventDefault();
    const clean = searchCode.trim();
    if (/^\d{6}$/.test(clean)) {
      setSelectedFocusCode(clean);
      setSearchCode("");
    }
  };

  return (
    <div className="focus-layout">
      {/* Left: Focus Pool Queue */}
      <div className="panel">
        <div className="panel-head" style={{ flexDirection: "column", alignItems: "stretch", gap: 7 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2 className="panel-title">L3 焦点池 ({filteredList.length})</h2>
            <span className="muted mono" style={{ fontSize: 10.5 }}>↑ / ↓ 切股</span>
          </div>

          <div className="seg-group" style={{ width: "100%" }}>
            {(
              [
                ["all", "全部"],
                ["limit_up", "涨停"],
                ["broken", "炸板"],
                ["watchlist", "自选"],
              ] as Array<[FocusFilter, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={`seg-btn ${filter === id ? "active" : ""}`}
                style={{ flex: 1 }}
                onClick={() => setFilter(id)}
              >
                {label}
              </button>
            ))}
          </div>

          <form onSubmit={handleQuickLookup}>
            <input
              className="input mono"
              type="text"
              value={searchCode}
              onChange={(e) => setSearchCode(e.target.value)}
              placeholder="筛选或输入6位代码回车直达..."
              style={{ width: "100%", height: 25, fontSize: 11 }}
            />
          </form>
        </div>

        <div className="focus-list-scroll">
          {filteredList.length === 0 ? (
            <div className="empty-state">
              <span>当前筛选下暂无焦点股</span>
              <span>
                {isReplayMode
                  ? `历史复盘日 ${selectedDate} 冷库暂无匹配焦点归档`
                  : "可在上方直接输入任意 6 位股票代码按需拉取"}
              </span>
            </div>
          ) : (
            filteredList.map((s) => {
              const isSel = s.code === selectedFocusCode;
              const isBroken = s.tags.includes("broken") && !s.tags.includes("limit_up");
              return (
                <div
                  key={s.code}
                  className={`focus-row ${isSel ? "active" : ""}`}
                  onClick={() => setSelectedFocusCode(s.code)}
                >
                  <div className="focus-row-top">
                    <span className="focus-row-name">
                      {s.name || s.code}
                      {isBroken ? (
                        <span className="badge warn" style={{ padding: "1px 5px", fontSize: 10 }}>
                          炸板
                        </span>
                      ) : s.board_height > 0 ? (
                        <span
                          className={`badge ${s.board_height >= 4 ? "gold" : ""}`}
                          style={{ padding: "1px 5px", fontSize: 10 }}
                        >
                          {s.board_height}板
                        </span>
                      ) : null}
                    </span>
                    <span
                      className={`mono ${pctClass(s.quote?.pct_change)}`}
                      style={{ fontWeight: 600 }}
                    >
                      {fmtPct(s.quote?.pct_change)}
                    </span>
                  </div>
                  <div className="focus-row-bot mono" style={{ fontSize: 10.5 }}>
                    <span className="secondary">
                      {s.bid1_seal_yuan > 0
                        ? `封 ${fmtYuan(s.bid1_seal_yuan)}`
                        : s.open_count > 0
                        ? `开板 ${s.open_count}次`
                        : s.code}
                    </span>
                    <span className={pctClass(s.net_large_yuan)}>
                      大单 {fmtYuan(s.net_large_yuan, true)}
                    </span>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Middle: Telemetry Header + Seal Evolution Curve */}
      <div className="panel">
        {selectedFocusCode ? (
          <>
            <div className="focus-header-strip">
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <strong style={{ fontSize: 16 }}>
                    {displayName}
                  </strong>
                  <span className="mono muted">
                    {selectedFocusCode}
                    {!isReplayMode && quote?.market ? ` · ${quote.market.toUpperCase()}` : ""}
                  </span>
                  {merged?.board_height ? (
                    <span className="badge gold">{merged.board_height}连板</span>
                  ) : null}
                  {merged?.industry && <span className="badge">{merged.industry}</span>}
                  {isReplayMode && <span className="badge gold mono">复盘 {selectedDate}</span>}
                  <button
                    type="button"
                    className={`star-btn ${isStarred ? "starred" : ""}`}
                    onClick={() => void toggleWatchlist(selectedFocusCode)}
                    title={isStarred ? "移出自选池" : "加入 L3 自选池"}
                  >
                    <Star size={14} fill={isStarred ? "currentColor" : "none"} />
                  </button>
                  <button
                    type="button"
                    className="btn"
                    style={{ height: 22, padding: "0 7px", fontSize: 10.5 }}
                    disabled={refreshing || isReplayMode}
                    onClick={() => void loadDetail(selectedFocusCode, true)}
                    title={
                      isReplayMode
                        ? "历史复盘模式禁用强制刷新"
                        : "按需立即强刷五档与当日完整分笔"
                    }
                  >
                    <RefreshCw size={11} />
                    {refreshing ? "拉取中" : "强刷"}
                  </button>
                </div>

                <div className="secondary" style={{ marginTop: 5, fontSize: 11 }}>
                  流通市值{" "}
                  <span className="mono">{fmtYuan(quote?.float_market_cap_yuan)}</span> · 换手{" "}
                  <span className="mono">
                    {quote?.turnover_rate ? `${quote.turnover_rate.toFixed(2)}%` : "—"}
                  </span>{" "}
                  · 封流比{" "}
                  <span className="mono gold">
                    {merged?.seal_float_ratio ? fmtRatioPct(merged.seal_float_ratio, 2) : "—"}
                  </span>{" "}
                  · 开板{" "}
                  <span className={`mono ${(merged?.open_count ?? 0) > 0 ? "warn" : ""}`}>
                    {merged?.open_count ?? 0}次
                  </span>
                </div>
              </div>

              <div style={{ textAlign: "right" }}>
                <div className={`focus-price-big mono ${pctClass(headerPct)}`}>
                  {headerPrice}
                </div>
                <div
                  className={`mono ${pctClass(headerPct)}`}
                  style={{ fontSize: 11.5, marginTop: 2 }}
                >
                  {isReplayMode ? (headerPct === undefined ? "归档日线" : fmtPct(headerPct)) : fmtPct(headerPct)}
                </div>
              </div>
            </div>

            <div className="panel-head" style={{ borderBottom: "none", paddingBottom: 0 }}>
              <h2 className="panel-title">买一封单金额与分时涨幅演化轨迹</h2>
              <span
                className={`badge gold mono ${
                  flashDir === "up" ? "flash-up" : flashDir === "down" ? "flash-down" : ""
                }`}
              >
                {merged && merged.bid1_seal_yuan > 0
                  ? `买一封单 ${fmtYuan(merged.bid1_seal_yuan)}`
                  : "当前未封板"}
              </span>
            </div>

            <div className="panel-body" style={{ paddingTop: 4 }}>
              {sealHistory.length > 0 ? (
                <EChart option={sealOption} themeKey={settings.theme} style={{ minHeight: 240 }} />
              ) : (
                <div className="empty-state" style={{ height: "100%", justifyContent: "center" }}>
                  <span>
                    {loadingDetail
                      ? "正在加载 L3 封单与盘口轨迹..."
                      : isReplayMode
                      ? `历史复盘日 ${selectedDate} 冷库暂无封单轨迹归档`
                      : "盘中 L3 采集器每 5 秒采样买一封单，累积 2 个采样点后绘制曲线"}
                  </span>
                </div>
              )}
            </div>

            {isReplayMode && (
              <div
                className="panel-body"
                style={{ paddingTop: 0, paddingBottom: 8 }}
                data-testid="replay-daily-bar"
              >
                {dailyBar ? (
                  <div className="secondary mono" style={{ fontSize: 11 }}>
                    归档日线 {dailyBar.trade_date} · 开 {fmtPrice(dailyBar.open)} · 高{" "}
                    {fmtPrice(dailyBar.high)} · 低 {fmtPrice(dailyBar.low)} · 收{" "}
                    {fmtPrice(dailyBar.close)} · 量{" "}
                    {(dailyBar.volume_shares / 100).toLocaleString()}手 · 额{" "}
                    {fmtYuan(dailyBar.amount_yuan)}
                  </div>
                ) : (
                  <div className="muted" style={{ fontSize: 11 }}>
                    历史复盘暂无归档日线快照
                  </div>
                )}
                {missingFields.length > 0 && (
                  <div className="muted mono" style={{ fontSize: 10.5, marginTop: 4 }}>
                    missing_fields: {missingFields.join(", ")}
                  </div>
                )}
              </div>
            )}

            <div className="focus-metrics-bar">
              <div className="focus-metric-cell">
                <div className="m-label">大单主动买</div>
                <div className="m-val mono up">{fmtYuan(largeSummary.buy, true)}</div>
              </div>
              <div className="focus-metric-cell">
                <div className="m-label">大单主动卖</div>
                <div className="m-val mono down">
                  {largeSummary.sell > 0 ? `-${fmtYuan(largeSummary.sell)}` : "—"}
                </div>
              </div>
              <div className="focus-metric-cell">
                <div className="m-label">大单净额</div>
                <div className={`m-val mono ${pctClass(largeSummary.net)}`}>
                  {fmtYuan(largeSummary.net, true)}
                </div>
              </div>
              <div className="focus-metric-cell">
                <div className="m-label">大单笔数 (≥50万)</div>
                <div className="m-val mono gold">{largeSummary.count} 笔</div>
              </div>
            </div>
          </>
        ) : (
          <div className="empty-state" style={{ height: "100%", justifyContent: "center" }}>
            <span>请从左侧焦点池选择一只股票，或按 ⌘K 输入 6 位代码按需查看五档与分笔</span>
          </div>
        )}
      </div>

      {/* Right: 5-Level Order Book + Tick Stream */}
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">{isReplayMode ? "历史复盘五档盘口" : "实时五档盘口"}</h2>
          <span className={`badge ${isReplayMode ? "warn" : isSealed ? "up" : "warn"}`}>
            {isReplayMode ? "无五档" : quote ? (isSealed ? "涨停封死" : "盘口撮合") : "待拉取"}
          </span>
        </div>

        {orderbookUnavailable ? (
          <div
            className="empty-state"
            data-testid="orderbook-unavailable"
            style={{ padding: "24px 14px", justifyContent: "center" }}
          >
            <span style={{ fontWeight: 500 }}>历史复盘暂无五档盘口快照</span>
            <span>复盘模式仅展示归档分笔成交与归档日线，绝不使用实时行情补全</span>
          </div>
        ) : (
          <div className="book-section mono">
            {asks.map((lv, i) => {
              const label = ["卖五", "卖四", "卖三", "卖二", "卖一"][i];
              const w = lv.volume_lots > 0 ? Math.max(6, (lv.volume_lots / maxBookVol) * 100) : 0;
              return (
                <div className="book-row" key={label}>
                  <div
                    className="book-depth"
                    style={{ width: `${w}%`, background: "var(--sa-down-bg)" }}
                  />
                  <span className="muted">{label}</span>
                  <span className={lv.price > 0 ? "down" : "muted"}>
                    {lv.price > 0 ? lv.price.toFixed(2) : "—"}
                  </span>
                  <span className={`num ${lv.volume_lots > 0 ? "" : "muted"}`}>
                    {lv.volume_lots > 0 ? lv.volume_lots.toLocaleString() : "0"}
                  </span>
                </div>
              );
            })}

            <div className="book-mid-line" />

            {bids.map((lv, i) => {
              const label = ["买一", "买二", "买三", "买四", "买五"][i];
              const w = lv.volume_lots > 0 ? Math.max(6, (lv.volume_lots / maxBookVol) * 100) : 0;
              const highlightBid1 = i === 0 && isSealed;
              return (
                <div
                  className={`book-row ${highlightBid1 ? "bid1-sealed" : ""}`}
                  key={label}
                >
                  <div
                    className="book-depth"
                    style={{
                      width: `${w}%`,
                      background: highlightBid1 ? "var(--sa-gold-dim)" : "var(--sa-up-bg)",
                    }}
                  />
                  <span className={highlightBid1 ? "gold" : "muted"}>{label}</span>
                  <span className={lv.price > 0 ? "up" : "muted"}>
                    {lv.price > 0 ? lv.price.toFixed(2) : "—"}
                  </span>
                  <span
                    className={`num ${highlightBid1 ? "gold" : lv.volume_lots > 0 ? "" : "muted"}`}
                    style={highlightBid1 ? { fontWeight: 600 } : undefined}
                  >
                    {lv.volume_lots > 0 ? lv.volume_lots.toLocaleString() : "0"}
                  </span>
                </div>
              );
            })}
          </div>
        )}

        <div className="panel-head">
          <h2 className="panel-title">分笔成交 ({visibleTicks.length})</h2>
          <button
            type="button"
            className={`seg-btn ${largeOnly ? "active" : ""}`}
            style={{ border: "1px solid var(--sa-border)" }}
            onClick={() => setLargeOnly((v) => !v)}
          >
            仅看大单 (Space)
          </button>
        </div>

        <div className="tick-list mono">
          {visibleTicks.length === 0 ? (
            <div className="empty-state">
              <span>
                {isReplayMode
                  ? replayPending
                    ? "正在加载历史复盘分笔归档..."
                    : `历史复盘日 ${selectedDate} 暂无归档分笔成交明细`
                  : largeOnly
                  ? "暂无符合大单阈值的成交明细"
                  : "暂无分笔成交明细"}
              </span>
            </div>
          ) : (
            visibleTicks.slice(0, 200).map((tk, idx) => (
              <div
                key={`${tk.tick_time}-${idx}`}
                className={`tick-row ${tk.is_large_order ? "is-large" : ""}`}
                title={`成交额 ${fmtYuan(tk.amount_yuan)}`}
              >
                <span className="muted">{tk.tick_time}</span>
                <span className={tk.side === "B" ? "up" : tk.side === "S" ? "down" : ""}>
                  {fmtPrice(tk.price)}
                </span>
                <span className="num">{tk.volume_lots.toLocaleString()}手</span>
                <span
                  className={`num ${tk.side === "B" ? "up" : tk.side === "S" ? "down" : "muted"}`}
                  style={{ fontWeight: 600 }}
                >
                  {tk.side}
                </span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
