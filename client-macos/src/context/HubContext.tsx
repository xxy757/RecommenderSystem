import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { ApiError, HubApiClient } from "../services/api";
import {
  type AppSettings,
  getActiveBaseUrl,
  loadSettings,
  saveSettings,
  type ServerProfileId,
} from "../services/config";
import {
  getKeychainToken,
  sendDesktopNotification,
  setKeychainToken,
  updateTraySummary,
} from "../services/native";
import { HubWSManager, type WSStatus } from "../services/ws";
import type {
  AlertEvent,
  FocusStockState,
  FollowedSeat,
  MarketOverview,
  NavWorkbenchId,
  SectorInfo,
  SentimentPoint,
  SystemHealth,
} from "../types/api";

export type SentimentVersion = "market.sentiment.v2" | "market.sentiment.v1";

interface HubContextValue {
  settings: AppSettings;
  updateSettings: (updater: (prev: AppSettings) => AppSettings) => void;
  tokenLoaded: boolean;
  hasToken: boolean;
  saveProfileToken: (profile: ServerProfileId, token: string) => Promise<void>;
  api: HubApiClient;
  ws: HubWSManager;
  wsStatus: WSStatus;
  wsReconnectAttempt: number;
  health: SystemHealth | null;
  healthLatencyMs: number | null;
  authError: string | null;
  connError: string | null;
  refreshHealthAndCore: () => Promise<void>;

  canGoBack: boolean;
  canGoForward: boolean;
  goBack: () => void;
  goForward: () => void;
  activeView: NavWorkbenchId;
  setActiveView: (v: NavWorkbenchId) => void;
  sectorTab: "linkage" | "flow";
  setSectorTab: (tab: "linkage" | "flow") => void;
  dragonTab: "board" | "seats";
  setDragonTab: (tab: "board" | "seats") => void;
  selectedSeatId: string;
  setSelectedSeatId: (id: string) => void;
  dragonStockCode: string;
  setDragonStockCode: (code: string) => void;
  openSeatTracker: (seatId?: string) => void;
  openDragonBoard: (stockCode?: string) => void;
  followedSeats: FollowedSeat[];
  followedSeatMap: Map<string, FollowedSeat>;
  toggleFollowSeat: (seat: {
    seat_id: string;
    seat_kind: "dept" | "hot_money";
    seat_name: string;
    note?: string;
  }) => Promise<void>;
  saveSeatNote: (
    seat: { seat_id: string; seat_kind: "dept" | "hot_money"; seat_name: string },
    note: string
  ) => Promise<void>;
  selectedDate: string; // "" means live / effective trade date
  setSelectedDate: (d: string) => void;
  isReplayMode: boolean;
  replayLoading: boolean;
  sentimentVersion: SentimentVersion;
  setSentimentVersion: (v: SentimentVersion) => void;

  overview: MarketOverview | null;
  intradaySentiment: SentimentPoint[];
  alerts: AlertEvent[];
  watchlist: string[];
  focusList: FocusStockState[];
  liveConceptSectors: SectorInfo[];
  liveIndustrySectors: SectorInfo[];

  selectedFocusCode: string;
  setSelectedFocusCode: (code: string) => void;
  chartTab: FocusChartTab;
  setChartTab: (tab: FocusChartTab) => void;
  jumpToFocusStock: (code: string, tab?: FocusChartTab) => void;
  toggleWatchlist: (code: string) => Promise<void>;

  toast: string | null;
  showToast: (msg: string) => void;
}

const HubContext = createContext<HubContextValue | null>(null);

function isReplayResponseFor(responseDate: string, reqDate: string, mode?: string): boolean {
  if (mode && mode !== "replay") return false;
  return responseDate === reqDate;
}

type FocusChartTab = "minute" | "kline" | "seal" | "dragon";

