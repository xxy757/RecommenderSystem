package store

import (
	"context"
	"encoding/json"
	"path/filepath"
	"sync"
	"testing"

	"github.com/stockadvisor/server-go/internal/model"
)

func TestHotStoreDeltaAlertsAndOverview(t *testing.T) {
	hot := NewHotStore("2026-12-08", 50)
	hot.SetPhase("2026-12-08", "afternoon")

	// Initial quote frame
	q1 := model.StockQuote{
		Code: "000721", Name: "西安饮食", Price: 6.70, PreClose: 6.24, High: 6.70,
		PctChange: 7.37, AmountYuan: 50_000_000, LimitUpPrice: 6.86, LimitDownPrice: 5.62,
		FloatMarketCapYuan: 3_500_000_000,
	}
	q2 := model.StockQuote{
		Code: "300750", Name: "宁德时代", Price: 200.0, PreClose: 220.0, High: 220.0,
		PctChange: -9.09, AmountYuan: 1_000_000_000, LimitUpPrice: 264.0, LimitDownPrice: 176.0,
	}
	hot.UpdateQuotes([]model.StockQuote{q1, q2}, 5_000_000)

	// Next frame: 000721 hits limit-up!
	q1Next := q1
	q1Next.Price = 6.86
	q1Next.High = 6.86
	q1Next.PctChange = 9.94
	q1Next.AmountYuan = 62_000_000
	q1Next.Bids[0] = model.OrderLevel{Price: 6.86, VolumeLots: 100000}

	alerts := hot.UpdateQuotes([]model.StockQuote{q1Next}, 5_000_000)
	if len(alerts) != 1 || alerts[0].EventType != "delta_limit_up" {
		t.Fatalf("expected 1 delta_limit_up alert, got %+v", alerts)
	}

	ov := hot.Overview()
	if ov.LimitUpCount != 1 || ov.LimitDownCount != 0 || ov.UpCount != 1 || ov.DownCount != 1 {
		t.Errorf("unexpected overview counts: %+v", ov)
	}
	// Verify 000721 automatically entered the L3 focus pool
	focusList := hot.FocusList()
	if len(focusList) != 1 || focusList[0].Code != "000721" {
		t.Fatalf("expected 000721 in focus pool, got %+v", focusList)
	}
}

