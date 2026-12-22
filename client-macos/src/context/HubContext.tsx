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
  MarketOverview,
  SectorInfo,
  SentimentPoint,
  SystemHealth,
  WorkbenchId,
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

  activeView: WorkbenchId;
  setActiveView: (v: WorkbenchId) => void;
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
  jumpToFocusStock: (code: string) => void;
  toggleWatchlist: (code: string) => Promise<void>;

  toast: string | null;
  showToast: (msg: string) => void;
}

const HubContext = createContext<HubContextValue | null>(null);

function isReplayResponseFor(responseDate: string, reqDate: string, mode?: string): boolean {
  if (mode && mode !== "replay") return false;
  return responseDate === reqDate;
}

export function HubProvider({ children }: { children: React.ReactNode }) {
  const [settings, setSettings] = useState<AppSettings>(() => loadSettings());
  const [token, setToken] = useState<string>("");
  const [tokenLoaded, setTokenLoaded] = useState<boolean>(false);

  const [activeView, setActiveView] = useState<WorkbenchId>("market");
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

  const fetchCoreData = useCallback(async () => {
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
      const [ov, sent, al, wl, fl] = await Promise.all([
        api.getMarketOverview(),
        api.getSentimentIntraday(),
        api.getAlerts(80),
        api.getWatchlist(),
        api.getFocusList(),
      ]);
      setAuthError(null);
      // Only live slots are refreshed here; replay slots remain isolated.
      setLiveOverview(ov);
      setLiveIntradaySentiment(sent.points ?? []);
      setAlerts(al.items ?? []);
      setWatchlist(wl.codes ?? []);
      setLiveFocusList(fl.items ?? []);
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
      showToast("WebSocket 已自动重连并补齐当日实时曲线");
    });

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
      } else if (env.channel.startsWith("focus:") && env.data) {
        const updated = env.data as FocusStockState;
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

  const jumpToFocusStock = useCallback((code: string) => {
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
        const fl = await apiRef.current.getFocusList();
        setLiveFocusList(fl.items ?? []);
      } catch (err) {
        showToast(err instanceof Error ? `自选操作失败：${err.message}` : "自选操作失败");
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
    activeView,
    setActiveView,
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
