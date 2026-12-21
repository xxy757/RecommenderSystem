package model

import "time"

// SentimentInputs carries explicit known flags for every sentiment component input.
// A false known flag or nil PrevZTAvgPct is a missing input, never a numeric zero.
type SentimentInputs struct {
	UpCount        int      `json:"up_count"`
	DownCount      int      `json:"down_count"`
	FlatCount      int      `json:"flat_count"`
	BreadthKnown   bool     `json:"breadth_known"`
	LimitUpCount   int      `json:"limit_up_count"`
	LimitDownCount int      `json:"limit_down_count"`
	BrokenCount    int      `json:"broken_count"`
	LimitUpKnown   bool     `json:"limit_up_known"`
	LimitDownKnown bool     `json:"limit_down_known"`
	BrokenKnown    bool     `json:"broken_known"`
	PrevZTAvgPct   *float64 `json:"prev_zt_avg_pct,omitempty"`
	PrevZTKnown    bool     `json:"prev_zt_known"`
	PrevZTCount    int      `json:"prev_zt_count"`
	STScope        string   `json:"st_scope"`
	SnapshotID     string   `json:"snapshot_id"`
	TradeDate      string   `json:"trade_date"`
	TimeLabel      string   `json:"time_label"`
}

// SentimentComponents holds the four versioned sub-scores (nil means unavailable).
type SentimentComponents struct {
	BreadthScore       *float64 `json:"breadth_score"`
	LimitStrengthScore *float64 `json:"limit_strength_score"`
	SealSuccessScore   *float64 `json:"seal_success_score"`
	PrevZTPremiumScore *float64 `json:"prev_zt_premium_score"`
}

// SentimentResult is the pure indicator output for one formula version.
type SentimentResult struct {
	FormulaVersion string              `json:"formula_version,omitempty"`
	Score          *float64            `json:"sentiment_score"`
	Stage          string              `json:"sentiment_stage,omitempty"`
	StageLabel     string              `json:"sentiment_stage_label,omitempty"`
	Quality        string              `json:"sentiment_quality,omitempty"`
	STScope        string              `json:"sentiment_st_scope,omitempty"`
	SnapshotID     string              `json:"snapshot_id,omitempty"`
	BlinkRate      *float64            `json:"blink_rate,omitempty"`
	PrevZTAvgPct   *float64            `json:"prev_zt_avg_pct,omitempty"`
	Components     SentimentComponents `json:"sentiment_components"`
	MissingReasons []string            `json:"sentiment_missing_reasons,omitempty"`
}

// OverviewInputs is a value snapshot of raw market state consumed by pure overview builders.
type OverviewInputs struct {
	TradeDate    string                       `json:"trade_date"`
	Phase        string                       `json:"phase"`
	UpdatedAt    time.Time                    `json:"updated_at"`
	Indices      []IndexQuote                 `json:"indices"`
	Quotes       []StockQuote                 `json:"quotes"`
	Pools        map[PoolType][]LimitPoolItem `json:"pools"`
	PoolKnown    map[PoolType]bool            `json:"pool_known"`
	QuoteQuality *QuoteQuality                `json:"quote_quality,omitempty"`
	PoolQuality  map[string]PoolQuality       `json:"pool_quality,omitempty"`
	STScope      string                       `json:"st_scope"`
	SnapshotID   string                       `json:"snapshot_id"`
}

// GainRule declares a cumulative adjusted gain threshold over a rolling day window.
type GainRule struct {
	Days    int     `json:"days"`
	Percent float64 `json:"percent"`
}

// FocusRules is the configurable rolling focus membership rule set.
type FocusRules struct {
	RuleVersion string     `json:"rule_version,omitempty"`
	Hold        int        `json:"hold_days"`
	Gains       []GainRule `json:"gains"`
}

// RollingSignal is one historical touch signal observed on a trade date.
type RollingSignal struct {
	TradeDate string `json:"trade_date"`
	Code      string `json:"code"`
	Reason    string `json:"reason"`
}

// RollingBar is one closing price observation for rolling gain calculation.
type RollingBar struct {
	TradeDate  string  `json:"trade_date"`
	Code       string  `json:"code"`
	ClosePrice float64 `json:"close_price"`
}

// RollingAdjustment is one ex-dividend / share-change adjustment observation.
type RollingAdjustment struct {
	TradeDate string  `json:"trade_date"`
	Code      string  `json:"code"`
	Dividend  float64 `json:"dividend"`
	NewShares float64 `json:"new_shares"`
	Payment   float64 `json:"payment"`
}