export function HubProvider({ children }: { children: React.ReactNode }) {
  const [settings, setSettings] = useState<AppSettings>(() => loadSettings());
  const [token, setToken] = useState<string>("");
  const [tokenLoaded, setTokenLoaded] = useState<boolean>(false);

  const [history, setHistory] = useState<{ views: NavWorkbenchId[]; index: number }>({
    views: ["market"], index: 0,
  });
  const activeView = history.views[history.index];
  const setActiveView = useCallback((view: NavWorkbenchId) => {
    setHistory(h => {
      if (h.views[h.index] === view) return h;
      const views = [...h.views.slice(0, h.index + 1), view].slice(-50);
      return { views, index: views.length - 1 };
    });
  }, []);
  const goBack = useCallback(() => {
    setHistory(h => h.index > 0 ? { ...h, index: h.index - 1 } : h);
  }, []);
  const goForward = useCallback(() => {
    setHistory(h => h.index + 1 < h.views.length ? { ...h, index: h.index + 1 } : h);
  }, []);
  const [sectorTab, setSectorTab] = useState<"linkage" | "flow">("linkage");
  const [dragonTab, setDragonTab] = useState<"board" | "seats">("board");
  const [selectedSeatId, setSelectedSeatId] = useState<string>("");
  const [dragonStockCode, setDragonStockCode] = useState<string>("");
  const [followedSeats, setFollowedSeats] = useState<FollowedSeat[]>([]);

  const openSeatTracker = useCallback((seatId?: string) => {
    if (seatId) setSelectedSeatId(seatId);
    setDragonTab("seats");
    setActiveView("dragon");
  }, []);

  const openDragonBoard = useCallback((stockCode?: string) => {
    if (stockCode) setDragonStockCode(stockCode);
    setDragonTab("board");
    setActiveView("dragon");
  }, []);
  const [selectedDate, setSelectedDateState] = useState<string>("");
  const [selectedFocusCode, setSelectedFocusCode] = useState<string>("");
  const [sentimentVersion, setSentimentVersion] = useState<SentimentVersion>(
    "market.sentiment.v2"
  );

  const [wsStatus, setWsStatus] = useState<WSStatus>("disconnected");
  const [wsReconnectAttempt, setWsReconnectAttempt] = useState<number>(0);
  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [healthLatencyMs, setHealthLatencyMs] = useState<number | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);
  const [connError, setConnError] = useState<string | null>(null);

  // Live slots are only mutated by live fetch + WebSocket frames.
  const [liveOverview, setLiveOverview] = useState<MarketOverview | null>(null);
  const [liveIntradaySentiment, setLiveIntradaySentiment] = useState<SentimentPoint[]>([]);
  const [liveFocusList, setLiveFocusList] = useState<FocusStockState[]>([]);
  // Replay slots are bound strictly to selectedDate + sentimentVersion.
  const [replayOverview, setReplayOverview] = useState<MarketOverview | null>(null);
  const [replayFocusList, setReplayFocusList] = useState<FocusStockState[]>([]);
  const [replayIntradaySentiment, setReplayIntradaySentiment] = useState<SentimentPoint[]>([]);
  const [replayLoading, setReplayLoading] = useState<boolean>(false);

  const [alerts, setAlerts] = useState<AlertEvent[]>([]);
  const [watchlist, setWatchlist] = useState<string[]>([]);
  const [liveConceptSectors, setLiveConceptSectors] = useState<SectorInfo[]>([]);
  const [liveIndustrySectors, setLiveIndustrySectors] = useState<SectorInfo[]>([]);
  const [toast, setToast] = useState<string | null>(null);

  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const watchlistRef = useRef(watchlist);
  watchlistRef.current = watchlist;
  const followedSeatsRef = useRef(followedSeats);
  followedSeatsRef.current = followedSeats;
  const selectedFocusCodeRef = useRef(selectedFocusCode);
  selectedFocusCodeRef.current = selectedFocusCode;
  const selectedDateRef = useRef(selectedDate);
  selectedDateRef.current = selectedDate;
  const replaySeqRef = useRef(0);
  const replayAbortRef = useRef<AbortController | null>(null);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToast(null), 2600);
  }, []);

  const baseUrl = useMemo(() => getActiveBaseUrl(settings), [settings]);
  const apiRef = useRef<HubApiClient>(new HubApiClient(baseUrl, token));
  const wsRef = useRef<HubWSManager>(new HubWSManager());

  // Sync theme to document root
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", settings.theme);
    saveSettings(settings);
  }, [settings]);

  // Load macOS Keychain token whenever active profile changes
  useEffect(() => {
    let cancelled = false;
    setTokenLoaded(false);
    getKeychainToken(settings.activeProfile)
      .then((tk) => {
        if (!cancelled) {
          setToken(tk);
          setTokenLoaded(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setToken("");
          setTokenLoaded(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [settings.activeProfile]);

  // Child pages fetch data in passive effects after credentials are ready.
  useLayoutEffect(() => {
    apiRef.current.updateAuth(baseUrl, token);
  }, [baseUrl, token]);

  const updateSettings = useCallback((updater: (prev: AppSettings) => AppSettings) => {
    setSettings((prev) => updater(prev));
  }, []);

  const saveProfileToken = useCallback(
    async (profile: ServerProfileId, nextToken: string) => {
      await setKeychainToken(profile, nextToken);
      if (profile === settingsRef.current.activeProfile) {
        setToken(nextToken.trim());
        apiRef.current.updateAuth(getActiveBaseUrl(settingsRef.current), nextToken.trim());
      }
    },
    []
  );

  // A slow REST bootstrap must not overwrite WS updates received while it ran.
  const focusSequence = useRef(0);
  const focusFrames = useRef(new Map<string, number>());
  const acceptFocusList = useCallback((rows: FocusStockState[], started: number, keepOrder = false) => {
    const newer = new Set(rows.filter(s => (focusFrames.current.get(s.code) ?? 0) > started).map(s => s.code));
    setLiveFocusList(prev => {
      const incoming = new Map(rows.map(s => [s.code, s]));
      if (newer.size) {
        for (const s of prev) if (newer.has(s.code)) incoming.set(s.code, s);
      }
      if (!keepOrder) return [...incoming.values()];
      const result: FocusStockState[] = [];
      for (const s of prev) {
        const fresh = incoming.get(s.code);
        if (fresh) result.push(fresh);
        incoming.delete(s.code);
      }
      return [...result, ...incoming.values()];
    });
  }, []);

  const fetchCoreData = useCallback(async () => {
    const started = focusSequence.current;
    const api = apiRef.current;
    const t0 = performance.now();
    try {
      const h = await api.getHealth();
      setHealth(h);
      setHealthLatencyMs(Math.round(performance.now() - t0));
      setConnError(null);
    } catch (err) {
      setHealth(null);
      setHealthLatencyMs(null);
      setConnError(err instanceof Error ? err.message : "无法连接到 Go 数据中台");
      return;
    }

    try {
      const [ov, sent, al, wl, fl, fs] = await Promise.all([
        api.getMarketOverview(),
        api.getSentimentIntraday(),
        api.getAlerts(80),
        api.getWatchlist(),
        api.getFocusList(),
        api.getFollowedSeats().catch(() => ({ items: [] })),
      ]);
      setAuthError(null);
      // Only live slots are refreshed here; replay slots remain isolated.
      setLiveOverview(ov);
      setLiveIntradaySentiment(sent.points ?? []);
      setAlerts(al.items ?? []);
      setWatchlist(wl.codes ?? []);
      setFollowedSeats(fs.items ?? []);
      acceptFocusList(fl.items ?? [], started);
      if (fl.items?.length && !selectedFocusCodeRef.current) {
        setSelectedFocusCode(fl.items[0].code);
      }
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setAuthError(err.message);
      } else {
        setConnError(err instanceof Error ? err.message : "数据加载失败");
      }
    }
  }, []);

  // Connect WebSocket + initial fetch once Keychain token is loaded
  useEffect(() => {
    if (!tokenLoaded) return;
    apiRef.current.updateAuth(baseUrl, token);
    void fetchCoreData();

    const ws = wsRef.current;
    ws.connect(baseUrl, token);

    const offStatus = ws.onStatus((st, attempt) => {
      setWsStatus(st);
      setWsReconnectAttempt(attempt);
    });

    const offReconn = ws.onReconnected(() => {
      // Gap-fill missed minutes immediately after reconnect (C-2)
      void fetchCoreData();
      showToast("WebSocket 已重连，正在刷新行情");
    });

    let loadingPool = false;
    let closed = false;
    const offMsg = ws.onMessage((env) => {
      // Incoming WS frames ONLY update live slots, never replay state.
      if (env.channel === "market_overview" && env.data) {
        setLiveOverview(env.data as MarketOverview);
      } else if (env.channel === "sentiment" && env.data) {
        const pt = env.data as SentimentPoint;
        setLiveIntradaySentiment((prev) => {
          if (prev.length > 0 && prev[prev.length - 1].time_label === pt.time_label) {
            return [...prev.slice(0, -1), pt];
          }
          return [...prev, pt];
        });
      } else if (env.channel === "alerts" && Array.isArray(env.data)) {
        const incoming = env.data as AlertEvent[];
        setAlerts((prev) => {
          const seen = new Set(prev.map((x) => x.id));
          const fresh = incoming.filter((x) => !seen.has(x.id));
          if (fresh.length === 0) return prev;

          // Native macOS alert notification for key events (C-6)
          const cfg = settingsRef.current;
          const wlSet = new Set(watchlistRef.current);
          for (const ev of fresh) {
            const isBroken =
              ev.event_type.includes("broken") ||
              ev.event_name.includes("炸板") ||
              ev.event_name.includes("打开涨停");
            const isSweep =
              ev.event_type.includes("limit_up") || ev.event_name.includes("封涨停");
            if (cfg.notifyBrokenLimit && isBroken && (wlSet.has(ev.code) || ev.source === "delta")) {
              void sendDesktopNotification(
                `炸板提醒 · ${ev.name} (${ev.code})`,
                `${ev.event_name} ${ev.detail}`
              );
            } else if (cfg.notifyLargeSweep && isSweep && ev.amount_yuan >= 30_000_000) {
              void sendDesktopNotification(
                `大单封板 · ${ev.name} (${ev.code})`,
                `${ev.event_name} ${ev.detail}`
              );
            }
          }
          return [...fresh, ...prev].slice(0, 150);
        });
      } else if (env.channel === "sectors_concept" && Array.isArray(env.data)) {
        setLiveConceptSectors(env.data as SectorInfo[]);
      } else if (env.channel === "sectors_industry" && Array.isArray(env.data)) {
        setLiveIndustrySectors(env.data as SectorInfo[]);
      } else if (env.channel === "focus_updates" && env.data) {
        const { items, membership } = env.data as {
          items: {code: string; price: number; pct: number; seal: number; net: number; open: number; tags: string}[];
          membership: boolean;
        };
        const seq = ++focusSequence.current;
        for (const r of items) focusFrames.current.set(r.code, seq);
        const byCode = new Map(items.map(r => [r.code, r]));
        setLiveFocusList(prev => prev.map(stock => {
          const r = byCode.get(stock.code);
          if (!r) return stock;
          return { ...stock, bid1_seal_yuan: r.seal, net_large_yuan: r.net, open_count: r.open,
            tags: r.tags ? r.tags.split(",") : [],
            quote: stock.quote && r.price > 0 ? { ...stock.quote, price: r.price, pct_change: r.pct } : stock.quote };
        }));
        if (membership && !loadingPool) {
          loadingPool = true;
          void apiRef.current.getFocusList().then(fl => {
            if (closed) return;
            acceptFocusList(fl.items, seq, true);
          }).catch(() => {}).finally(() => { loadingPool = false; });
        }
      } else if (env.channel.startsWith("focus:") && env.data) {
        const updated = env.data as FocusStockState;
        focusFrames.current.set(updated.code, ++focusSequence.current);
        setLiveFocusList((prev) => {
          const idx = prev.findIndex((x) => x.code === updated.code);
          if (idx < 0) return [updated, ...prev];
          const copy = [...prev];
          copy[idx] = { ...copy[idx], ...updated };
          return copy;
        });
      }
    });

    const healthTimer = setInterval(() => {
      const t0 = performance.now();
      apiRef.current
        .getHealth()
        .then((h) => {
          setHealth(h);
          setHealthLatencyMs(Math.round(performance.now() - t0));
          setConnError(null);
        })
        .catch(() => {
          setHealthLatencyMs(null);
        });
    }, 15000);

    return () => {
      closed = true;
      offStatus();
      offReconn();
      offMsg();
      clearInterval(healthTimer);
      ws.disconnect();
    };
  }, [baseUrl, token, tokenLoaded, fetchCoreData, showToast]);

  // Selected date change: immediately clear stale replay slots, invalidate in-flight
  // replay queries, then fetch the exact historical slice for this date/version.
  const setSelectedDate = useCallback(
    (d: string) => {
      const next = d || "";
      if (selectedDateRef.current === next) return;
      const prev = selectedDateRef.current;
      selectedDateRef.current = next;

      replayAbortRef.current?.abort();
      replayAbortRef.current = null;
      replaySeqRef.current += 1;

      setReplayOverview(null);
      setReplayFocusList([]);
      setReplayIntradaySentiment([]);
      setReplayLoading(Boolean(next));
      setSelectedDateState(next);

      if (prev !== "" && next === "") {
        // Switching back from replay: immediately restore live slots and refresh live data.
        void fetchCoreData();
      }
    },
    [fetchCoreData]
  );

  useEffect(() => {
    replayAbortRef.current?.abort();
    replayAbortRef.current = null;
    const seq = ++replaySeqRef.current;
    const date = selectedDate;

    // Clear immediately on every date/version change so D1 data never renders under D2.
    setReplayOverview(null);
    setReplayFocusList([]);
    setReplayIntradaySentiment([]);

    if (!date || !tokenLoaded) {
      setReplayLoading(false);
      return;
    }

    const controller = new AbortController();
    replayAbortRef.current = controller;
    setReplayLoading(true);
    const api = apiRef.current;
    const version = sentimentVersion;

    Promise.all([
      api.getMarketOverview({ date, version, readonly: true, signal: controller.signal }),
      api.getFocusList(date, controller.signal),
      api.getSentimentIntraday(date, { version, signal: controller.signal }),
    ])
      .then(([ov, fl, intra]) => {
        if (seq !== replaySeqRef.current || date !== selectedDateRef.current) return;
        if (isReplayResponseFor(ov.trade_date, date, ov.mode)) {
          setReplayOverview(ov);
        } else {
          setReplayOverview(null);
        }
        if (isReplayResponseFor(fl.trade_date, date, fl.mode)) {
          setReplayFocusList(fl.items ?? []);
        } else {
          setReplayFocusList([]);
        }
        if (isReplayResponseFor(intra.trade_date, date, intra.mode)) {
          setReplayIntradaySentiment(intra.points ?? []);
        } else {
          setReplayIntradaySentiment([]);
        }
      })
      .catch((err) => {
        if (seq !== replaySeqRef.current) return;
        if (err instanceof ApiError && err.status === 499) return;
        setReplayOverview(null);
        setReplayFocusList([]);
        setReplayIntradaySentiment([]);
      })
      .finally(() => {
        if (seq === replaySeqRef.current) setReplayLoading(false);
      });

    return () => {
      controller.abort();
    };
  }, [selectedDate, sentimentVersion, tokenLoaded, baseUrl, token]);

  // Sync macOS menu bar tray summary when enabled (C-6) using live overview only.
  useEffect(() => {
    if (!settings.traySummaryEnabled) {
      void updateTraySummary(false, "");
      return;
    }
    let label = "StockAdvisor";
    if (liveOverview) {
      const scoreText =
        liveOverview.sentiment_score === null || liveOverview.sentiment_score === undefined
          ? "暂无数据"
          : liveOverview.sentiment_score.toFixed(0);
      label = `情绪 ${scoreText} · 涨停 ${liveOverview.limit_up_count}`;
    }
    void updateTraySummary(true, label);
  }, [settings.traySummaryEnabled, liveOverview]);

  const [chartTab, setChartTab] = useState<FocusChartTab>("minute");
  const jumpToFocusStock = useCallback((code: string, tab: FocusChartTab = "minute") => {
    setChartTab(tab);
    setSelectedFocusCode(code);
    setActiveView("focus");
  }, []);

  const toggleWatchlist = useCallback(
    async (code: string) => {
      const exists = watchlistRef.current.includes(code);
      try {
        if (exists) {
          await apiRef.current.removeWatchlist(code);
          setWatchlist((prev) => prev.filter((c) => c !== code));
          showToast(`已移出自选关注池：${code}`);
        } else {
          await apiRef.current.addWatchlist(code);
          setWatchlist((prev) => (prev.includes(code) ? prev : [...prev, code]));
          showToast(`已加入 L3 自选关注池：${code}`);
        }
        // Refresh live focus list so tags reflect watchlist change
        const started = focusSequence.current;
        const fl = await apiRef.current.getFocusList();
        acceptFocusList(fl.items ?? [], started, true);
      } catch (err) {
        showToast(err instanceof Error ? `自选操作失败：${err.message}` : "自选操作失败");
      }
    },
    [showToast]
  );

  const followedSeatMap = useMemo(
    () => new Map(followedSeats.map((s) => [s.seat_id, s])),
    [followedSeats]
  );

  const toggleFollowSeat = useCallback(
    async (seat: {
      seat_id: string;
      seat_kind: "dept" | "hot_money";
      seat_name: string;
      note?: string;
    }) => {
      const existing = followedSeatsRef.current.find((x) => x.seat_id === seat.seat_id);
      try {
        if (existing) {
          await apiRef.current.removeFollowedSeat(seat.seat_id);
          setFollowedSeats((prev) => prev.filter((x) => x.seat_id !== seat.seat_id));
          showToast(`已取消关注席位：${seat.seat_name || seat.seat_id}`);
        } else {
          const res = await apiRef.current.upsertFollowedSeat(seat.seat_id, {
            seat_kind: seat.seat_kind,
            seat_name: seat.seat_name,
            note: seat.note ?? "",
          });
          setFollowedSeats((prev) => [
            res.item,
            ...prev.filter((x) => x.seat_id !== res.item.seat_id),
          ]);
          showToast(`已关注席位：${seat.seat_name || seat.seat_id}`);
        }
      } catch (err) {
        showToast(err instanceof Error ? `席位关注操作失败：${err.message}` : "席位关注操作失败");
      }
    },
    [showToast]
  );

  const saveSeatNote = useCallback(
    async (
      seat: { seat_id: string; seat_kind: "dept" | "hot_money"; seat_name: string },
      note: string
    ) => {
      try {
        const res = await apiRef.current.upsertFollowedSeat(seat.seat_id, {
          seat_kind: seat.seat_kind,
          seat_name: seat.seat_name,
          note: note.trim(),
        });
        setFollowedSeats((prev) => [
          res.item,
          ...prev.filter((x) => x.seat_id !== res.item.seat_id),
        ]);
        showToast("已保存席位备注");
      } catch (err) {
        showToast(err instanceof Error ? `保存备注失败：${err.message}` : "保存备注失败");
      }
    },
    [showToast]
  );

  const isReplayMode = Boolean(
    selectedDate && (!health?.trade_date || selectedDate !== health.trade_date)
  );

  const overview = isReplayMode ? replayOverview : liveOverview;
  const intradaySentiment = isReplayMode ? replayIntradaySentiment : liveIntradaySentiment;
  const focusList = isReplayMode ? replayFocusList : liveFocusList;

  const value: HubContextValue = {
    settings,
    updateSettings,
    tokenLoaded,
    hasToken: Boolean(token),
    saveProfileToken,
    api: apiRef.current,
    ws: wsRef.current,
    wsStatus,
    wsReconnectAttempt,
    health,
    healthLatencyMs,
    authError,
    connError,
    refreshHealthAndCore: fetchCoreData,
    canGoBack: history.index > 0,
    canGoForward: history.index + 1 < history.views.length,
    goBack,
    goForward,
    activeView,
    setActiveView,
    sectorTab,
    setSectorTab,
    dragonTab,
    setDragonTab,
    selectedSeatId,
    setSelectedSeatId,
    dragonStockCode,
    setDragonStockCode,
    openSeatTracker,
    openDragonBoard,
    followedSeats,
    followedSeatMap,
    toggleFollowSeat,
    saveSeatNote,
    selectedDate,
    setSelectedDate,
    isReplayMode,
    replayLoading,
    sentimentVersion,
    setSentimentVersion,
    overview,
    intradaySentiment,
    alerts,
    watchlist,
    focusList,
    liveConceptSectors,
    liveIndustrySectors,
    selectedFocusCode,
    setSelectedFocusCode,
    chartTab,
    setChartTab,
    jumpToFocusStock,
    toggleWatchlist,
    toast,
    showToast,
  };

  return <HubContext.Provider value={value}>{children}</HubContext.Provider>;
}

export function useHub(): HubContextValue {
  const ctx = useContext(HubContext);
  if (!ctx) throw new Error("useHub must be used within HubProvider");
  return ctx;
}
