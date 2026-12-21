package engine

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

type fakeMarket struct {
	day      string
	universe []provider.UniverseStock
	quotes   map[string]model.StockQuote
	quoteErr error
	pool     map[model.PoolType][]model.LimitPoolItem
	poolErr  map[model.PoolType]error
	tickErr  error
}

func (f *fakeMarket) Name() string { return "fake_market" }
func (f *fakeMarket) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: f.Name(), Status: "ok"}
}
func (f *fakeMarket) FetchIndices(context.Context) ([]model.IndexQuote, error) { return nil, nil }
func (f *fakeMarket) FetchUniverse(context.Context) ([]provider.UniverseStock, error) {
	return f.universe, nil
}
func (f *fakeMarket) FetchSectors(context.Context, model.SectorKind) ([]model.SectorInfo, error) {
	return nil, nil
}
func (f *fakeMarket) FetchSectorConstituents(context.Context, string) ([]string, error) {
	return nil, nil
}
func (f *fakeMarket) FetchLimitPool(_ context.Context, _ string, pt model.PoolType) ([]model.LimitPoolItem, error) {
	if err := f.poolErr[pt]; err != nil {
		return nil, err
	}
	return f.pool[pt], nil
}
func (f *fakeMarket) FetchIntradayAlerts(context.Context, int) ([]model.AlertEvent, error) {
	return nil, nil
}
func (f *fakeMarket) FetchStockTicks(_ context.Context, code, day string, _ int, _ float64) ([]model.FocusTick, error) {
	if f.tickErr != nil {
		return nil, f.tickErr
	}
	return []model.FocusTick{{Code: code, TradeDate: day, TickTime: "14:00:00", Price: 10, VolumeLots: 1}}, nil
}
func (f *fakeMarket) FetchQuotes(_ context.Context, codes []string) ([]model.StockQuote, error) {
	if f.quoteErr != nil {
		return nil, f.quoteErr
	}
	out := make([]model.StockQuote, 0, len(codes))
	for _, code := range codes {
		if q, ok := f.quotes[code]; ok {
			out = append(out, q)
		}
	}
	return out, nil
}

func quoteFor(code, day string, price float64) model.StockQuote {
	return model.StockQuote{Code: code, Name: code, Price: price, Open: price, High: price, Low: price,
		PreClose: price, LimitUpPrice: price * 1.1, LimitDownPrice: price * 0.9,
		VolumeLots: 10, AmountYuan: 10000, QuoteTime: strings.ReplaceAll(day, "-", "") + "150000"}
}

