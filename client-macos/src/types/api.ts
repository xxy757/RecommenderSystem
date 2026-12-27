// Exact TypeScript mirror of server-go/internal/model/types.go, model/replay.go, model/kline.go & internal/api/router.go

export type ReplayMode = "live" | "replay";

export interface OrderLevel {
  price: number;
  volume_lots: number;
}

export interface StockQuote {
  code: string;
  market: string;
  name: string;
  price: number;
  pre_close: number;
  open: number;
  high: number;
  low: number;
  change: number;
  pct_change: number;
  volume_lots: number;
  amount_yuan: number;
  outer_vol_lots: number;
  inner_vol_lots: number;
  turnover_rate: number;
  volume_ratio: number;
  float_market_cap_yuan: number;
  total_market_cap_yuan: number;
  limit_up_price: number;
  limit_down_price: number;
  bids: OrderLevel[];
  asks: OrderLevel[];
  main_net_inflow: number | null;
  super_large_net_inflow: number | null;
  money_flow_status?: "ok" | "partial" | "unknown";
  quote_time: string;
  updated_at: string;
}

export interface IndexQuote {
  symbol: string;
  code: string;
  name: string;
  price: number;
  pre_close: number;
  open: number;
  high: number;
  low: number;
  change: number;
  pct_change: number;
  amount_yuan: number;
  quote_time: string;
}

export interface DistributionBucket {
  label: string;
  count: number;
}

export interface SentimentComponents {
  breadth_score: number | null;
  limit_strength_score: number | null;
  seal_success_score: number | null;
  prev_zt_premium_score: number | null;
}

export interface DailyBar {
  trade_date: string;
  code: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume_shares: number;
  amount_yuan: number;
}

export interface MinutePoint {
  time: string; // "HH:MM"
  price: number;
  avg_price: number;
  volume_lots: number;
  amount_yuan: number;
  phase?: "open_auction" | "continuous" | "close_auction" | string;
}

export interface IntradayMinuteResp {
  code: string;
  market: string;
  name: string;
  trade_date: string;
  pre_close: number;
  mode: "live" | "replay";
  source?: string;
  available: boolean;
  points: MinutePoint[];
  missing_reason?: string;
}

export interface KlineBar {
  trade_date: string; // "YYYY-MM-DD"
  open: number;
  high: number;
  low: number;
  close: number;
  volume_lots: number;
  amount_yuan: number;
  pct_change: number;
}

export interface DailyKlineResp {
  code: string;
  market: string;
  name: string;
  adjust: string; // "qfq" | "none"
  as_of_date: string;
  mode: "live" | "replay";
  source?: string;
  bars: KlineBar[];
  missing_reason?: string;
}

export interface SentimentVersionedFields {
  mode?: ReplayMode;
  formula_version?: string;
  sentiment_stage?: string;
  sentiment_stage_label?: string;
  sentiment_quality?: string;
  sentiment_st_scope?: string;
  sentiment_components?: SentimentComponents | null;
  sentiment_missing_reasons?: string[];
  snapshot_id?: string;
  missing_fields?: string[];
}

export interface MarketOverview {
  trade_date: string;
  phase: string;
  updated_at: string;
  indices: IndexQuote[];
  total_stocks: number;
  up_count: number;
  down_count: number;
  flat_count: number;
  limit_up_count: number;
  limit_down_count: number;
  broken_count: number;
  blink_rate: number; // 0..1 ratio from Go server
  max_board_height: number;
  prev_zt_avg_pct: number;
  total_amount_yi: number;
  sentiment_score: number | null; // 0..100 from versioned indicators; null when inputs missing
  distribution: DistributionBucket[];
  formula_version?: string;
  sentiment_stage?: string;
  sentiment_stage_label?: string;
  sentiment_quality?: string;
  sentiment_st_scope?: string;
  sentiment_components?: SentimentComponents | null;
  sentiment_missing_reasons?: string[];
  snapshot_id?: string;
  mode?: ReplayMode;
  missing_fields?: string[];
  quote_quality?: {
    trade_date?: string;
    requested_at: string;
    expected: number;
    valid: number;
    missing: string[] | null;
    quality: string;
  };
  pool_quality?: Record<
    string,
    {
      trade_date?: string;
      observed_at: string;
      quality: string;
      stale: boolean;
      count: number;
      source?: string;
    }
  >;
}

export interface SentimentPoint {
  trade_date: string;
  time_label: string;
  up_count: number;
  down_count: number;
  limit_up_count: number;
  limit_down_count: number;
  broken_count: number;
  blink_rate: number; // 0..1
  max_board_height: number;
  prev_zt_avg_pct: number;
  total_amount_yi: number;
  sentiment_score: number | null;
  formula_version?: string;
  sentiment_stage?: string;
  sentiment_stage_label?: string;
  sentiment_quality?: string;
  sentiment_st_scope?: string;
  sentiment_components?: SentimentComponents | null;
  sentiment_missing_reasons?: string[];
  snapshot_id?: string;
}

