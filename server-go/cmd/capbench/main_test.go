package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

func TestRunBenchmarkScaledTiers(t *testing.T) {
	baseDir := t.TempDir()
	cfg := benchConfig{
		Tiers:         []int{100, 200},
		UniverseSize:  300,
		L1Cycles:      1,
		L3Cycles:      2,
		TicksPerStock: 5,
		TradeDate:     "2026-12-08",
		BaseDir:       baseDir,
	}
	started := time.Now()
	report, err := runBenchmark(cfg)
	if err != nil {
		t.Fatalf("runBenchmark: %v", err)
	}
	if elapsed := time.Since(started); elapsed > 15*time.Second {
		t.Fatalf("scaled benchmark too slow: %v", elapsed)
	}
	if len(report.Tiers) != 2 {
		t.Fatalf("tiers = %d, want 2", len(report.Tiers))
	}
	if report.GeneratedAt.IsZero() || report.GoVersion == "" || report.NumCPU <= 0 || len(report.Recommendations) == 0 {
		t.Fatalf("incomplete benchmark header: %+v", report)
	}
	for i, wantTier := range []int{100, 200} {
		tier := report.Tiers[i]
		if tier.TierStocks != wantTier || tier.UniverseSize != 300 {
			t.Fatalf("tier identity wrong: %+v", tier)
		}
		if tier.L1Cycles != 1 || tier.L3Cycles != 2 {
			t.Fatalf("cycles wrong: %+v", tier)
		}
		if tier.L1LatencyP50Ms < 0 || tier.L1LatencyP50Ms > tier.L1LatencyP95Ms || tier.L1LatencyP95Ms > tier.L1LatencyMaxMs || tier.L1LatencyMaxMs <= 0 {
			t.Fatalf("L1 latency percentiles invalid: p50=%v p95=%v max=%v", tier.L1LatencyP50Ms, tier.L1LatencyP95Ms, tier.L1LatencyMaxMs)
		}
		if tier.L3LatencyP50Ms < 0 || tier.L3LatencyP50Ms > tier.L3LatencyP95Ms || tier.L3LatencyP95Ms > tier.L3LatencyMaxMs || tier.L3LatencyMaxMs <= 0 {
			t.Fatalf("L3 latency percentiles invalid: p50=%v p95=%v max=%v", tier.L3LatencyP50Ms, tier.L3LatencyP95Ms, tier.L3LatencyMaxMs)
		}
		if tier.ArchiveDurationMs <= 0 {
			t.Fatalf("archive duration must be measured: %v", tier.ArchiveDurationMs)
		}
		if tier.HeapAllocMB <= 0 || tier.HeapSysMB <= 0 || tier.TotalAllocMB <= 0 || tier.CPUTimeMs < 0 {
			t.Fatalf("resource metrics missing: %+v", tier)
		}
		if tier.SQLiteBytes <= 0 || tier.BooksDirBytes <= 0 {
			t.Fatalf("disk accounting missing: sqlite=%d books=%d", tier.SQLiteBytes, tier.BooksDirBytes)
		}
		tierDir := filepath.Join(baseDir, "tier-"+itoa(wantTier))
		if info, err := os.Stat(filepath.Join(tierDir, "state.db")); err != nil || info.Size() == 0 {
			t.Fatalf("expected sqlite db file for tier %d: info=%v err=%v", wantTier, info, err)
		}
		if books := dirBytes(filepath.Join(tierDir, "focus")); books <= 0 {
			t.Fatalf("expected focus books bytes for tier %d, got %d", wantTier, books)
		}
		if len(tier.Limitations) == 0 {
			t.Fatalf("limitations must be explicit: %+v", tier)
		}

		cov := tier.Coverage
		if cov.TradeDate != "2026-12-08" || cov.ActiveFocusCount != wantTier {
			t.Fatalf("coverage identity wrong: %+v", cov)
		}
		if cov.L1PollAttempts != 2 || cov.L1PollSuccesses != 2 || cov.L1PollSuccessRate != 100 {
			// 1 requested L1 cycle + 1 L1 refresh inside ArchivePostMarket.
			t.Fatalf("L1 poll coverage wrong: %+v", cov)
		}
		if cov.L3PollAttempts != 2 || cov.L3PollSuccesses != 2 || cov.L3PollSuccessRate != 100 {
			t.Fatalf("L3 poll coverage wrong: %+v", cov)
		}
		if cov.QuoteExpectedSamples != wantTier*2 || cov.QuoteObservedSamples != wantTier*2 || cov.QuoteCoveragePct != 100 {
			t.Fatalf("quote coverage wrong: %+v", cov)
		}
		if cov.QuoteTarget.Metric != "l3_5level_quote_coverage" || cov.QuoteTarget.TargetPct != 99.0 || !cov.QuoteTarget.Provisional {
			t.Fatalf("quote target wrong: %+v", cov.QuoteTarget)
		}
		wantTickAttempts := 12 + wantTier
		if cov.TickAttempts != wantTickAttempts || cov.TickSuccesses != wantTickAttempts || cov.TickErrors != 0 || cov.TickRowsSaved != wantTickAttempts*5 {
			t.Fatalf("tick telemetry wrong (want attempts=%d): %+v", wantTickAttempts, cov)
		}
		if cov.TickCompletenessStatus != "unverified_no_ground_truth" || cov.TickCompletenessNote == "" {
			t.Fatalf("tick completeness status wrong: %+v", cov)
		}
		if cov.Archive.Runs != 1 || cov.Archive.LastFocusCount != wantTier || cov.Archive.LastMissingTicks != 0 || cov.Archive.LastError != "" {
			t.Fatalf("archive telemetry wrong: %+v", cov.Archive)
		}
		if cov.TotalGapStocks != 0 || len(cov.TopGaps) != 0 {
			t.Fatalf("unexpected gaps in clean run: total=%d top=%+v", cov.TotalGapStocks, cov.TopGaps)
		}
	}
}

