import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import * as echarts from "echarts/core";
import { CandlestickChart } from "echarts/charts";
import { AxisPointerComponent, MarkAreaComponent, MarkLineComponent } from "echarts/components";
import { RefreshCw, Star } from "lucide-react";
import { EChart, getThemeColors } from "../../components/EChart";
import { ThreePaneSplit } from "../../components/SplitPane";
import { StockBoard, useDragons } from "../../components/InsightDesk";
import { useHub } from "../../context/HubContext";
import { ApiError } from "../../services/api";
import type {
  DailyKlineResp,
  FocusArchiveResp,
  FocusStockState,
  IntradayMinuteResp,
  MinutePoint,
  OrderLevel,
} from "../../types/api";
import { calcMA, fmtPct, fmtPrice, fmtRatioPct, fmtYuan, pctClass } from "../../utils/format";

echarts.use([CandlestickChart, MarkLineComponent, MarkAreaComponent, AxisPointerComponent]);

type FocusFilter = "all" | "limit_up" | "broken" | "gain" | "watchlist";

type TriggerKind = "limit_up" | "broken" | "gain";

function triggerLabels(stock: FocusStockState) {
  const labels: { kind: TriggerKind; text: string; title: string }[] = [];
  for (const kind of ["limit_up", "broken"] as const) {
    const name = kind === "limit_up" ? "涨停" : "炸板";
    const current = stock.tags.includes(kind);
    const date = (kind === "limit_up" ? stock.last_limit_up_date : stock.last_broken_date)
      || (stock.trigger_reason === kind ? stock.last_trigger_date : undefined);
    if (!current && !date) continue;
    const height = kind === "limit_up" && stock.board_height > 0 ? ` · ${stock.board_height}板` : "";
    labels.push({
      kind,
      text: current ? name + height : `${name} ${date?.slice(5).replace("-", "/")}`,
      title: current ? `所选交易日${name}` : `${date} 曾触发${name}，仍在跟踪期内`,
    });
  }
  for (const g of stock.gain_triggers ?? []) {
    labels.push({
      kind: "gain",
      text: `${g.days}日累涨≥${g.percent}%`,
      title: `${g.trade_date} 触发 · ${g.days} 个交易日累计涨幅 ≥ ${g.percent}%`,
    });
  }
  const legacyGain = stock.trigger_reason?.match(/^gain_(\d+)d$/);
  if (legacyGain && !stock.gain_triggers?.length) {
    labels.push({ kind: "gain", text: `${legacyGain[1]}日累涨`, title: stock.last_trigger_date ?? "" });
  }
  return labels;
}

const triggerColors = { limit_up: "up", broken: "warn", gain: "tech" };

function TriggerBadges({ stock }: { stock: FocusStockState }) {
  const labels = triggerLabels(stock);
  if (!labels.length) return stock.tags.includes("watchlist") ? <span className="badge">自选</span> : null;
  return (
    <span className="focus-triggers">
      {labels.map(({ kind, text, title }) => (
        <span key={text} data-trigger={kind} className={`badge ${triggerColors[kind]}`} title={title}>
          {text}
        </span>
      ))}
    </span>
  );
}

type FocusChartTab = "minute" | "kline" | "seal" | "dragon";

function buildMinuteSlots(startHour: number, startMinute: number): string[] {
  const slots: string[] = [];
  const pushRange = (startMin: number, endMin: number) => {
    for (let m = startMin; m <= endMin; m++) {
      const h = Math.floor(m / 60);
      const mm = m % 60;
      slots.push(`${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}`);
    }
  };
  pushRange(startHour * 60 + startMinute, 11 * 60 + 30);
  pushRange(13 * 60 + 1, 15 * 60);
  return slots;
}

const MINUTE_SLOTS_REGULAR = buildMinuteSlots(9, 30);
const MINUTE_SLOTS_FULL = buildMinuteSlots(9, 15);
const MINUTE_REGULAR_INDEX = new Map<string, number>(MINUTE_SLOTS_REGULAR.map((t, i) => [t, i]));
const MINUTE_FULL_INDEX = new Map<string, number>(MINUTE_SLOTS_FULL.map((t, i) => [t, i]));
const MINUTE_TICK_LABELS_REGULAR = new Set(["09:30", "10:30", "11:30", "14:00", "15:00"]);
const MINUTE_TICK_LABELS_FULL = new Set(["09:15", "10:30", "11:30", "14:00", "15:00"]);

function minutePhaseLabel(time: string, phase?: string): { text: string; isAuction: boolean } {
  if (phase === "open_auction" || (time >= "09:15" && time <= "09:29")) {
    return { text: "早盘集合竞价", isAuction: true };
  }
  if (phase === "close_auction" || (time >= "14:57" && time <= "15:00")) {
    return { text: "尾盘集合竞价", isAuction: true };
  }
  return { text: "连续竞价", isAuction: false };
}
const MA_COLORS = { ma5: "#f59e0b", ma10: "#38bdf8", ma20: "#c084fc", ma60: "#22c55e" };
const KLINE_UP = "#ef4444";
const KLINE_DOWN = "#10b981";
const CHART_MONO_FONT = "SF Mono, Menlo, monospace";

function normalizeMinuteTime(time: string): string {
  const t = (time || "").trim().slice(0, 5);
  if (t === "13:00") return "13:01";
  return t;
}

function parseQuoteDateTime(raw: string): { date: string; hhmm: string } | null {
  const m = (raw || "").trim().match(/^(\d{4})-?(\d{2})-?(\d{2})[ T]?(\d{2}):?(\d{2})/);
  if (!m) return null;
  return { date: `${m[1]}-${m[2]}-${m[3]}`, hhmm: `${m[4]}:${m[5]}` };
}

