package store

import (
	"context"
	"github.com/stockadvisor/server-go/internal/model"
	"testing"
)

func TestFocusExcludeST(t *testing.T) {
	const day = "2026-12-22"
	h := NewHotStore(day, 50)
	h.SetWatchlist([]string{"000001", "000002"})
	h.SetUniverse([]model.UniverseStock{{Code: "000001", Name: "ST甲"}, {Code: "000002", Name: "正常"}})
	h.SetPool(model.PoolLimitUp, []model.LimitPoolItem{{Code: "000003", Name: "*ST乙"}})
	h.SetPool(model.PoolBroken, []model.LimitPoolItem{{Code: "000004", Name: "SST丙"}})
	h.RestoreRolling(day, map[string]model.FocusWindow{"000005": {TriggerReason: "gain_5d"}})
	h.UpdateQuotes([]model.StockQuote{{Code: "000005", Name: "S*ST丁", Price: 10}}, 0)
	h.UpdateFocusStockData("000003", nil, nil)
	h.UpdateFocusStockData("000006", &model.StockQuote{Code: "000006", Name: "*ST戊"}, nil)
	h.SetWatchlist([]string{"000001", "000002", "000006"})
	if got := h.FocusList(); len(got) != 1 || got[0].Code != "000002" {
		t.Fatalf("focus %v", h.FocusCodes())
	}
	if len(h.Pool(model.PoolLimitUp)) != 1 {
		t.Fatal("lost raw pool")
	}
	h.ResetForNewDay("2026-12-23")
	if _, ok := h.FocusDetail("000001"); ok {
		t.Fatal("ST returned on reset")
	}
	h.SetUniverse([]model.UniverseStock{{Code: "000001", Name: "普通甲"}})
	if _, ok := h.FocusDetail("000001"); !ok {
		t.Fatal("lost watchlist")
	}
}
func TestReplayExcludeST(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	const day = "2026-12-22"
	if err := s.ReplaceLimitPool(ctx, day, model.PoolLimitUp, []model.LimitPoolItem{{Code: "000001", Name: "*ST甲"}, {Code: "000002", Name: "普通"}}); err != nil {
		t.Fatal(err)
	}
	if err := s.SaveUniverse(ctx, []UniverseRecord{{Code: "000003", Name: "ST丙", UpdatedAt: day + "T01:00:00Z"}, {Code: "000002", Name: "ST乙", UpdatedAt: "2026-12-23T01:00:00Z"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := s.db.Exec("INSERT INTO hub_focus_signals VALUES(?,?,?)", day, "000003", "broken"); err != nil {
		t.Fatal(err)
	}
	got, err := s.GetFocusListByDate(ctx, day)
	if err != nil || len(got) != 1 || got[0].Code != "000002" {
		t.Fatalf("replay %d %v", len(got), err)
	}
	if err := s.SaveUniverse(ctx, []UniverseRecord{{Code: "000003", Name: "正常", UpdatedAt: "2026-12-23T01:00:00Z"}}); err != nil {
		t.Fatal(err)
	}
	got, err = s.GetFocusListByDate(ctx, day)
	if err != nil || len(got) != 1 || got[0].Code != "000002" {
		t.Fatalf("replay after replacement %d %v", len(got), err)
	}
	raw, err := s.GetLimitPool(ctx, day, model.PoolLimitUp)
	if err != nil || len(raw) != 2 {
		t.Fatal("lost raw pool", err)
	}
}
