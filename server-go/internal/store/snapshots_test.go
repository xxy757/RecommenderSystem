package store

import (
	"context"
	"encoding/json"
	"path/filepath"
	"testing"
	"time"
)

func TestSnapshotPublishStaleRollbackAndProjection(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	day := "2026-12-08"

	poolPayload := `{"codes":["000001","000002"],"items":[{"trade_date":"2026-12-08","pool_type":"limit_up","code":"000001","name":"A"},{"trade_date":"2026-12-08","pool_type":"limit_up","code":"000002","name":"B"}]}`
	first := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "p1", Source: "test",
		AvailableAt: "2026-12-08T15:05:00+08:00", Quality: "complete", PayloadJSON: poolPayload}
	if err := s.PublishSnapshot(ctx, first); err != nil {
		t.Fatal(err)
	}
	if cur, err := s.CurrentSnapshot(ctx, "limit_up", day); err != nil || cur == nil || cur.SnapshotID != "p1" {
		t.Fatal(cur, err)
	}
	rows, err := s.GetLimitPool(ctx, day, "limit_up")
	if err != nil || len(rows) != 2 {
		t.Fatal(rows, err)
	}

	// Empty complete pool replaces current and projection.
	empty := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "p2", Source: "test",
		AvailableAt: "2026-12-08T15:10:00+08:00", Quality: "complete", PayloadJSON: `{"codes":[]}`}
	if err := s.PublishSnapshot(ctx, empty); err != nil {
		t.Fatal(err)
	}
	rows, err = s.GetLimitPool(ctx, day, "limit_up")
	if err != nil || len(rows) != 0 {
		t.Fatal("empty complete pool did not clear projection", rows, err)
	}

	// Failed observation keeps current pointer but marks it stale.
	failed := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "p3", Source: "test",
		AvailableAt: "2026-12-08T15:15:00+08:00", Quality: "failed", PayloadJSON: `{"codes":[],"error":"upstream"}`}
	if err := s.PublishSnapshot(ctx, failed); err != nil {
		t.Fatal(err)
	}
	cur, stale, err := s.SnapshotStatus(ctx, "limit_up", day)
	if err != nil || cur == nil || cur.SnapshotID != "p2" || !stale {
		t.Fatal(cur, stale, err)
	}
	if rows, _ = s.GetLimitPool(ctx, day, "limit_up"); len(rows) != 0 {
		t.Fatal("failed publish changed projection")
	}

	// Recovery with same content after failure becomes usable and clears stale.
	recover := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "p4", Source: "test",
		AvailableAt: "2026-12-08T15:20:00+08:00", Quality: "complete", PayloadJSON: `{"codes":[]}`}
	if err := s.PublishSnapshot(ctx, recover); err != nil {
		t.Fatal(err)
	}
	cur, stale, err = s.SnapshotStatus(ctx, "limit_up", day)
	if err != nil || cur.SnapshotID != "p4" || stale {
		t.Fatal(cur, stale, err)
	}

	// Explicit rollback restores old complete evidence and projection.
	if err := s.RollbackSnapshot(ctx, "limit_up", day, "p1"); err != nil {
		t.Fatal(err)
	}
	cur, stale, err = s.SnapshotStatus(ctx, "limit_up", day)
	if err != nil || cur.SnapshotID != "p1" || stale {
		t.Fatal(cur, stale, err)
	}
	rows, err = s.GetLimitPool(ctx, day, "limit_up")
	if err != nil || len(rows) != 2 {
		t.Fatal("rollback did not restore pool projection", rows, err)
	}

	// Re-publishing identical evidence is a no-op preserving original available_at.
	replay := first
	replay.AvailableAt = "2026-12-09T09:00:00+08:00"
	if err := s.PublishSnapshot(ctx, replay); err != nil {
		t.Fatal(err)
	}
	list, err := s.ListSnapshots(ctx, "limit_up", day)
	if err != nil || len(list) != 4 {
		t.Fatal(len(list), err)
	}
	for _, snap := range list {
		if snap.SnapshotID == "p1" && snap.AvailableAt != first.AvailableAt {
			t.Fatal("duplicate overwrote original evidence timestamp", snap.AvailableAt)
		}
	}

	// Same snapshot id cannot change quality evidence; recovery must use a new id.
	part := Snapshot{Dataset: "limit_down", TradeDate: day, SnapshotID: "d1", Source: "test",
		AvailableAt: "2026-12-08T15:00:00+08:00", Quality: "partial", PayloadJSON: `{"codes":[]}`}
	if err := s.PublishSnapshot(ctx, part); err != nil {
		t.Fatal(err)
	}
	changed := part
	changed.Quality = "complete"
	changed.AvailableAt = "2026-12-08T15:01:00+08:00"
	if err := s.PublishSnapshot(ctx, changed); err == nil {
		t.Fatal("expected immutable quality rejection")
	}
	recovered := part
	recovered.SnapshotID = "d2"
	recovered.Quality = "complete"
	recovered.AvailableAt = "2026-12-08T15:02:00+08:00"
	if err := s.PublishSnapshot(ctx, recovered); err != nil {
		t.Fatal(err)
	}
	if cur, err := s.CurrentSnapshot(ctx, "limit_down", day); err != nil || cur == nil || cur.SnapshotID != "d2" || cur.Quality != "complete" {
		t.Fatal(cur, err)
	}
}

