package model

// BacktestStrategyMetrics summarizes portfolio performance for one strategy or benchmark (XUE-20 / F-6).
type BacktestStrategyMetrics struct {
	Strategy            string   `json:"strategy"`
	Label               string   `json:"label"`
	TradingDays         int      `json:"trading_days"`
	ActiveDays          int      `json:"active_days"`
	CashDays            int      `json:"cash_days"`
	TotalPicks          int      `json:"total_picks"`
	BuyablePicks        int      `json:"buyable_picks"`
	UnbuyablePicks      int      `json:"unbuyable_picks"`
	HitCount            int      `json:"hit_count"`
	EvaluatedHitCount   int      `json:"evaluated_hit_count"`
	HitRate             *float64 `json:"hit_rate"`
	FinalNAV            float64  `json:"final_nav"`
	CumulativeReturnPct float64  `json:"cumulative_return_pct"`
	MaxDrawdownPct      float64  `json:"max_drawdown_pct"`
	WinRate             *float64 `json:"win_rate"`
	ProfitLossRatio     *float64 `json:"profit_loss_ratio"`
	AvgDailyReturnPct   *float64 `json:"avg_daily_return_pct"`
	ExcessVsLimitUpPct  *float64 `json:"excess_vs_limit_up_pct"`
	ExcessVsCSI300Pct   *float64 `json:"excess_vs_csi300_pct"`
}

// BacktestABDiff compares LLM final picks against a pure-model baseline on aligned overlap dates (F-7).
type BacktestABDiff struct {
	BaselineStrategy          string   `json:"baseline_strategy"`
	OverlapDays               int      `json:"overlap_days"`
	LLMCumulativeReturnPct    *float64 `json:"llm_cumulative_return_pct"`
	BaselineCumulativeRetPct  *float64 `json:"baseline_cumulative_return_pct"`
	CumulativeReturnDiffPct   *float64 `json:"cumulative_return_diff_pct"`
	AvgDailyReturnDiffPct     *float64 `json:"avg_daily_return_diff_pct"`
	WinRateDiff               *float64 `json:"win_rate_diff"`
	HitRateDiff               *float64 `json:"hit_rate_diff"`
	MaxDrawdownDiffPct        *float64 `json:"max_drawdown_diff_pct"`
}

// BacktestABComparison bundles filtered and raw pure-model Top-3 control diffs.
type BacktestABComparison struct {
	LLMVsModelTop3Filtered BacktestABDiff `json:"llm_vs_model_top3_filtered"`
	LLMVsModelTop3Raw      BacktestABDiff `json:"llm_vs_model_top3_raw"`
}

// BacktestPoint aligns daily NAV and return across strategies and dual benchmarks for one rec_date.
type BacktestPoint struct {
	RecDate          string   `json:"rec_date"`
	TrackDate        string   `json:"track_date"`
	LLMNAV           *float64 `json:"llm_nav"`
	LLMReturn        *float64 `json:"llm_return"`
	LLMBuyable       int      `json:"llm_buyable"`
	LLMUnbuyable     int      `json:"llm_unbuyable"`
	ModelTop3NAV     *float64 `json:"model_top3_nav"`
	ModelTop3Return  *float64 `json:"model_top3_return"`
	ModelTop3Buyable int      `json:"model_top3_buyable"`
	ModelTop3RawNAV  *float64 `json:"model_top3_raw_nav"`
	ModelTop3RawRet  *float64 `json:"model_top3_raw_return"`
	LimitUpNAV       *float64 `json:"limit_up_nav"`
	LimitUpReturn    *float64 `json:"limit_up_return"`
	CSI300NAV        *float64 `json:"csi300_nav"`
	CSI300Return     *float64 `json:"csi300_return"`
}

// BacktestSummary is returned by GET /api/v1/backtest/summary.
type BacktestSummary struct {
	StartDate    string                    `json:"start_date"`
	EndDate      string                    `json:"end_date"`
	CostBps      float64                   `json:"cost_bps"`
	TotalDays    int                       `json:"total_days"`
	Strategies   []BacktestStrategyMetrics `json:"strategies"`
	ABComparison BacktestABComparison      `json:"ab_comparison"`
	Points       []BacktestPoint           `json:"points"`
}
