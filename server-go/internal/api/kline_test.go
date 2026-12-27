package api

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	_ "modernc.org/sqlite"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

type chartStubQuoteProvider struct {
	mu              sync.Mutex
	minuteCalls     int
	klineCalls      int
	minuteCallsBy   map[string]int
	klineCallsBy    map[string]int
	lastKlineDays   int
	lastKlineAdjust string
	minutePoints    []model.MinutePoint
	minutePreClose  float64
	minuteDate      string
	minuteSource    string
	klineBars       []model.KlineBar
	klineSource     string
	minuteErr       error
	klineErr        error
}

func (p *chartStubQuoteProvider) Name() string { return "chart_stub" }
func (p *chartStubQuoteProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: "chart_stub", Status: "ok"}
}
func (p *chartStubQuoteProvider) FetchQuotes(context.Context, []string) ([]model.StockQuote, error) {
	return nil, nil
}
func (p *chartStubQuoteProvider) FetchIndices(context.Context) ([]model.IndexQuote, error) {
	return nil, nil
}
func (p *chartStubQuoteProvider) FetchMinute(_ context.Context, code string) ([]model.MinutePoint, float64, string, string, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.minuteCalls++
	if p.minuteCallsBy == nil {
		p.minuteCallsBy = make(map[string]int)
	}
	p.minuteCallsBy[code]++
	if p.minuteErr != nil {
		return nil, 0, "", "", p.minuteErr
	}
	src := p.minuteSource
	if src == "" {
		src = "tencent"
	}
	return p.minutePoints, p.minutePreClose, p.minuteDate, src, nil
}
func (p *chartStubQuoteProvider) FetchDailyKline(_ context.Context, code string, days int, adjust string) ([]model.KlineBar, string, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.klineCalls++
	if p.klineCallsBy == nil {
		p.klineCallsBy = make(map[string]int)
	}
	p.klineCallsBy[code]++
	p.lastKlineDays = days
	p.lastKlineAdjust = adjust
	if p.klineErr != nil {
		return nil, "", p.klineErr
	}
	src := p.klineSource
	if src == "" {
		src = "tencent"
	}
	return p.klineBars, src, nil
}

func (p *chartStubQuoteProvider) counts() (minute, kline int, minuteBy, klineBy map[string]int) {
	p.mu.Lock()
	defer p.mu.Unlock()
	mBy := make(map[string]int, len(p.minuteCallsBy))
	for k, v := range p.minuteCallsBy {
		mBy[k] = v
	}
	kBy := make(map[string]int, len(p.klineCallsBy))
	for k, v := range p.klineCallsBy {
		kBy[k] = v
	}
	return p.minuteCalls, p.klineCalls, mBy, kBy
}

type chartFixture struct {
	srv       *httptest.Server
	hot       *store.HotStore
	cold      *store.ColdStore
	collector *engine.Collector
	provider  *chartStubQuoteProvider
	dbPath    string
}

func newChartFixture(t *testing.T, tradeDate, phase string, provider *chartStubQuoteProvider) *chartFixture {
	t.Helper()
	dbPath := filepath.Join(t.TempDir(), "kline_api_test.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatalf("OpenSQLite: %v", err)
	}
	t.Cleanup(func() { _ = cold.Close() })

	cal := calendar.New("")
	hot := store.NewHotStore(tradeDate, 20)
	hot.SetPhase(tradeDate, phase)
	q := model.StockQuote{
		Code: "000001", Market: "sz", Name: "平安银行", Price: 10.50, PreClose: 10.00,
		PctChange: 5.0, LimitUpPrice: 11.00, LimitDownPrice: 9.00,
		FloatMarketCapYuan: 10_000_000_000, QuoteTime: strings.ReplaceAll(tradeDate, "-", "") + "150000",
	}
	q.Bids[0] = model.OrderLevel{Price: 10.50, VolumeLots: 1000}
	hot.UpdateFocusStockData("000001", &q, nil)

	hub := &stubHubProvider{}
	collector := engine.NewCollector(provider, hub, hot, cold, cal, nil, 500000)
	cfg := config.Config{APIToken: "tok", AllowedOrigins: []string{"tauri://localhost"}}
	wsHub := NewWSHub(cfg.AllowedOrigins)
	handler := NewHandler(cfg, cal, hot, cold, collector, provider, hub, nil, wsHub)
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	return &chartFixture{srv: srv, hot: hot, cold: cold, collector: collector, provider: provider, dbPath: dbPath}
}

