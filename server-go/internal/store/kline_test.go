package store

import (
	"context"
	"path/filepath"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

func TestColdStoreKlineDailyRoundTripTruncateAndCount(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "kline_test.db")
	cs, err := OpenSQLite(dbPath)
	if err != nil {
		t.Fatalf("OpenSQLite: %v", err)
	}
	defer cs.Close()
	ctx := context.Background()

	start := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	bars := make([]model.KlineBar, 0, 320)
	for i := 0; i < 320; i++ {
		date := start.AddDate(0, 0, i).Format("2006-01-02")
		bars = append(bars, model.KlineBar{
			TradeDate:  date,
			Open:       10 + float64(i)*0.01,
			High:       10.5 + float64(i)*0.01,
			Low:        9.8 + float64(i)*0.01,
			Close:      10.2 + float64(i)*0.01,
			VolumeLots: int64(1000 + i),
			AmountYuan: float64(1000000 + i*1000),
			PctChange:  0.5,
		})
	}
	if err := cs.UpsertDailyKlines(ctx, "000001", "qfq", "tencent", bars); err != nil {
		t.Fatalf("UpsertDailyKlines: %v", err)
	}
	// Upsert idempotency + update on same PK.
	if err := cs.UpsertDailyKlines(ctx, "000001", "qfq", "tdx", bars[len(bars)-1:]); err != nil {
		t.Fatalf("UpsertDailyKlines(update): %v", err)
	}
	// Separate adjust namespace must stay isolated.
	if err := cs.UpsertDailyKlines(ctx, "000001", "none", "tencent", bars[:1]); err != nil {
		t.Fatalf("UpsertDailyKlines(none): %v", err)
	}

	all, err := cs.GetDailyKlines(ctx, "000001", "qfq", "", 320)
	if err != nil {
		t.Fatalf("GetDailyKlines all: %v", err)
	}
	if len(all) != 320 {
		t.Fatalf("GetDailyKlines len = %d, want 320", len(all))
	}
	for i := 1; i < len(all); i++ {
		if all[i-1].TradeDate >= all[i].TradeDate {
			t.Fatalf("bars not ascending at %d: %q >= %q", i, all[i-1].TradeDate, all[i].TradeDate)
		}
	}
	if all[0].TradeDate != bars[0].TradeDate || all[len(all)-1].TradeDate != bars[len(bars)-1].TradeDate {
		t.Fatalf("date range mismatch: first=%q last=%q", all[0].TradeDate, all[len(all)-1].TradeDate)
	}

	cutoff := bars[149].TradeDate
	truncated, err := cs.GetDailyKlines(ctx, "000001", "qfq", cutoff, 500)
	if err != nil {
		t.Fatalf("GetDailyKlines cutoff: %v", err)
	}
	if len(truncated) != 150 {
		t.Fatalf("truncated len = %d, want 150", len(truncated))
	}
	if truncated[len(truncated)-1].TradeDate != cutoff {
		t.Fatalf("truncated last = %q, want %q", truncated[len(truncated)-1].TradeDate, cutoff)
	}
	for _, bar := range truncated {
		if bar.TradeDate > cutoff {
			t.Fatalf("future bar leaked: %q > %q", bar.TradeDate, cutoff)
		}
	}

	limited, err := cs.GetDailyKlines(ctx, "000001", "qfq", cutoff, 50)
	if err != nil {
		t.Fatalf("GetDailyKlines limit: %v", err)
	}
	if len(limited) != 50 || limited[0].TradeDate != bars[100].TradeDate ||
		limited[len(limited)-1].TradeDate != cutoff {
		t.Fatalf("limited window mismatch: len=%d first=%q last=%q", len(limited), limited[0].TradeDate, limited[len(limited)-1].TradeDate)
	}

	noneBars, err := cs.GetDailyKlines(ctx, "000001", "none", "", 320)
	if err != nil || len(noneBars) != 1 {
		t.Fatalf("adjust none isolation mismatch: len=%d err=%v", len(noneBars), err)
	}

	stats, err := cs.CountDailyKlinesByCodes(ctx, []string{"000001", "000002"}, "qfq")
	if err != nil {
		t.Fatalf("CountDailyKlinesByCodes: %v", err)
	}
	if stats["000001"].Count != 320 || stats["000001"].LatestDate != bars[len(bars)-1].TradeDate {
		t.Fatalf("000001 coverage mismatch: %+v", stats["000001"])
	}
	if stat, ok := stats["000002"]; !ok || stat.Count != 0 || stat.LatestDate != "" {
		t.Fatalf("000002 coverage mismatch: %+v ok=%v", stat, ok)
	}

	// qfq K-lines must never pollute the unadjusted hub_daily_bars table.
	var dailyBarsCount int
	if err := cs.db.QueryRow(`SELECT COUNT(*) FROM hub_daily_bars`).Scan(&dailyBarsCount); err != nil {
		t.Fatalf("count hub_daily_bars: %v", err)
	}
	if dailyBarsCount != 0 {
		t.Fatalf("hub_daily_bars polluted: %d rows", dailyBarsCount)
	}
}

