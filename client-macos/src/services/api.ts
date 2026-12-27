import type {
  AlertsResp,
  BacktestSummary,
  DailyKlineResp,
  FocusArchiveResp,
  FocusListResp,
  FocusStockState,
  FollowedSeat,
  FollowedSeatsResp,
  IntradayMinuteResp,
  MarketOverview,
  PoolResp,
  PoolType,
  PredictionsTopResp,
  RecommendationItem,
  RecommendationsTodayResp,
  SectorKind,
  SectorsResp,
  SectorStocksResp,
  SentimentHistoryResp,
  SentimentIntradayResp,
  StockQuote,
  SystemHealth,
  TrackSummary,
  WatchlistResp,
  WorkerStatus,
} from "../types/api";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export class HubApiClient {
  private baseUrl: string;
  private token: string;

  constructor(baseUrl: string, token: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.token = token.trim();
  }

  updateAuth(baseUrl: string, token: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.token = token.trim();
  }

  private async request<T>(
    path: string,
    init: RequestInit = {},
    skipAuth = false
  ): Promise<T> {
    const { signal: externalSignal, ...restInit } = init;
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...(restInit.headers as Record<string, string> | undefined),
    };
    if (!skipAuth && this.token) {
      headers.Authorization = `Bearer ${this.token}`;
    }

    const controller = new AbortController();
    let timedOut = false;
    const timeoutId = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 15000);
    const onExternalAbort = () => controller.abort();
    if (externalSignal) {
      if (externalSignal.aborted) controller.abort();
      else externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
    try {
      const resp = await fetch(`${this.baseUrl}${path}`, {
        ...restInit,
        headers,
        signal: controller.signal,
      });
      if (!resp.ok) {
        let msg = `HTTP ${resp.status}`;
        try {
          const body = (await resp.json()) as { error?: string };
          if (body.error) msg = body.error;
        } catch {
          // ignore non-json error body
        }
        throw new ApiError(resp.status, msg);
      }
      return (await resp.json()) as T;
    } catch (err) {
      if (err instanceof ApiError) throw err;
      if (err instanceof DOMException && err.name === "AbortError") {
        if (externalSignal?.aborted) throw new ApiError(499, "请求已取消");
        if (timedOut) throw new ApiError(0, "请求超时，请检查服务端是否在线");
        throw new ApiError(0, "请求已取消");
      }
      throw new ApiError(0, err instanceof Error ? err.message : "网络连接失败");
    } finally {
      clearTimeout(timeoutId);
      externalSignal?.removeEventListener("abort", onExternalAbort);
    }
  }

  getInsight<T>(kind: string, date: string, signal: AbortSignal) {
    const suffix = date ? "?date=" + encodeURIComponent(date) : "";
    return this.request<{trade_date:string; views:T[];dates:string[]}>(
      "/api/v1/insights/" + kind + suffix, { signal }
    );
  }

  getHealth(): Promise<SystemHealth> {
    return this.request<SystemHealth>("/health", {}, true);
  }

  getMarketOverview(opts?: {
    date?: string;
    version?: string;
    stScope?: string;
    readonly?: boolean;
    signal?: AbortSignal;
  }): Promise<MarketOverview> {
    const params = new URLSearchParams();
    if (opts?.date) params.set("date", opts.date);
    if (opts?.version) params.set("version", opts.version);
    if (opts?.stScope) params.set("st_scope", opts.stScope);
    if (opts?.readonly) params.set("readonly", "true");
    const qs = params.toString();
    return this.request<MarketOverview>(
      `/api/v1/market/overview${qs ? `?${qs}` : ""}`,
      { signal: opts?.signal }
    );
  }

  getMarketQuote(
    code: string,
    refresh = false,
    opts?: { date?: string; readonly?: boolean; signal?: AbortSignal }
  ): Promise<StockQuote> {
    const params = new URLSearchParams();
    if (refresh) params.set("refresh", "true");
    if (opts?.date) params.set("date", opts.date);
    if (opts?.readonly) params.set("readonly", "true");
    const qs = params.toString();
    return this.request<StockQuote>(
      `/api/v1/market/quote/${encodeURIComponent(code)}${qs ? `?${qs}` : ""}`,
      { signal: opts?.signal }
    );
  }

  getIntradayMinute(
    code: string,
    opts?: { date?: string; readonly?: boolean; signal?: AbortSignal }
  ): Promise<IntradayMinuteResp> {
    const params = new URLSearchParams();
    if (opts?.date) params.set("date", opts.date);
    if (opts?.readonly) params.set("readonly", "true");
    const qs = params.toString();
    return this.request<IntradayMinuteResp>(
      `/api/v1/market/minute/${encodeURIComponent(code)}${qs ? `?${qs}` : ""}`,
      { signal: opts?.signal }
    );
  }

  getDailyKline(
    code: string,
    opts?: {
      days?: number;
      date?: string;
      adjust?: string;
      readonly?: boolean;
      signal?: AbortSignal;
    }
  ): Promise<DailyKlineResp> {
    const params = new URLSearchParams();
    params.set("days", String(opts?.days ?? 320));
    params.set("adjust", opts?.adjust ?? "qfq");
    if (opts?.date) params.set("date", opts.date);
    if (opts?.readonly) params.set("readonly", "true");
    return this.request<DailyKlineResp>(
      `/api/v1/market/kline/${encodeURIComponent(code)}?${params.toString()}`,
      { signal: opts?.signal }
    );
  }

  getSentimentIntraday(
    date?: string,
    opts?: { version?: string; stScope?: string; signal?: AbortSignal }
  ): Promise<SentimentIntradayResp> {
    const params = new URLSearchParams();
    if (date) params.set("date", date);
    if (opts?.version) params.set("version", opts.version);
    if (opts?.stScope) params.set("st_scope", opts.stScope);
    const qs = params.toString();
    return this.request<SentimentIntradayResp>(
      `/api/v1/sentiment/intraday${qs ? `?${qs}` : ""}`,
      { signal: opts?.signal }
    );
  }

  getSentimentHistory(
    days = 60,
    opts?: {
      endDate?: string;
      version?: string;
      stScope?: string;
      signal?: AbortSignal;
    }
  ): Promise<SentimentHistoryResp> {
    const params = new URLSearchParams({ days: String(days) });
    if (opts?.endDate) params.set("end_date", opts.endDate);
    if (opts?.version) params.set("version", opts.version);
    if (opts?.stScope) params.set("st_scope", opts.stScope);
    return this.request<SentimentHistoryResp>(
      `/api/v1/sentiment/history?${params.toString()}`,
      { signal: opts?.signal }
    );
  }

  getSectors(
    kind: SectorKind,
    limit = 50,
    date?: string,
    signal?: AbortSignal
  ): Promise<SectorsResp> {
    const params = new URLSearchParams({ kind, limit: String(limit) });
    if (date) params.set("date", date);
    return this.request<SectorsResp>(`/api/v1/sectors?${params.toString()}`, { signal });
  }

  getSectorStocks(
    code: string,
    opts?: { date?: string; readonly?: boolean; signal?: AbortSignal }
  ): Promise<SectorStocksResp> {
    const params = new URLSearchParams();
    if (opts?.date) params.set("date", opts.date);
    if (opts?.readonly) params.set("readonly", "true");
    const qs = params.toString();
    return this.request<SectorStocksResp>(
      `/api/v1/sectors/${encodeURIComponent(code)}/stocks${qs ? `?${qs}` : ""}`,
      { signal: opts?.signal }
    );
  }

  getPool(poolType: PoolType, date?: string, signal?: AbortSignal): Promise<PoolResp> {
    const q = date ? `?date=${encodeURIComponent(date)}` : "";
    return this.request<PoolResp>(`/api/v1/pools/${encodeURIComponent(poolType)}${q}`, {
      signal,
    });
  }

  getAlerts(limit = 60): Promise<AlertsResp> {
    return this.request<AlertsResp>(`/api/v1/alerts?limit=${limit}`);
  }

  getFocusList(date?: string, signal?: AbortSignal): Promise<FocusListResp> {
    const q = date ? `?date=${encodeURIComponent(date)}` : "";
    return this.request<FocusListResp>(`/api/v1/focus${q}`, { signal });
  }

  getFocusDetail(
    code: string,
    opts?: {
      date?: string;
      refresh?: boolean;
      largeOnly?: boolean;
      readonly?: boolean;
      signal?: AbortSignal;
    }
  ): Promise<FocusStockState | FocusArchiveResp> {
    const params = new URLSearchParams();
    if (opts?.date) params.set("date", opts.date);
    if (opts?.refresh) params.set("refresh", "true");
    if (opts?.largeOnly) params.set("large_only", "true");
    if (opts?.readonly) params.set("readonly", "true");
    const qs = params.toString();
    return this.request<FocusStockState | FocusArchiveResp>(
      `/api/v1/focus/${encodeURIComponent(code)}${qs ? `?${qs}` : ""}`,
      { signal: opts?.signal }
    );
  }

  getWatchlist(): Promise<WatchlistResp> {
    return this.request<WatchlistResp>("/api/v1/watchlist");
  }

  addWatchlist(code: string, note = ""): Promise<{ status: string; code: string }> {
    const q = note ? `?note=${encodeURIComponent(note)}` : "";
    return this.request(`/api/v1/watchlist/${encodeURIComponent(code)}${q}`, { method: "POST" });
  }

  removeWatchlist(code: string): Promise<{ status: string; code: string }> {
    return this.request(`/api/v1/watchlist/${encodeURIComponent(code)}`, { method: "DELETE" });
  }

  getFollowedSeats(): Promise<FollowedSeatsResp> {
    return this.request<FollowedSeatsResp>("/api/v1/seats/followed");
  }

  upsertFollowedSeat(
    seatId: string,
    body: { seat_kind: "dept" | "hot_money"; seat_name: string; note: string }
  ): Promise<{ status: string; item: FollowedSeat }> {
    return this.request(`/api/v1/seats/followed/${encodeURIComponent(seatId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  removeFollowedSeat(seatId: string): Promise<{ status: string; seat_id: string }> {
    return this.request(`/api/v1/seats/followed/${encodeURIComponent(seatId)}`, {
      method: "DELETE",
    });
  }

  getRecommendationsToday(): Promise<RecommendationsTodayResp> {
    return this.request<RecommendationsTodayResp>("/api/v1/recommendations/today");
  }

  getRecommendationDates(): Promise<string[]> {
    return this.request<string[]>("/api/v1/recommendations/dates");
  }

  getRecommendationsByDate(date: string): Promise<RecommendationItem[]> {
    return this.request<RecommendationItem[]>(
      `/api/v1/recommendations/date/${encodeURIComponent(date)}`
    );
  }

  getPredictionsTop(date?: string, topN = 20): Promise<PredictionsTopResp> {
    const params = new URLSearchParams({ top_n: String(topN) });
    if (date) params.set("date", date);
    return this.request<PredictionsTopResp>(`/api/v1/predictions/top?${params.toString()}`);
  }

  getTrackingPerformance(start?: string, end?: string): Promise<TrackSummary> {
    const params = new URLSearchParams();
    if (start) params.set("start", start);
    if (end) params.set("end", end);
    const qs = params.toString();
    return this.request<TrackSummary>(`/api/v1/tracking/performance${qs ? `?${qs}` : ""}`);
  }

  getBacktestSummary(opts?: {
    start?: string;
    end?: string;
    costBps?: number;
    signal?: AbortSignal;
  }): Promise<BacktestSummary> {
    const params = new URLSearchParams();
    if (opts?.start) params.set("start", opts.start);
    if (opts?.end) params.set("end", opts.end);
    if (opts?.costBps !== undefined) params.set("cost_bps", String(opts.costBps));
    const qs = params.toString();
    return this.request<BacktestSummary>(`/api/v1/backtest/summary${qs ? `?${qs}` : ""}`, {
      signal: opts?.signal,
    });
  }

  triggerCollectorRefresh(): Promise<{ status: string; trade_date: string; overview: MarketOverview }> {
    return this.request("/api/v1/collector/refresh", { method: "POST" });
  }

  triggerCollectorArchive(date?: string): Promise<{ status: string; trade_date: string }> {
    const q = date ? `?date=${encodeURIComponent(date)}` : "";
    return this.request(`/api/v1/collector/archive${q}`, { method: "POST" });
  }

  getWorkerStatus(): Promise<WorkerStatus> {
    return this.request<WorkerStatus>("/api/v1/worker/status");
  }

  triggerWorkerRun(date?: string): Promise<{ status: string; trade_date: string }> {
    const q = date ? `?date=${encodeURIComponent(date)}` : "";
    return this.request(`/api/v1/worker/run${q}`, { method: "POST" });
  }
}
