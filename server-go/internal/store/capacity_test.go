package store

import (
	"errors"
	"sync"
	"testing"
	"time"
)

func TestCoverageTrackerDefaultsAndSeparation(t *testing.T) {
	tracker := NewCoverageTracker("2026-12-08")
	now := time.Date(2026, 12, 8, 15, 5, 0, 0, time.UTC)
	empty := tracker.Report(now)
	if empty.TradeDate != "2026-12-08" {
		t.Fatalf("trade date = %q", empty.TradeDate)
	}
	if empty.QuoteTarget.Metric != "l3_5level_quote_coverage" || empty.QuoteTarget.TargetPct != 99.0 || !empty.QuoteTarget.Provisional {
		t.Fatalf("unexpected target: %+v", empty.QuoteTarget)
	}
	if empty.TickCompletenessStatus != "unverified_no_ground_truth" || empty.TickCompletenessNote == "" {
		t.Fatalf("tick status must be explicitly unverified: %+v", empty)
	}
	if empty.QuoteTarget.Note == "" {
		t.Fatalf("quote target note missing")
	}
	if empty.TopGaps == nil || len(empty.TopGaps) != 0 {
		t.Fatalf("top gaps must be non-nil empty: %#v", empty.TopGaps)
	}

	tracker.RecordL1Poll(100, 100, nil, 12*time.Millisecond)
	tracker.RecordL1Poll(100, 0, errors.New("rate limited"), 15*time.Millisecond)
	// Poll 1 succeeds with one stock missing; poll 2 fails outright.
	tracker.RecordL3QuotePoll([]string{"000001", "000002", "000003"}, []string{"000001", "000003"}, nil, 4*time.Millisecond)
	tracker.RecordL3QuotePoll([]string{"000001", "000002", "000003"}, []string{"000001", "000002", "000003"}, errors.New("upstream down"), 5*time.Millisecond)
	tracker.RecordL3TickFetch("000001", 12, nil)
	tracker.RecordL3TickFetch("000002", 0, nil)
	tracker.RecordL3TickFetch("000003", 0, errors.New("tick failed"))
	tracker.RecordArchive("2026-12-08", 3, 2, 120*time.Millisecond, errors.New("missing focus ticks"))

	report := tracker.Report(now)
	if report.L1PollAttempts != 2 || report.L1PollSuccesses != 1 || report.L1PollSuccessRate != 50.0 {
		t.Fatalf("L1 poll stats wrong: %+v", report)
	}
	if report.L3PollAttempts != 2 || report.L3PollSuccesses != 1 || report.L3PollSuccessRate != 50.0 {
		t.Fatalf("L3 poll stats wrong: %+v", report)
	}
	if report.ActiveFocusCount != 3 {
		t.Fatalf("active focus = %d, want 3", report.ActiveFocusCount)
	}
	if report.QuoteExpectedSamples != 6 || report.QuoteObservedSamples != 2 || report.QuoteCoveragePct != 33.33 {
		t.Fatalf("quote coverage wrong: exp=%d obs=%d pct=%v", report.QuoteExpectedSamples, report.QuoteObservedSamples, report.QuoteCoveragePct)
	}
	if report.TickAttempts != 3 || report.TickSuccesses != 1 || report.TickErrors != 2 || report.TickRowsSaved != 12 {
		t.Fatalf("tick stats wrong: %+v", report)
	}
	if report.TickCompletenessStatus != "unverified_no_ground_truth" {
		t.Fatalf("tick completeness status changed: %q", report.TickCompletenessStatus)
	}
	if report.Archive.Runs != 1 || report.Archive.LastDurationMs != 120 || report.Archive.LastFocusCount != 3 || report.Archive.LastMissingTicks != 2 || report.Archive.LastError == "" {
		t.Fatalf("archive stats wrong: %+v", report.Archive)
	}
	if report.TotalGapStocks != 3 || len(report.TopGaps) != 3 {
		t.Fatalf("gaps = total %d top %+v", report.TotalGapStocks, report.TopGaps)
	}
	// 000002 0/2; 000003 and 000001 1/2, tie broken by tick success rate then code.
	if report.TopGaps[0].Code != "000002" || report.TopGaps[0].QuoteCoveragePct != 0 || report.TopGaps[0].MissingReason != "quote_poll_error" {
		t.Fatalf("unexpected worst gap: %+v", report.TopGaps[0])
	}
	if report.TopGaps[1].Code != "000003" || report.TopGaps[1].QuoteCoveragePct != 50 || report.TopGaps[1].TickAttempts != 1 || report.TopGaps[1].TickSuccesses != 0 {
		t.Fatalf("unexpected second gap: %+v", report.TopGaps[1])
	}
	if report.TopGaps[2].Code != "000001" || report.TopGaps[2].TickSuccesses != 1 {
		t.Fatalf("unexpected third gap: %+v", report.TopGaps[2])
	}

	// A later successful tick fetch clears the tick-only reason; archive success clears LastError.
	tracker.RecordL3TickFetch("000003", 7, nil)
	tracker.RecordArchive("2026-12-08", 3, 0, 90*time.Millisecond, nil)
	updated := tracker.Report(now)
	if updated.Archive.LastError != "" || updated.Archive.Runs != 2 || updated.Archive.LastDurationMs != 90 {
		t.Fatalf("archive recovery wrong: %+v", updated.Archive)
	}
	if updated.TickSuccesses != 2 || updated.TickRowsSaved != 19 {
		t.Fatalf("tick update wrong: %+v", updated)
	}
	if updated.TotalGapStocks != 3 {
		t.Fatalf("quote gap remains for 3 stocks: %d", updated.TotalGapStocks)
	}
}