func newPublishCollector(t *testing.T, f *fakeMarket) (*Collector, *store.HotStore, *store.ColdStore, *calendar.Calendar) {
	t.Helper()
	dbPath := filepath.Join(t.TempDir(), "publish.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cold.Close() })
	t.Setenv("TEST_PUBLISH_DB", dbPath)
	cal := calendar.New("")
	hot := store.NewHotStore(f.day, 10)
	return NewCollector(f, f, hot, cold, cal, nil, 0), hot, cold, cal
}

func TestPoolEmptyFailureStaleAndRecovery(t *testing.T) {
	day := "2026-12-08"
	f := &fakeMarket{
		day: day,
		universe: []provider.UniverseStock{{Code: "000001", MainNetInflow: 0, SuperLargeInflow: 0, MainNetInflowKnown: true, SuperLargeInflowKnown: true},
			{Code: "000002"}},
		quotes: map[string]model.StockQuote{
			"000001": quoteFor("000001", day, 11),
			"000002": quoteFor("000002", day, 10),
		},
		pool:    map[model.PoolType][]model.LimitPoolItem{model.PoolLimitUp: {{Code: "000001", TradeDate: day, PoolType: model.PoolLimitUp}}},
		poolErr: map[model.PoolType]error{},
	}
	c, hot, cold, _ := newPublishCollector(t, f)
	ctx := context.Background()
	if err := c.RefreshL1(ctx); err != nil {
		t.Fatal(err)
	}
	q, ok := hot.QuoteQuality()
	if !ok || q.Quality != "complete" || q.Expected != 2 || q.Valid != 2 || len(q.Missing) != 0 || q.RequestedAt.IsZero() {
		t.Fatalf("unexpected complete quote quality: %+v ok=%v", q, ok)
	}
	// HiThink-style unknown flow must be explicit unknown/null, not a real zero.
	if got, _ := hot.Quote("000002"); got.MoneyFlowStatus != "unknown" || got.MainNetInflow != nil {
		t.Fatalf("missing flow status wrong: %+v", got)
	}
	if got, _ := hot.Quote("000001"); got.MainNetInflow == nil || *got.MainNetInflow != 0 || got.MoneyFlowStatus != "ok" {
		t.Fatalf("known zero flow lost: %+v", got)
	}

	c.RefreshL2(ctx, day)
	if got := hot.Pool(model.PoolLimitUp); len(got) != 1 || !hot.PoolKnown(model.PoolLimitUp) {
		t.Fatal("pool not set", got)
	}
	snap, err := cold.CurrentSnapshot(ctx, "limit_up", day)
	if err != nil || snap == nil || snap.Quality != "complete" || snap.Source != "fake_market" {
		t.Fatal(snap, err)
	}
	meta1, _ := hot.PoolQuality(model.PoolLimitUp)

	// Failure keeps the previous observation/time and marks stale.
	f.poolErr[model.PoolLimitUp] = errors.New("upstream down")
	c.RefreshL2(ctx, day)
	if got := hot.Pool(model.PoolLimitUp); len(got) != 1 {
		t.Fatal("failure dropped prior observation")
	}
	meta2, _ := hot.PoolQuality(model.PoolLimitUp)
	if meta2.Quality != "failed" || !meta2.Stale || !meta2.ObservedAt.Equal(meta1.ObservedAt) {
		t.Fatalf("failure metadata wrong: before=%+v after=%+v", meta1, meta2)
	}
	if _, stale, _ := cold.SnapshotStatus(ctx, "limit_up", day); !stale {
		t.Fatal("failed snapshot did not mark current stale")
	}
	// Recovery with the same pool content must become usable again.
	f.poolErr[model.PoolLimitUp] = nil
	c.RefreshL2(ctx, day)
	if _, stale, _ := cold.SnapshotStatus(ctx, "limit_up", day); stale {
		t.Fatal("recovery still stale")
	}
	if _, ready, stale, err := cold.ReadyDailyBars(ctx, day); err != nil || ready || stale {
		t.Fatal("daily bars unexpectedly ready", ready, stale, err)
	}

	// Complete empty pool clears old value and must not fall back to quote-derived counts.
	f.pool[model.PoolLimitUp] = []model.LimitPoolItem{}
	c.RefreshL2(ctx, day)
	if got := hot.Pool(model.PoolLimitUp); len(got) != 0 || !hot.PoolKnown(model.PoolLimitUp) {
		t.Fatal("empty complete pool not cleared", got, hot.PoolKnown(model.PoolLimitUp))
	}
	if ov := hot.Overview(); ov.LimitUpCount != 0 {
		t.Fatalf("authoritative empty pool recomputed from quotes: %d", ov.LimitUpCount)
	}
	emptySnap, err := cold.CurrentSnapshot(ctx, "limit_up", day)
	if err != nil || emptySnap == nil || emptySnap.PayloadJSON == "" {
		t.Fatal(emptySnap, err)
	}
	// Failure after empty keeps empty current but stale.
	f.poolErr[model.PoolLimitUp] = errors.New("down again")
	c.RefreshL2(ctx, day)
	if got := hot.Pool(model.PoolLimitUp); len(got) != 0 {
		t.Fatal("failure resurrected old value", got)
	}
	if _, stale, _ := cold.SnapshotStatus(ctx, "limit_up", day); !stale {
		t.Fatal("second failure not stale")
	}
}

func TestQuotePartialAndDailyBarsVerification(t *testing.T) {
	day := "2026-12-08"
	f := &fakeMarket{
		day:      day,
		universe: []provider.UniverseStock{{Code: "000001"}, {Code: "000002"}},
		quotes: map[string]model.StockQuote{
			"000001": quoteFor("000001", day, 11),
			"000002": quoteFor("000002", day, 10),
		},
		pool:    map[model.PoolType][]model.LimitPoolItem{},
		poolErr: map[model.PoolType]error{},
	}
	c, hot, cold, _ := newPublishCollector(t, f)
	ctx := context.Background()
	if err := c.RefreshL1(ctx); err != nil {
		t.Fatal(err)
	}
	if err := c.PublishDailyBars(ctx, day); err != nil {
		t.Fatal(err)
	}
	if id, ready, stale, err := cold.ReadyDailyBars(ctx, day); err != nil || !ready || stale || id == "" {
		t.Fatal(id, ready, stale, err)
	}
	// Projection has the complete bars.
	dbPath := os.Getenv("TEST_PUBLISH_DB")
	if count := queryInt(t, dbPath, `SELECT count(*) FROM hub_daily_bars WHERE trade_date=?`, day); count != 2 {
		t.Fatal(count)
	}
	// Partial quote response is recorded as partial, not complete, and does not overwrite projection.
	delete(f.quotes, "000002")
	if err := c.RefreshL1(ctx); err != nil {
		t.Fatal(err)
	}
	q, _ := hot.QuoteQuality()
	if q.Quality != "partial" || q.Valid != 1 || len(q.Missing) != 1 || q.Missing[0] != "000002" {
		t.Fatalf("partial quote quality wrong: %+v", q)
	}
	if err := c.PublishDailyBars(ctx, day); err == nil {
		t.Fatal("partial daily bars must not succeed")
	}
	if _, ready, stale, _ := cold.ReadyDailyBars(ctx, day); ready || !stale {
		t.Fatal("partial daily bars remained ready", ready, stale)
	}
	if count := queryInt(t, dbPath, `SELECT count(*) FROM hub_daily_bars WHERE trade_date=?`, day); count != 2 {
		t.Fatal("partial quotes polluted projection", count)
	}
	// Total quote failure records failed with missing list.
	f.quoteErr = errors.New("down")
	if err := c.RefreshL1(ctx); err == nil {
		t.Fatal("expected quote error")
	}
	q, _ = hot.QuoteQuality()
	if q.Quality != "failed" || q.Valid != 0 || len(q.Missing) != 2 || q.RequestedAt.IsZero() {
		t.Fatalf("failed quote quality wrong: %+v", q)
	}
}

func TestArchiveKeepsDailyReadyWhenTicksMissing(t *testing.T) {
	day := "2026-12-08"
	f := &fakeMarket{
		day:      day,
		universe: []provider.UniverseStock{{Code: "000001"}},
		quotes:   map[string]model.StockQuote{"000001": quoteFor("000001", day, 11)},
		pool:     map[model.PoolType][]model.LimitPoolItem{model.PoolLimitUp: {{Code: "000001", TradeDate: day, PoolType: model.PoolLimitUp}}},
		poolErr:  map[model.PoolType]error{},
		tickErr:  errors.New("ticks unavailable"),
	}
	c, hot, cold, _ := newPublishCollector(t, f)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	err := c.ArchivePostMarket(ctx, day)
	if err == nil {
		t.Fatal("archive should report missing ticks")
	}
	if _, ready, _, _ := cold.ReadyDailyBars(ctx, day); !ready {
		t.Fatal("missing ticks blocked daily publication")
	}
	snap, _ := cold.CurrentSnapshot(ctx, "daily_bars", day)
	if snap == nil || snap.Source != "tencent_quote" {
		// fakeMarket implements QuoteProvider via same struct; Name is fake_market, so source must be quote provider name.
		if snap == nil || snap.Source != "fake_market" {
			t.Fatalf("unexpected daily source: %+v", snap)
		}
	}
	_ = hot
}

func TestPoolIsFinalCreatesNewRevisionForSameCodes(t *testing.T) {
	day := "2026-12-08"
	f := &fakeMarket{
		day:      day,
		universe: []provider.UniverseStock{{Code: "000001"}},
		quotes:   map[string]model.StockQuote{"000001": quoteFor("000001", day, 11)},
		pool:     map[model.PoolType][]model.LimitPoolItem{model.PoolLimitUp: {{Code: "000001", TradeDate: day, PoolType: model.PoolLimitUp}}},
		poolErr:  map[model.PoolType]error{},
	}
	c, _, cold, _ := newPublishCollector(t, f)
	ctx := context.Background()
	loc := time.FixedZone("CST", 8*3600)
	c.Now = func() time.Time { return time.Date(2026, 12, 8, 14, 30, 0, 0, loc) }
	c.RefreshL2(ctx, day)
	pre, err := cold.CurrentSnapshot(ctx, "limit_up", day)
	if err != nil || pre == nil {
		t.Fatal(pre, err)
	}
	if !strings.Contains(pre.PayloadJSON, `"is_final":false`) {
		t.Fatalf("intraday payload missing is_final false: %s", pre.PayloadJSON)
	}
	c.Now = func() time.Time { return time.Date(2026, 12, 8, 15, 5, 0, 0, loc) }
	c.RefreshL2(ctx, day)
	post, err := cold.CurrentSnapshot(ctx, "limit_up", day)
	if err != nil || post == nil {
		t.Fatal(post, err)
	}
	if post.SnapshotID == pre.SnapshotID {
		t.Fatalf("same codes did not create new revision when is_final changed: %s", post.SnapshotID)
	}
	if !strings.Contains(post.PayloadJSON, `"is_final":true`) {
		t.Fatalf("final payload missing is_final true: %s", post.PayloadJSON)
	}
	list, _ := cold.ListSnapshots(ctx, "limit_up", day)
	if len(list) != 2 {
		t.Fatalf("expected two revisions, got %d", len(list))
	}
	// Past trading date is always final regardless of wall clock.
	if !poolIsFinal("2026-12-07", time.Date(2026, 12, 8, 9, 0, 0, 0, loc)) {
		t.Fatal("past date should be final")
	}
}

func TestUnknownMoneyFlowJSONIsNull(t *testing.T) {
	unknown := model.StockQuote{Code: "000001", Price: 10, MoneyFlowStatus: "unknown"}
	raw, err := json.Marshal(unknown)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(raw), `"main_net_inflow":null`) || !strings.Contains(string(raw), `"super_large_net_inflow":null`) {
		t.Fatalf("unknown flow not null: %s", raw)
	}
	zero := 0.0
	known := model.StockQuote{Code: "000001", Price: 10, MainNetInflow: &zero, SuperLargeInflow: &zero, MoneyFlowStatus: "ok"}
	raw, _ = json.Marshal(known)
	if !strings.Contains(string(raw), `"main_net_inflow":0`) {
		t.Fatalf("known zero flow not numeric zero: %s", raw)
	}
}