func TestColdStoreSQLiteRoundTrip(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "hub_test.db")
	cs, err := OpenSQLite(dbPath)
	if err != nil {
		t.Fatalf("OpenSQLite: %v", err)
	}
	defer cs.Close()

	ctx := context.Background()

	// Sentiment + 1m curve
	score := 72.4
	ov := model.MarketOverview{
		TradeDate: "2026-12-08", UpCount: 3100, DownCount: 2000,
		LimitUpCount: 108, LimitDownCount: 4, BrokenCount: 25,
		BlinkRate: 0.188, MaxBoardHeight: 6, PrevZTAvgPct: 2.45,
		TotalAmountYi: 15200.5, SentimentScore: &score,
	}
	if err := cs.UpsertSentimentDaily(ctx, ov); err != nil {
		t.Fatalf("UpsertSentimentDaily: %v", err)
	}
	hist, err := cs.GetSentimentHistory(ctx, 10)
	if err != nil || len(hist) != 1 || hist[0].BrokenCount != 25 || hist[0].SentimentScore == nil || *hist[0].SentimentScore != 72.4 {
		t.Fatalf("unexpected sentiment history: err=%v hist=%+v", err, hist)
	}
	// Nullable score must round-trip as SQL NULL, not a fabricated zero.
	if err := cs.UpsertSentimentDaily(ctx, model.MarketOverview{TradeDate: "2026-12-09", UpCount: 1}); err != nil {
		t.Fatalf("UpsertSentimentDaily(nil): %v", err)
	}
	hist, err = cs.GetSentimentHistory(ctx, 10)
	if err != nil || len(hist) != 2 || hist[1].SentimentScore != nil {
		t.Fatalf("nil score did not stay null: err=%v hist=%+v", err, hist)
	}

	// Sectors + 1:N mapping
	secs := []model.SectorInfo{{
		Code: "BK1074", Name: "托育服务", Kind: model.SectorConcept,
		PctChange: 6.32, MainNetInflow: 49728058, UpCount: 6, DownCount: 0,
	}}
	if err := cs.UpsertSectorsDaily(ctx, "2026-12-08", secs); err != nil {
		t.Fatalf("UpsertSectorsDaily: %v", err)
	}
	if err := cs.UpsertStockSectorMappings(ctx, "BK1074", "托育服务", model.SectorConcept, []string{"002955", "000721"}); err != nil {
		t.Fatalf("UpsertStockSectorMappings: %v", err)
	}
	stocks, err := cs.GetSectorStocks(ctx, "BK1074")
	if err != nil || len(stocks) != 2 {
		t.Fatalf("GetSectorStocks: err=%v stocks=%v", err, stocks)
	}

	// L3 Focus Ticks archive
	ticks := []model.FocusTick{
		{TradeDate: "2026-12-08", Code: "000721", TickTime: "09:25:00", Price: 6.86, VolumeLots: 1500, AmountYuan: 1029000, TradeCount: 40, Side: "B", IsLargeOrder: true},
		{TradeDate: "2026-12-08", Code: "000721", TickTime: "09:30:03", Price: 6.86, VolumeLots: 10, AmountYuan: 6860, TradeCount: 2, Side: "B", IsLargeOrder: false},
	}
	if err := cs.SaveFocusTicks(ctx, ticks); err != nil {
		t.Fatalf("SaveFocusTicks: %v", err)
	}
	largeTicks, err := cs.GetFocusTicks(ctx, "2026-12-08", "000721", true)
	if err != nil || len(largeTicks) != 1 || largeTicks[0].AmountYuan != 1029000 {
		t.Fatalf("GetFocusTicks(largeOnly): err=%v ticks=%+v", err, largeTicks)
	}

	// Watchlist CRUD
	if err := cs.AddWatchlist(ctx, "000721", "龙头"); err != nil {
		t.Fatalf("AddWatchlist: %v", err)
	}
	wl, err := cs.GetWatchlist(ctx)
	if err != nil || len(wl) != 1 || wl[0] != "000721" {
		t.Fatalf("GetWatchlist: err=%v wl=%v", err, wl)
	}
}

func TestHotStoreFocusDataCopyIsolation(t *testing.T) {
	hot := NewHotStore("2026-12-22", 16)
	hot.SetPhase("2026-12-22", "morning")

	var wg sync.WaitGroup
	wg.Add(2)
	go func() {
		defer wg.Done()
		for i := 0; i < 100; i++ {
			q := model.StockQuote{
				Code:      "000721",
				Name:      "西安饮食",
				Price:     6.86,
				PreClose:  6.24,
				PctChange: 9.94,
				QuoteTime: "20261222093100",
			}
			ticks := []model.FocusTick{{
				TradeDate: "2026-12-22", Code: "000721", TickTime: "09:31:00",
				Price: 6.86, VolumeLots: int64(i + 1), AmountYuan: float64(i+1) * 686,
				Side: "B", IsLargeOrder: true,
			}}
			st := hot.UpdateFocusStockData("000721", &q, ticks)
			if _, err := json.Marshal(st); err != nil {
				t.Errorf("marshal returned state: %v", err)
			}
		}
	}()
	go func() {
		defer wg.Done()
		for i := 0; i < 100; i++ {
			if st, ok := hot.FocusDetail("000721"); ok {
				if _, err := json.Marshal(st); err != nil {
					t.Errorf("marshal focus detail: %v", err)
				}
			}
			list := hot.FocusList()
			if _, err := json.Marshal(list); err != nil {
				t.Errorf("marshal focus list: %v", err)
			}
		}
	}()
	wg.Wait()
}
