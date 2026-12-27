package model

import "time"

// OrderLevel represents one price/volume level in a 5-level order book.
type OrderLevel struct {
	Price      float64 `json:"price"`
	VolumeLots int64   `json:"volume_lots"` // Volume in hands (100 shares)
}

// StockQuote holds an L1 real-time quote plus 5-level order book and money-flow fields.
type StockQuote struct {
	Code               string        `json:"code"`   // 6-digit A-share code, e.g. "000001"
	Market             string        `json:"market"` // "sh", "sz", "bj"
	Name               string        `json:"name"`
	Price              float64       `json:"price"`
	PreClose           float64       `json:"pre_close"`
	Open               float64       `json:"open"`
	High               float64       `json:"high"`
	Low                float64       `json:"low"`
	Change             float64       `json:"change"`
	PctChange          float64       `json:"pct_change"`
	VolumeLots         int64         `json:"volume_lots"` // 手
	AmountYuan         float64       `json:"amount_yuan"` // 元
	OuterVolLots       int64         `json:"outer_vol_lots"`
	InnerVolLots       int64         `json:"inner_vol_lots"`
	TurnoverRate       float64       `json:"turnover_rate"` // %
	VolumeRatio        float64       `json:"volume_ratio"`
	FloatMarketCapYuan float64       `json:"float_market_cap_yuan"`
	TotalMarketCapYuan float64       `json:"total_market_cap_yuan"`
	LimitUpPrice       float64       `json:"limit_up_price"`
	LimitDownPrice     float64       `json:"limit_down_price"`
	Bids               [5]OrderLevel `json:"bids"`
	Asks               [5]OrderLevel `json:"asks"`
	MainNetInflow      *float64      `json:"main_net_inflow"`             // 元 (null when source has no value)
	SuperLargeInflow   *float64      `json:"super_large_net_inflow"`      // 元
	MoneyFlowStatus    string        `json:"money_flow_status,omitempty"` // "ok", "partial" or "unknown"
	QuoteTime          string        `json:"quote_time"`
	UpdatedAt          time.Time     `json:"updated_at"`
}

// IndexQuote holds a major market index snapshot (e.g., sh000001, sz399001, sz399006).
type IndexQuote struct {
	Symbol     string  `json:"symbol"`
	Code       string  `json:"code"`
	Name       string  `json:"name"`
	Price      float64 `json:"price"`
	PreClose   float64 `json:"pre_close"`
	Open       float64 `json:"open"`
	High       float64 `json:"high"`
	Low        float64 `json:"low"`
	Change     float64 `json:"change"`
	PctChange  float64 `json:"pct_change"`
	AmountYuan float64 `json:"amount_yuan"`
	QuoteTime  string  `json:"quote_time"`
}

// UniverseStock holds minimal universe identity plus optional money-flow fields.
type UniverseStock struct {
	Code                  string
	Market                string
	Name                  string
	MainNetInflow         float64
	SuperLargeInflow      float64
	MainNetInflowKnown    bool
	SuperLargeInflowKnown bool
}

// DistributionBucket summarizes stock count within a pct_change bucket.
type DistributionBucket struct {
	Label string `json:"label"`
	Count int    `json:"count"`
}

