package api

import (
	"context"
	"database/sql"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"testing"
	"time"

	_ "modernc.org/sqlite"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

type stubQuoteProvider struct {
	fetchQuotesCalls int
	fetchIndicesCall int
}

func (p *stubQuoteProvider) Name() string { return "stub-quote" }
func (p *stubQuoteProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: "stub-quote", Status: "ok"}
}
func (p *stubQuoteProvider) FetchQuotes(ctx context.Context, codes []string) ([]model.StockQuote, error) {
	p.fetchQuotesCalls++
	return []model.StockQuote{{Code: codes[0], Name: "LIVE_FETCH", Price: 888.88}}, nil
}
func (p *stubQuoteProvider) FetchIndices(ctx context.Context) ([]model.IndexQuote, error) {
	p.fetchIndicesCall++
	return []model.IndexQuote{{Symbol: "sh000001", Name: "LIVE_INDEX", Price: 9999}}, nil
}

type stubHubProvider struct {
	fetchSectorCalls int
	fetchTicksCalls  int
	fetchUniverse    int
	fetchSectors     int
	fetchPools       int
	fetchAlerts      int
}

func (p *stubHubProvider) Name() string { return "stub-hub" }
func (p *stubHubProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: "stub-hub", Status: "ok"}
}
func (p *stubHubProvider) FetchUniverse(ctx context.Context) ([]provider.UniverseStock, error) {
	p.fetchUniverse++
	return nil, nil
}
func (p *stubHubProvider) FetchSectors(ctx context.Context, kind model.SectorKind) ([]model.SectorInfo, error) {
	p.fetchSectors++
	return []model.SectorInfo{{Code: "FETCHED", Name: "FETCHED"}}, nil
}
func (p *stubHubProvider) FetchSectorConstituents(ctx context.Context, sectorCode string) ([]string, error) {
	p.fetchSectorCalls++
	return []string{"999999"}, nil
}
func (p *stubHubProvider) FetchLimitPool(ctx context.Context, tradeDate string, poolType model.PoolType) ([]model.LimitPoolItem, error) {
	p.fetchPools++
	return nil, nil
}
func (p *stubHubProvider) FetchIntradayAlerts(ctx context.Context, limit int) ([]model.AlertEvent, error) {
	p.fetchAlerts++
	return nil, nil
}
func (p *stubHubProvider) FetchStockTicks(ctx context.Context, code, tradeDate string, limit int, largeThreshold float64) ([]model.FocusTick, error) {
	p.fetchTicksCalls++
	return []model.FocusTick{{TradeDate: tradeDate, Code: code, TickTime: "14:59:00", Price: 888.88, IsLargeOrder: true}}, nil
}

type replayFixture struct {
	srv       *httptest.Server
	hot       *store.HotStore
	cold      *store.ColdStore
	db        *sql.DB
	quotes    *stubQuoteProvider
	hub       *stubHubProvider
	collect   *engine.Collector
	histDate  string
	prev1     string
	prev2     string
	emptyDate string
}