func TestSnapshotRecoverySameContentAndDuplicateState(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	day := "2026-12-08"
	payload := `{"codes":["000001"]}`
	a := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "A", Source: "test",
		AvailableAt: "2026-12-08T15:00:00+08:00", Quality: "complete", PayloadJSON: payload}
	if err := s.PublishSnapshot(ctx, a); err != nil {
		t.Fatal(err)
	}
	// Duplicate success keeps the same current and clears stale state.
	if err := s.PublishSnapshot(ctx, a); err != nil {
		t.Fatal(err)
	}
	if cur, stale, err := s.SnapshotStatus(ctx, "limit_up", day); err != nil || cur.SnapshotID != "A" || stale {
		t.Fatal(cur, stale, err)
	}
	// A later partial observation marks A stale.
	b := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "B", Source: "test",
		AvailableAt: "2026-12-08T15:05:00+08:00", Quality: "partial", PayloadJSON: payload}
	if err := s.PublishSnapshot(ctx, b); err != nil {
		t.Fatal(err)
	}
	if err := s.PublishSnapshot(ctx, b); err != nil {
		t.Fatal(err)
	}
	if cur, stale, err := s.SnapshotStatus(ctx, "limit_up", day); err != nil || cur.SnapshotID != "A" || !stale {
		t.Fatal(cur, stale, err)
	}
	// Re-observing the same complete content (same id) recovers without rewriting old evidence.
	if err := s.PublishSnapshot(ctx, a); err != nil {
		t.Fatal(err)
	}
	if cur, stale, err := s.SnapshotStatus(ctx, "limit_up", day); err != nil || cur.SnapshotID != "A" || stale {
		t.Fatal(cur, stale, err)
	}
	// Duplicate failure also keeps stale and does not switch current.
	f := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "F", Source: "test",
		AvailableAt: "2026-12-08T15:10:00+08:00", Quality: "failed", PayloadJSON: `{"codes":[],"error":"x"}`}
	if err := s.PublishSnapshot(ctx, f); err != nil {
		t.Fatal(err)
	}
	if err := s.PublishSnapshot(ctx, f); err != nil {
		t.Fatal(err)
	}
	if cur, stale, err := s.SnapshotStatus(ctx, "limit_up", day); err != nil || cur.SnapshotID != "A" || !stale {
		t.Fatal(cur, stale, err)
	}
	// Complete daily bars with empty bars or duplicate codes are rejected.
	badEmpty := Snapshot{Dataset: "daily_bars", TradeDate: day, SnapshotID: "e1", Source: "test",
		AvailableAt: "2026-12-08T15:00:00+08:00", Quality: "complete", PayloadJSON: `{"bars":[]}`}
	if err := s.PublishSnapshot(ctx, badEmpty); err == nil {
		t.Fatal("empty bars accepted as complete")
	}
	badDup := Snapshot{Dataset: "daily_bars", TradeDate: day, SnapshotID: "e2", Source: "test",
		AvailableAt: "2026-12-08T15:00:00+08:00", Quality: "complete",
		PayloadJSON: `{"bars":[["000001",1,1,1,1,1,1],["000001",1,1,1,1,1,1]]}`}
	if err := s.PublishSnapshot(ctx, badDup); err == nil {
		t.Fatal("duplicate bars accepted as complete")
	}
}

