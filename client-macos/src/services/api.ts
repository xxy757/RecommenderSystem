import type {
  AlertsResp,
  FocusArchiveResp,
  FocusListResp,
  FocusStockState,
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
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...(init.headers as Record<string, string> | undefined),
    };
    if (!skipAuth && this.token) {
      headers.Authorization = `Bearer ${this.token}`;
    }

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 15000);
    try {
      const resp = await fetch(`${this.baseUrl}${path}`, {
        ...init,
        headers,
        signal: init.signal ?? controller.signal,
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
        throw new ApiError(0, "请求超时，请检查服务端是否在线");
      }
      throw new ApiError(0, err instanceof Error ? err.message : "网络连接失败");
    } finally {
      clearTimeout(timeoutId);
    }
  }

  getHealth(): Promise<SystemHealth> {
    return this.request<SystemHealth>("/health", {}, true);
  }

  getMarketOverview(): Promise<MarketOverview> {
    return this.request<MarketOverview>("/api/v1/market/overview");
  }

  getMarketQuote(code: string, refresh = false): Promise<StockQuote> {
    const q = refresh ? "?refresh=true" : "";
    return this.request<StockQuote>(`/api/v1/market/quote/${encodeURIComponent(code)}${q}`);
  }

  getSentimentIntraday(date?: string): Promise<SentimentIntradayResp> {
    const q = date ? `?date=${encodeURIComponent(date)}` : "";
    return this.request<SentimentIntradayResp>(`/api/v1/sentiment/intraday${q}`);
  }

  getSentimentHistory(days = 60): Promise<SentimentHistoryResp> {
    return this.request<SentimentHistoryResp>(`/api/v1/sentiment/history?days=${days}`);
  }

  getSectors(kind: SectorKind, limit = 50, date?: string): Promise<SectorsResp> {
    const params = new URLSearchParams({ kind, limit: String(limit) });
    if (date) params.set("date", date);
    return this.request<SectorsResp>(`/api/v1/sectors?${params.toString()}`);
  }

  getSectorStocks(code: string): Promise<SectorStocksResp> {
    return this.request<SectorStocksResp>(`/api/v1/sectors/${encodeURIComponent(code)}/stocks`);
  }

  getPool(poolType: PoolType, date?: string): Promise<PoolResp> {
    const q = date ? `?date=${encodeURIComponent(date)}` : "";
    return this.request<PoolResp>(`/api/v1/pools/${encodeURIComponent(poolType)}${q}`);
  }

  getAlerts(limit = 60): Promise<AlertsResp> {
    return this.request<AlertsResp>(`/api/v1/alerts?limit=${limit}`);
  }

  getFocusList(): Promise<FocusListResp> {
    return this.request<FocusListResp>("/api/v1/focus");
  }

  getFocusDetail(
    code: string,
    opts?: { date?: string; refresh?: boolean; largeOnly?: boolean }
  ): Promise<FocusStockState | FocusArchiveResp> {
    const params = new URLSearchParams();
    if (opts?.date) params.set("date", opts.date);
    if (opts?.refresh) params.set("refresh", "true");
    if (opts?.largeOnly) params.set("large_only", "true");
    const qs = params.toString();
    return this.request<FocusStockState | FocusArchiveResp>(
      `/api/v1/focus/${encodeURIComponent(code)}${qs ? `?${qs}` : ""}`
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