func (f *chartFixture) getJSON(t *testing.T, path string, out any) int {
	t.Helper()
	req, err := http.NewRequest(http.MethodGet, f.srv.URL+path, nil)
	if err != nil {
		t.Fatalf("new request: %v", err)
	}
	req.Header.Set("Authorization", "Bearer tok")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET %s: %v", path, err)
	}
	defer resp.Body.Close()
	if out != nil {
		if err := json.NewDecoder(resp.Body).Decode(out); err != nil {
			t.Fatalf("decode %s: %v", path, err)
		}
	}
	return resp.StatusCode
}

func klineBarsEnding(end time.Time, n int) []model.KlineBar {
	bars := make([]model.KlineBar, 0, n)
	for i := 0; i < n; i++ {
		date := end.AddDate(0, 0, -(n - 1 - i)).Format("2006-01-02")
		bars = append(bars, model.KlineBar{
			TradeDate:  date,
			Open:       10 + float64(i)*0.01,
			High:       10.4 + float64(i)*0.01,
			Low:        9.8 + float64(i)*0.01,
			Close:      10.2 + float64(i)*0.01,
			VolumeLots: int64(1000 + i),
			AmountYuan: float64(1_000_000 + i*1000),
			PctChange:  0.25,
		})
	}
	return bars
}

