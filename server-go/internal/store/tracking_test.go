package store

import (
	"context"
	"testing"
)

func TestTrackingSummaryOnlyTrueNextTradingDay(t *testing.T) {
	s := testFocusStore(t)
	ctx := context.Background()
	_, err := s.db.Exec(`CREATE TABLE track_results (
		rec_date TEXT, track_date TEXT, stock_code TEXT, stock_name TEXT,
		open_price REAL, high_price REAL, close_price REAL,
		max_return REAL, close_return REAL, is_hit INTEGER, rec_rank INTEGER)`)
	if err != nil {
		t.Fatal(err)
	}
	_, err = s.db.Exec(`INSERT INTO track_results VALUES
		('2026-12-08','2026-12-09','000001','ok1',10,11,10.5,10,5,1,1),
		('2026-12-08','2026-12-10','000002','wrong',10,20,20,100,100,1,2),
		('2026-09-30','2026-10-08','000003','holiday-ok',10,11,10.5,10,5,0,3),
		('2026-09-30','2026-10-01','000004','holiday-wrong',10,20,20,100,100,1,4)`)
	if err != nil {
		t.Fatal(err)
	}
	summary, err := s.GetTrackingSummary(ctx, "", "")
	if err != nil {
		t.Fatal(err)
	}
	if summary.Total != 2 || len(summary.Details) != 2 || summary.Hits != 1 || summary.Evaluated != 2 {
		t.Fatalf("wrong tracking rows counted: %+v", summary)
	}
	for _, it := range summary.Details {
		if it.StockCode == "000002" || it.StockCode == "000004" {
			t.Fatalf("wrong-date row leaked: %+v", it)
		}
	}
	if summary.AvgMaxReturn != 10 || summary.AvgCloseReturn != 5 {
		t.Fatalf("averages polluted: %+v", summary)
	}
}