// MarketOverview is the live or archived macro summary of the whole A-share market.
type MarketOverview struct {
	TradeDate               string                 `json:"trade_date"`
	Phase                   string                 `json:"phase"`
	UpdatedAt               time.Time              `json:"updated_at"`
	Indices                 []IndexQuote           `json:"indices"`
	TotalStocks             int                    `json:"total_stocks"`
	UpCount                 int                    `json:"up_count"`
	DownCount               int                    `json:"down_count"`
	FlatCount               int                    `json:"flat_count"`
	LimitUpCount            int                    `json:"limit_up_count"`
	LimitDownCount          int                    `json:"limit_down_count"`
	BrokenCount             int                    `json:"broken_count"`
	BlinkRate               float64                `json:"blink_rate"`
	MaxBoardHeight          int                    `json:"max_board_height"`
	PrevZTAvgPct            float64                `json:"prev_zt_avg_pct"`
	TotalAmountYi           float64                `json:"total_amount_yi"` // 亿元
	SentimentScore          *float64               `json:"sentiment_score"` // 0-100 composite score, null when unavailable
	FormulaVersion          string                 `json:"formula_version,omitempty"`
	SentimentStage          string                 `json:"sentiment_stage,omitempty"`
	SentimentStageLabel     string                 `json:"sentiment_stage_label,omitempty"`
	SentimentQuality        string                 `json:"sentiment_quality,omitempty"`
	SentimentSTScope        string                 `json:"sentiment_st_scope,omitempty"`
	SentimentComponents     *SentimentComponents   `json:"sentiment_components,omitempty"`
	SentimentMissingReasons []string               `json:"sentiment_missing_reasons,omitempty"`
	SnapshotID              string                 `json:"snapshot_id,omitempty"`
	Distribution            []DistributionBucket   `json:"distribution"`
	QuoteQuality            *QuoteQuality          `json:"quote_quality,omitempty"`
	PoolQuality             map[string]PoolQuality `json:"pool_quality,omitempty"`
}

// QuoteQuality records one quote request's coverage and freshness.
type QuoteQuality struct {
	TradeDate   string    `json:"trade_date,omitempty"`
	RequestedAt time.Time `json:"requested_at"`
	Expected    int       `json:"expected"`
	Valid       int       `json:"valid"`
	Missing     []string  `json:"missing"`
	Quality     string    `json:"quality"` // complete, partial, failed
}

// PoolQuality records one authoritative pool observation's freshness.
type PoolQuality struct {
	TradeDate  string    `json:"trade_date,omitempty"`
	ObservedAt time.Time `json:"observed_at"`
	Quality    string    `json:"quality"` // complete, partial, failed
	Stale      bool      `json:"stale"`
	Count      int       `json:"count"`
	Source     string    `json:"source,omitempty"`
}

// SentimentPoint represents one minute-level or daily sentiment observation.
type SentimentPoint struct {
	TradeDate               string               `json:"trade_date"`
	TimeLabel               string               `json:"time_label"` // "HH:MM" for intraday, "YYYY-MM-DD" for daily
	UpCount                 int                  `json:"up_count"`
	DownCount               int                  `json:"down_count"`
	LimitUpCount            int                  `json:"limit_up_count"`
	LimitDownCount          int                  `json:"limit_down_count"`
	BrokenCount             int                  `json:"broken_count"`
	BlinkRate               float64              `json:"blink_rate"`
	MaxBoardHeight          int                  `json:"max_board_height"`
	PrevZTAvgPct            float64              `json:"prev_zt_avg_pct"`
	TotalAmountYi           float64              `json:"total_amount_yi"`
	SentimentScore          *float64             `json:"sentiment_score"`
	FormulaVersion          string               `json:"formula_version,omitempty"`
	SentimentStage          string               `json:"sentiment_stage,omitempty"`
	SentimentStageLabel     string               `json:"sentiment_stage_label,omitempty"`
	SentimentQuality        string               `json:"sentiment_quality,omitempty"`
	SentimentSTScope        string               `json:"sentiment_st_scope,omitempty"`
	SentimentComponents     *SentimentComponents `json:"sentiment_components,omitempty"`
	SentimentMissingReasons []string             `json:"sentiment_missing_reasons,omitempty"`
	SnapshotID              string               `json:"snapshot_id,omitempty"`
}

// SectorKind distinguishes industry boards from concept/theme boards.
type SectorKind string

const (
	SectorIndustry SectorKind = "industry"
	SectorConcept  SectorKind = "concept"
)