func TestRunBenchmarkGapReporting(t *testing.T) {
	cfg := benchConfig{
		Tiers:          []int{20},
		UniverseSize:   30,
		L1Cycles:       1,
		L3Cycles:       2,
		TicksPerStock:  3,
		TradeDate:      "2026-12-08",
		BaseDir:        t.TempDir(),
		SkipArchive:    true,
		MissingEvery:   7,
		QuoteFailEvery: 3,
		TickFailEvery:  5,
		TickEmptyEvery: 4,
	}
	report, err := runBenchmark(cfg)
	if err != nil {
		t.Fatalf("runBenchmark: %v", err)
	}
	if len(report.Tiers) != 1 {
		t.Fatalf("tiers = %d", len(report.Tiers))
	}
	tier := report.Tiers[0]
	cov := tier.Coverage
	if cov.ActiveFocusCount != 18 {
		t.Fatalf("active focus = %d, want 18 (missing 7 and 14)", cov.ActiveFocusCount)
	}
	if cov.L3PollAttempts != 2 || cov.L3PollSuccesses != 1 || cov.L3PollSuccessRate != 50 {
		t.Fatalf("L3 poll failure not reported: %+v", cov)
	}
	if cov.QuoteExpectedSamples != 36 || cov.QuoteObservedSamples != 18 || cov.QuoteCoveragePct != 50 {
		t.Fatalf("quote coverage gap wrong: %+v", cov)
	}
	if cov.TickAttempts != 6 || cov.TickSuccesses != 4 || cov.TickErrors != 2 || cov.TickRowsSaved != 12 {
		t.Fatalf("tick gap telemetry wrong: %+v", cov)
	}
	if cov.TickCompletenessStatus != "unverified_no_ground_truth" {
		t.Fatalf("tick status = %q", cov.TickCompletenessStatus)
	}
	if cov.Archive.Runs != 0 {
		t.Fatalf("archive should be skipped: %+v", cov.Archive)
	}
	if cov.TotalGapStocks != 18 || len(cov.TopGaps) == 0 || len(cov.TopGaps) > 50 {
		t.Fatalf("gap reporting wrong: total=%d top=%d", cov.TotalGapStocks, len(cov.TopGaps))
	}
	worse := cov.TopGaps[0]
	if worse.QuoteCoveragePct != 50 || worse.MissingReason == "" {
		t.Fatalf("worst gap detail wrong: %+v", worse)
	}
	foundTickGap := false
	for _, gap := range cov.TopGaps {
		if gap.TickAttempts > 0 && gap.TickSuccesses < gap.TickAttempts {
			foundTickGap = true
			break
		}
	}
	if !foundTickGap {
		t.Fatalf("expected at least one per-stock tick gap in top_gaps: %+v", cov.TopGaps)
	}
	if len(tier.Limitations) == 0 {
		t.Fatalf("limitations missing")
	}
}

