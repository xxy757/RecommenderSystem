package store

import (
	"context"
	"path/filepath"
	"testing"

	"github.com/stockadvisor/server-go/internal/model"
)

func floatPtrValue(v float64) *float64 { return &v }

func TestVersionedSentimentDualVersionCoexistence(t *testing.T) {
	s, err := OpenSQLite(filepath.Join(t.TempDir(), "ind.db"))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	ctx := context.Background()
	day := "2026-12-08"

	v1Score := 61.5
	v1 := model.MarketOverview{
		TradeDate: day, FormulaVersion: "market.sentiment.v1", SentimentSTScope: "include_st",
		SnapshotID: "snap-day-1", SentimentScore: &v1Score,
		SentimentStage: "ferment", SentimentStageLabel: "发酵", SentimentQuality: "complete",
		UpCount: 3000, DownCount: 2000, FlatCount: 100,
		LimitUpCount: 80, LimitDownCount: 5, BrokenCount: 20, MaxBoardHeight: 5,
		BlinkRate: 0.2, PrevZTAvgPct: 2.5, TotalAmountYi: 12000.5,
		SentimentComponents: &model.SentimentComponents{
			BreadthScore: floatPtrValue(60), LimitStrengthScore: floatPtrValue(94.11),
			SealSuccessScore: floatPtrValue(80), PrevZTPremiumScore: floatPtrValue(70),
		},
	}
	v2Score := 58.25
	v2 := model.MarketOverview{
		TradeDate: day, FormulaVersion: "market.sentiment.v2", SentimentSTScope: "include_st",
		SnapshotID: "snap-day-2", SentimentScore: &v2Score,
		SentimentStage: "ferment", SentimentStageLabel: "发酵", SentimentQuality: "complete",
		UpCount: 3000, DownCount: 2000, FlatCount: 100,
		LimitUpCount: 80, LimitDownCount: 5, BrokenCount: 20, MaxBoardHeight: 5,
		BlinkRate: 0.2, PrevZTAvgPct: 2.5, TotalAmountYi: 12000.5,
		SentimentComponents: &model.SentimentComponents{
			BreadthScore: floatPtrValue(60), LimitStrengthScore: floatPtrValue(94.11),
			SealSuccessScore: floatPtrValue(80), PrevZTPremiumScore: floatPtrValue(70),
		},
	}
	partial := model.MarketOverview{
		TradeDate: "2026-12-09", FormulaVersion: "market.sentiment.v2", SentimentSTScope: "include_st",
		SnapshotID: "snap-missing", SentimentScore: nil,
		SentimentStage: "unavailable", SentimentStageLabel: "暂无数据", SentimentQuality: "partial",
		UpCount: 1, DownCount: 2,
		SentimentComponents: &model.SentimentComponents{
			BreadthScore: floatPtrValue(33.33), LimitStrengthScore: nil,
			SealSuccessScore: nil, PrevZTPremiumScore: floatPtrValue(50),
		},
		SentimentMissingReasons: []string{"limit_pool_missing", "seal_pool_missing"},
	}
	for _, ov := range []model.MarketOverview{v1, v2, partial} {
		if err := s.UpsertVersionedSentimentDaily(ctx, ov); err != nil {
			t.Fatal(err)
		}
	}

	gotV1, err := s.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v1", "include_st")
	if err != nil || gotV1 == nil || gotV1.SentimentScore == nil || *gotV1.SentimentScore != v1Score {
		t.Fatalf("v1 read failed: %+v err=%v", gotV1, err)
	}
	if gotV1.SnapshotID != "snap-day-1" || gotV1.FormulaVersion != "market.sentiment.v1" {
		t.Fatalf("v1 metadata changed: %+v", gotV1)
	}
	gotV2, err := s.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v2", "include_st")
	if err != nil || gotV2 == nil || gotV2.SentimentScore == nil || *gotV2.SentimentScore != v2Score {
		t.Fatalf("v2 read failed: %+v err=%v", gotV2, err)
	}
	if gotV2.SnapshotID != "snap-day-2" {
		t.Fatalf("v2 snapshot_id lost: %+v", gotV2)
	}
	// Updating v2 must not overwrite v1 (version rollback stays exact).
	v2Updated := v2Score + 1.0
	v2.SentimentScore = &v2Updated
	v2.SnapshotID = "snap-day-3"
	if err := s.UpsertVersionedSentimentDaily(ctx, v2); err != nil {
		t.Fatal(err)
	}
	gotV1, _ = s.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v1", "include_st")
	if gotV1.SentimentScore == nil || *gotV1.SentimentScore != v1Score || gotV1.SnapshotID != "snap-day-1" {
		t.Fatalf("v1 overwritten by v2 update: %+v", gotV1)
	}
	gotV2, _ = s.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v2", "include_st")
	if gotV2.SentimentScore == nil || *gotV2.SentimentScore != v2Updated || gotV2.SnapshotID != "snap-day-3" {
		t.Fatalf("v2 update missing: %+v", gotV2)
	}

	// Missing score remains SQL NULL and missing reasons/partial components round-trip.
	gotPartial, err := s.GetVersionedSentimentDaily(ctx, "2026-12-09", "market.sentiment.v2", "include_st")
	if err != nil || gotPartial == nil || gotPartial.SentimentScore != nil {
		t.Fatalf("partial score must stay nil: %+v err=%v", gotPartial, err)
	}
	if gotPartial.SentimentStage != "unavailable" || gotPartial.SentimentStageLabel != "暂无数据" || gotPartial.SentimentQuality != "partial" {
		t.Fatalf("partial metadata wrong: %+v", gotPartial)
	}
	if len(gotPartial.SentimentMissingReasons) != 2 || gotPartial.SentimentComponents == nil || gotPartial.SentimentComponents.LimitStrengthScore != nil {
		t.Fatalf("partial details wrong: %+v", gotPartial)
	}

	// Same date and version under another ST scope coexists independently.
	excludeScore := 70.0
	exclude := v2
	exclude.SentimentSTScope = "exclude_st"
	exclude.SnapshotID = "snap-exclude"
	exclude.SentimentScore = &excludeScore
	if err := s.UpsertVersionedSentimentDaily(ctx, exclude); err != nil {
		t.Fatal(err)
	}
	gotEx, err := s.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v2", "exclude_st")
	if err != nil || gotEx == nil || gotEx.SentimentScore == nil || *gotEx.SentimentScore != excludeScore {
		t.Fatalf("exclude scope row wrong: %+v err=%v", gotEx, err)
	}
	gotDefaultScope, _ := s.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v2", "include_st")
	if gotDefaultScope.SentimentScore == nil || *gotDefaultScope.SentimentScore != v2Updated {
		t.Fatalf("scope overwrite: %+v", gotDefaultScope)
	}
	missing, err := s.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v2", "other_scope")
	if err != nil || missing != nil {
		t.Fatalf("unknown scope should be absent: %+v err=%v", missing, err)
	}

	history, err := s.GetVersionedSentimentHistory(ctx, 10, "market.sentiment.v2", "include_st")
	if err != nil || len(history) != 2 || history[0].TradeDate != day || history[1].TradeDate != "2026-12-09" {
		t.Fatalf("versioned history wrong: %+v err=%v", history, err)
	}
	if history[1].SentimentScore != nil || history[0].SentimentScore == nil || *history[0].SentimentScore != v2Updated {
		t.Fatalf("history scores wrong: %+v", history)
	}
	v1History, err := s.GetVersionedSentimentHistory(ctx, 10, "market.sentiment.v1", "include_st")
	if err != nil || len(v1History) != 1 || v1History[0].SentimentScore == nil || *v1History[0].SentimentScore != v1Score {
		t.Fatalf("v1 history wrong: %+v err=%v", v1History, err)
	}
}