// SectorInfo captures real-time or daily performance and capital flow for a sector/theme.
type SectorInfo struct {
	TradeDate        string     `json:"trade_date"`
	Code             string     `json:"code"`
	Name             string     `json:"name"`
	Kind             SectorKind `json:"kind"`
	Price            float64    `json:"price"`
	PctChange        float64    `json:"pct_change"`
	Change           float64    `json:"change"`
	TurnoverRate     float64    `json:"turnover_rate"`
	MainNetInflow    float64    `json:"main_net_inflow"`
	SuperLargeInflow float64    `json:"super_large_inflow"`
	SuperLargePct    float64    `json:"super_large_pct"`
	UpCount          int        `json:"up_count"`
	DownCount        int        `json:"down_count"`
	LimitUpCount     int        `json:"limit_up_count"`
	LeaderCode       string     `json:"leader_code"`
	LeaderName       string     `json:"leader_name"`
	LeaderPct        float64    `json:"leader_pct"`
	UpdatedAt        time.Time  `json:"updated_at"`
}

// PoolType classifies special daily pools.
type PoolType string

const (
	PoolLimitUp     PoolType = "limit_up"
	PoolBroken      PoolType = "broken"
	PoolLimitDown   PoolType = "limit_down"
	PoolPrevLimitUp PoolType = "prev_limit_up"
)

// LimitPoolItem represents a stock in the limit-up, broken-limit, limit-down, or prev-limit-up pool.
type LimitPoolItem struct {
	TradeDate      string   `json:"trade_date"`
	PoolType       PoolType `json:"pool_type"`
	Code           string   `json:"code"`
	Market         string   `json:"market"`
	Name           string   `json:"name"`
	Price          float64  `json:"price"`
	PctChange      float64  `json:"pct_change"`
	LimitPrice     float64  `json:"limit_price"`
	AmountYuan     float64  `json:"amount_yuan"`
	FloatMarketCap float64  `json:"float_market_cap"`
	TurnoverRate   float64  `json:"turnover_rate"`
	BoardHeight    int      `json:"board_height"`
	FirstBoardTime string   `json:"first_board_time"`
	LastBoardTime  string   `json:"last_board_time"`
	SealAmountYuan float64  `json:"seal_amount_yuan"`
	OpenCount      int      `json:"open_count"`
	Industry       string   `json:"industry"`
	StatDays       int      `json:"stat_days"`
	StatBoards     int      `json:"stat_boards"`
}

// AlertEvent represents a real-time unusual market movement or large-order delta event.
type AlertEvent struct {
	ID         string    `json:"id"`
	TradeDate  string    `json:"trade_date"`
	EventTime  string    `json:"event_time"` // "HH:MM:SS"
	Code       string    `json:"code"`
	Name       string    `json:"name"`
	EventType  string    `json:"event_type"`
	EventName  string    `json:"event_name"`
	Detail     string    `json:"detail"`
	AmountYuan float64   `json:"amount_yuan"`
	PctChange  float64   `json:"pct_change"`
	Source     string    `json:"source"` // "eastmoney" or "delta"
	CreatedAt  time.Time `json:"created_at"`
}

// FocusTick is one intraday trade tick for a stock in the L3 limit-up focus pool.
type FocusTick struct {
	TradeDate    string  `json:"trade_date"`
	Code         string  `json:"code"`
	TickTime     string  `json:"tick_time"` // "HH:MM:SS"
	Price        float64 `json:"price"`
	VolumeLots   int64   `json:"volume_lots"`
	AmountYuan   float64 `json:"amount_yuan"`
	TradeCount   int     `json:"trade_count"`
	Side         string  `json:"side"` // "B" (active buy), "S" (active sell), "N" (neutral)
	IsLargeOrder bool    `json:"is_large_order"`
}