export type SectorKind = "industry" | "concept";

export interface SectorInfo {
  trade_date: string;
  code: string;
  name: string;
  kind: SectorKind;
  price: number;
  pct_change: number;
  change: number;
  turnover_rate: number;
  main_net_inflow: number; // Yuan
  super_large_inflow: number; // Yuan
  super_large_pct: number; // %
  up_count: number;
  down_count: number;
  limit_up_count: number;
  leader_code: string;
  leader_name: string;
  leader_pct: number;
  updated_at: string;
}

export type PoolType = "limit_up" | "broken" | "limit_down" | "prev_limit_up";

export interface LimitPoolItem {
  trade_date: string;
  pool_type: PoolType;
  code: string;
  market: string;
  name: string;
  price: number;
  pct_change: number;
  limit_price: number;
  amount_yuan: number;
  float_market_cap: number;
  turnover_rate: number;
  board_height: number;
  first_board_time: string;
  last_board_time: string;
  seal_amount_yuan: number;
  open_count: number;
  industry: string;
  stat_days: number;
  stat_boards: number;
}

export interface AlertEvent {
  id: string;
  trade_date: string;
  event_time: string;
  code: string;
  name: string;
  event_type: string;
  event_name: string;
  detail: string;
  amount_yuan: number;
  pct_change: number;
  source: string; // "eastmoney" | "delta"
  created_at: string;
}

export interface FocusTick {
  trade_date: string;
  code: string;
  tick_time: string;
  price: number;
  volume_lots: number;
  amount_yuan: number;
  trade_count: number;
  side: "B" | "S" | "N" | string;
  is_large_order: boolean;
}

export interface SealPoint {
  time: string;
  price: number;
  pct_change: number;
  bid1_price: number;
  bid1_volume_lots: number;
  bid1_amount_yuan: number;
  ask1_price: number;
  ask1_volume_lots: number;
  is_sealed: boolean;
}

export interface FocusStockState {
  gain_triggers?: { days: number; percent: number; trade_date: string }[];
  last_trigger_date?: string;
  last_limit_up_date?: string;
  last_broken_date?: string;
  trigger_reason?: string;
  expires_on?: string;
  code: string;
  name: string;
  industry: string;
  tags: string[];
  board_height: number;
  open_count: number;
  quote?: StockQuote;
  bid1_seal_yuan: number;
  seal_float_ratio: number; // 0..1 ratio from Go server
  large_buy_yuan: number;
  large_sell_yuan: number;
  net_large_yuan: number;
  large_order_count: number;
  seal_history?: SealPoint[];
  ticks_fetched_at?: string;
  recent_ticks?: FocusTick[];
  updated_at: string;
}

export interface ProviderHealth {
  name: string;
  status: "ok" | "degraded" | "circuit_open" | "idle" | string;
  last_success_at?: string;
  last_error_at?: string;
  last_error?: string;
  consecutive_errors: number;
  last_latency_ms: number;
}

export interface SystemHealth {
  service: string;
  version: string;
  status: string;
  trade_date: string;
  phase: string;
  uptime_sec: number;
  mem_alloc_mb: number;
  mem_sys_mb: number;
  goroutines: number;
  ws_clients: number;
  hot_quotes_count: number;
  focus_pool_count: number;
  providers: ProviderHealth[];
}

export interface RecommendationItem {
  trade_date: string;
  stock_code: string;
  stock_name: string;
  reason: string;
  risk: string;
  model_prob: number | null;
  rank: number | null;
}

export interface PredictionItem {
  trade_date: string;
  rank: number;
  stock_code: string;
  stock_name: string;
  limit_up_prob: number;
  model_version: string;
}

export interface TrackResultItem {
  rec_date: string;
  track_date: string;
  stock_code: string;
  stock_name: string;
  open_price: number | null;
  high_price: number | null;
  close_price: number | null;
  low_price?: number | null;
  max_return: number | null;
  close_return: number | null;
  open_max_return?: number | null;
  open_close_return?: number | null;
  is_buyable?: number | null;
  buyability_reason?: string | null;
  is_hit: number | null;
  rec_rank: number | null;
}

export interface TrackSummary {
  total: number;
  evaluated: number;
  hits: number;
  hit_rate: number;
  avg_max_return: number;
  avg_close_return: number;
  buyable_count?: number;
  unbuyable_count?: number;
  avg_open_max_return?: number | null;
  avg_open_close_return?: number | null;
  start_date: string;
  end_date: string;
  details: TrackResultItem[];
}

