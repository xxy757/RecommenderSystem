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
	read := func(day string) map[string]model.FocusWindow {
		out, err := s.Rolling(ctx, cal, day, DefaultRules())
		if err != nil {
			t.Fatal(err)
		}
		return out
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
	if len(read("2026-11-30")) != 0 {
		t.Fatal("lookahead")
	}
	if len(hot.FocusCodes()) != 759 {
		t.Fatal("truncated")
	}
	hot = NewHotStore("2026-12-03", 1)
	hot.RestoreRolling(hot.TradeDate(), read(hot.TradeDate()))
	stock, _ := hot.FocusDetail("000001")
	if len(hot.FocusCodes()) != 759 || stock.ExpiresOn != "2026-12-15" || stock.TriggerReason != "broken" || len(stock.Tags) != 1 || stock.Tags[0] != "rolling" {
		t.Fatal(stock)
	}
	hot.UpdateQuotes([]model.StockQuote{{Code: "000001", Price: 11, LimitUpPrice: 11}}, 0)
	if err := s.RecordTouches(ctx, hot, cal, 10); err != nil {
		t.Fatal(err)
	}
	hot.SetWatchlist([]string{"000002"})
	hot.ResetForNewDay("2026-12-17")
	hot.RestoreRolling(hot.TradeDate(), read(hot.TradeDate()))
	if len(hot.FocusCodes()) != 2 || read("2026-12-17")["000001"].LastTriggerDate != "2026-12-03" {
		t.Fatal(hot.FocusCodes())
	}
	hot.ResetForNewDay("2026-12-18")
	hot.RestoreRolling(hot.TradeDate(), read(hot.TradeDate()))
	if codes := hot.FocusCodes(); len(codes) != 1 || codes[0] != "000002" {
		t.Fatal(codes)
	}
	if _, err := s.db.Exec("CREATE TABLE daily_limit_up AS SELECT '2026-12-18' trade_date, '000003' stock_code"); err != nil {
		t.Fatal(err)
	}
	if read("2026-12-21")["000003"].LastTriggerDate != "2026-12-18" {
		t.Fatal("missing legacy touch")
	}
}
func TestGainDates(t *testing.T) {
	s := testFocusStore(t)
	cal := calendar.New("")
	ctx := context.Background()
	days := []string{"2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24", "2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08", "2026-10-09", "2026-10-12", "2026-10-13"}
	for i, d := range days {
		prices := map[string]float64{"short": 10, "long": 11, "gap": 10, "below": 10}
		if i == 0 {
			prices["long"] = 10
		}
		if i == 3 {
			delete(prices, "gap")
		}
		if i == 5 || i == 6 {
			prices["short"] = 12
			prices["gap"] = 12
			prices["below"] = 11.99
		}
		if i == 10 {
			prices["long"] = 13
		}
		for code, p := range prices {
			if _, err := s.db.Exec("INSERT INTO hub_daily_bars(trade_date,stock_code,close_price) VALUES(?,?,?)", d, code, p); err != nil {
				t.Fatal(err)
			}
		}
	}
	out, err := s.Rolling(ctx, cal, days[10], DefaultRules())
	if err != nil || len(out) != 2 || out["long"].TriggerReason != "gain_10d" || out["short"].LastTriggerDate != days[6] || out["short"].ExpiresOn != "2026-10-21" {
		t.Fatal(err, out)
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

func TestExDateOnly(t *testing.T) {
	s := testFocusStore(t)
	_, err := s.db.Exec(`INSERT INTO hub_daily_bars(trade_date,stock_code,close_price) VALUES
 ('2026-12-01','000001',11),('2026-12-02','000001',11),('2026-12-03','000001',6);
 INSERT INTO hub_adjustments VALUES('2026-12-03','000001',1,1,0)`)
	if err != nil {
		t.Fatal(err)
	}
	rules := FocusRules{Hold: 10, Gains: []GainRule{{Days: 1, Percent: 20}}}
	for _, day := range []string{"2026-12-02", "2026-12-03"} {
		out, err := s.Rolling(context.Background(), calendar.New(""), day, rules)
		if err != nil || (len(out) == 1) != (day == "2026-12-03") {
			t.Fatal(day, out, err)
		}
	}
}