func TestHotStoreSealPointPostCloseGuardAndQuoteTime(t *testing.T) {
	hot := NewHotStore("2026-12-21", 10)
	hot.SetPhase("2026-12-21", "closed")

	q1 := model.StockQuote{
		Code: "000001", Market: "sz", Name: "平安银行", Price: 10.50, PreClose: 10.00,
		PctChange: 5.0, LimitUpPrice: 11.00, LimitDownPrice: 9.00,
		FloatMarketCapYuan: 10_000_000_000, QuoteTime: "20261221145959",
	}
	q1.Bids[0] = model.OrderLevel{Price: 10.50, VolumeLots: 1000}
	fs := hot.UpdateFocusStockData("000001", &q1, nil)
	if len(fs.SealHistory) != 1 || fs.SealHistory[0].Time != "14:59:59" {
		t.Fatalf("first closed seal point mismatch: %+v", fs.SealHistory)
	}

	// Post-close manual refresh with evening wall-clock quote time must not append.
	q2 := q1
	q2.Price = 10.60
	q2.QuoteTime = "20261221211827"
	q2.Bids[0] = model.OrderLevel{Price: 10.60, VolumeLots: 2500}
	ticks := []model.FocusTick{{
		TradeDate: "2026-12-21", Code: "000001", TickTime: "14:59:58",
		Price: 10.60, VolumeLots: 1000, AmountYuan: 1_060_000, Side: "B", IsLargeOrder: true,
	}}
	fs = hot.UpdateFocusStockData("000001", &q2, ticks)
	if len(fs.SealHistory) != 1 {
		t.Fatalf("post-close refresh appended seal point: len=%d %+v", len(fs.SealHistory), fs.SealHistory)
	}
	if fs.SealHistory[0].Time != "14:59:59" {
		t.Fatalf("existing seal point time mutated: %+v", fs.SealHistory[0])
	}
	if fs.Quote == nil || fs.Quote.Price != 10.60 {
		t.Fatalf("quote not updated on post-close refresh: %+v", fs.Quote)
	}
	if fs.Bid1SealYuan != 2_650_000 {
		t.Fatalf("Bid1SealYuan = %v, want 2650000", fs.Bid1SealYuan)
	}
	if fs.LargeBuyYuan != 1_060_000 || fs.LargeOrderCnt != 1 {
		t.Fatalf("ticks not updated on post-close refresh: %+v", fs)
	}
	if q, ok := hot.Quote("000001"); !ok || q.Price != 10.60 {
		t.Fatalf("hot quote not updated: ok=%v q=%+v", ok, q)
	}

	// Intraday consecutive identical samples (same time/bid/price) are deduped,
	// but distinct quote times append normally.
	hotIntraday := NewHotStore("2026-12-21", 10)
	hotIntraday.SetPhase("2026-12-21", "afternoon")
	iq := q1
	iq.QuoteTime = "20261221103000"
	hotIntraday.UpdateFocusStockData("000001", &iq, nil)
	fsIntraday := hotIntraday.UpdateFocusStockData("000001", &iq, nil)
	if len(fsIntraday.SealHistory) != 1 || fsIntraday.SealHistory[0].Time != "10:30:00" {
		t.Fatalf("duplicate intraday sample not deduped: %+v", fsIntraday.SealHistory)
	}
	iq2 := iq
	iq2.QuoteTime = "20261221103005"
	iq2.Bids[0].VolumeLots = 1500
	fsIntraday = hotIntraday.UpdateFocusStockData("000001", &iq2, nil)
	if len(fsIntraday.SealHistory) != 2 || fsIntraday.SealHistory[1].Time != "10:30:05" {
		t.Fatalf("distinct intraday sample not appended: %+v", fsIntraday.SealHistory)
	}

	// Missing quote time falls back to Shanghai wall clock.
	noTime := q1
	noTime.QuoteTime = ""
	fsFallback := hotIntraday.UpdateFocusStockData("000002", &noTime, nil)
	if len(fsFallback.SealHistory) != 1 || len(fsFallback.SealHistory[0].Time) != 8 {
		t.Fatalf("fallback seal time mismatch: %+v", fsFallback.SealHistory)
	}
}