func newReplayFixture(t *testing.T) *replayFixture {
	t.Helper()
	cal := calendar.New("")
	effDate := cal.EffectiveTradeDate(time.Now())
	effT, err := time.ParseInLocation(time.DateOnly, effDate, calendar.ShanghaiLoc)
	if err != nil {
		t.Fatalf("parse effective date: %v", err)
	}
	histT := cal.PrevTradingDay(effT)
	prev1T := cal.PrevTradingDay(histT)
	prev2T := cal.PrevTradingDay(prev1T)
	emptyT := cal.PrevTradingDay(prev2T)
	histDate := histT.Format(time.DateOnly)
	prev1 := prev1T.Format(time.DateOnly)
	prev2 := prev2T.Format(time.DateOnly)
	emptyDate := emptyT.Format(time.DateOnly)

	dbPath := filepath.Join(t.TempDir(), "replay_test.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatalf("OpenSQLite: %v", err)
	}
	t.Cleanup(func() { _ = cold.Close() })
	db, err := sql.Open("sqlite", dbPath+"?_pragma=busy_timeout(5000)")
	if err != nil {
		t.Fatalf("sql.Open: %v", err)
	}
	t.Cleanup(func() { _ = db.Close() })

	hot := store.NewHotStore(effDate, 20)
	hot.SetPhase(effDate, "afternoon")
	liveQuote := model.StockQuote{
		Code: "000001", Name: "LIVE_PINGAN", Price: 99.99, PreClose: 90, High: 99.99,
		PctChange: 11.1, AmountYuan: 9_900_000_000, LimitUpPrice: 130, LimitDownPrice: 70,
		QuoteTime: effDate + " 150000",
	}
	hot.UpdateQuotes([]model.StockQuote{liveQuote}, 5_000_000)
	// Put an extra live-only focus code in HotStore that must never appear in historical replay.
	hotCode := "600000"
	hot.UpdateFocusStockData(hotCode, &liveQuote, []model.FocusTick{{
		TradeDate: effDate, Code: hotCode, TickTime: "14:59:59", Price: 88.88, IsLargeOrder: true,
	}})
	hot.UpdateFocusStockData("000001", &liveQuote, []model.FocusTick{{
		TradeDate: effDate, Code: "000001", TickTime: "14:59:59", Price: 77.77, IsLargeOrder: true,
	}})
	hot.SetSectors(model.SectorConcept, []model.SectorInfo{{Code: "LIVE_SEC", Name: "LIVE_SEC", Kind: model.SectorConcept, PctChange: 9.9}})
	hot.RecordSentimentMinute("09:30")

	ctx := context.Background()
	// Seed historical cold slices for histDate using stable store methods / raw SQL.
	if err := cold.UpsertIndicesDaily(ctx, histDate, []model.IndexQuote{{
		Symbol: "sh000001", Code: "sh000001", Name: "HIST_INDEX", Price: 3210.5, PctChange: 1.2, AmountYuan: 5_000_000_000,
	}}); err != nil {
		t.Fatalf("UpsertIndicesDaily: %v", err)
	}
	if _, err := db.Exec(`INSERT INTO hub_sentiment_daily
		(trade_date, up_count, down_count, flat_count, limit_up_count, limit_down_count, broken_count,
		 blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		histDate, 3100, 1800, 100, 66, 5, 12, 0.1538, 5, 2.25, 1234.5, 42.5, histDate+"T15:10:00+08:00"); err != nil {
		t.Fatalf("seed hub_sentiment_daily: %v", err)
	}
	if _, err := db.Exec(`INSERT INTO hub_sentiment_daily
		(trade_date, up_count, down_count, flat_count, limit_up_count, limit_down_count, broken_count,
		 blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		prev1, 2000, 2500, 100, 50, 8, 20, 0.2857, 4, 1.1, 999.0, 38.0, prev1+"T15:10:00+08:00"); err != nil {
		t.Fatalf("seed prev1 sentiment: %v", err)
	}
	if _, err := db.Exec(`INSERT INTO hub_sentiment_daily
		(trade_date, up_count, down_count, flat_count, limit_up_count, limit_down_count, broken_count,
		 blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		prev2, 1500, 3000, 100, 30, 20, 10, 0.25, 3, -0.5, 800.0, 25.0, prev2+"T15:10:00+08:00"); err != nil {
		t.Fatalf("seed prev2 sentiment: %v", err)
	}

	if err := cold.ReplaceLimitPool(ctx, histDate, model.PoolLimitUp, []model.LimitPoolItem{
		{TradeDate: histDate, PoolType: model.PoolLimitUp, Code: "000001", Market: "sz", Name: "平安银行", Price: 6.50, PctChange: 10.01, LimitPrice: 6.50, SealAmountYuan: 120_000_000, FloatMarketCap: 120_000_000_000, TurnoverRate: 5.5, BoardHeight: 3, OpenCount: 1, Industry: "银行"},
		{TradeDate: histDate, PoolType: model.PoolLimitUp, Code: "000002", Market: "sz", Name: "万科A", Price: 8.80, PctChange: 9.99, LimitPrice: 8.80, SealAmountYuan: 50_000_000, FloatMarketCap: 80_000_000_000, BoardHeight: 2, Industry: "地产"},
	}); err != nil {
		t.Fatalf("ReplaceLimitPool limit_up: %v", err)
	}
	if err := cold.ReplaceLimitPool(ctx, histDate, model.PoolBroken, []model.LimitPoolItem{
		{TradeDate: histDate, PoolType: model.PoolBroken, Code: "000003", Market: "sz", Name: "国华网安", Price: 11.20, PctChange: 4.5, OpenCount: 2},
	}); err != nil {
		t.Fatalf("ReplaceLimitPool broken: %v", err)
	}

	if _, err := db.Exec(`INSERT INTO hub_focus_signals (trade_date, stock_code, reason) VALUES (?, ?, ?)`, histDate, "000004", "gain_5d"); err != nil {
		t.Fatalf("seed focus_signals: %v", err)
	}
	if _, err := db.Exec(`INSERT INTO hub_focus_ticks
		(trade_date, stock_code, tick_time, price, volume_lots, amount_yuan, trade_count, side, is_large_order)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?), (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		histDate, "000001", "09:30:05", 6.30, 1200, 756000, 12, "B", 1,
		histDate, "000001", "09:35:10", 6.50, 5000, 3250000, 40, "B", 1); err != nil {
		t.Fatalf("seed focus ticks: %v", err)
	}
	if _, err := db.Exec(`INSERT INTO hub_focus_seal_history
		(trade_date, stock_code, sample_time, price, pct_change, bid1_price, bid1_volume_lots, bid1_amount_yuan, ask1_price, ask1_volume_lots, is_sealed)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		histDate, "000001", "09:36:00", 6.50, 10.01, 6.50, 18_000_000, 117_000_000, 0, 0, 1); err != nil {
		t.Fatalf("seed seal history: %v", err)
	}
	if _, err := db.Exec(`INSERT INTO hub_daily_bars
		(trade_date, stock_code, open_price, high_price, low_price, close_price, volume_shares, amount_yuan)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?), (?, ?, ?, ?, ?, ?, ?, ?)`,
		histDate, "000001", 6.0, 6.5, 5.9, 6.5, 12_000_000, 78_000_000,
		histDate, "000003", 10.5, 11.5, 10.2, 11.2, 5_000_000, 56_000_000); err != nil {
		t.Fatalf("seed daily bars: %v", err)
	}
	if _, err := db.Exec(`INSERT INTO hub_intraday_sentiment_1m
		(trade_date, time_label, up_count, down_count, limit_up_count, limit_down_count, broken_count,
		 blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?), (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		histDate, "09:31", 1800, 1500, 20, 2, 4, 0.1667, 3, 1.5, 300.0, 55.5,
		histDate, "09:32", 2100, 1300, 25, 1, 3, 0.1071, 4, 1.8, 420.0, 61.0); err != nil {
		t.Fatalf("seed intraday sentiment: %v", err)
	}

	if err := cold.UpsertSectorsDaily(ctx, histDate, []model.SectorInfo{{
		Code: "BK1001", Name: "HIST_SECTOR", Kind: model.SectorConcept, PctChange: 4.2,
		MainNetInflow: 100_000_000, UpCount: 12, DownCount: 1, LimitUpCount: 2,
	}}); err != nil {
		t.Fatalf("UpsertSectorsDaily: %v", err)
	}
	if err := cold.UpsertStockSectorMappings(ctx, "BK1001", "HIST_SECTOR", model.SectorConcept, []string{"000001", "000002"}); err != nil {
		t.Fatalf("UpsertStockSectorMappings: %v", err)
	}

	cfg := config.Config{APIToken: "replay-token", AllowedOrigins: []string{"tauri://localhost"}}
	quotesStub := &stubQuoteProvider{}
	hubStub := &stubHubProvider{}
	collector := engine.NewCollector(quotesStub, hubStub, hot, cold, cal, nil, 500000)
	wsHub := NewWSHub(cfg.AllowedOrigins)
	handler := NewHandler(cfg, cal, hot, cold, collector, quotesStub, hubStub, nil, wsHub)
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	return &replayFixture{
		srv: srv, hot: hot, cold: cold, db: db,
		quotes: quotesStub, hub: hubStub, collect: collector,
		histDate: histDate, prev1: prev1, prev2: prev2, emptyDate: emptyDate,
	}
}

func (f *replayFixture) getJSON(t *testing.T, path string, out any) *http.Response {
	t.Helper()
	req, err := http.NewRequest(http.MethodGet, f.srv.URL+path, nil)
	if err != nil {
		t.Fatalf("new request: %v", err)
	}
	req.Header.Set("Authorization", "Bearer replay-token")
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
	return resp
}

func contains(values []string, target string) bool {
	for _, v := range values {
		if v == target {
			return true
		}
	}
	return false
}

func TestReplayMarketOverviewIsolation(t *testing.T) {
	f := newReplayFixture(t)

	var ov model.ReplayMarketOverview
	resp := f.getJSON(t, "/api/v1/market/overview?date="+f.histDate+"&version=market.sentiment.v2&st_scope=include_st&readonly=true", &ov)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("overview status=%d", resp.StatusCode)
	}
	if ov.Mode != "replay" || ov.TradeDate != f.histDate {
		t.Fatalf("overview not bound to replay date: mode=%q trade_date=%q", ov.Mode, ov.TradeDate)
	}
	if ov.SentimentScore == nil || *ov.SentimentScore != 42.5 {
		t.Fatalf("legacy sentiment score = %v, want 42.5", ov.SentimentScore)
	}
	if ov.FormulaVersion != "market.sentiment.v1" {
		t.Fatalf("legacy formula_version = %q", ov.FormulaVersion)
	}
	if ov.UpCount != 3100 || ov.LimitUpCount != 66 || ov.TotalStocks != 5000 {
		t.Fatalf("unexpected legacy counts: %+v", ov)
	}
	if len(ov.Indices) != 1 || ov.Indices[0].Name != "HIST_INDEX" {
		t.Fatalf("indices = %+v", ov.Indices)
	}
	if len(ov.Distribution) != 0 {
		t.Fatalf("replay distribution must be empty, got %+v", ov.Distribution)
	}
	if !contains(ov.MissingFields, "distribution") {
		t.Fatalf("missing_fields = %v, want distribution", ov.MissingFields)
	}
	if contains(ov.MissingFields, "sentiment") || contains(ov.MissingFields, "indices") {
		t.Fatalf("unexpected missing_fields = %v", ov.MissingFields)
	}

	// A date with no archived slices must explicitly surface missing fields and pool counts.
	var missing model.ReplayMarketOverview
	f.getJSON(t, "/api/v1/market/overview?date="+f.emptyDate+"&readonly=true", &missing)
	if missing.SentimentScore != nil || missing.SentimentStage != "unavailable" || missing.SentimentStageLabel != "暂无数据" || missing.SentimentQuality != "missing" {
		t.Fatalf("unexpected missing sentiment fields: %+v", missing)
	}
	if !contains(missing.MissingFields, "sentiment") || !contains(missing.MissingFields, "indices") || !contains(missing.MissingFields, "distribution") {
		t.Fatalf("missing_fields = %v", missing.MissingFields)
	}

	// Live overview must remain live and include mode marker.
	var live map[string]any
	f.getJSON(t, "/api/v1/market/overview", &live)
	if live["mode"] != "live" {
		t.Fatalf("live overview mode = %v", live["mode"])
	}

	if f.quotes.fetchQuotesCalls != 0 || f.quotes.fetchIndicesCall != 0 {
		t.Fatalf("historical overview called quote provider: %+v", f.quotes)
	}
	if f.hub.fetchSectorCalls != 0 || f.hub.fetchTicksCalls != 0 || f.hub.fetchUniverse != 0 || f.hub.fetchPools != 0 {
		t.Fatalf("historical overview called hub provider: %+v", f.hub)
	}
}