func TestDailyBarsSnapshotAtomicProjectionAndReadiness(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	day := "2026-12-08"
	payload, _ := json.Marshal(map[string]any{"bars": [][]any{{"000001", 10.0, 11.0, 9.5, 10.5, 1000.0, 10500.0}}})
	snap := Snapshot{Dataset: "daily_bars", TradeDate: day, SnapshotID: "db1", Source: "test",
		AvailableAt: time.Now().Format(time.RFC3339Nano), Quality: "complete", PayloadJSON: string(payload)}
	if err := s.PublishSnapshot(ctx, snap); err != nil {
		t.Fatal(err)
	}
	if id, ready, stale, err := s.ReadyDailyBars(ctx, day); err != nil || !ready || stale || id != "db1" {
		t.Fatal(id, ready, stale, err)
	}
	var closePrice float64
	if err := s.db.QueryRow(`SELECT close_price FROM hub_daily_bars WHERE trade_date=? AND stock_code='000001'`, day).Scan(&closePrice); err != nil || closePrice != 10.5 {
		t.Fatal(closePrice, err)
	}
	// Partial quote coverage is recorded but cannot replace current or readiness.
	partialPayload, _ := json.Marshal(map[string]any{"bars": [][]any{{"000002", 1.0, 1.0, 1.0, 1.0, 100.0, 100.0}}})
	partial := Snapshot{Dataset: "daily_bars", TradeDate: day, SnapshotID: "db2", Source: "test",
		AvailableAt: time.Now().Add(time.Second).Format(time.RFC3339Nano), Quality: "partial", PayloadJSON: string(partialPayload)}
	if err := s.PublishSnapshot(ctx, partial); err != nil {
		t.Fatal(err)
	}
	if id, ready, stale, err := s.ReadyDailyBars(ctx, day); err != nil || ready || !stale || id != "db1" {
		t.Fatal(id, ready, stale, err)
	}
	// Invalid timezone and invalid pool payload are rejected.
	if err := s.PublishSnapshot(ctx, Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "bad", Source: "test",
		AvailableAt: "2026-12-08 15:00:00", Quality: "complete", PayloadJSON: `{"codes":[]}`}); err == nil {
		t.Fatal("expected timezone rejection")
	}
	if err := s.PublishSnapshot(ctx, Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "bad2", Source: "test",
		AvailableAt: "2026-12-08T15:00:00+08:00", Quality: "complete", PayloadJSON: `{"codes":["123"]}`}); err == nil {
		t.Fatal("expected invalid code rejection")
	}
	_ = filepath.Join
}

func queryIntStore(t *testing.T, s *ColdStore, query string, args ...any) int {
	t.Helper()
	var n int
	if err := s.db.QueryRow(query, args...).Scan(&n); err != nil {
		t.Fatal(err)
	}
	return n
}

func TestFirstConsecutiveNonCompleteNeverCreatesCurrentOrProjection(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	day := "2026-12-08"
	partial := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "p1", Source: "test",
		AvailableAt: "2026-12-08T15:00:00+08:00", Quality: "partial", PayloadJSON: `{"codes":["000001"]}`}
	if err := s.PublishSnapshot(ctx, partial); err != nil {
		t.Fatal(err)
	}
	if err := s.PublishSnapshot(ctx, partial); err != nil {
		t.Fatal(err)
	}
	failed := Snapshot{Dataset: "limit_up", TradeDate: day, SnapshotID: "f1", Source: "test",
		AvailableAt: "2026-12-08T15:05:00+08:00", Quality: "failed", PayloadJSON: `{"codes":[],"error":"x"}`}
	if err := s.PublishSnapshot(ctx, failed); err != nil {
		t.Fatal(err)
	}
	if err := s.PublishSnapshot(ctx, failed); err != nil {
		t.Fatal(err)
	}
	if cur, err := s.CurrentSnapshot(ctx, "limit_up", day); err != nil || cur != nil {
		t.Fatalf("non-complete created current: %+v %v", cur, err)
	}
	if n := queryIntStore(t, s, `SELECT count(*) FROM hub_limit_pools WHERE trade_date=?`, day); n != 0 {
		t.Fatalf("non-complete touched projection: %d", n)
	}
	var quality string
	if err := s.db.QueryRow(`SELECT last_quality FROM hub_snapshot_state WHERE dataset='limit_up' AND trade_date=?`, day).Scan(&quality); err != nil || quality != "failed" {
		t.Fatal(quality, err)
	}
}

func TestCodesOnlyPublishedSnapshotReadsPoolCodesWithoutFakeDetails(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	day := "2026-12-08"
	// Simulate Python history writing snapshot/current directly without hub_limit_pools projection.
	if _, err := s.db.Exec(`INSERT INTO hub_snapshots(dataset,trade_date,snapshot_id,source,available_at,quality,payload_json)
		VALUES('limit_up',?,'hist1','history','2026-12-08T15:05:00+08:00','complete','{"codes":["000002","000001"]}')`, day); err != nil {
		t.Fatal(err)
	}
	if _, err := s.db.Exec(`INSERT INTO hub_current(dataset,trade_date,snapshot_id) VALUES('limit_up',?, 'hist1')`, day); err != nil {
		t.Fatal(err)
	}
	items, err := s.GetLimitPool(ctx, day, "limit_up")
	if err != nil || len(items) != 2 || items[0].Code != "000001" || items[1].Code != "000002" {
		t.Fatal(items, err)
	}
	for _, it := range items {
		if it.Price != 0 || it.LimitPrice != 0 || it.AmountYuan != 0 || it.Name != "" {
			t.Fatalf("missing detail fabricated values: %+v", it)
		}
	}
}