// SealPoint records bid1/ask1 seal evolution over time for a focus stock.
type SealPoint struct {
	Time           string  `json:"time"` // "HH:MM:SS"
	Price          float64 `json:"price"`
	PctChange      float64 `json:"pct_change"`
	Bid1Price      float64 `json:"bid1_price"`
	Bid1VolumeLots int64   `json:"bid1_volume_lots"`
	Bid1AmountYuan float64 `json:"bid1_amount_yuan"`
	Ask1Price      float64 `json:"ask1_price"`
	Ask1VolumeLots int64   `json:"ask1_volume_lots"`
	IsSealed       bool    `json:"is_sealed"`
}

// GainTrigger records the latest qualifying session for a gain rule.
type GainTrigger struct {
	GainRule
	TradeDate string `json:"trade_date"`
}

type FocusWindow struct {
	LastLimitUpDate string        `json:"last_limit_up_date,omitempty"`
	LastBrokenDate  string        `json:"last_broken_date,omitempty"`
	GainTriggers    []GainTrigger `json:"gain_triggers,omitempty"`
	LastTriggerDate string        `json:"last_trigger_date,omitempty"`
	ExpiresOn       string        `json:"expires_on,omitempty"`
	TriggerReason   string        `json:"trigger_reason,omitempty"`
}

// MergeTriggers preserves the other reasons when a newer session renews membership.
func (w *FocusWindow) MergeTriggers(previous FocusWindow) {
	w.LastLimitUpDate = max(w.LastLimitUpDate, previous.LastLimitUpDate)
	w.LastBrokenDate = max(w.LastBrokenDate, previous.LastBrokenDate)
	w.GainTriggers = previous.GainTriggers
}

func (w *FocusWindow) RecordTouch(day, reason string) {
	switch reason {
	case "limit_up":
		w.LastLimitUpDate = max(w.LastLimitUpDate, day)
	case "broken":
		w.LastBrokenDate = max(w.LastBrokenDate, day)
	}
}

type FocusStockState struct {
	FocusWindow
	Code           string      `json:"code"`
	Name           string      `json:"name"`
	Industry       string      `json:"industry"`
	Tags           []string    `json:"tags"` // e.g. ["limit_up", "broken", "watchlist"]
	BoardHeight    int         `json:"board_height"`
	OpenCount      int         `json:"open_count"`
	Quote          *StockQuote `json:"quote,omitempty"`
	Bid1SealYuan   float64     `json:"bid1_seal_yuan"`
	SealFloatRatio float64     `json:"seal_float_ratio"`
	LargeBuyYuan   float64     `json:"large_buy_yuan"`
	LargeSellYuan  float64     `json:"large_sell_yuan"`
	NetLargeYuan   float64     `json:"net_large_yuan"`
	LargeOrderCnt  int         `json:"large_order_count"`
	SealHistory    []SealPoint `json:"seal_history,omitempty"`
	TicksFetchedAt string      `json:"ticks_fetched_at,omitempty"`
	RecentTicks    []FocusTick `json:"recent_ticks,omitempty"`
	UpdatedAt      time.Time   `json:"updated_at"`
}

// ProviderHealth reports the live status of an upstream market data source.
type ProviderHealth struct {
	Name            string    `json:"name"`
	Status          string    `json:"status"` // "ok", "degraded", "circuit_open", "idle"
	LastSuccessAt   time.Time `json:"last_success_at,omitempty"`
	LastErrorAt     time.Time `json:"last_error_at,omitempty"`
	LastError       string    `json:"last_error,omitempty"`
	ConsecutiveErrs int       `json:"consecutive_errors"`
	LastLatencyMs   int64     `json:"last_latency_ms"`
}