func TestProviderHealthsIncludesQuoteAndHubDetails(t *testing.T) {
	cal := calendar.New("")
	hot := store.NewHotStore("2026-12-08", 10)
	quotes := &syntheticQuoteProvider{day: "2026-12-08", focusMax: 10}
	hub := &syntheticHubProvider{day: "2026-12-08", ticksPerStock: 1}
	collector := engine.NewCollector(quotes, hub, hot, nil, cal, nil, 0)
	healths := collector.ProviderHealths()
	names := make([]string, 0, len(healths))
	for _, h := range healths {
		names = append(names, h.Name)
	}
	want := []string{"synthetic_quote", "synthetic_hub", "synthetic_quote_primary", "synthetic_quote_backup", "synthetic_hub_pools", "synthetic_hub_ticks"}
	if len(names) != len(want) {
		t.Fatalf("provider healths = %v, want %v", names, want)
	}
	for i := range want {
		if names[i] != want[i] {
			t.Fatalf("provider health order[%d] = %q, want %q (all=%v)", i, names[i], want[i], names)
		}
	}
}

func TestParseTiersAndInvalidConfig(t *testing.T) {
	tiers, err := parseTiers("1000, 1700,4600")
	if err != nil || len(tiers) != 3 || tiers[0] != 1000 || tiers[2] != 4600 {
		t.Fatalf("parseTiers = %v err=%v", tiers, err)
	}
	if _, err := parseTiers("1000,abc"); err == nil {
		t.Fatalf("expected invalid tier error")
	}
	if _, err := runBenchmark(benchConfig{Tiers: []int{50}, UniverseSize: 40, BaseDir: t.TempDir()}); err == nil {
		t.Fatalf("expected tier > universe error")
	}

	report := model.CapacityBenchmarkReport{
		GeneratedAt: time.Now(),
		GoVersion:   "go-test",
		NumCPU:      2,
		Tiers: []model.CapacityTierResult{{
			TierStocks: 100, UniverseSize: 200, ArchiveDurationMs: 1.5,
			HeapAllocMB: 10, HeapSysMB: 20, CPUTimeMs: 5, SQLiteBytes: 4096, BooksDirBytes: 2048,
			Coverage: model.CoverageReport{
				ActiveFocusCount: 100, L1PollSuccessRate: 100, L3PollSuccessRate: 100,
				QuoteCoveragePct: 100, TickCompletenessStatus: "unverified_no_ground_truth",
			},
			Passed2C2GBudget: true, Passed4C8GBudget: true,
		}},
		Recommendations: []string{"test recommendation"},
	}
	md := formatMarkdown(report)
	for _, needle := range []string{"# Capacity Benchmark Report", "| 100 |", "unverified_no_ground_truth", "test recommendation", "Coverage"} {
		if !strings.Contains(md, needle) {
			t.Fatalf("markdown missing %q:\n%s", needle, md)
		}
	}
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	digits := make([]byte, 0, 10)
	for n > 0 {
		digits = append(digits, byte('0'+n%10))
		n /= 10
	}
	for i, j := 0, len(digits)-1; i < j; i, j = i+1, j-1 {
		digits[i], digits[j] = digits[j], digits[i]
	}
	return string(digits)
}