func TestVersionedSentiment1mCoexistenceAndNullScore(t *testing.T) {
	s, err := OpenSQLite(filepath.Join(t.TempDir(), "ind1m.db"))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	ctx := context.Background()
	day := "2026-12-08"
	scoreV1 := 60.0
	ptV1 := model.SentimentPoint{
		TradeDate: day, TimeLabel: "14:30", FormulaVersion: "market.sentiment.v1",
		SentimentSTScope: "include_st", SnapshotID: "snap-1m",
		SentimentScore: &scoreV1, SentimentStage: "ferment", SentimentStageLabel: "发酵",
		SentimentQuality: "complete", UpCount: 1, DownCount: 2,
		SentimentComponents: &model.SentimentComponents{BreadthScore: floatPtrValue(33.33)},
	}
	ptV2 := ptV1
	ptV2.FormulaVersion = "market.sentiment.v2"
	ptV2.SentimentScore = nil
	ptV2.SentimentStage = "unavailable"
	ptV2.SentimentStageLabel = "暂无数据"
	ptV2.SentimentQuality = "missing"
	ptV2.SentimentMissingReasons = []string{"limit_pool_missing"}
	for _, pt := range []model.SentimentPoint{ptV1, ptV2} {
		if err := s.UpsertVersionedSentiment1m(ctx, pt); err != nil {
			t.Fatal(err)
		}
	}
	v1Points, err := s.GetVersionedIntradaySentiment(ctx, day, "market.sentiment.v1", "include_st")
	if err != nil || len(v1Points) != 1 || v1Points[0].SentimentScore == nil || *v1Points[0].SentimentScore != scoreV1 {
		t.Fatalf("1m v1 wrong: %+v err=%v", v1Points, err)
	}
	v2Points, err := s.GetVersionedIntradaySentiment(ctx, day, "market.sentiment.v2", "include_st")
	if err != nil || len(v2Points) != 1 || v2Points[0].SentimentScore != nil || v2Points[0].SnapshotID != "snap-1m" {
		t.Fatalf("1m v2 null score wrong: %+v err=%v", v2Points, err)
	}
	if len(v2Points[0].SentimentMissingReasons) != 1 || v2Points[0].SentimentMissingReasons[0] != "limit_pool_missing" {
		t.Fatalf("1m missing reasons lost: %+v", v2Points[0])
	}
}