func TestMarketMinuteAndKlineReplayReadonlyZeroSideEffects(t *testing.T) {
	provider := &chartStubQuoteProvider{
		minutePoints:   []model.MinutePoint{{Time: "09:30", Price: 10.5, AvgPrice: 10.5, VolumeLots: 10, AmountYuan: 10500}},
		minutePreClose: 10.0,
		minuteDate:     "2026-12-10",
		klineBars:      klineBarsEnding(time.Date(2026, 12, 10, 0, 0, 0, 0, time.UTC), 3),
	}
	f := newChartFixture(t, "2026-12-10", "closed", provider)

	seed := klineBarsEnding(time.Date(2026, 12, 5, 0, 0, 0, 0, time.UTC), 5)
	if err := f.cold.UpsertDailyKlines(context.Background(), "000001", "qfq", "tencent", seed); err != nil {
		t.Fatalf("seed cold klines: %v", err)
	}

	// 1) Historical replay K-line: cold only, <= date truncation.
	var replay model.DailyKlineResp
	if status := f.getJSON(t, "/api/v1/market/kline/000001?days=3&date=2026-12-04", &replay); status != http.StatusOK {
		t.Fatalf("replay kline status = %d", status)
	}
	if replay.Mode != "replay" || len(replay.Bars) != 3 {
		t.Fatalf("replay kline mismatch: mode=%q len=%d", replay.Mode, len(replay.Bars))
	}
	if replay.Bars[len(replay.Bars)-1].TradeDate != "2026-12-04" {
		t.Fatalf("replay last bar = %q, want 2026-12-04", replay.Bars[len(replay.Bars)-1].TradeDate)
	}
	for _, bar := range replay.Bars {
		if bar.TradeDate > "2026-12-04" {
			t.Fatalf("future bar leaked in replay: %q", bar.TradeDate)
		}
	}

	// 2) Live readonly K-line: cold only, no upstream call, no write.
	var readonlyKline model.DailyKlineResp
	if status := f.getJSON(t, "/api/v1/market/kline/000001?days=320&readonly=true", &readonlyKline); status != http.StatusOK {
		t.Fatalf("readonly kline status = %d", status)
	}
	if readonlyKline.Mode != "live" || len(readonlyKline.Bars) != 5 || readonlyKline.Source != "hub_kline_daily" {
		t.Fatalf("readonly kline mismatch: mode=%q len=%d source=%q", readonlyKline.Mode, len(readonlyKline.Bars), readonlyKline.Source)
	}

	// 3) Historical replay minute: zero upstream, explicit missing reason.
	var replayMinute model.IntradayMinuteResp
	if status := f.getJSON(t, "/api/v1/market/minute/000001?date=2026-12-04", &replayMinute); status != http.StatusOK {
		t.Fatalf("replay minute status = %d", status)
	}
	if replayMinute.Mode != "replay" || replayMinute.Available || replayMinute.MissingReason != "historical_minute_unavailable" ||
		len(replayMinute.Points) != 0 {
		t.Fatalf("replay minute mismatch: %+v", replayMinute)
	}

	// 4) Live readonly minute without cache: zero upstream, readonly_cache_miss.
	var readonlyMinute model.IntradayMinuteResp
	if status := f.getJSON(t, "/api/v1/market/minute/000001?readonly=true", &readonlyMinute); status != http.StatusOK {
		t.Fatalf("readonly minute status = %d", status)
	}
	if readonlyMinute.Mode != "live" || readonlyMinute.Available || readonlyMinute.MissingReason != "readonly_cache_miss" ||
		len(readonlyMinute.Points) != 0 {
		t.Fatalf("readonly minute mismatch: %+v", readonlyMinute)
	}

	// 5) Invalid code validation.
	if status := f.getJSON(t, "/api/v1/market/kline/abc", nil); status != http.StatusBadRequest {
		t.Fatalf("invalid code status = %d, want 400", status)
	}
	if status := f.getJSON(t, "/api/v1/market/kline/000001?adjust=hfq", nil); status != http.StatusBadRequest {
		t.Fatalf("invalid adjust status = %d, want 400", status)
	}

	minuteCalls, klineCalls, _, _ := provider.counts()
	if minuteCalls != 0 || klineCalls != 0 {
		t.Fatalf("replay/readonly triggered upstream calls: minute=%d kline=%d", minuteCalls, klineCalls)
	}
	// Cold data must be unchanged (still 5 bars).
	bars, err := f.cold.GetDailyKlines(context.Background(), "000001", "qfq", "", 320)
	if err != nil || len(bars) != 5 {
		t.Fatalf("cold klines mutated by replay/readonly: len=%d err=%v", len(bars), err)
	}
}

