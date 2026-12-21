package store

import (
	"context"
	"database/sql"
	"path/filepath"
	"testing"

	_ "modernc.org/sqlite"
)

func floatPtr(v float64) *float64 { return &v }

func TestUniverseSaveLoadPreservesNullAndZeroMoneyFlow(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "universe.db")
	cs, err := OpenSQLite(dbPath)
	if err != nil {
		t.Fatalf("OpenSQLite: %v", err)
	}
	defer cs.Close()
	ctx := context.Background()

	records := []UniverseRecord{
		{Code: "000001", Market: "SZ", Name: "平安银行", MainNetInflow: floatPtr(0), SuperLargeInflow: nil, UpdatedAt: "2026-12-18T08:00:00Z"},
		{Code: "600000", Market: "SH", Name: "浦发银行", MainNetInflow: nil, SuperLargeInflow: floatPtr(0), UpdatedAt: "2026-12-18T08:00:00Z"},
		{Code: "300750", Market: "SZ", Name: "宁德时代", MainNetInflow: floatPtr(-1234.5), SuperLargeInflow: floatPtr(6789.25), UpdatedAt: "2026-12-18T08:00:00Z"},
		{Code: "920001", Market: "BJ", Name: "北交所样本", MainNetInflow: nil, SuperLargeInflow: nil, UpdatedAt: "2026-12-18T08:00:00Z"},
	}
	if err := cs.SaveUniverse(ctx, records); err != nil {
		t.Fatalf("SaveUniverse: %v", err)
	}

	// Verify SQL NULLs and numeric zeros are stored distinctly.
	db, err := sql.Open("sqlite", dbPath)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	var nullCount, zeroCount int
	if err := db.QueryRow(`SELECT count(*) FROM hub_stock_universe WHERE main_net_inflow IS NULL`).Scan(&nullCount); err != nil {
		t.Fatal(err)
	}
	if err := db.QueryRow(`SELECT count(*) FROM hub_stock_universe WHERE main_net_inflow = 0`).Scan(&zeroCount); err != nil {
		t.Fatal(err)
	}
	if nullCount != 2 || zeroCount != 1 {
		t.Fatalf("expected 2 NULL and 1 zero main_net_inflow, got null=%d zero=%d", nullCount, zeroCount)
	}

	loaded, err := cs.LoadUniverse(ctx)
	if err != nil {
		t.Fatalf("LoadUniverse: %v", err)
	}
	if len(loaded) != len(records) {
		t.Fatalf("expected %d records, got %d", len(records), len(loaded))
	}
	byCode := map[string]UniverseRecord{}
	for _, r := range loaded {
		byCode[r.Code] = r
	}
	if r := byCode["000001"]; r.MainNetInflow == nil || *r.MainNetInflow != 0 || r.SuperLargeInflow != nil || r.Market != "SZ" || r.Name != "平安银行" {
		t.Fatalf("000001 mismatch: %+v", r)
	}
	if r := byCode["600000"]; r.MainNetInflow != nil || r.SuperLargeInflow == nil || *r.SuperLargeInflow != 0 {
		t.Fatalf("600000 mismatch: %+v", r)
	}
	if r := byCode["300750"]; r.MainNetInflow == nil || *r.MainNetInflow != -1234.5 || r.SuperLargeInflow == nil || *r.SuperLargeInflow != 6789.25 {
		t.Fatalf("300750 mismatch: %+v", r)
	}
	if r := byCode["920001"]; r.MainNetInflow != nil || r.SuperLargeInflow != nil {
		t.Fatalf("920001 mismatch: %+v", r)
	}

	// A second full save atomically replaces stale rows.
	if err := cs.SaveUniverse(ctx, []UniverseRecord{
		{Code: "000002", Market: "SZ", Name: "万科A", MainNetInflow: nil, SuperLargeInflow: nil},
	}); err != nil {
		t.Fatalf("SaveUniverse replace: %v", err)
	}
	loaded, err = cs.LoadUniverse(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if len(loaded) != 1 || loaded[0].Code != "000002" || loaded[0].UpdatedAt == "" {
		t.Fatalf("replacement mismatch: %+v", loaded)
	}
}
