package model

import "time"

// DailyBar is one immutable archived daily OHLCV bar for a stock on a trade date.
type DailyBar struct {
	TradeDate    string  `json:"trade_date"`
	Code         string  `json:"code"`
	Open         float64 `json:"open"`
	High         float64 `json:"high"`
	Low          float64 `json:"low"`
	Close        float64 `json:"close"`
	VolumeShares int64   `json:"volume_shares"`
	AmountYuan   float64 `json:"amount_yuan"`
}

// ReplaySentimentComponents mirrors the versioned four-factor sentiment breakdown.
// Every component is nullable so a missing input never becomes a fabricated zero.
type ReplaySentimentComponents struct {
	BreadthScore       *float64 `json:"breadth_score"`
	LimitStrengthScore *float64 `json:"limit_strength_score"`
	SealSuccessScore   *float64 `json:"seal_success_score"`
	PrevZTPremiumScore *float64 `json:"prev_zt_premium_score"`
}

// ReplayMarketOverview is the replay JSON superset of MarketOverview bound to one
// historical trade date, formula version, and ST scope.
type ReplayMarketOverview struct {
	Mode                    string                     `json:"mode"`
	TradeDate               string                     `json:"trade_date"`
	Phase                   string                     `json:"phase"`
	UpdatedAt               time.Time                  `json:"updated_at"`
	Indices                 []IndexQuote               `json:"indices"`
	TotalStocks             int                        `json:"total_stocks"`
	UpCount                 int                        `json:"up_count"`
	DownCount               int                        `json:"down_count"`
	FlatCount               int                        `json:"flat_count"`
	LimitUpCount            int                        `json:"limit_up_count"`
	LimitDownCount          int                        `json:"limit_down_count"`
	BrokenCount             int                        `json:"broken_count"`
	BlinkRate               float64                    `json:"blink_rate"`
	MaxBoardHeight          int                        `json:"max_board_height"`
	PrevZTAvgPct            float64                    `json:"prev_zt_avg_pct"`
	TotalAmountYi           float64                    `json:"total_amount_yi"`
	SentimentScore          *float64                   `json:"sentiment_score"`
	Distribution            []DistributionBucket       `json:"distribution"`
	QuoteQuality            *QuoteQuality              `json:"quote_quality,omitempty"`
	PoolQuality             map[string]PoolQuality     `json:"pool_quality,omitempty"`
	FormulaVersion          string                     `json:"formula_version"`
	SentimentStage          string                     `json:"sentiment_stage"`
	SentimentStageLabel     string                     `json:"sentiment_stage_label"`
	SentimentQuality        string                     `json:"sentiment_quality"`
	SentimentSTScope        string                     `json:"sentiment_st_scope"`
	SentimentComponents     *ReplaySentimentComponents `json:"sentiment_components"`
	SentimentMissingReasons []string                   `json:"sentiment_missing_reasons"`
	SnapshotID              string                     `json:"snapshot_id"`
	MissingFields           []string                   `json:"missing_fields"`
}

// LiveMarketOverview adds the live mode marker to the runtime MarketOverview without
// constraining how sibling branches extend the shared live model.
type LiveMarketOverview struct {
	MarketOverview
	Mode string `json:"mode"`
}

// ReplaySentimentPoint is the replay JSON superset of SentimentPoint.
type ReplaySentimentPoint struct {
	TradeDate               string                     `json:"trade_date"`
	TimeLabel               string                     `json:"time_label"`
	UpCount                 int                        `json:"up_count"`
	DownCount               int                        `json:"down_count"`
	LimitUpCount            int                        `json:"limit_up_count"`
	LimitDownCount          int                        `json:"limit_down_count"`
	BrokenCount             int                        `json:"broken_count"`
	BlinkRate               float64                    `json:"blink_rate"`
	MaxBoardHeight          int                        `json:"max_board_height"`
	PrevZTAvgPct            float64                    `json:"prev_zt_avg_pct"`
	TotalAmountYi           float64                    `json:"total_amount_yi"`
	SentimentScore          *float64                   `json:"sentiment_score"`
	FormulaVersion          string                     `json:"formula_version"`
	SentimentStage          string                     `json:"sentiment_stage"`
	SentimentStageLabel     string                     `json:"sentiment_stage_label"`
	SentimentQuality        string                     `json:"sentiment_quality"`
	SentimentSTScope        string                     `json:"sentiment_st_scope"`
	SentimentComponents     *ReplaySentimentComponents `json:"sentiment_components"`
	SentimentMissingReasons []string                   `json:"sentiment_missing_reasons"`
	SnapshotID              string                     `json:"snapshot_id"`
}

// FocusReplayDetail is the read-only historical focus stock detail payload. It never
// contains a live 5-level order book.
type FocusReplayDetail struct {
	Mode               string      `json:"mode"`
	TradeDate          string      `json:"trade_date"`
	Code               string      `json:"code"`
	Name               string      `json:"name"`
	Ticks              []FocusTick `json:"ticks"`
	SealHistory        []SealPoint `json:"seal_history"`
	DailyBar           *DailyBar   `json:"daily_bar"`
	OrderbookAvailable bool        `json:"orderbook_available"`
	MissingFields      []string    `json:"missing_fields"`
}

// SectorStocksReplayResp binds historical sector membership to archived daily bars.
type SectorStocksReplayResp struct {
	Mode          string       `json:"mode"`
	TradeDate     string       `json:"trade_date"`
	SectorCode    string       `json:"sector_code"`
	StockCodes    []string     `json:"stock_codes"`
	Quotes        []StockQuote `json:"quotes"`
	DailyBars     []DailyBar   `json:"daily_bars"`
	MissingFields []string     `json:"missing_fields"`
}