func TestReplayFocusListAndDetailIsolation(t *testing.T) {
	f := newReplayFixture(t)

	var list struct {
		Mode          string                  `json:"mode"`
		TradeDate     string                  `json:"trade_date"`
		Count         int                     `json:"count"`
		Items         []model.FocusStockState `json:"items"`
		MissingFields []string                `json:"missing_fields"`
	}
	resp := f.getJSON(t, "/api/v1/focus?date="+f.histDate+"&readonly=true", &list)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("focus list status=%d", resp.StatusCode)
	}
	if list.Mode != "replay" || list.TradeDate != f.histDate {
		t.Fatalf("focus list mode/date = %q/%q", list.Mode, list.TradeDate)
	}
	if !contains(list.MissingFields, "orderbook") {
		t.Fatalf("focus list missing_fields = %v", list.MissingFields)
	}
	codes := map[string]model.FocusStockState{}
	for _, it := range list.Items {
		codes[it.Code] = it
	}
	for _, want := range []string{"000001", "000002", "000003", "000004"} {
		if _, ok := codes[want]; !ok {
			t.Fatalf("focus list missing cold code %s: %+v", want, list.Items)
		}
	}
	if _, ok := codes["600000"]; ok {
		t.Fatalf("focus list leaked live-only HotStore code 600000")
	}
	if codes["000001"].LastLimitUpDate != f.histDate || codes["000003"].LastBrokenDate != f.histDate || codes["000004"].TriggerReason != "gain_5d" {
		t.Fatalf("missing archived trigger dates: %+v", codes)
	}
	if codes["000001"].Name != "平安银行" || codes["000001"].BoardHeight != 3 || codes["000001"].Bid1SealYuan != 120_000_000 {
		t.Fatalf("focus list not enriched from cold pool: %+v", codes["000001"])
	}
	if codes["000001"].Quote == nil || codes["000001"].Quote.Price != 6.5 {
		t.Fatalf("focus list quote should use archived daily bar close 6.5: %+v", codes["000001"].Quote)
	}
	if codes["000001"].Quote != nil && (codes["000001"].Quote.Bids[0].VolumeLots != 0 || codes["000001"].Quote.Asks[0].Price != 0) {
		t.Fatalf("focus list must not carry live 5-level orderbook: %+v", codes["000001"].Quote)
	}

	var detail model.FocusReplayDetail
	resp = f.getJSON(t, "/api/v1/focus/000001?date="+f.histDate+"&refresh=true&large_only=true&readonly=true", &detail)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("focus detail status=%d", resp.StatusCode)
	}
	if detail.Mode != "replay" || detail.TradeDate != f.histDate || detail.Code != "000001" {
		t.Fatalf("detail not bound: %+v", detail)
	}
	if detail.OrderbookAvailable {
		t.Fatalf("replay detail must report orderbook_available=false")
	}
	if !contains(detail.MissingFields, "orderbook") {
		t.Fatalf("detail missing_fields = %v", detail.MissingFields)
	}
	if len(detail.Ticks) != 2 || detail.Ticks[0].Price != 6.30 || detail.Ticks[1].Price != 6.50 {
		t.Fatalf("detail ticks = %+v", detail.Ticks)
	}
	if len(detail.SealHistory) != 1 || detail.SealHistory[0].Time != "09:36:00" {
		t.Fatalf("detail seal_history = %+v", detail.SealHistory)
	}
	if detail.DailyBar == nil || detail.DailyBar.Close != 6.5 {
		t.Fatalf("detail daily_bar = %+v", detail.DailyBar)
	}
	if detail.Name != "平安银行" {
		t.Fatalf("detail name = %q", detail.Name)
	}

	// Detail for date without archive must not trigger live fetch and must mark missing fields.
	var empty model.FocusReplayDetail
	f.getJSON(t, "/api/v1/focus/000001?date="+f.prev1+"&refresh=true&readonly=true", &empty)
	if empty.OrderbookAvailable || !contains(empty.MissingFields, "orderbook") || !contains(empty.MissingFields, "ticks") || !contains(empty.MissingFields, "seal_history") || !contains(empty.MissingFields, "daily_bar") {
		t.Fatalf("empty detail missing_fields = %v", empty.MissingFields)
	}

	if f.hub.fetchTicksCalls != 0 || f.quotes.fetchQuotesCalls != 0 {
		t.Fatalf("historical focus endpoints triggered provider fetch: quotes=%+v hub=%+v", f.quotes, f.hub)
	}
}

