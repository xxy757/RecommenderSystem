package store

import (
	"sort"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	tickCompletenessUnverified = "unverified_no_ground_truth"
	tickCompletenessNote       = "no independent tick ground truth comparator is available; tick completeness cannot be verified"
	quoteCoverageTargetNote    = "provisional 99% five-level quote coverage target pending capacity validation"
	maxReportedGaps            = 50
)

type stockGapState struct {
	expectedQuotes int
	observedQuotes int
	quoteReason    string
	tickAttempts   int
	tickSuccesses  int
	tickRows       int
	tickReason     string
}

// CoverageTracker is a thread-safe in-memory telemetry recorder for collection coverage.
// It performs no network or disk writes and never imports provider or indicator packages.
type CoverageTracker struct {
	mu         sync.Mutex
	tradeDate  string
	active     map[string]struct{}
	l1Attempts int
	l1Success  int
	l3Attempts int
	l3Success  int
	quoteExp   int
	quoteObs   int
	tickAtt    int
	tickSucc   int
	tickErrs   int
	tickRows   int
	archive    model.ArchiveTelemetry
	gaps       map[string]*stockGapState
}

// NewCoverageTracker creates an empty coverage tracker bound to tradeDate.
func NewCoverageTracker(tradeDate string) *CoverageTracker {
	return &CoverageTracker{
		tradeDate: tradeDate,
		active:    make(map[string]struct{}),
		gaps:      make(map[string]*stockGapState),
	}
}

// TradeDate returns the trade date currently tracked.
func (t *CoverageTracker) TradeDate() string {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.tradeDate
}

// Reset clears all counters and binds the tracker to a new trade date.
func (t *CoverageTracker) Reset(tradeDate string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.tradeDate = tradeDate
	t.active = make(map[string]struct{})
	t.l1Attempts = 0
	t.l1Success = 0
	t.l3Attempts = 0
	t.l3Success = 0
	t.quoteExp = 0
	t.quoteObs = 0
	t.tickAtt = 0
	t.tickSucc = 0
	t.tickErrs = 0
	t.tickRows = 0
	t.archive = model.ArchiveTelemetry{}
	t.gaps = make(map[string]*stockGapState)
}

func (t *CoverageTracker) gapForLocked(code string) *stockGapState {
	st, ok := t.gaps[code]
	if !ok {
		st = &stockGapState{}
		t.gaps[code] = st
	}
	return st
}

// RecordL1Poll records one L1 full-market poll attempt and outcome.
func (t *CoverageTracker) RecordL1Poll(expected int, valid int, err error, elapsed time.Duration) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.l1Attempts++
	if err == nil {
		t.l1Success++
	}
}

// RecordL3QuotePoll records one L3 five-level quote poll over the active focus pool.
func (t *CoverageTracker) RecordL3QuotePoll(activeCodes []string, observedCodes []string, err error, elapsed time.Duration) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.l3Attempts++
	if err == nil {
		t.l3Success++
	}
	active := make(map[string]struct{}, len(activeCodes))
	for _, code := range activeCodes {
		if code == "" {
			continue
		}
		active[code] = struct{}{}
	}
	t.active = active

	observed := make(map[string]struct{}, len(observedCodes))
	if err == nil {
		for _, code := range observedCodes {
			if code == "" {
				continue
			}
			if _, inActive := active[code]; inActive {
				observed[code] = struct{}{}
			}
		}
	}

	for code := range active {
		st := t.gapForLocked(code)
		st.expectedQuotes++
		t.quoteExp++
		if _, ok := observed[code]; ok {
			st.observedQuotes++
			t.quoteObs++
			if st.quoteReason == "quote_missing" || st.quoteReason == "quote_poll_error" {
				st.quoteReason = ""
			}
			continue
		}
		if err != nil {
			st.quoteReason = "quote_poll_error"
		} else {
			st.quoteReason = "quote_missing"
		}
	}
}

// RecordL3TickFetch records one intraday tick fetch attempt for a stock.
func (t *CoverageTracker) RecordL3TickFetch(code string, tickCount int, err error) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.tickAtt++
	st := t.gapForLocked(code)
	st.tickAttempts++
	if err != nil {
		t.tickErrs++
		st.tickReason = "tick_error"
		return
	}
	if tickCount <= 0 {
		t.tickErrs++
		st.tickReason = "tick_empty"
		return
	}
	t.tickSucc++
	t.tickRows += tickCount
	st.tickSuccesses++
	st.tickRows += tickCount
	if st.tickReason != "" {
		st.tickReason = ""
	}
}