func TestCoverageTrackerCapsTopGapsAndReset(t *testing.T) {
	tracker := NewCoverageTracker("2026-12-08")
	active := make([]string, 0, 60)
	for i := 0; i < 60; i++ {
		active = append(active, code6(i+1))
	}
	tracker.RecordL3QuotePoll(active, nil, nil, time.Millisecond)
	report := tracker.Report(time.Now())
	if report.TotalGapStocks != 60 || len(report.TopGaps) != 50 {
		t.Fatalf("expected total=60 top=50, got total=%d top=%d", report.TotalGapStocks, len(report.TopGaps))
	}

	tracker.RecordL1Poll(10, 10, nil, time.Second)
	tracker.Reset("2026-12-09")
	reset := tracker.Report(time.Now())
	if reset.TradeDate != "2026-12-09" || reset.L1PollAttempts != 0 || reset.L3PollAttempts != 0 || reset.QuoteExpectedSamples != 0 || reset.TotalGapStocks != 0 || reset.Archive.Runs != 0 {
		t.Fatalf("reset did not clear state: %+v", reset)
	}
	if reset.TickCompletenessStatus != "unverified_no_ground_truth" || !reset.QuoteTarget.Provisional {
		t.Fatalf("reset lost defaults: %+v", reset)
	}
}

func TestCoverageTrackerConcurrentAccess(t *testing.T) {
	tracker := NewCoverageTracker("2026-12-08")
	var wg sync.WaitGroup
	for g := 0; g < 8; g++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := 0; i < 50; i++ {
				tracker.RecordL1Poll(100, 99, nil, time.Millisecond)
				tracker.RecordL3QuotePoll([]string{"000001", "000002"}, []string{"000001"}, nil, time.Millisecond)
				tracker.RecordL3TickFetch("000001", 5, nil)
				tracker.RecordArchive("2026-12-08", 2, 0, time.Millisecond, nil)
				_ = tracker.Report(time.Now())
			}
		}()
	}
	wg.Wait()
	report := tracker.Report(time.Now())
	if report.L1PollAttempts != 400 || report.L3PollAttempts != 400 || report.TickAttempts != 400 || report.Archive.Runs != 400 {
		t.Fatalf("concurrent counters lost updates: %+v", report)
	}
	if report.QuoteExpectedSamples != 800 || report.QuoteObservedSamples != 400 {
		t.Fatalf("concurrent quote samples wrong: %+v", report)
	}
}

func code6(n int) string {
	return string([]byte{
		byte('0' + (n/100000)%10),
		byte('0' + (n/10000)%10),
		byte('0' + (n/1000)%10),
		byte('0' + (n/100)%10),
		byte('0' + (n/10)%10),
		byte('0' + n%10),
	})
}