func TestReplaySectorStocksNoSideEffects(t *testing.T) {
	f := newReplayFixture(t)

	var sectors struct {
		Mode      string             `json:"mode"`
		TradeDate string             `json:"trade_date"`
		Items     []model.SectorInfo `json:"items"`
	}
	resp := f.getJSON(t, "/api/v1/sectors?kind=concept&limit=10&date="+f.histDate, &sectors)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("sectors status=%d", resp.StatusCode)
	}
	if sectors.Mode != "replay" || sectors.TradeDate != f.histDate {
		t.Fatalf("sectors mode/date = %q/%q", sectors.Mode, sectors.TradeDate)
	}
	if len(sectors.Items) != 1 || sectors.Items[0].Code != "BK1001" {
		t.Fatalf("historical sectors leaked live or missing cold: %+v", sectors.Items)
	}

	var mapCountBefore int
	if err := f.db.QueryRow(`SELECT COUNT(*) FROM hub_stock_sector_map`).Scan(&mapCountBefore); err != nil {
		t.Fatalf("query map count: %v", err)
	}

	var stocks model.SectorStocksReplayResp
	resp = f.getJSON(t, "/api/v1/sectors/BK1001/stocks?date="+f.histDate+"&readonly=true", &stocks)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("sector stocks status=%d", resp.StatusCode)
	}
	if stocks.Mode != "replay" || stocks.TradeDate != f.histDate || stocks.SectorCode != "BK1001" {
		t.Fatalf("sector stocks binding = %+v", stocks)
	}
	if len(stocks.Quotes) != 0 {
		t.Fatalf("historical sector stocks must not include live quotes: %+v", stocks.Quotes)
	}
	if len(stocks.StockCodes) != 2 {
		t.Fatalf("stock_codes = %v", stocks.StockCodes)
	}
	if len(stocks.DailyBars) != 1 || stocks.DailyBars[0].Code != "000001" || stocks.DailyBars[0].Close != 6.5 {
		t.Fatalf("daily_bars = %+v", stocks.DailyBars)
	}
	if !contains(stocks.MissingFields, "quotes") {
		t.Fatalf("missing_fields = %v, want quotes", stocks.MissingFields)
	}

	// Live + readonly on an unknown sector code must not fetch upstream or write mappings.
	var liveReadonly map[string]any
	resp = f.getJSON(t, "/api/v1/sectors/BK_UNKNOWN/stocks?readonly=true", &liveReadonly)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("live readonly sector stocks status=%d", resp.StatusCode)
	}
	var mapCountAfter int
	if err := f.db.QueryRow(`SELECT COUNT(*) FROM hub_stock_sector_map`).Scan(&mapCountAfter); err != nil {
		t.Fatalf("query map count after: %v", err)
	}
	if mapCountAfter != mapCountBefore {
		t.Fatalf("readonly/historical sector requests wrote hub_stock_sector_map: before=%d after=%d", mapCountBefore, mapCountAfter)
	}
	if f.hub.fetchSectorCalls != 0 {
		t.Fatalf("readonly/historical sector requests called FetchSectorConstituents %d times", f.hub.fetchSectorCalls)
	}
	if f.quotes.fetchQuotesCalls != 0 || f.quotes.fetchIndicesCall != 0 {
		t.Fatalf("sector requests called quote provider: %+v", f.quotes)
	}
}