func TestMarketLiveKlineMinutePersistAndCache(t *testing.T) {
	provider := &chartStubQuoteProvider{
		minutePoints: []model.MinutePoint{
			{Time: "09:30", Price: 10.50, AvgPrice: 10.50, VolumeLots: 10, AmountYuan: 10500},
			{Time: "09:31", Price: 10.60, AvgPrice: 10.55, VolumeLots: 20, AmountYuan: 21200},
		},
		minutePreClose: 10.20,
		minuteDate:     "2026-12-10",
		klineBars:      klineBarsEnding(time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC), 4), // last bar is future vs liveDate
	}
	f := newChartFixture(t, "2026-12-10", "closed", provider)

	// Pre-seed 240 latest bars for 600519 -> cold short-circuit without upstream call.
	seed600519 := klineBarsEnding(time.Date(2026, 12, 10, 0, 0, 0, 0, time.UTC), 240)
	if err := f.cold.UpsertDailyKlines(context.Background(), "600519", "qfq", "tencent", seed600519); err != nil {
		t.Fatalf("seed 600519: %v", err)
	}

	var liveKline model.DailyKlineResp
	if status := f.getJSON(t, "/api/v1/market/kline/000001?days=3", &liveKline); status != http.StatusOK {
		t.Fatalf("live kline status = %d", status)
	}
	if liveKline.Mode != "live" || liveKline.Source != "tencent" || len(liveKline.Bars) != 3 {
		t.Fatalf("live kline mismatch: mode=%q source=%q len=%d", liveKline.Mode, liveKline.Source, len(liveKline.Bars))
	}
	if liveKline.Bars[len(liveKline.Bars)-1].TradeDate != "2026-12-10" {
		t.Fatalf("live kline last bar = %q, want 2026-12-10 (future bar must be filtered)",
			liveKline.Bars[len(liveKline.Bars)-1].TradeDate)
	}
	if provider.lastKlineDays != 3 || provider.lastKlineAdjust != "qfq" {
		t.Fatalf("provider request days=%d adjust=%q, want 3/qfq", provider.lastKlineDays, provider.lastKlineAdjust)
	}
	persisted, err := f.cold.GetDailyKlines(context.Background(), "000001", "qfq", "2026-12-10", 320)
	if err != nil || len(persisted) != 3 {
		t.Fatalf("live kline persistence mismatch: len=%d err=%v", len(persisted), err)
	}

	// Second identical call must be served from cache/cold without another upstream request.
	var liveKline2 model.DailyKlineResp
	if status := f.getJSON(t, "/api/v1/market/kline/000001?days=3", &liveKline2); status != http.StatusOK {
		t.Fatalf("live kline 2nd status = %d", status)
	}
	_, klineCalls, _, klineBy := provider.counts()
	if klineCalls != 1 || klineBy["000001"] != 1 {
		t.Fatalf("live kline 2nd call hit upstream: total=%d byCode=%v", klineCalls, klineBy)
	}

	// Cold-sufficient stock returns straight from SQLite without upstream call.
	var coldKline model.DailyKlineResp
	if status := f.getJSON(t, "/api/v1/market/kline/600519?days=320", &coldKline); status != http.StatusOK {
		t.Fatalf("cold kline status = %d", status)
	}
	if coldKline.Source != "hub_kline_daily" || len(coldKline.Bars) != 240 {
		t.Fatalf("cold short-circuit mismatch: source=%q len=%d", coldKline.Source, len(coldKline.Bars))
	}
	_, _, _, klineBy = provider.counts()
	if klineBy["600519"] != 0 {
		t.Fatalf("cold-sufficient stock called upstream: %v", klineBy)
	}

	// Live minute: fetch, fill metadata, cache subsequent calls.
	var liveMinute model.IntradayMinuteResp
	if status := f.getJSON(t, "/api/v1/market/minute/000001", &liveMinute); status != http.StatusOK {
		t.Fatalf("live minute status = %d", status)
	}
	if !liveMinute.Available || liveMinute.Mode != "live" || liveMinute.Source != "tencent" ||
		liveMinute.PreClose != 10.20 || liveMinute.Name != "平安银行" || liveMinute.Market != "sz" ||
		liveMinute.TradeDate != "2026-12-10" || len(liveMinute.Points) != 2 {
		t.Fatalf("live minute mismatch: %+v", liveMinute)
	}
	var liveMinute2 model.IntradayMinuteResp
	if status := f.getJSON(t, "/api/v1/market/minute/000001", &liveMinute2); status != http.StatusOK {
		t.Fatalf("live minute 2nd status = %d", status)
	}
	if !liveMinute2.Available || len(liveMinute2.Points) != 2 {
		t.Fatalf("live minute cached response mismatch: %+v", liveMinute2)
	}
	// Live readonly after a fresh live fetch may serve from in-memory cache (no upstream call).
	var readonlyCached model.IntradayMinuteResp
	if status := f.getJSON(t, "/api/v1/market/minute/000001?readonly=true", &readonlyCached); status != http.StatusOK {
		t.Fatalf("readonly cached minute status = %d", status)
	}
	if !readonlyCached.Available || len(readonlyCached.Points) != 2 {
		t.Fatalf("readonly cached minute mismatch: %+v", readonlyCached)
	}
	minuteCalls, _, minuteBy, _ := provider.counts()
	if minuteCalls != 1 || minuteBy["000001"] != 1 {
		t.Fatalf("minute cache miss: total=%d byCode=%v", minuteCalls, minuteBy)
	}
}