function isArchiveResp(x: FocusStockState | FocusArchiveResp): x is FocusArchiveResp {
  return "ticks" in x && !("recent_ticks" in x) && !("bid1_seal_yuan" in x);
}

export function FocusMonitorPage() {
  const {
    api,
    ws,
    focusList,
    health,
    watchlist,
    chartTab, setChartTab,
    selectedFocusCode,
    setSelectedFocusCode,
    selectedDate,
    isReplayMode,
    replayLoading,
    settings,
    toggleWatchlist,
    showToast,
  } = useHub();

  const dragons = useDragons();
  const ranked = useMemo(() => new Set(dragons.views[0]?.items.map(x=>x.code)), [dragons.views]);
  const [filter, setFilter] = useState<FocusFilter>("all");
  const [searchCode, setSearchCode] = useState("");
  const [largeOnly, setLargeOnly] = useState(false);
  const [detail, setDetail] = useState<FocusStockState | null>(null);
  const [archiveDetail, setArchiveDetail] = useState<FocusArchiveResp | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [flashDir, setFlashDir] = useState<"up" | "down" | null>(null);

  const [includeAuction, setIncludeAuction] = useState<boolean>(true);
  const [minuteData, setMinuteData] = useState<IntradayMinuteResp | null>(null);
  const [klineData, setKlineData] = useState<DailyKlineResp | null>(null);
  const [loadingChart, setLoadingChart] = useState(false);

  const prevSealRef = useRef<number>(0);
  const detailSeqRef = useRef(0);
  const detailAbortRef = useRef<AbortController | null>(null);
  const chartSeqRef = useRef(0);
  const chartAbortRef = useRef<AbortController | null>(null);
  const activeCodeRef = useRef(selectedFocusCode);
  activeCodeRef.current = selectedFocusCode;
  const activeDateRef = useRef(selectedDate);
  activeDateRef.current = selectedDate;
  const isReplayModeRef = useRef(isReplayMode);
  isReplayModeRef.current = isReplayMode;
  const chartTabRef = useRef(chartTab);
  chartTabRef.current = chartTab;

  const wlSet = useMemo(() => new Set(watchlist), [watchlist]);

  const filteredList = useMemo(() => {
    const q = searchCode.trim().toLowerCase();
    return focusList.filter((item) => {
      if (filter === "watchlist") {
        if (!wlSet.has(item.code) && !item.tags.includes("watchlist")) return false;
      } else if (filter !== "all" && !triggerLabels(item).some((label) => label.kind === filter)) {
        return false;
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
          setDetail(prev => prev?.code === code && Date.parse(prev.updated_at) >= Date.parse(res.updated_at) ? prev : res);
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

  const loadChart = useCallback(
    async (code: string, tab: "minute" | "kline", background = false) => {
      if (!code) return;
      chartAbortRef.current?.abort();
      const controller = new AbortController();
      chartAbortRef.current = controller;
      const seq = ++chartSeqRef.current;
      const reqDate = selectedDate || "";
      const reqReplay = isReplayMode || Boolean(selectedDate);
      if (!background) setLoadingChart(true);

      const stillCurrent = () => {
        if (seq !== chartSeqRef.current) return false;
        if (code !== activeCodeRef.current) return false;
        if (tab !== chartTabRef.current) return false;
        if (reqDate !== (activeDateRef.current || "")) return false;
        if (reqReplay !== (isReplayModeRef.current || Boolean(activeDateRef.current))) return false;
        return true;
      };

      try {
        if (tab === "minute") {
          const res = await api.getIntradayMinute(code, {
            date: reqDate || undefined,
            readonly: reqReplay || undefined,
            signal: controller.signal,
          });
          if (!stillCurrent()) return;
          if (res && res.code && res.code !== code) return;
          if (reqReplay && reqDate && res?.trade_date && res.trade_date !== reqDate) return;
          setMinuteData(res);
        } else {
          const res = await api.getDailyKline(code, {
            days: 320,
            date: reqDate || undefined,
            adjust: "qfq",
            readonly: reqReplay || undefined,
            signal: controller.signal,
          });
          if (!stillCurrent()) return;
          if (res && res.code && res.code !== code) return;
          setKlineData(res);
        }
      } catch (err) {
        if (seq !== chartSeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        if (!stillCurrent()) return;
        if (background) return;
        if (tab === "minute") setMinuteData(null);
        else setKlineData(null);
      } finally {
        if (seq === chartSeqRef.current) setLoadingChart(false);
      }
    },
    [api, selectedDate, isReplayMode]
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

  // Chart data is bound to (code, tab, date, mode); late responses are discarded.
  useEffect(() => {
    chartAbortRef.current?.abort();
    chartAbortRef.current = null;
    chartSeqRef.current += 1;
    setMinuteData(null);
    setKlineData(null);
    setLoadingChart(false);
    if (!selectedFocusCode || chartTab === "seal" || chartTab === "dragon") return;
    void loadChart(selectedFocusCode, chartTab);
    return () => {
      chartAbortRef.current?.abort();
    };
  }, [selectedFocusCode, selectedDate, isReplayMode, chartTab, loadChart]);

  // Reconcile finished candles while live book frames move the last point.
  useEffect(() => {
    if (!selectedFocusCode || isReplayMode || selectedDate || chartTab !== "minute") return;
    const refresh = () => void loadChart(selectedFocusCode, "minute", true);
    const reconnect = ws.onReconnected(refresh);
    const timer = health?.phase === "morning" || health?.phase === "afternoon"
      ? window.setInterval(refresh, 20000) : undefined;
    return () => { reconnect(); window.clearInterval(timer); };
  }, [selectedFocusCode, selectedDate, isReplayMode, chartTab, loadChart, health?.phase, ws]);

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
      if (incoming.code !== selectedFocusCode || activeDateRef.current) return;
      const delta = incoming.bid1_seal_yuan - prevSealRef.current;
      if (Math.abs(delta) > 1000) {
        setFlashDir(delta > 0 ? "up" : "down");
        setTimeout(() => setFlashDir(null), 200);
      }
      prevSealRef.current = incoming.bid1_seal_yuan;
      setDetail(prev => prev?.code === incoming.code && Date.parse(prev.updated_at) > Date.parse(incoming.updated_at) ? prev : incoming);
    });
    return () => {
      off();
      ws.unsubscribe([channel]);
    };
  }, [selectedFocusCode, noLiveSubscription, ws]);

  // Keyboard navigation: ↑ / ↓ fast stock switch, Space toggle large orders only
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
      const active = document.activeElement;
      if (active?.closest("input, textarea, select, [contenteditable], [role=separator]") ||
          document.querySelector('[role="menu"], [role="dialog"]')) return;
      if (e.code === "Space" && active?.closest('button, [role="button"], a')) return;
      if ((e.key === "ArrowDown" || e.key === "ArrowUp") && filteredList.length > 0) {
        e.preventDefault();
        const code = active?.closest<HTMLElement>(".focus-row")?.dataset.stockCode ?? selectedFocusCode;
        const idx = filteredList.findIndex((s) => s.code === code);
        const nextIdx = e.key === "ArrowDown"
          ? (idx + 1) % filteredList.length
          : idx <= 0 ? filteredList.length - 1 : idx - 1;
        setSelectedFocusCode(filteredList[nextIdx].code);
        const next = document.querySelectorAll<HTMLElement>(".focus-list-scroll .focus-row")[nextIdx];
        next?.focus({ preventScroll: true });
        next?.scrollIntoView({ block: "nearest" });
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

  const activeMinuteRaw = useMemo(() => {
    if (!minuteData) return null;
    if (minuteData.code && minuteData.code !== selectedFocusCode) return null;
    if (selectedDate && minuteData.trade_date && minuteData.trade_date !== selectedDate) return null;
    return minuteData;
  }, [minuteData, selectedFocusCode, selectedDate]);

  // Live quote tail overlay: gently update/extend the final minute point without refetching.
  const activeMinutePoints = useMemo<MinutePoint[]>(() => {
    const base = activeMinuteRaw?.available ? activeMinuteRaw.points ?? [] : [];
    if (base.length === 0) return [];
    if (selectedDate || isReplayMode || !quote) return base;
    const qdt = parseQuoteDateTime(quote.quote_time);
    if (!qdt || !activeMinuteRaw || qdt.date !== activeMinuteRaw.trade_date) return base;
    const qTime = normalizeMinuteTime(qdt.hhmm);
    const qIdx = MINUTE_FULL_INDEX.get(qTime);
    if (qIdx === undefined) return base;
    const sorted = [...base].sort((a, b) =>
      normalizeMinuteTime(a.time).localeCompare(normalizeMinuteTime(b.time))
    );
    const last = sorted[sorted.length - 1];
    const lastIdx = MINUTE_FULL_INDEX.get(normalizeMinuteTime(last.time));
    if (lastIdx === undefined) return sorted;
    const isVirtualOpen = qTime >= "09:15" && qTime <= "09:24";
    const nextPrice =
      isVirtualOpen && quote.bids?.[0]?.price > 0
        ? quote.bids[0].price
        : quote.price > 0
          ? quote.price
          : last.price;
    const rawVwap =
      !isVirtualOpen && quote.volume_lots > 0 && quote.amount_yuan > 0
        ? quote.amount_yuan / (quote.volume_lots * 100)
        : 0;
    const vwap =
      rawVwap > 0 && rawVwap >= nextPrice * 0.4 && rawVwap <= nextPrice * 2.5
        ? Number(rawVwap.toFixed(3))
        : null;
    if (qIdx < lastIdx) return sorted;
    if (qIdx === lastIdx) {
      const priorLots = sorted.slice(0, -1).reduce((sum, pt) => sum + pt.volume_lots, 0);
      const updated: MinutePoint = {
        ...last,
        volume_lots: isVirtualOpen ? 0 : Math.max(last.volume_lots, quote.volume_lots - priorLots),
        price: nextPrice,
        avg_price: isVirtualOpen ? 0 : vwap !== null ? vwap : last.avg_price,
      };
      return [...sorted.slice(0, -1), updated];
    }
    if (qIdx > lastIdx && qTime <= "15:00") {
      const baseVol = sorted.reduce((s, p) => s + p.volume_lots, 0);
      const baseAmt = sorted.reduce((s, p) => s + p.amount_yuan, 0);
      const volDelta = isVirtualOpen ? 0 : Math.max(0, quote.volume_lots - baseVol);
      const amtDelta = isVirtualOpen ? 0 : Math.max(0, quote.amount_yuan - baseAmt);
      const tail: MinutePoint = {
        time: qTime,
        price: nextPrice,
        avg_price: isVirtualOpen ? 0 : vwap !== null ? vwap : last.avg_price,
        volume_lots: volDelta,
        amount_yuan: amtDelta > 0 ? amtDelta : volDelta * nextPrice * 100,
        phase:
          qTime <= "09:29" ? "open_auction" : qTime >= "14:57" ? "close_auction" : "continuous",
      };
      return [...sorted, tail];
    }
    return sorted;
  }, [activeMinuteRaw, quote, isReplayMode, selectedDate]);

  const hasOpenAuctionPoints = useMemo(
    () => activeMinutePoints.some((p) => normalizeMinuteTime(p.time) < "09:30"),
    [activeMinutePoints]
  );

  const activeKline = useMemo(() => {
    if (!klineData) return null;
    if (klineData.code && klineData.code !== selectedFocusCode) return null;
    const sorted = [...(klineData.bars ?? [])].sort((a, b) =>
      a.trade_date.localeCompare(b.trade_date)
    );
    const closesAll = sorted.map((b) => b.close);
    const ma5All = calcMA(closesAll, 5);
    const ma10All = calcMA(closesAll, 10);
    const ma20All = calcMA(closesAll, 20);
    const ma60All = calcMA(closesAll, 60);
    const idxs: number[] = [];
    for (let i = 0; i < sorted.length; i++) {
      if (selectedDate && sorted[i].trade_date > selectedDate) continue;
      idxs.push(i);
    }
    return {
      resp: klineData,
      bars: idxs.map((i) => sorted[i]),
      ma5: idxs.map((i) => ma5All[i]),
      ma10: idxs.map((i) => ma10All[i]),
      ma20: idxs.map((i) => ma20All[i]),
      ma60: idxs.map((i) => ma60All[i]),
    };
  }, [klineData, selectedFocusCode, selectedDate]);

  const minuteOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    const pts = activeMinutePoints;
    const showAuction = includeAuction;
    const slots = showAuction ? MINUTE_SLOTS_FULL : MINUTE_SLOTS_REGULAR;
    const slotIndex = showAuction ? MINUTE_FULL_INDEX : MINUTE_REGULAR_INDEX;
    const tickLabels = showAuction ? MINUTE_TICK_LABELS_FULL : MINUTE_TICK_LABELS_REGULAR;
    const preClose =
      activeMinuteRaw && activeMinuteRaw.pre_close > 0 ? activeMinuteRaw.pre_close : 0;
    const priceColor = settings.theme === "light" ? c.tech : "#38bdf8";
    const auctionBg =
      settings.theme === "light" ? "rgba(154, 116, 50, 0.09)" : "rgba(201, 169, 110, 0.10)";
    const priceData: (number | null)[] = new Array(slots.length).fill(null);
    const avgData: (number | null)[] = new Array(slots.length).fill(null);
    const volData: Array<{ value: number; itemStyle: { color: string } } | null> = new Array(
      slots.length
    ).fill(null);
    const pointByIndex = new Map<number, MinutePoint>();
    const sortedPts = [...pts].sort((a, b) =>
      normalizeMinuteTime(a.time).localeCompare(normalizeMinuteTime(b.time))
    );
    let prevPrice = preClose > 0 ? preClose : 0;
    let maxAbsPct = 2;
    for (const p of sortedPts) {
      const nt = normalizeMinuteTime(p.time);
      const idx = slotIndex.get(nt);
      if (idx === undefined) continue;
      priceData[idx] = p.price;
      avgData[idx] = p.avg_price > 0 ? p.avg_price : null;
      const isUp = prevPrice > 0 ? p.price >= prevPrice : true;
      const isAuctionSlot = nt <= "09:29" || nt >= "14:57";
      volData[idx] = {
        value: p.volume_lots,
        itemStyle: { color: isAuctionSlot ? c.gold : isUp ? c.up : c.down },
      };
      pointByIndex.set(idx, p);
      if (p.price > 0) prevPrice = p.price;
      if (preClose > 0) {
        const absPct = Math.abs(((p.price - preClose) / preClose) * 100);
        if (absPct > maxAbsPct) maxAbsPct = absPct;
      }
    }
    const pctBound = Math.ceil(maxAbsPct * 100) / 100;
    const priceMin =
      preClose > 0 ? Number((preClose * (1 - pctBound / 100)).toFixed(2)) : undefined;
    const priceMax =
      preClose > 0 ? Number((preClose * (1 + pctBound / 100)).toFixed(2)) : undefined;
    const axisText = { color: c.textMuted, fontSize: 10, fontFamily: CHART_MONO_FONT };

    const markLineData: Array<Record<string, unknown>> = [];
    if (preClose > 0) {
      markLineData.push({
        yAxis: preClose,
        lineStyle: { color: c.textMuted, type: "dashed", width: 1 },
      });
    }
    if (showAuction) {
      markLineData.push(
        {
          xAxis: "09:30",
          lineStyle: { color: c.gold, type: "dotted", width: 1, opacity: 0.55 },
        },
        {
          xAxis: "14:57",
          lineStyle: { color: c.gold, type: "dotted", width: 1, opacity: 0.55 },
        }
      );
    }

    const priceMarkArea = showAuction
      ? {
          silent: true,
          itemStyle: { color: auctionBg },
          label: {
            show: true,
            position: "insideTop",
            distance: 4,
            color: c.gold,
            fontSize: 9.5,
            fontFamily: CHART_MONO_FONT,
          },
          data: [
            [{ name: "早竞", xAxis: "09:15" }, { xAxis: "09:29" }],
            [{ name: "尾", xAxis: "14:57" }, { xAxis: "15:00" }],
          ],
        }
      : undefined;

    const volMarkArea = showAuction
      ? {
          silent: true,
          itemStyle: { color: auctionBg },
          label: { show: false },
          data: [
            [{ xAxis: "09:15" }, { xAxis: "09:29" }],
            [{ xAxis: "14:57" }, { xAxis: "15:00" }],
          ],
        }
      : undefined;

    return {
      animationDuration: 180,
      tooltip: {
        trigger: "axis",
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11.5, fontFamily: CHART_MONO_FONT },
        formatter: (raw: any) => {
          const arr = Array.isArray(raw) ? raw : [raw];
          const dataIndex =
            arr[0] && typeof arr[0].dataIndex === "number" ? arr[0].dataIndex : -1;
          const p = pointByIndex.get(dataIndex);
          if (!p) return "";
          const pct = preClose > 0 ? ((p.price - preClose) / preClose) * 100 : null;
          const pctColor =
            pct === null
              ? c.textSecondary
              : pct > 0
              ? c.up
              : pct < 0
              ? c.down
              : c.textSecondary;
          const phase = minutePhaseLabel(normalizeMinuteTime(p.time), p.phase);
          return (
            `<div style="font-family:${CHART_MONO_FONT};font-size:11.5px;line-height:1.65">` +
            `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:2px">` +
            `<span style="color:${c.textMuted}">${p.time}</span>` +
            `<span style="font-size:10px;color:${phase.isAuction ? c.gold : c.textMuted}">${phase.text}</span>` +
            `</div>` +
            `<div>价格 <b style="color:${pctColor}">${p.price.toFixed(2)}</b>${
              pct === null ? "" : ` <span style="color:${pctColor}">${fmtPct(pct)}</span>`
            }</div>` +
            `<div>均价 <span style="color:#f59e0b">${
              p.avg_price > 0 ? p.avg_price.toFixed(2) : "—"
            }</span></div>` +
            `<div>成交量 <b>${p.volume_lots.toLocaleString()}手</b>${
              p.amount_yuan > 0
                ? ` <span style="color:${c.textSecondary}">(${fmtYuan(p.amount_yuan)})</span>`
                : ""
            }</div>` +
            `</div>`
          );
        },
      },
      grid: [
        { left: 52, right: 52, top: 16, height: "61%" },
        { left: 52, right: 52, top: "74%", height: "20%" },
      ],
      xAxis: [
        {
          type: "category",
          gridIndex: 0,
          data: slots,
          boundaryGap: false,
          axisLine: { lineStyle: { color: c.border } },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: false },
        },
        {
          type: "category",
          gridIndex: 1,
          data: slots,
          boundaryGap: false,
          axisLine: { lineStyle: { color: c.border } },
          axisTick: { show: false },
          axisLabel: {
            color: c.textMuted,
            fontSize: 10,
            fontFamily: CHART_MONO_FONT,
            interval: 0,
            formatter: (value: string) => (tickLabels.has(value) ? value : ""),
          },
          splitLine: { show: false },
        },
      ],
      yAxis: [
        {
          type: "value",
          gridIndex: 0,
          scale: true,
          min: priceMin,
          max: priceMax,
          splitNumber: 3,
          axisLabel: { ...axisText, formatter: (v: number) => v.toFixed(2) },
          splitLine: { lineStyle: { color: c.border, type: "dashed" } },
        },
        {
          type: "value",
          gridIndex: 0,
          min: preClose > 0 ? -pctBound : undefined,
          max: preClose > 0 ? pctBound : undefined,
          splitNumber: 3,
          axisLabel: {
            ...axisText,
            formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(2)}%`,
          },
          splitLine: { show: false },
        },
        {
          type: "value",
          gridIndex: 1,
          splitNumber: 2,
          axisLabel: {
            color: c.textMuted,
            fontSize: 9,
            fontFamily: CHART_MONO_FONT,
            formatter: (v: number) => (v >= 10000 ? `${(v / 10000).toFixed(0)}万` : String(v)),
          },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: "分时价",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: priceData,
          smooth: false,
          symbol: "none",
          connectNulls: false,
          lineStyle: { color: priceColor, width: 1.8 },
          itemStyle: { color: priceColor },
          areaStyle: { color: priceColor, opacity: 0.12 },
          markArea: priceMarkArea as any,
          markLine:
            markLineData.length > 0
              ? {
                  silent: true,
                  symbol: "none",
                  label: { show: false },
                  data: markLineData as any,
                }
              : undefined,
        },
        {
          name: "均价",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: avgData,
          smooth: false,
          symbol: "none",
          connectNulls: false,
          lineStyle: { color: "#f59e0b", width: 1.4 },
          itemStyle: { color: "#f59e0b" },
        },
        {
          name: "成交量",
          type: "bar",
          xAxisIndex: 1,
          yAxisIndex: 2,
          data: volData,
          barWidth: "65%",
          markArea: volMarkArea as any,
        },
      ],
    };
  }, [activeMinutePoints, activeMinuteRaw, includeAuction, settings.theme]);

  const klineOption = useMemo<EChartsOption>(() => {
    const c = getThemeColors();
    const kd = activeKline;
    if (!kd || kd.bars.length === 0) return {};
    const bars = kd.bars;
    const dates = bars.map((b) => b.trade_date);
    const startValue = Math.max(0, bars.length - 90);
    const endValue = Math.max(0, bars.length - 1);
    const axisText = { color: c.textMuted, fontSize: 10, fontFamily: CHART_MONO_FONT };
    const fmtMa = (v: number | null | undefined) =>
      v === null || v === undefined ? "—" : v.toFixed(2);

    return {
      animationDuration: 180,
      legend: {
        top: 0,
        left: 52,
        itemWidth: 14,
        itemHeight: 8,
        itemGap: 10,
        textStyle: { color: c.textSecondary, fontSize: 10, fontFamily: CHART_MONO_FONT },
        data: ["MA5", "MA10", "MA20", "MA60"],
      },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "cross" },
        backgroundColor: c.bgPanel,
        borderColor: c.borderStrong,
        textStyle: { color: c.textPrimary, fontSize: 11.5, fontFamily: CHART_MONO_FONT },
        formatter: (raw: any) => {
          const arr = Array.isArray(raw) ? raw : [raw];
          const dataIndex =
            arr[0] && typeof arr[0].dataIndex === "number" ? arr[0].dataIndex : -1;
          const bar = bars[dataIndex];
          if (!bar) return "";
          const pctColor = bar.pct_change >= 0 ? KLINE_UP : KLINE_DOWN;
          return (
            `<div style="font-family:${CHART_MONO_FONT};font-size:11.5px;line-height:1.65">` +
            `<div style="color:${c.textMuted};margin-bottom:2px">${bar.trade_date}</div>` +
            `<div>开 ${bar.open.toFixed(2)} · 高 ${bar.high.toFixed(2)}</div>` +
            `<div>低 ${bar.low.toFixed(2)} · 收 <b style="color:${pctColor}">${bar.close.toFixed(
              2
            )}</b></div>` +
            `<div>涨幅 <span style="color:${pctColor}">${fmtPct(bar.pct_change)}</span></div>` +
            `<div>成交量 <b>${bar.volume_lots.toLocaleString()}手</b></div>` +
            `<div style="margin-top:3px">MA5 <span style="color:${MA_COLORS.ma5}">${fmtMa(
              kd.ma5[dataIndex]
            )}</span> · MA10 <span style="color:${MA_COLORS.ma10}">${fmtMa(
              kd.ma10[dataIndex]
            )}</span></div>` +
            `<div>MA20 <span style="color:${MA_COLORS.ma20}">${fmtMa(
              kd.ma20[dataIndex]
            )}</span> · MA60 <span style="color:${MA_COLORS.ma60}">${fmtMa(
              kd.ma60[dataIndex]
            )}</span></div>` +
            `</div>`
          );
        },
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: [
        { left: 52, right: 16, top: 26, height: "56%" },
        { left: 52, right: 16, top: "72%", height: "16%" },
      ],
      xAxis: [
        {
          type: "category",
          gridIndex: 0,
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: c.border } },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: false },
        },
        {
          type: "category",
          gridIndex: 1,
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: c.border } },
          axisTick: { show: false },
          axisLabel: { ...axisText, formatter: (value: string) => value.slice(5) },
          splitLine: { show: false },
        },
      ],
      yAxis: [
        {
          type: "value",
          gridIndex: 0,
          scale: true,
          splitNumber: 3,
          axisLabel: { ...axisText, formatter: (v: number) => v.toFixed(2) },
          splitLine: { lineStyle: { color: c.border, type: "dashed" } },
        },
        {
          type: "value",
          gridIndex: 1,
          scale: true,
          splitNumber: 2,
          axisLabel: {
            color: c.textMuted,
            fontSize: 9,
            fontFamily: CHART_MONO_FONT,
            formatter: (v: number) => (v >= 10000 ? `${(v / 10000).toFixed(0)}万` : String(v)),
          },
          splitLine: { show: false },
        },
      ],
      dataZoom: [
        { type: "inside", xAxisIndex: [0, 1], startValue, endValue },
        {
          type: "slider",
          xAxisIndex: [0, 1],
          bottom: 4,
          height: 14,
          startValue,
          endValue,
          borderColor: c.border,
          backgroundColor: "transparent",
          fillerColor: "rgba(78,140,255,0.14)",
          handleStyle: { color: c.tech },
          textStyle: { color: c.textMuted, fontSize: 9 },
          dataBackground: {
            lineStyle: { color: c.border },
            areaStyle: { color: "rgba(78,140,255,0.08)" },
          },
        },
      ],
      series: [
        {
          name: "日K",
          type: "candlestick",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: bars.map((b) => [b.open, b.close, b.low, b.high]),
          itemStyle: {
            color: KLINE_UP,
            color0: KLINE_DOWN,
            borderColor: KLINE_UP,
            borderColor0: KLINE_DOWN,
          },
        },
        {
          name: "MA5",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: kd.ma5,
          symbol: "none",
          smooth: true,
          lineStyle: { color: MA_COLORS.ma5, width: 1.2 },
          itemStyle: { color: MA_COLORS.ma5 },
        },
        {
          name: "MA10",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: kd.ma10,
          symbol: "none",
          smooth: true,
          lineStyle: { color: MA_COLORS.ma10, width: 1.2 },
          itemStyle: { color: MA_COLORS.ma10 },
        },
        {
          name: "MA20",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: kd.ma20,
          symbol: "none",
          smooth: true,
          lineStyle: { color: MA_COLORS.ma20, width: 1.2 },
          itemStyle: { color: MA_COLORS.ma20 },
        },
        {
          name: "MA60",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: kd.ma60,
          symbol: "none",
          smooth: true,
          lineStyle: { color: MA_COLORS.ma60, width: 1.2 },
          itemStyle: { color: MA_COLORS.ma60 },
        },
        {
          name: "成交量",
          type: "bar",
          xAxisIndex: 1,
          yAxisIndex: 1,
          barWidth: "65%",
          data: bars.map((b) => ({
            value: b.volume_lots,
            itemStyle: { color: b.close >= b.open ? KLINE_UP : KLINE_DOWN },
          })),
        },
      ],
    };
  }, [activeKline, settings.theme]);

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

  const handleForceRefresh = () => {
    if (!selectedFocusCode) return;
    void loadDetail(selectedFocusCode, true);
    if (!isReplayMode && !selectedDate && chartTab === "minute") {
      void loadChart(selectedFocusCode, "minute");
    }
  };

  return (
    <ThreePaneSplit
      className="focus-layout"
      testIdPrefix="focus"
      defaultLeft={256}
      defaultRight={278}
      minLeft={200}
      maxLeft={420}
      minCenter={360}
      minRight={220}
      maxRight={440}
      left={
      <div className="panel">
        <div className="panel-head" style={{ flexDirection: "column", alignItems: "stretch", gap: 7 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
            <h2 className="panel-title">L3 焦点池 ({filteredList.length})</h2>
            <span className="muted mono" style={{ fontSize: 10.5, whiteSpace: "nowrap", flexShrink: 0 }}>
              {isReplayMode ? `复盘 ${selectedDate}` : `${health?.trade_date ?? ""}`}
            </span>
          </div>

          <div className="seg-group focus-filter-group" style={{ width: "100%" }}>
            {(
              [
                ["all", "全部"],
                ["limit_up", "涨停"],
                ["broken", "炸板"],
                ["gain", "累涨"],
                ["watchlist", "自选"],
              ] as Array<[FocusFilter, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={`seg-btn ${filter === id ? "active" : ""}`}
                style={{ flex: 1, paddingInline: 2, whiteSpace: "nowrap" }}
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
              const openKline = () => {
                setSelectedFocusCode(s.code);
                setChartTab("kline");
              };
              return (
                <div
                  key={s.code}
                  className={`focus-row ${isSel ? "active" : ""}`}
                  data-stock-code={s.code} data-stock-name={s.name}
                  tabIndex={0}
                  aria-current={isSel}
                  title="单击查看详情，双击或回车查看日 K"
                  onClick={() => setSelectedFocusCode(s.code)}
                  onDoubleClick={openKline}
                  onKeyDown={(e) => {
                    if (e.target !== e.currentTarget || e.key !== "Enter" || e.nativeEvent.isComposing) return;
                    e.preventDefault();
                    openKline();
                  }}
                >
                  <div className="focus-row-top">
                    <span className="focus-row-name">{s.name || s.code}</span>
                    <span
                      className={`mono ${pctClass(s.quote?.pct_change)}`}
                      style={{ fontWeight: 600 }}
                    >
                      {fmtPct(s.quote?.pct_change)}
                    </span>
                  </div>
                  <TriggerBadges stock={s} />
                  {ranked.has(s.code) && (
                    <button
                      type="button"
                      className="badge gold"
                      style={{ alignSelf: "flex-start", cursor: "pointer" }}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedFocusCode(s.code);
                        setChartTab("dragon");
                      }}
                      onDoubleClick={(e) => e.stopPropagation()}
                      title="点开个股龙虎榜"
                    >
                      榜 {dragons.views[0].day.slice(5)}
                    </button>
                  )}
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
      }
      center={
      <div className="panel">
        {selectedFocusCode ? (
          <>
            <div className="focus-header-strip" data-stock-code={selectedFocusCode} data-stock-name={displayName}>
              <div className="focus-header-main">
                <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap" }}>
                  <strong style={{ fontSize: 16, whiteSpace: "nowrap" }}>
                    {displayName}
                  </strong>
                  {merged && <TriggerBadges stock={merged} />}
                  {merged?.expires_on && <span className="muted" style={{ fontSize: 11 }}>
                    留池至 {merged.expires_on}
                  </span>}
                  <span className="mono muted" style={{ whiteSpace: "nowrap" }}>
                    {selectedFocusCode}
                    {!isReplayMode && quote?.market ? ` · ${quote.market.toUpperCase()}` : ""}
                  </span>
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
                    onClick={handleForceRefresh}
                    title={
                      isReplayMode
                        ? "历史复盘模式禁用强制刷新"
                        : "立即刷新五档与最近分笔"
                    }
                  >
                    <RefreshCw size={11} />
                    {refreshing ? "拉取中" : "强刷"}
                  </button>
                </div>

                <div className="secondary focus-meta-line">
                  <span>
                    流通市值 <span className="mono">{fmtYuan(quote?.float_market_cap_yuan)}</span>
                  </span>
                  <span className="muted">·</span>
                  <span>
                    换手{" "}
                    <span className="mono">
                      {quote?.turnover_rate ? `${quote.turnover_rate.toFixed(2)}%` : "—"}
                    </span>
                  </span>
                  <span className="muted">·</span>
                  <span>
                    封流比{" "}
                    <span className="mono gold">
                      {merged?.seal_float_ratio ? fmtRatioPct(merged.seal_float_ratio, 2) : "—"}
                    </span>
                  </span>
                  <span className="muted">·</span>
                  <span>
                    开板{" "}
                    <span className={`mono ${(merged?.open_count ?? 0) > 0 ? "warn" : ""}`}>
                      {merged?.open_count ?? 0}次
                    </span>
                  </span>
                </div>
              </div>

              <div className="focus-header-price">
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

            <div
              className="panel-head"
              style={{ borderBottom: "none", paddingBottom: 0, flexWrap: "wrap" }}
            >
              <div
                className="seg-group"
                role="tablist"
                aria-label="焦点图表模式"
                data-testid="focus-chart-tabs"
              >
                {(
                  [
                    ["minute", "分时"],
                    ["kline", "日K"],
                    ["seal", "封单轨迹"],
                    ["dragon", "龙虎榜"],
                  ] as Array<[FocusChartTab, string]>
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    role="tab"
                    aria-selected={chartTab === id}
                    data-testid={`chart-tab-${id}`}
                    className={`seg-btn ${chartTab === id ? "active" : ""}`}
                    onClick={() => setChartTab(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 6,
                  flexWrap: "wrap",
                  justifyContent: "flex-end",
                }}
              >
                {chartTab === "minute" && (
                  <button
                    type="button"
                    data-testid="minute-auction-toggle"
                    className={`seg-btn ${includeAuction ? "active" : ""}`}
                    style={{
                      height: 22,
                      padding: "0 8px",
                      fontSize: 10.5,
                      border: "1px solid var(--sa-border-strong)",
                      borderRadius: "var(--sa-radius-ctrl)",
                    }}
                    onClick={() => setIncludeAuction((v) => !v)}
                    title="显示/隐藏早盘集合竞价 (09:15–09:29) 与尾盘集合竞价 (14:57–15:00)"
                  >
                    {includeAuction
                      ? hasOpenAuctionPoints
                        ? "含竞价 09:15–15:00"
                        : "含竞价"
                      : "仅连续 09:30–15:00"}
                  </button>
                )}
                {chartTab === "kline" && (
                  <>
                    <span className="mono" style={{ fontSize: 10, color: MA_COLORS.ma5 }}>
                      MA5
                    </span>
                    <span className="mono" style={{ fontSize: 10, color: MA_COLORS.ma10 }}>
                      MA10
                    </span>
                    <span className="mono" style={{ fontSize: 10, color: MA_COLORS.ma20 }}>
                      MA20
                    </span>
                    <span className="mono" style={{ fontSize: 10, color: MA_COLORS.ma60 }}>
                      MA60
                    </span>
                    <span className="badge mono">
                      {activeKline?.resp.adjust === "none" ? "不复权" : "前复权"} ·{" "}
                      {selectedDate ? `截至 ${selectedDate}` : "320日"}
                    </span>
                  </>
                )}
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
            </div>

            <div
              className="panel-body focus-chart-body"
              style={{ paddingTop: 6 }}
              data-testid="focus-chart-body"
            >
              {chartTab === "dragon" ? (
                <StockBoard code={selectedFocusCode} data={dragons} />
              ) : chartTab === "seal" ? (
                sealHistory.length > 0 ? (
                  <EChart
                    option={sealOption}
                    themeKey={settings.theme}
                    style={{ flex: 1, minHeight: 0, height: "auto" }}
                  />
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
                )
              ) : chartTab === "minute" ? (
                loadingChart && activeMinutePoints.length === 0 ? (
                  <div className="empty-state" style={{ height: "100%", justifyContent: "center" }}>
                    <span>正在加载分时数据...</span>
                  </div>
                ) : activeMinuteRaw && !activeMinuteRaw.available ? (
                  <div
                    className="empty-state"
                    data-testid="minute-unavailable"
                    style={{ height: "100%", justifyContent: "center" }}
                  >
                    <span>
                      {isReplayMode || selectedDate
                        ? `历史复盘日 ${selectedDate} 暂未归档分钟分时，可切换「日K」查看截至当日的历史走势`
                        : `分时数据暂不可用${
                            activeMinuteRaw.missing_reason
                              ? `：${activeMinuteRaw.missing_reason}`
                              : ""
                          }`}
                    </span>
                  </div>
                ) : activeMinutePoints.length > 0 ? (
                  <EChart
                    option={minuteOption}
                    themeKey={settings.theme}
                    style={{ flex: 1, minHeight: 0, height: "auto" }}
                  />
                ) : (
                  <div
                    className="empty-state"
                    data-testid="minute-empty"
                    style={{ height: "100%", justifyContent: "center" }}
                  >
                    <span>
                      {isReplayMode || selectedDate
                        ? `历史复盘日 ${selectedDate} 暂未归档分钟分时，可切换「日K」查看截至当日的历史走势`
                        : `暂无当日分时数据${
                            minuteData?.missing_reason ? `：${minuteData.missing_reason}` : ""
                          }`}
                    </span>
                  </div>
                )
              ) : loadingChart && !activeKline ? (
                <div className="empty-state" style={{ height: "100%", justifyContent: "center" }}>
                  <span>正在加载前复权日 K 线...</span>
                </div>
              ) : activeKline && activeKline.bars.length > 0 ? (
                <EChart
                  option={klineOption}
                  themeKey={settings.theme}
                  style={{ flex: 1, minHeight: 0, height: "auto" }}
                />
              ) : (
                <div
                  className="empty-state"
                  data-testid="kline-empty"
                  style={{ height: "100%", justifyContent: "center" }}
                >
                  <span>
                    {isReplayMode || selectedDate
                      ? `历史复盘日 ${selectedDate} 冷库暂无截至当日的历史日 K 归档`
                      : `暂无日 K 数据${
                          klineData?.missing_reason ? `：${klineData.missing_reason}` : ""
                        }`}
                  </span>
                </div>
              )}
            </div>

            {isReplayMode && (
              <div
                className="panel-body"
                style={{ paddingTop: 0, paddingBottom: 8, flex: "0 0 auto" }}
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
                <div className="m-label" title="大单主动买">大单主动买</div>
                <div className="m-val mono up">{fmtYuan(largeSummary.buy, true)}</div>
              </div>
              <div className="focus-metric-cell">
                <div className="m-label" title="大单主动卖">大单主动卖</div>
                <div className="m-val mono down">
                  {largeSummary.sell > 0 ? `-${fmtYuan(largeSummary.sell)}` : "—"}
                </div>
              </div>
              <div className="focus-metric-cell">
                <div className="m-label" title="大单净额">大单净额</div>
                <div className={`m-val mono ${pctClass(largeSummary.net)}`}>
                  {fmtYuan(largeSummary.net, true)}
                </div>
              </div>
              <div className="focus-metric-cell">
                <div className="m-label" title="大单笔数 (≥50万)">大单笔数 (≥50万)</div>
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
      }
      right={
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">{isReplayMode ? "历史复盘五档盘口" : "实时五档盘口"}</h2>
          {!isReplayMode && quote?.quote_time?.length === 14 && (
            <span className="mono muted" style={{fontSize: 11}} title="上游盘口时间">
              {quote.quote_time.slice(8,10)}:{quote.quote_time.slice(10,12)}:{quote.quote_time.slice(12)}
            </span>
          )}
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
          <h2 className="panel-title" style={{whiteSpace:"nowrap"}}>分笔成交 ({visibleTicks.length})</h2>
          {!isReplayMode && activeDetail?.ticks_fetched_at && (
            <span className="mono muted" style={{fontSize: 10}} title="最近成功获取分笔的时间，成交时刻见各行">
              {activeDetail.ticks_fetched_at.slice(11, 19)}
            </span>
          )}
          <button
            type="button"
            className={`seg-btn ${largeOnly ? "active" : ""}`}
            style={{ border: "1px solid var(--sa-border)", whiteSpace: "nowrap", flexShrink: 0 }}
            title="按空格键切换大单筛选"
            onClick={() => setLargeOnly((v) => !v)}
          >
            仅看大单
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
            visibleTicks.slice(0, isReplayMode ? 200 : 600).map((tk, idx) => (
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
      }
    />
  );
}