func TestReplaySentimentIntradayHistoryAndQuote(t *testing.T) {
	f := newReplayFixture(t)

	// 1. Historical intraday sentiment must come from cold archive only.
	var intraday struct {
		Mode           string                       `json:"mode"`
		TradeDate      string                       `json:"trade_date"`
		FormulaVersion string                       `json:"formula_version"`
		Points         []model.ReplaySentimentPoint `json:"points"`
		MissingFields  []string                     `json:"missing_fields"`
	}
	resp := f.getJSON(t, "/api/v1/sentiment/intraday?date="+f.histDate+"&version=market.sentiment.v2&st_scope=include_st", &intraday)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("intraday status=%d", resp.StatusCode)
	}
	if intraday.Mode != "replay" || intraday.TradeDate != f.histDate {
		t.Fatalf("intraday binding = %+v", intraday)
	}
	if len(intraday.Points) != 2 || intraday.Points[0].TimeLabel != "09:31" || intraday.Points[0].SentimentScore == nil || *intraday.Points[0].SentimentScore != 55.5 {
		t.Fatalf("intraday points = %+v", intraday.Points)
	}
	if intraday.FormulaVersion != "market.sentiment.v1" {
		t.Fatalf("legacy intraday formula_version = %q", intraday.FormulaVersion)
	}
	for _, p := range intraday.Points {
		if p.TimeLabel == "09:30" {
			t.Fatalf("historical intraday leaked live HotStore point")
		}
	}

	var emptyIntraday struct {
		Points        []model.ReplaySentimentPoint `json:"points"`
		MissingFields []string                     `json:"missing_fields"`
	}
	f.getJSON(t, "/api/v1/sentiment/intraday?date="+f.prev1, &emptyIntraday)
	if len(emptyIntraday.Points) != 0 || !contains(emptyIntraday.MissingFields, "intraday_sentiment") {
		t.Fatalf("empty intraday missing_fields = %v points=%d", emptyIntraday.MissingFields, len(emptyIntraday.Points))
	}

	// 2. Sentiment history must obey end_date/as_of/date cutoff with ascending output.
	var hist struct {
		Days           int                          `json:"days"`
		EndDate        string                       `json:"end_date"`
		FormulaVersion string                       `json:"formula_version"`
		Points         []model.ReplaySentimentPoint `json:"points"`
	}
	f.getJSON(t, "/api/v1/sentiment/history?days=10&end_date="+f.prev1+"&version=market.sentiment.v2", &hist)
	if hist.EndDate != f.prev1 {
		t.Fatalf("history end_date = %q", hist.EndDate)
	}
	if len(hist.Points) != 2 {
		t.Fatalf("history points = %+v", hist.Points)
	}
	if hist.Points[0].TradeDate != f.prev2 || hist.Points[1].TradeDate != f.prev1 {
		t.Fatalf("history cutoff/order wrong: %+v", hist.Points)
	}
	for _, p := range hist.Points {
		if p.TradeDate > f.prev1 {
			t.Fatalf("history leaked point beyond end_date: %s", p.TradeDate)
		}
	}

	var histAlias struct {
		EndDate string                       `json:"end_date"`
		Points  []model.ReplaySentimentPoint `json:"points"`
	}
	f.getJSON(t, "/api/v1/sentiment/history?days=10&as_of="+f.prev2, &histAlias)
	if len(histAlias.Points) != 1 || histAlias.Points[0].TradeDate != f.prev2 || histAlias.EndDate != f.prev2 {
		t.Fatalf("history as_of alias cutoff = %+v", histAlias)
	}

	var histAll struct {
		Points []model.ReplaySentimentPoint `json:"points"`
	}
	f.getJSON(t, "/api/v1/sentiment/history?days=10", &histAll)
	if len(histAll.Points) != 3 || histAll.Points[2].TradeDate != f.histDate {
		t.Fatalf("history without end_date = %+v", histAll.Points)
	}

	// 3. Historical quote must read archived daily bar only.
	var bar model.DailyBar
	resp = f.getJSON(t, "/api/v1/market/quote/000001?date="+f.histDate+"&readonly=true", &bar)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("historical quote status=%d", resp.StatusCode)
	}
	if bar.Close != 6.5 || bar.Code != "000001" {
		t.Fatalf("historical quote bar = %+v", bar)
	}
	if f.quotes.fetchQuotesCalls != 0 {
		t.Fatalf("historical quote called quote provider")
	}

	// Missing historical bar returns 404.
	resp = f.getJSON(t, "/api/v1/market/quote/999999?date="+f.histDate+"&readonly=true", nil)
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("missing historical bar status=%d, want 404", resp.StatusCode)
	}

	// 4. Live + readonly quote reads HotStore only, even when refresh=true.
	var liveQuote model.StockQuote
	resp = f.getJSON(t, "/api/v1/market/quote/000001?readonly=true&refresh=true", &liveQuote)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("live readonly quote status=%d", resp.StatusCode)
	}
	if liveQuote.Price != 99.99 || liveQuote.Name != "LIVE_PINGAN" {
		t.Fatalf("live readonly quote = %+v", liveQuote)
	}
	resp = f.getJSON(t, "/api/v1/market/quote/999999?readonly=true", nil)
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("live readonly missing quote status=%d, want 404", resp.StatusCode)
	}
	if f.quotes.fetchQuotesCalls != 0 {
		t.Fatalf("readonly live quote called quote provider %d times", f.quotes.fetchQuotesCalls)
	}

	// 5. Live + readonly focus detail reads HotStore only and never triggers collector/provider.
	var liveDetail model.FocusStockState
	resp = f.getJSON(t, "/api/v1/focus/000001?readonly=true&refresh=true", &liveDetail)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("live readonly focus detail status=%d", resp.StatusCode)
	}
	if liveDetail.Code != "000001" {
		t.Fatalf("live readonly focus detail = %+v", liveDetail)
	}
	resp = f.getJSON(t, "/api/v1/focus/600123?readonly=true", nil)
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("live readonly missing focus status=%d, want 404", resp.StatusCode)
	}
	if f.hub.fetchTicksCalls != 0 || f.quotes.fetchQuotesCalls != 0 {
		t.Fatalf("live readonly focus triggered provider: hub=%+v quotes=%+v", f.hub, f.quotes)
	}
	if f.collect == nil {
		t.Fatalf("collector missing in fixture")
	}
}