// RecordArchive records one post-market archive run.
func (t *CoverageTracker) RecordArchive(tradeDate string, focusCount int, missingTicks int, elapsed time.Duration, err error) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if tradeDate == "" {
		tradeDate = t.tradeDate
	}
	t.archive.TradeDate = tradeDate
	t.archive.Runs++
	t.archive.LastDurationMs = model.Round2(float64(elapsed) / float64(time.Millisecond))
	t.archive.LastFocusCount = focusCount
	t.archive.LastMissingTicks = missingTicks
	t.archive.LastError = ""
	if err != nil {
		t.archive.LastError = err.Error()
	}
}

// Report returns a consistent read-only snapshot of all accumulated telemetry.
func (t *CoverageTracker) Report(now time.Time) model.CoverageReport {
	t.mu.Lock()
	defer t.mu.Unlock()

	report := model.CoverageReport{
		TradeDate:            t.tradeDate,
		GeneratedAt:          now,
		ActiveFocusCount:     len(t.active),
		L1PollAttempts:       t.l1Attempts,
		L1PollSuccesses:      t.l1Success,
		L1PollSuccessRate:    ratePct(t.l1Success, t.l1Attempts),
		L3PollAttempts:       t.l3Attempts,
		L3PollSuccesses:      t.l3Success,
		L3PollSuccessRate:    ratePct(t.l3Success, t.l3Attempts),
		QuoteExpectedSamples: t.quoteExp,
		QuoteObservedSamples: t.quoteObs,
		QuoteCoveragePct:     ratePct(t.quoteObs, t.quoteExp),
		QuoteTarget: model.CoverageTarget{
			Metric:      "l3_5level_quote_coverage",
			TargetPct:   99.0,
			Provisional: true,
			Note:        quoteCoverageTargetNote,
		},
		TickAttempts:           t.tickAtt,
		TickSuccesses:          t.tickSucc,
		TickErrors:             t.tickErrs,
		TickRowsSaved:          t.tickRows,
		TickCompletenessStatus: tickCompletenessUnverified,
		TickCompletenessNote:   tickCompletenessNote,
		Archive:                t.archive,
	}

	gaps := make([]model.StockCoverageGap, 0)
	for code, st := range t.gaps {
		quoteGap := st.expectedQuotes > st.observedQuotes
		tickGap := st.tickAttempts > st.tickSuccesses
		if !quoteGap && !tickGap {
			continue
		}
		reason := ""
		if quoteGap {
			reason = st.quoteReason
			if reason == "" {
				reason = "quote_missing"
			}
		} else if tickGap {
			reason = st.tickReason
			if reason == "" {
				reason = "tick_missing"
			}
		}
		gaps = append(gaps, model.StockCoverageGap{
			Code:                 code,
			ExpectedQuoteSamples: st.expectedQuotes,
			ObservedQuoteSamples: st.observedQuotes,
			QuoteCoveragePct:     ratePct(st.observedQuotes, st.expectedQuotes),
			TickAttempts:         st.tickAttempts,
			TickSuccesses:        st.tickSuccesses,
			TickRows:             st.tickRows,
			MissingReason:        reason,
		})
	}
	sort.Slice(gaps, func(i, j int) bool {
		if gaps[i].QuoteCoveragePct != gaps[j].QuoteCoveragePct {
			return gaps[i].QuoteCoveragePct < gaps[j].QuoteCoveragePct
		}
		missI := gaps[i].ExpectedQuoteSamples - gaps[i].ObservedQuoteSamples
		missJ := gaps[j].ExpectedQuoteSamples - gaps[j].ObservedQuoteSamples
		if missI != missJ {
			return missI > missJ
		}
		rateI := ratePct(gaps[i].TickSuccesses, gaps[i].TickAttempts)
		rateJ := ratePct(gaps[j].TickSuccesses, gaps[j].TickAttempts)
		if rateI != rateJ {
			return rateI < rateJ
		}
		return gaps[i].Code < gaps[j].Code
	})
	report.TotalGapStocks = len(gaps)
	if len(gaps) > maxReportedGaps {
		gaps = gaps[:maxReportedGaps]
	}
	report.TopGaps = gaps
	return report
}

func ratePct(numerator, denominator int) float64 {
	if denominator <= 0 {
		return 0
	}
	return model.Round2(float64(numerator) / float64(denominator) * 100)
}
