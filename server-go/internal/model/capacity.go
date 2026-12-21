package model

import "time"

// CoverageTarget declares the target for a coverage metric and whether it is provisional.
type CoverageTarget struct {
	Metric      string  `json:"metric"`
	TargetPct   float64 `json:"target_pct"`
	Provisional bool    `json:"provisional"`
	Note        string  `json:"note,omitempty"`
}

// StockCoverageGap records quote and tick gaps for one focus stock.
type StockCoverageGap struct {
	Code                 string  `json:"code"`
	ExpectedQuoteSamples int     `json:"expected_quote_samples"`
	ObservedQuoteSamples int     `json:"observed_quote_samples"`
	QuoteCoveragePct     float64 `json:"quote_coverage_pct"`
	TickAttempts         int     `json:"tick_attempts"`
	TickSuccesses        int     `json:"tick_successes"`
	TickRows             int     `json:"tick_rows"`
	MissingReason        string  `json:"missing_reason,omitempty"`
}

// ArchiveTelemetry records post-market archive run telemetry.
type ArchiveTelemetry struct {
	TradeDate        string  `json:"trade_date"`
	Runs             int     `json:"runs"`
	LastDurationMs   float64 `json:"last_duration_ms"`
	LastFocusCount   int     `json:"last_focus_count"`
	LastMissingTicks int     `json:"last_missing_ticks"`
	LastError        string  `json:"last_error,omitempty"`
}

// CoverageReport is the read-only snapshot returned by GET /api/v1/system/coverage.
type CoverageReport struct {
	TradeDate              string             `json:"trade_date"`
	GeneratedAt            time.Time          `json:"generated_at"`
	ActiveFocusCount       int                `json:"active_focus_count"`
	L1PollAttempts         int                `json:"l1_poll_attempts"`
	L1PollSuccesses        int                `json:"l1_poll_successes"`
	L1PollSuccessRate      float64            `json:"l1_poll_success_rate"`
	L3PollAttempts         int                `json:"l3_poll_attempts"`
	L3PollSuccesses        int                `json:"l3_poll_successes"`
	L3PollSuccessRate      float64            `json:"l3_poll_success_rate"`
	QuoteExpectedSamples   int                `json:"quote_expected_samples"`
	QuoteObservedSamples   int                `json:"quote_observed_samples"`
	QuoteCoveragePct       float64            `json:"quote_coverage_pct"`
	QuoteTarget            CoverageTarget     `json:"quote_target"`
	TickAttempts           int                `json:"tick_attempts"`
	TickSuccesses          int                `json:"tick_successes"`
	TickErrors             int                `json:"tick_errors"`
	TickRowsSaved          int                `json:"tick_rows_saved"`
	TickCompletenessStatus string             `json:"tick_completeness_status"`
	TickCompletenessNote   string             `json:"tick_completeness_note"`
	Archive                ArchiveTelemetry   `json:"archive"`
	TopGaps                []StockCoverageGap `json:"top_gaps"`
	TotalGapStocks         int                `json:"total_gap_stocks"`
}

// CapacityTierResult reports one synthetic focus-pool tier in the offline capacity benchmark.
type CapacityTierResult struct {
	TierStocks        int            `json:"tier_stocks"`
	UniverseSize      int            `json:"universe_size"`
	L1Cycles          int            `json:"l1_cycles"`
	L3Cycles          int            `json:"l3_cycles"`
	L1LatencyP50Ms    float64        `json:"l1_latency_p50_ms"`
	L1LatencyP95Ms    float64        `json:"l1_latency_p95_ms"`
	L1LatencyMaxMs    float64        `json:"l1_latency_max_ms"`
	L3LatencyP50Ms    float64        `json:"l3_latency_p50_ms"`
	L3LatencyP95Ms    float64        `json:"l3_latency_p95_ms"`
	L3LatencyMaxMs    float64        `json:"l3_latency_max_ms"`
	ArchiveDurationMs float64        `json:"archive_duration_ms"`
	HeapAllocMB       float64        `json:"heap_alloc_mb"`
	HeapSysMB         float64        `json:"heap_sys_mb"`
	TotalAllocMB      float64        `json:"total_alloc_mb"`
	CPUTimeMs         float64        `json:"cpu_time_ms"`
	SQLiteBytes       int64          `json:"sqlite_bytes"`
	BooksDirBytes     int64          `json:"books_dir_bytes"`
	Coverage          CoverageReport `json:"coverage"`
	Limitations       []string       `json:"limitations"`
	Passed2C2GBudget  bool           `json:"passed_2c2g_budget"`
	Passed4C8GBudget  bool           `json:"passed_4c8g_budget"`
}

// CapacityBenchmarkReport aggregates all tiers and capacity recommendations.
type CapacityBenchmarkReport struct {
	GeneratedAt     time.Time            `json:"generated_at"`
	GoVersion       string               `json:"go_version"`
	NumCPU          int                  `json:"num_cpu"`
	Tiers           []CapacityTierResult `json:"tiers"`
	Recommendations []string             `json:"recommendations"`
}