func TestIntegratedIndicatorsStoreAndReplayVersionSwitch(t *testing.T) {
	f := newReplayFixture(t)
	ctx := context.Background()
	day := "2026-12-10"
	v1Score := 60.0
	b50 := 50.0
	s100 := 100.0
	ovV1 := model.MarketOverview{
		TradeDate:           day,
		SentimentScore:      &v1Score,
		FormulaVersion:      "market.sentiment.v1",
		SentimentStage:      "ferment",
		SentimentStageLabel: "发酵",
		SentimentQuality:    "complete",
		SentimentSTScope:    "include_st",
		SentimentComponents: &model.SentimentComponents{
			BreadthScore:       &b50,
			LimitStrengthScore: &b50,
			SealSuccessScore:   &s100,
			PrevZTPremiumScore: &b50,
		},
	}
	ovV2 := model.MarketOverview{
		TradeDate:               day,
		SentimentScore:          nil,
		FormulaVersion:          "market.sentiment.v2",
		SentimentStage:          "unavailable",
		SentimentStageLabel:     "暂无数据",
		SentimentQuality:        "missing",
		SentimentSTScope:        "include_st",
		SentimentComponents:     &model.SentimentComponents{},
		SentimentMissingReasons: []string{"breadth_missing", "limit_pool_missing", "seal_pool_missing", "prev_zt_missing"},
	}
	if err := f.cold.UpsertVersionedSentimentDaily(ctx, ovV1); err != nil {
		t.Fatal(err)
	}
	if err := f.cold.UpsertVersionedSentimentDaily(ctx, ovV2); err != nil {
		t.Fatal(err)
	}

	var gotV2 model.ReplayMarketOverview
	resp := f.getJSON(t, "/api/v1/market/overview?date="+day+"&version=market.sentiment.v2", &gotV2)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("v2 overview status=%d", resp.StatusCode)
	}
	if gotV2.SentimentScore != nil || gotV2.SentimentStage != "unavailable" || gotV2.SentimentStageLabel != "暂无数据" || gotV2.FormulaVersion != "market.sentiment.v2" {
		t.Fatalf("unexpected v2 replay overview: %+v", gotV2)
	}
	if len(gotV2.SentimentMissingReasons) != 4 {
		t.Fatalf("expected 4 missing reasons, got %+v", gotV2.SentimentMissingReasons)
	}

	var gotV1 model.ReplayMarketOverview
	resp = f.getJSON(t, "/api/v1/market/overview?date="+day+"&version=market.sentiment.v1", &gotV1)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("v1 overview status=%d", resp.StatusCode)
	}
	if gotV1.SentimentScore == nil || *gotV1.SentimentScore != 60.0 || gotV1.SentimentStageLabel != "发酵" || gotV1.FormulaVersion != "market.sentiment.v1" {
		t.Fatalf("unexpected v1 rollback overview: %+v", gotV1)
	}
}
