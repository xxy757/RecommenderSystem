package engine

import (
	"context"
	"fmt"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

type countingMarket struct {
	*fakeMarket
	mu            sync.Mutex
	universeCalls int
}

func (m *countingMarket) FetchUniverse(ctx context.Context) ([]provider.UniverseStock, error) {
	m.mu.Lock()
	m.universeCalls++
	m.mu.Unlock()
	return m.fakeMarket.FetchUniverse(ctx)
}

func (m *countingMarket) universeCallCount() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.universeCalls
}

func TestRestoreUniverseCache5400Under3SecondsAndMoneyFlowSemantics(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "universe.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()
	ctx := context.Background()

	const total = 5400
	stocks := make([]provider.UniverseStock, 0, total)
	for i := 0; i < total; i++ {
		code := fmt.Sprintf("%06d", i+1)
		stock := provider.UniverseStock{Code: code, Market: "SZ", Name: "股票" + code}
		switch i {
		case 0:
			stock.MainNetInflow = 0
			stock.MainNetInflowKnown = true
		case 1:
			stock.SuperLargeInflow = -123.5
			stock.SuperLargeInflowKnown = true
		case 2:
			stock.MainNetInflow = 88.8
			stock.MainNetInflowKnown = true
			stock.SuperLargeInflow = 0
			stock.SuperLargeInflowKnown = true
		}
		stocks = append(stocks, stock)
	}

	f := &countingMarket{fakeMarket: &fakeMarket{day: "2026-12-18"}}
	cal := calendar.New("")
	hot := store.NewHotStore("2026-12-18", 10)
	c := NewCollector(f, f, hot, cold, cal, nil, 0)
	if err := c.PersistUniverseCache(ctx, stocks); err != nil {
		t.Fatalf("PersistUniverseCache: %v", err)
	}
	records, err := cold.LoadUniverse(ctx)
	if err != nil || len(records) != total {
		t.Fatalf("persisted records mismatch: len=%d err=%v", len(records), err)
	}
	if records[0].MainNetInflow == nil || *records[0].MainNetInflow != 0 || records[0].SuperLargeInflow != nil {
		t.Fatalf("persisted nil/zero semantics lost: %+v", records[0])
	}

	restartedHot := store.NewHotStore("2026-12-18", 10)
	restarted := NewCollector(f, f, restartedHot, cold, cal, nil, 0)
	started := time.Now()
	n, err := restarted.RestoreUniverseCache(ctx)
	elapsed := time.Since(started)
	if err != nil {
		t.Fatalf("RestoreUniverseCache: %v", err)
	}
	if n != total || len(restartedHot.UniverseCodes()) != total {
		t.Fatalf("restored count mismatch: n=%d hot=%d", n, len(restartedHot.UniverseCodes()))
	}
	if elapsed >= 3*time.Second {
		t.Fatalf("restore took %v, expected <3s", elapsed)
	}
	if got := f.universeCallCount(); got != 0 {
		t.Fatalf("unexpected upstream FetchUniverse calls: %d", got)
	}

	restartedHot.UpdateQuotes([]model.StockQuote{
		{Code: "000001", Name: "股票000001", Price: 10, PreClose: 10},
		{Code: "000002", Name: "股票000002", Price: 10, PreClose: 10},
		{Code: "000003", Name: "股票000003", Price: 10, PreClose: 10},
	}, 0)
	q1, _ := restartedHot.Quote("000001")
	if q1.MainNetInflow == nil || *q1.MainNetInflow != 0 || q1.SuperLargeInflow != nil || q1.MoneyFlowStatus != "partial" {
		t.Fatalf("nil/zero restore wrong for 000001: %+v", q1)
	}
	q2, _ := restartedHot.Quote("000002")
	if q2.MainNetInflow != nil || q2.SuperLargeInflow == nil || *q2.SuperLargeInflow != -123.5 || q2.MoneyFlowStatus != "partial" {
		t.Fatalf("nil/zero restore wrong for 000002: %+v", q2)
	}
	q3, _ := restartedHot.Quote("000003")
	if q3.MainNetInflow == nil || *q3.MainNetInflow != 88.8 || q3.SuperLargeInflow == nil || *q3.SuperLargeInflow != 0 || q3.MoneyFlowStatus != "ok" {
		t.Fatalf("nil/zero restore wrong for 000003: %+v", q3)
	}
}

func TestRefreshUniversePersistsCache(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "universe-refresh.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()
	ctx := context.Background()

	f := &fakeMarket{
		day: "2026-12-18",
		universe: []provider.UniverseStock{
			{Code: "000001", Market: "SZ", Name: "平安银行", MainNetInflow: 0, MainNetInflowKnown: true},
			{Code: "600000", Market: "SH", Name: "浦发银行"},
		},
	}
	hot := store.NewHotStore("2026-12-18", 10)
	c := NewCollector(f, f, hot, cold, calendar.New(""), nil, 0)
	if err := c.RefreshUniverse(ctx); err != nil {
		t.Fatalf("RefreshUniverse: %v", err)
	}
	loaded, err := cold.LoadUniverse(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if len(loaded) != 2 {
		t.Fatalf("expected 2 persisted universe rows, got %d", len(loaded))
	}
	byCode := map[string]store.UniverseRecord{}
	for _, r := range loaded {
		byCode[r.Code] = r
	}
	if r := byCode["000001"]; r.MainNetInflow == nil || *r.MainNetInflow != 0 || r.SuperLargeInflow != nil {
		t.Fatalf("000001 persistence mismatch: %+v", r)
	}
	if r := byCode["600000"]; r.MainNetInflow != nil || r.SuperLargeInflow != nil {
		t.Fatalf("600000 persistence mismatch: %+v", r)
	}
}
