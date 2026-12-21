package engine

import (
	"compress/gzip"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"testing"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

type sampleMarket struct {
	provider.HubDataProvider
	day string
}

func (m sampleMarket) FetchIndices(context.Context) ([]model.IndexQuote, error) { return nil, nil }
func (m sampleMarket) FetchUniverse(context.Context) ([]provider.UniverseStock, error) {
	return []provider.UniverseStock{{Code: "000001"}, {Code: "000002"}}, nil
}
func (m sampleMarket) FetchQuotes(_ context.Context, codes []string) ([]model.StockQuote, error) {
	var quotes []model.StockQuote
	for _, c := range codes {
		q := model.StockQuote{Code: c, Price: 10, PreClose: 10, LimitUpPrice: 11, QuoteTime: "20261201140000"}
		if c == "000001" {
			q.High = 11
		}
		q.Asks[4].Price = 10.55
		quotes = append(quotes, q)
	}
	return quotes, nil
}
func (m sampleMarket) FetchStockTicks(_ context.Context, code, day string, limit int, threshold float64) ([]model.FocusTick, error) {
	return []model.FocusTick{{Code: code, TradeDate: day, TickTime: "14:00:00", Price: 10, VolumeLots: 1}}, nil
}
func TestFocusCapture(t *testing.T) {
	dir := t.TempDir()
	m := sampleMarket{day: "2026-12-01"}
	ctx := context.Background()
	s, err := store.OpenSQLite(filepath.Join(dir, "db"))
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	h := store.NewHotStore(m.day, 0)
	c := NewCollector(m, m, h, s, calendar.New(""), nil, 0)
	if err := c.RefreshL1(ctx); err != nil {
		t.Fatal(err)
	}
	c.Universe = func(context.Context) ([]provider.UniverseStock, error) { return nil, errors.New("partial") }
	if c.RefreshUniverse(ctx) == nil || len(h.UniverseCodes()) != 2 {
		t.Fatal("lost previous roster")
	}
	if _, err := c.FetchFocusOnDemand(ctx, "000002", m.day); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		c.RefreshL3Focus(ctx, m.day)
	}
	ticks, err := s.GetFocusTicks(ctx, m.day, "000001", false)
	if err != nil || len(ticks) != 1 {
		t.Fatal(ticks, err)
	}
	f, err := os.Open(filepath.Join(dir, "focus", m.day, "books.jsonl.gz"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	reader, err := gzip.NewReader(f)
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	dec := json.NewDecoder(reader)
	var q model.StockQuote
	for range 2 {
		if err := dec.Decode(&q); err != nil || q.Code != "000001" || q.Asks[4].Price != 10.55 {
			t.Fatal(err, q)
		}
	}
	if err := dec.Decode(&q); err != io.EOF {
		t.Fatal("unexpected non-member book", err)
	}
	c.StartDay(ctx, "2026-12-02")
	if err := c.RefreshL1(ctx); err != nil {
		t.Fatal(err)
	}
	member, ok := h.FocusDetail("000001")
	if !ok || member.LastTriggerDate != m.day || member.TriggerReason != "broken" || member.Quote != nil || len(h.FocusCodes()) != 1 {
		t.Fatal(member)
	}
}