func TestCollectorPersistsDualVersionedIndicators(t *testing.T) {
	day := "2026-12-08"
	q := quoteFor("000001", day, 11)
	q.PreClose = 10
	q.High = 11
	q.PctChange = 10
	q.LimitUpPrice = 11
	q.LimitDownPrice = 9
	q.AmountYuan = 100_000_000
	f := &fakeMarket{
		day:      day,
		universe: []provider.UniverseStock{{Code: "000001"}, {Code: "000002"}},
		quotes: map[string]model.StockQuote{
			"000001": q,
			"000002": quoteFor("000002", day, 10),
		},
		pool: map[model.PoolType][]model.LimitPoolItem{
			model.PoolLimitUp:     {{Code: "000001", TradeDate: day, PoolType: model.PoolLimitUp, PctChange: 10}},
			model.PoolPrevLimitUp: {{Code: "000001", TradeDate: day, PoolType: model.PoolPrevLimitUp, PctChange: 3.0}},
		},
		poolErr: map[model.PoolType]error{},
	}
	c, hot, cold, _ := newPublishCollector(t, f)
	c.SentimentVersion = "market.sentiment.v1"
	c.SentimentSTScope = "include_st"
	ctx := context.Background()

	if err := c.RefreshL1(ctx); err != nil {
		t.Fatal(err)
	}
	c.RefreshL2(ctx, day)
	if got := hot.Overview(); got.FormulaVersion != "market.sentiment.v1" || got.SentimentScore == nil {
		t.Fatalf("configured v1 overview wrong: %+v", got)
	}
	for _, version := range []string{"market.sentiment.v1", "market.sentiment.v2"} {
		pts, err := cold.GetVersionedIntradaySentiment(ctx, day, version, "include_st")
		if err != nil || len(pts) != 1 {
			t.Fatalf("1m %s read failed: %+v err=%v", version, pts, err)
		}
		if pts[0].FormulaVersion != version || pts[0].SnapshotID == "" || pts[0].SentimentScore == nil {
			t.Fatalf("1m %s metadata/score wrong: %+v", version, pts[0])
		}
		if len(pts[0].SentimentMissingReasons) != 0 {
			t.Fatalf("1m %s unexpectedly missing components: %+v", version, pts[0])
		}
	}

	c.persistVersionedDaily(ctx, c.overviewInputs())
	for _, version := range []string{"market.sentiment.v1", "market.sentiment.v2"} {
		daily, err := cold.GetVersionedSentimentDaily(ctx, day, version, "include_st")
		if err != nil || daily == nil || daily.SnapshotID == "" || daily.SentimentScore == nil {
			t.Fatalf("daily %s read failed: %+v err=%v", version, daily, err)
		}
		if daily.FormulaVersion != version || daily.SentimentSTScope != "include_st" {
			t.Fatalf("daily %s metadata wrong: %+v", version, daily)
		}
	}
	v1Before, _ := cold.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v1", "include_st")
	v2Before, _ := cold.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v2", "include_st")
	if v1Before.SentimentScore == nil || v2Before.SentimentScore == nil || *v1Before.SentimentScore != *v2Before.SentimentScore {
		t.Fatalf("complete inputs should match v1/v2 score, got v1=%+v v2=%+v", v1Before.SentimentScore, v2Before.SentimentScore)
	}

	// Switching the configured default changes the hot projection, not the other stored version.
	c.SentimentVersion = "market.sentiment.v2"
	c.RefreshL2(ctx, day)
	if got := hot.Overview(); got.FormulaVersion != "market.sentiment.v2" || got.SentimentScore == nil {
		t.Fatalf("switched v2 overview wrong: %+v", got)
	}
	v1After, err := cold.GetVersionedSentimentDaily(ctx, day, "market.sentiment.v1", "include_st")
	if err != nil || v1After == nil || v1After.FormulaVersion != "market.sentiment.v1" || v1After.SentimentScore == nil {
		t.Fatalf("v1 row changed after default switch: %+v err=%v", v1After, err)
	}
}
