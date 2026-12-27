package engine

import (
	"context"
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

func TestLiveBudget(t *testing.T) {
	now := time.Now()
	l := liveState{active: map[string]time.Time{}}
	var pool []string
	for i := 0; i < 882; i++ {
		code := fmt.Sprintf("%06d", i)
		pool = append(pool, code)
		if i >= 865 {
			l.active[code] = now.Add(12 * time.Second)
		}
	}
	pool = append(pool, "920123")
	seen := map[string]bool{}
	for i := 0; i < 56; i++ {
		batch := l.batch(now, pool, []string{"000864", "600001"}, false, false)
		if len(batch) != 22 || batch[0] != "000864" || slices.Contains(batch, "920123") || slices.Contains(batch, "600001") {
			t.Fatal(batch)
		}
		if i == 0 && batch[1] != "000865" {
			t.Fatal(batch)
		}
		slices.Sort(batch)
		if len(slices.Compact(batch)) != 22 {
			t.Fatal(batch)
		}
		for _, code := range batch {
			seen[code] = true
		}
	}
	if len(seen) != 882 {
		t.Fatal(len(seen))
	}
	if batch := l.batch(now, pool, nil, true, false); !slices.Equal(batch, []string{"920123"}) {
		t.Fatal(batch)
	}
	l.batch(now.Add(15*time.Second), pool, nil, false, false)
	if len(l.active) != 0 {
		t.Fatal("expired priority")
	}
}

type liveBus map[string]int

func (b liveBus) Broadcast(name string, _ any) { b[name]++ }
func TestLiveBookAndTicksIndependent(t *testing.T) {
	m := sampleMarket{day: "2026-12-01"}
	ctx := context.Background()
	s, err := store.OpenSQLite(t.TempDir() + "/state.db")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	h := store.NewHotStore(m.day, 0)
	h.SetWatchlist([]string{"000001", "000002"})
	b := liveBus{}
	c := NewCollector(m, m, h, s, calendar.New(""), b, 0)
	c.Selected = func() []string { return []string{"000001"} }
	c.FastTicks = m
	c.RefreshFocusBooks(ctx, m.day)
	if b["focus_updates"] != 1 || b["focus:000001"] != 1 || c.CoverageReport().TickAttempts != 0 {
		t.Fatal(b)
	}
	c.RefreshLiveTicks(ctx, m.day, false)
	if b["focus:000001"] != 2 || b["focus:000002"] != 0 {
		t.Fatal(b)
	}
	c.RefreshLiveTicks(ctx, m.day, false)
	if b["focus:000001"] != 2 {
		t.Fatal("duplicate tick push")
	}
	if rows, err := s.GetFocusTicks(ctx, m.day, "000002", false); err != nil || len(rows) != 1 {
		t.Fatal(rows, err)
	}
	q, _ := h.Quote("000002")
	q.VolumeLots = 20
	q.AmountYuan = 4000000
	q.QuoteTime = "20261201140002"
	if ok, active, ev := h.ApplyFocusBook(m.day, q, 3e6); !ok || !active || ev == nil {
		t.Fatal("missing surge")
	}
	for _, old := range []model.StockQuote{
		{Code: q.Code, Price: 2, VolumeLots: 21, QuoteTime: "20261201140001"},
		{Code: q.Code, Price: 2, VolumeLots: 19, QuoteTime: "20261201140003"},
	} {
		if ok, _, _ := h.ApplyFocusBook(m.day, old, 3e6); ok {
			t.Fatal("late book")
		}
		h.UpdateQuotes([]model.StockQuote{old}, 3e6)
		if got, _ := h.Quote(q.Code); got.Price != q.Price {
			t.Fatal("stale market poll")
		}
	}
}

func TestParallelTicksCoverDistinctCodes(t *testing.T) {
	m := sampleMarket{day: "2026-12-01"}
	h := store.NewHotStore(m.day, 0)
	var codes []string
	for i := 1; i <= 17; i++ {
		codes = append(codes, fmt.Sprintf("%06d", i))
	}
	h.SetWatchlist(codes)
	s, err := store.OpenSQLite(t.TempDir() + "/state.db")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	c := NewCollector(m, m, h, s, calendar.New(""), nil, 0)
	c.FastTicks = m
	c.PriorityTicks = m
	c.Selected = func() []string { return []string{"000017"} }
	c.RefreshLiveTicks(context.Background(), m.day, false)
	for _, code := range codes {
		v, ok := h.FocusDetail(code)
		if !ok || len(v.RecentTicks) != 1 || v.TicksFetchedAt == "" {
			t.Fatalf("missing %s", code)
		}
	}
	if c.CoverageReport().TickAttempts != len(codes) {
		t.Fatal("duplicated batch")
	}
}
