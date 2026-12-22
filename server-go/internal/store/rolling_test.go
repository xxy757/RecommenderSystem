package store

import (
	"context"
	"fmt"
	"path/filepath"
	"testing"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
)

func testFocusStore(t *testing.T) *ColdStore {
	t.Helper()
	s, err := OpenSQLite(filepath.Join(t.TempDir(), "hub.db"))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	return s
}

func TestRollingTouch(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	cal := calendar.New("")
	load := func(day string, rules FocusRules) ([]model.RollingSignal, []model.RollingBar, []model.RollingAdjustment) {
		signals, bars, adjustments, err := s.LoadRollingInputs(ctx, cal, day, rules)
		if err != nil {
			t.Fatal(err)
		}
		return signals, bars, adjustments
	}
	hot := NewHotStore("2026-12-01", 150)
	var pool []model.LimitPoolItem
	for i := 1; i <= 759; i++ {
		pool = append(pool, model.LimitPoolItem{Code: fmt.Sprintf("%06d", i)})
	}
	hot.SetPool(model.PoolBroken, pool)
	for range 2 {
		if err := s.RecordTouches(ctx, hot, cal, 10); err != nil {
			t.Fatal(err)
		}
	}
	if signals, _, _ := load("2026-11-30", DefaultRules()); len(signals) != 0 {
		t.Fatal("lookahead", len(signals))
	}
	if len(hot.FocusCodes()) != 759 {
		t.Fatal("truncated")
	}
	if signals, _, _ := load("2026-12-03", DefaultRules()); len(signals) != 759 {
		t.Fatal("signals missing", len(signals))
	}
	hot = NewHotStore("2026-12-03", 1)
	hot.RestoreRolling(hot.TradeDate(), map[string]model.FocusWindow{
		"000001": {LastTriggerDate: "2026-12-01", LastBrokenDate: "2026-12-01", ExpiresOn: "2026-12-15", TriggerReason: "broken"},
	})
	stock, _ := hot.FocusDetail("000001")
	if len(hot.FocusCodes()) != 1 || stock.ExpiresOn != "2026-12-15" || stock.TriggerReason != "broken" || len(stock.Tags) != 1 || stock.Tags[0] != "rolling" {
		t.Fatal(stock)
	}
	hot.UpdateQuotes([]model.StockQuote{{Code: "000001", Price: 11, LimitUpPrice: 11, QuoteTime: "20261203093000"}}, 0)
	if err := s.RecordTouches(ctx, hot, cal, 10); err != nil {
		t.Fatal(err)
	}
	stock, _ = hot.FocusDetail("000001")
	if stock.LastBrokenDate != "2026-12-01" || stock.LastLimitUpDate != "2026-12-03" {
		t.Fatal("intraday renewal dropped trigger dates", stock)
	}
	hot.SetWatchlist([]string{"000002"})
	hot.ResetForNewDay("2026-12-17")
	hot.RestoreRolling(hot.TradeDate(), map[string]model.FocusWindow{
		"000001": {LastTriggerDate: "2026-12-03", ExpiresOn: "2026-12-17", TriggerReason: "limit_up"},
	})
	if len(hot.FocusCodes()) != 2 {
		t.Fatal(hot.FocusCodes())
	}
	hot.ResetForNewDay("2026-12-18")
	hot.RestoreRolling(hot.TradeDate(), map[string]model.FocusWindow{"000002": {}})
	if codes := hot.FocusCodes(); len(codes) != 1 || codes[0] != "000002" {
		t.Fatal(codes)
	}
	if _, err := s.db.Exec("CREATE TABLE daily_limit_up AS SELECT '2026-12-18' trade_date, '000003' stock_code"); err != nil {
		t.Fatal(err)
	}
	signals, _, _ := load("2026-12-21", DefaultRules())
	found := false
	for _, sig := range signals {
		if sig.Code == "000003" && sig.TradeDate == "2026-12-18" && sig.Reason == "limit_up" {
			found = true
		}
	}
	if !found {
		t.Fatal("missing legacy touch", signals)
	}
}

func TestLoadRollingInputsFiltersAndAdjustments(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	cal := calendar.New("")
	if _, err := s.db.Exec(`
		INSERT INTO hub_focus_signals VALUES('2026-12-10','000001','limit_up');
		INSERT INTO hub_focus_signals VALUES('2026-11-02','000009','old');
		INSERT INTO hub_limit_pools(trade_date,pool_type,stock_code,updated_at) VALUES
			('2026-12-11','broken','000002','2026-12-11T00:00:00Z'),
			('2026-12-11','limit_down','000003','2026-12-11T00:00:00Z');
		INSERT INTO hub_daily_bars VALUES
			('2026-12-10','000001',10,10,10,10,100,1000),
			('2026-12-11','000001',10,10,10,11,100,1100),
			('2026-12-11','000002',10,10,10,9,100,900);
		INSERT INTO hub_adjustments VALUES('2026-12-11','000001',1,0,0);
	`); err != nil {
		t.Fatal(err)
	}
	rules := FocusRules{Hold: 10, Gains: []GainRule{{Days: 5, Percent: 20}}}
	signals, bars, adjustments, err := s.LoadRollingInputs(ctx, cal, "2026-12-11", rules)
	if err != nil {
		t.Fatal(err)
	}
	if len(signals) != 2 {
		t.Fatalf("expected focus signal + broken pool signal, got %+v", signals)
	}
	if len(bars) != 3 || len(adjustments) != 1 || adjustments[0].Dividend != 1 {
		t.Fatalf("bars/adjustments wrong: %+v %+v", bars, adjustments)
	}
	// Wider rules with long window include same recent rows but still exclude stale lookahead.
	wide := FocusRules{Hold: 10, Gains: []GainRule{{Days: 5, Percent: 20}, {Days: 10, Percent: 30}}}
	if sigs, _, _, err := s.LoadRollingInputs(ctx, cal, "2026-12-11", wide); err != nil || len(sigs) != 2 {
		t.Fatal(err, sigs)
	}
	if sigs, _, _, err := s.LoadRollingInputs(ctx, cal, "2026-12-04", wide); err != nil || len(sigs) != 0 {
		t.Fatal(err, sigs)
	}
}

func TestOnlyClosingPrices(t *testing.T) {
	s := testFocusStore(t)
	h := NewHotStore("2026-12-04", 1)
	h.UpdateQuotes([]model.StockQuote{{Code: "a", Price: 12, QuoteTime: "20261203150100"}, {Code: "b", Price: 13, QuoteTime: "20261204145900"}, {Code: "c", Price: 14, QuoteTime: "20261204150000"}}, 0)
	if err := s.SaveCloses(context.Background(), h, h.TradeDate()); err != nil {
		t.Fatal(err)
	}
	var codes string
	if err := s.db.QueryRow("SELECT group_concat(stock_code) FROM hub_daily_bars").Scan(&codes); err != nil || codes != "c" {
		t.Fatal(err, codes)
	}
}
