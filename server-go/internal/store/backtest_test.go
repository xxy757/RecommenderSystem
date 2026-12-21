package store

import (
	"context"
	"math"
	"testing"
)

func almostEq(a, b, tol float64) bool {
	return math.Abs(a-b) <= tol
}

func TestTrackingSummaryReadsOpenReturnColumnsWhenPresent(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	_, err := s.db.Exec(`CREATE TABLE track_results (
		rec_date TEXT, track_date TEXT, stock_code TEXT, stock_name TEXT,
		open_price REAL, high_price REAL, close_price REAL, low_price REAL,
		max_return REAL, close_return REAL, open_max_return REAL, open_close_return REAL,
		is_buyable INTEGER, buyability_reason TEXT, is_hit INTEGER, rec_rank INTEGER)`)
	if err != nil {
		t.Fatal(err)
	}
	_, err = s.db.Exec(`INSERT INTO track_results VALUES
		('2026-12-08','2026-12-09','000001','buy1',10,11,10.5,9.9,10,5,10,5,1,'buyable',0,1),
		('2026-12-08','2026-12-09','000002','oneword',11,11,11,11,10,10,NULL,NULL,0,'t1_one_word_limit_up',1,2)`)
	if err != nil {
		t.Fatal(err)
	}
	summary, err := s.GetTrackingSummary(ctx, "", "")
	if err != nil {
		t.Fatal(err)
	}
	if summary.BuyableCount != 1 || summary.UnbuyableCount != 1 {
		t.Fatalf("unexpected buyability counts: %+v", summary)
	}
	if summary.AvgOpenCloseReturn == nil || !almostEq(*summary.AvgOpenCloseReturn, 5.0, 1e-6) {
		t.Fatalf("unexpected AvgOpenCloseReturn: %+v", summary.AvgOpenCloseReturn)
	}
	if summary.Details[1].BuyabilityReason == nil || *summary.Details[1].BuyabilityReason != "t1_one_word_limit_up" {
		t.Fatalf("missing buyability reason: %+v", summary.Details[1])
	}
}

func TestGetBacktestSummaryEmptyAndPopulatedAndDerivedCost(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()

	// 1) Missing table must return clean empty summary without error.
	empty, err := s.GetBacktestSummary(ctx, "", "", 0)
	if err != nil {
		t.Fatalf("unexpected error on missing table: %v", err)
	}
	if empty.TotalDays != 0 || len(empty.Points) != 0 {
		t.Fatalf("expected empty summary, got %+v", empty)
	}

	// 2) Populate backtest_daily with SQLAlchemy-style DATE columns including a wrong-date row (2026-12-07 -> 2026-12-15) that must be ignored.
	_, err = s.db.Exec(`CREATE TABLE backtest_daily (
		rec_date DATE, track_date DATE, strategy TEXT, cost_bps REAL,
		total_count INTEGER, buyable_count INTEGER, unbuyable_count INTEGER,
		hit_count INTEGER, evaluated_hit_count INTEGER,
		daily_return REAL, gross_daily_return REAL, legacy_close_return REAL,
		nav REAL, drawdown REAL)`)
	if err != nil {
		t.Fatal(err)
	}
	_, err = s.db.Exec(`INSERT INTO backtest_daily VALUES
		('2026-12-07','2026-12-15','llm',0,1,1,0,1,1,99.0,99.0,99.0,1.99,0.0),
		('2026-12-07','2026-12-08','llm',0,2,1,1,1,2,5.0,5.0,7.5,1.05,0.0),
		('2026-12-08','2026-12-09','llm',0,1,0,1,1,1,0.0,0.0,10.0,1.05,0.0),
		('2026-12-09','2026-12-10','llm',0,1,1,0,0,1,-4.0,-4.0,-4.0,1.008,-4.0),
		('2026-12-07','2026-12-08','model_top3_filtered',0,2,2,0,0,2,1.5,1.5,1.5,1.015,0.0),
		('2026-12-08','2026-12-09','model_top3_filtered',0,2,1,1,1,2,3.0,3.0,6.5,1.04545,0.0),
		('2026-12-09','2026-12-10','model_top3_filtered',0,2,2,0,0,2,-1.0,-1.0,-1.0,1.034996,-1.0),
		('2026-12-07','2026-12-08','benchmark_limit_up',0,3,2,1,1,3,1.5,1.5,4.3,1.015,0.0),
		('2026-12-08','2026-12-09','benchmark_limit_up',0,2,1,1,1,2,3.0,3.0,6.5,1.04545,0.0),
		('2026-12-09','2026-12-10','benchmark_limit_up',0,2,2,0,0,2,-1.0,-1.0,-1.0,1.034996,-1.0),
		('2026-12-07','2026-12-08','benchmark_csi300',0,1,1,0,0,0,1.0,1.0,1.0,1.01,0.0),
		('2026-12-08','2026-12-09','benchmark_csi300',0,1,1,0,0,0,-0.5,-0.5,-0.5,1.00495,-0.5),
		('2026-12-09','2026-12-10','benchmark_csi300',0,0,0,0,0,0,NULL,NULL,NULL,1.00495,-0.5)`)
	if err != nil {
		t.Fatal(err)
	}

	sum0, err := s.GetBacktestSummary(ctx, "", "", 0)
	if err != nil {
		t.Fatalf("GetBacktestSummary(0) failed: %v", err)
	}
	if sum0.TotalDays != 3 || len(sum0.Points) != 3 {
		t.Fatalf("expected 3 days, got %+v", sum0)
	}
	byS := map[string]float64{}
	for _, st := range sum0.Strategies {
		byS[st.Strategy] = st.CumulativeReturnPct
	}
	if !almostEq(byS["llm"], 0.8, 1e-3) {
		t.Fatalf("llm cum return expected 0.8, got %v", byS["llm"])
	}
	if sum0.Points[2].CSI300Return != nil || sum0.Points[2].CSI300NAV != nil {
		t.Fatalf("missing csi300 must remain nil: %+v", sum0.Points[2])
	}
	if sum0.ABComparison.LLMVsModelTop3Filtered.OverlapDays != 3 {
		t.Fatalf("expected 3 overlap days: %+v", sum0.ABComparison.LLMVsModelTop3Filtered)
	}

	// 3) Derive cost_bps=15 cleanly from 0bps rows; cash day (day 2) must stay 0.0% without fee!
	sum15, err := s.GetBacktestSummary(ctx, "", "", 15)
	if err != nil {
		t.Fatalf("GetBacktestSummary(15) failed: %v", err)
	}
	if sum15.Points[1].LLMReturn == nil || !almostEq(*sum15.Points[1].LLMReturn, 0.0, 1e-6) {
		t.Fatalf("cash day must remain 0.0 under 15bps, got %+v", sum15.Points[1].LLMReturn)
	}
	expected15 := (1.0485*1.0*0.9585 - 1.0) * 100.0
	for _, st := range sum15.Strategies {
		if st.Strategy == "llm" && !almostEq(st.CumulativeReturnPct, expected15, 1e-3) {
			t.Fatalf("expected llm 15bps cum return %.4f, got %.4f", expected15, st.CumulativeReturnPct)
		}
	}
}