func TestBackfillFocusKlinesEngine(t *testing.T) {
	tradeDate := "2026-12-10"
	end := time.Date(2026, 12, 10, 0, 0, 0, 0, time.UTC)
	provider := &chartStubQuoteProvider{
		klineBars:   klineBarsEnding(end, 320),
		klineSource: "tencent",
	}
	f := newChartFixture(t, tradeDate, "closed", provider)
	f.hot.SetWatchlist([]string{"000001", "000002"})

	// 000001 already has 240 bars up to tradeDate -> must be skipped with zero requests.
	if err := f.cold.UpsertDailyKlines(context.Background(), "000001", "qfq", "tencent", klineBarsEnding(end, 240)); err != nil {
		t.Fatalf("seed 000001: %v", err)
	}
	// 000002 only has stale 5 bars -> must be backfilled to 320.
	staleEnd := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	if err := f.cold.UpsertDailyKlines(context.Background(), "000002", "qfq", "tencent", klineBarsEnding(staleEnd, 5)); err != nil {
		t.Fatalf("seed 000002: %v", err)
	}

	fetched, skipped, errs := f.collector.BackfillFocusKlines(context.Background(), 320)
	if fetched != 1 || skipped != 1 || errs != 0 {
		t.Fatalf("BackfillFocusKlines = fetched=%d skipped=%d errs=%d, want 1/1/0", fetched, skipped, errs)
	}
	_, _, _, klineBy := provider.counts()
	if klineBy["000001"] != 0 {
		t.Fatalf("already-covered stock requested upstream: %v", klineBy)
	}
	if klineBy["000002"] != 1 {
		t.Fatalf("missing stock request count = %d, want 1", klineBy["000002"])
	}
	stats, err := f.cold.CountDailyKlinesByCodes(context.Background(), []string{"000001", "000002"}, "qfq")
	if err != nil {
		t.Fatalf("CountDailyKlinesByCodes: %v", err)
	}
	if stats["000001"].Count != 240 || stats["000002"].Count != 320 {
		t.Fatalf("post-backfill coverage mismatch: %+v", stats)
	}

	// Unadjusted hub_daily_bars must remain untouched.
	db, err := sql.Open("sqlite", f.dbPath)
	if err != nil {
		t.Fatalf("sql.Open: %v", err)
	}
	defer db.Close()
	var dailyBarsCount int
	if err := db.QueryRow(`SELECT COUNT(*) FROM hub_daily_bars`).Scan(&dailyBarsCount); err != nil {
		t.Fatalf("count hub_daily_bars: %v", err)
	}
	if dailyBarsCount != 0 {
		t.Fatalf("hub_daily_bars polluted: %d rows", dailyBarsCount)
	}
}

type stubAuctionMinuteSource struct {
	pts      []model.MinutePoint
	preClose float64
	date     string
	err      error
	calls    int
}

func (s *stubAuctionMinuteSource) FetchMinute(_ context.Context, _ string) ([]model.MinutePoint, float64, string, string, error) {
	s.calls++
	if s.err != nil {
		return nil, 0, "", "", s.err
	}
	return s.pts, s.preClose, s.date, "eastmoney", nil
}