// SystemHealth is returned by GET /health.
type SystemHealth struct {
	Service        string           `json:"service"`
	Version        string           `json:"version"`
	Status         string           `json:"status"`
	TradeDate      string           `json:"trade_date"`
	Phase          string           `json:"phase"`
	UptimeSec      int64            `json:"uptime_sec"`
	MemAllocMB     float64          `json:"mem_alloc_mb"`
	MemSysMB       float64          `json:"mem_sys_mb"`
	Goroutines     int              `json:"goroutines"`
	WSClients      int              `json:"ws_clients"`
	HotQuotesCount int              `json:"hot_quotes_count"`
	FocusPoolCount int              `json:"focus_pool_count"`
	Providers      []ProviderHealth `json:"providers"`
}

// RecommendationItem mirrors the existing SQLite recommendations table.
type RecommendationItem struct {
	TradeDate string   `json:"trade_date"`
	StockCode string   `json:"stock_code"`
	StockName string   `json:"stock_name"`
	Reason    string   `json:"reason"`
	Risk      string   `json:"risk"`
	ModelProb *float64 `json:"model_prob"`
	Rank      *int     `json:"rank"`
}

// PredictionItem mirrors the existing SQLite model_predictions table.
type PredictionItem struct {
	TradeDate    string  `json:"trade_date"`
	Rank         int     `json:"rank"`
	StockCode    string  `json:"stock_code"`
	StockName    string  `json:"stock_name"`
	LimitUpProb  float64 `json:"limit_up_prob"`
	ModelVersion string  `json:"model_version"`
}

// TrackResultItem mirrors the existing SQLite track_results table.
type TrackResultItem struct {
	RecDate          string   `json:"rec_date"`
	TrackDate        string   `json:"track_date"`
	StockCode        string   `json:"stock_code"`
	StockName        string   `json:"stock_name"`
	OpenPrice        *float64 `json:"open_price"`
	HighPrice        *float64 `json:"high_price"`
	ClosePrice       *float64 `json:"close_price"`
	LowPrice         *float64 `json:"low_price,omitempty"`
	MaxReturn        *float64 `json:"max_return"`
	CloseReturn      *float64 `json:"close_return"`
	OpenMaxReturn    *float64 `json:"open_max_return,omitempty"`
	OpenCloseReturn  *float64 `json:"open_close_return,omitempty"`
	IsBuyable        *int     `json:"is_buyable,omitempty"`
	BuyabilityReason *string  `json:"buyability_reason,omitempty"`
	IsHit            *int     `json:"is_hit"`
	RecRank          *int     `json:"rec_rank"`
}

// TrackSummary aggregates track_results for the recommender sub-module.
type TrackSummary struct {
	Total              int               `json:"total"`
	Evaluated          int               `json:"evaluated"`
	Hits               int               `json:"hits"`
	HitRate            float64           `json:"hit_rate"`
	AvgMaxReturn       float64           `json:"avg_max_return"`
	AvgCloseReturn     float64           `json:"avg_close_return"`
	BuyableCount       int               `json:"buyable_count,omitempty"`
	UnbuyableCount     int               `json:"unbuyable_count,omitempty"`
	AvgOpenMaxReturn   *float64          `json:"avg_open_max_return,omitempty"`
	AvgOpenCloseReturn *float64          `json:"avg_open_close_return,omitempty"`
	StartDate          string            `json:"start_date"`
	EndDate            string            `json:"end_date"`
	Details            []TrackResultItem `json:"details"`
}

// WorkerStatus reports the state of the one-shot Python post-market ML/LLM worker.
type WorkerStatus struct {
	Running        bool      `json:"running"`
	LastRunDate    string    `json:"last_run_date,omitempty"`
	LastStatus     string    `json:"last_status,omitempty"` // "idle", "running", "success", "partial", "error", "blocked"
	LastSnapshotID string    `json:"last_snapshot_id,omitempty"`
	LastResult     string    `json:"last_result,omitempty"`
	StartedAt      time.Time `json:"started_at,omitempty"`
	FinishedAt     time.Time `json:"finished_at,omitempty"`
	LastOutput     string    `json:"last_output,omitempty"`
	LastError      string    `json:"last_error,omitempty"`
}