export interface BacktestStrategyMetrics {
  strategy: string;
  label: string;
  trading_days: number;
  active_days: number;
  cash_days: number;
  total_picks: number;
  buyable_picks: number;
  unbuyable_picks: number;
  hit_count: number;
  evaluated_hit_count: number;
  hit_rate: number | null;
  final_nav: number;
  cumulative_return_pct: number;
  max_drawdown_pct: number;
  win_rate: number | null;
  profit_loss_ratio: number | null;
  avg_daily_return_pct: number | null;
  excess_vs_limit_up_pct: number | null;
  excess_vs_csi300_pct: number | null;
}

export interface BacktestABDiff {
  baseline_strategy: string;
  overlap_days: number;
  llm_cumulative_return_pct: number | null;
  baseline_cumulative_return_pct: number | null;
  cumulative_return_diff_pct: number | null;
  avg_daily_return_diff_pct: number | null;
  win_rate_diff: number | null;
  hit_rate_diff: number | null;
  max_drawdown_diff_pct: number | null;
}

export interface BacktestABComparison {
  llm_vs_model_top3_filtered: BacktestABDiff;
  llm_vs_model_top3_raw: BacktestABDiff;
}

export interface BacktestPoint {
  rec_date: string;
  track_date: string;
  llm_nav: number | null;
  llm_return: number | null;
  llm_buyable: number;
  llm_unbuyable: number;
  model_top3_nav: number | null;
  model_top3_return: number | null;
  model_top3_buyable: number;
  model_top3_raw_nav: number | null;
  model_top3_raw_return: number | null;
  limit_up_nav: number | null;
  limit_up_return: number | null;
  csi300_nav: number | null;
  csi300_return: number | null;
}

export interface BacktestSummary {
  start_date: string;
  end_date: string;
  cost_bps: number;
  total_days: number;
  strategies: BacktestStrategyMetrics[];
  ab_comparison: BacktestABComparison;
  points: BacktestPoint[];
}

export interface WorkerStatus {
  running: boolean;
  last_run_date?: string;
  last_status?:
    | "idle"
    | "running"
    | "success"
    | "partial"
    | "blocked"
    | "error"
    | "disabled"
    | string;
  started_at?: string;
  finished_at?: string;
  last_output?: string;
  last_error?: string;
  last_snapshot_id?: string;
  last_result?: string;
}

/* API envelope responses */
export interface SentimentIntradayResp {
  mode?: ReplayMode;
  trade_date: string;
  formula_version?: string;
  missing_fields?: string[];
  points: SentimentPoint[];
}

export interface SentimentHistoryResp {
  mode?: ReplayMode;
  days: number;
  end_date?: string;
  formula_version?: string;
  points: SentimentPoint[];
}

export interface SectorsResp {
  mode?: ReplayMode;
  trade_date: string;
  kind: SectorKind;
  items: SectorInfo[];
}

export interface SectorStocksResp {
  mode?: ReplayMode;
  trade_date?: string;
  sector_code: string;
  stock_codes: string[];
  quotes: StockQuote[];
  daily_bars?: DailyBar[];
  missing_fields?: string[];
}

export interface PoolResp {
  trade_date: string;
  pool_type: PoolType;
  count: number;
  items: LimitPoolItem[];
}

export interface AlertsResp {
  count: number;
  items: AlertEvent[];
}

export interface FocusListResp {
  mode?: ReplayMode;
  trade_date: string;
  count: number;
  items: FocusStockState[];
  missing_fields?: string[];
}

export interface FocusArchiveResp {
  mode?: ReplayMode;
  trade_date: string;
  code: string;
  name?: string;
  ticks: FocusTick[];
  seal_history?: SealPoint[];
  daily_bar?: DailyBar | null;
  orderbook_available?: boolean;
  missing_fields?: string[];
}

export interface WatchlistResp {
  codes: string[];
}

export interface FollowedSeat {
  seat_id: string;
  seat_kind: "dept" | "hot_money";
  seat_name: string;
  note: string;
  created_at: string;
  updated_at: string;
}

export interface FollowedSeatsResp {
  items: FollowedSeat[];
}

export interface RecommendationsTodayResp {
  trade_date: string;
  recommendations: RecommendationItem[];
}

export interface PredictionsTopResp {
  trade_date: string;
  top_predictions: PredictionItem[];
}

export interface WSEnvelope<T = unknown> {
  channel: string;
  time: string;
  data: T;
}

export type WorkbenchId = "market" | "sentiment" | "sectors" | "focus" | "alpha" | "settings";

export type NavWorkbenchId = WorkbenchId | "auction" | "dragon";