func TestMinuteAuctionCaptureFallbackMergeAndReplayArchive(t *testing.T) {
	provider := &chartStubQuoteProvider{
		minutePoints: []model.MinutePoint{
			{Time: "09:30", Price: 10.50, AvgPrice: 10.50, VolumeLots: 100, AmountYuan: 105000, Phase: "continuous"},
			{Time: "15:00", Price: 10.80, AvgPrice: 10.65, VolumeLots: 50, AmountYuan: 54000, Phase: "close_auction"},
		},
		minutePreClose: 10.00,
		minuteDate:     "2026-12-25",
	}
	f := newChartFixture(t, "2026-12-25", "morning", provider)

	// 1) Self-captured live auction points (09:15 virtual bid1, 09:25 open match, 14:58 close auction).
	ups := f.hot.RecordAuctionMinutes("2026-12-25", []model.StockQuote{
		{
			Code: "000001", Price: 0, PreClose: 10.00, QuoteTime: "20261225091530",
			Bids: [5]model.OrderLevel{{Price: 10.30, VolumeLots: 500}},
		},
		{
			Code: "000001", Price: 10.45, Open: 10.45, PreClose: 10.00, VolumeLots: 80, AmountYuan: 83600, QuoteTime: "20261225092502",
		},
		{
			Code: "000001", Price: 10.60, PreClose: 10.00, VolumeLots: 200, AmountYuan: 210000, QuoteTime: "20261225101500", // continuous -> ignored
		},
		{
			Code: "000001", Price: 10.75, PreClose: 10.00, VolumeLots: 300, AmountYuan: 318000, QuoteTime: "20261225145810",
		},
	})
	if len(ups) != 3 {
		t.Fatalf("expected 3 auction minute updates (ignoring 10:15), got %d: %+v", len(ups), ups)
	}

	// 2) EastMoney AuctionMinutes fails -> falls back to Tencent and merges self-captured 09:15/09:25/14:58.
	emFail := &stubAuctionMinuteSource{err: errors.New("upstream eof")}
	f.collector.AuctionMinutes = emFail
	var liveResp model.IntradayMinuteResp
	if status := f.getJSON(t, "/api/v1/market/minute/000001", &liveResp); status != http.StatusOK {
		t.Fatalf("live minute fallback status=%d", status)
	}
	if !liveResp.Available || liveResp.Source != "tencent" || len(liveResp.Points) != 5 {
		t.Fatalf("expected 5 merged minute points via tencent fallback, got %+v", liveResp)
	}
	wantTimes := []string{"09:15", "09:25", "09:30", "14:58", "15:00"}
	for i, wt := range wantTimes {
		if liveResp.Points[i].Time != wt {
			t.Fatalf("merged point[%d].Time = %q, want %q", i, liveResp.Points[i].Time, wt)
		}
	}
	if liveResp.Points[0].Price != 10.30 || liveResp.Points[0].AvgPrice != 0 || liveResp.Points[0].Phase != "open_auction" {
		t.Fatalf("09:15 bid1 indicative price mismatch: %+v", liveResp.Points[0])
	}

	// 3) Archive full minute curve for historical date 2026-12-20 and verify zero-side-effect replay read.
	if err := f.cold.UpsertDailyKlines(context.Background(), "000001", "qfq", "tencent", []model.KlineBar{
		{TradeDate: "2026-12-19", Open: 9.8, High: 10.1, Low: 9.7, Close: 10.0, VolumeLots: 1000, AmountYuan: 1000000},
	}); err != nil {
		t.Fatal(err)
	}
	if err := f.cold.UpsertIntradayMinutes(context.Background(), "2026-12-20", "000001", "eastmoney", []model.MinutePoint{
		{Time: "09:15", Price: 10.2, AvgPrice: 0, VolumeLots: 0, AmountYuan: 0, Phase: "open_auction"},
		{Time: "09:30", Price: 10.4, AvgPrice: 10.4, VolumeLots: 120, AmountYuan: 124800, Phase: "continuous"},
		{Time: "15:00", Price: 10.9, AvgPrice: 10.6, VolumeLots: 90, AmountYuan: 98100, Phase: "close_auction"},
	}); err != nil {
		t.Fatal(err)
	}
	beforeEmCalls := emFail.calls
	beforeMinCalls, _, _, _ := provider.counts()
	var histResp model.IntradayMinuteResp
	if status := f.getJSON(t, "/api/v1/market/minute/000001?date=2026-12-20&readonly=true", &histResp); status != http.StatusOK {
		t.Fatalf("replay archived minute status=%d", status)
	}
	if !histResp.Available || histResp.Mode != "replay" || histResp.PreClose != 10.0 || len(histResp.Points) != 3 {
		t.Fatalf("replay archived minute mismatch: %+v", histResp)
	}
	afterMinCalls, _, _, _ := provider.counts()
	if emFail.calls != beforeEmCalls || afterMinCalls != beforeMinCalls {
		t.Fatalf("replay read called upstream: em=%d->%d tencent=%d->%d", beforeEmCalls, emFail.calls, beforeMinCalls, afterMinCalls)
	}
}
