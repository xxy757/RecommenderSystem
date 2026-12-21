package provider

import (
	"context"
	"errors"
	"net"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

type fakeQuoteProvider struct {
	mu         sync.Mutex
	name       string
	health     model.ProviderHealth
	details    []model.ProviderHealth
	quotes     []model.StockQuote
	quotesErr  error
	indices    []model.IndexQuote
	indicesErr error
	quoteCalls int
	indexCalls int
}

func (f *fakeQuoteProvider) Name() string {
	if f.name != "" {
		return f.name
	}
	return "fake_quote"
}

func (f *fakeQuoteProvider) Health() model.ProviderHealth {
	if f.health.Name == "" {
		return model.ProviderHealth{Name: f.Name(), Status: "ok"}
	}
	return f.health
}

func (f *fakeQuoteProvider) DetailHealths() []model.ProviderHealth {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]model.ProviderHealth(nil), f.details...)
}

func (f *fakeQuoteProvider) FetchQuotes(ctx context.Context, codes []string) ([]model.StockQuote, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.quoteCalls++
	if f.quotesErr != nil {
		return nil, f.quotesErr
	}
	return append([]model.StockQuote(nil), f.quotes...), nil
}

func (f *fakeQuoteProvider) FetchIndices(ctx context.Context) ([]model.IndexQuote, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.indexCalls++
	if f.indicesErr != nil {
		return nil, f.indicesErr
	}
	return append([]model.IndexQuote(nil), f.indices...), nil
}

func (f *fakeQuoteProvider) QuoteCalls() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.quoteCalls
}

func (f *fakeQuoteProvider) IndexCalls() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.indexCalls
}

type fakeHubProvider struct {
	mu               sync.Mutex
	name             string
	health           model.ProviderHealth
	details          []model.ProviderHealth
	ticks            []model.FocusTick
	ticksErr         error
	tickCalls        int
	pools            []model.LimitPoolItem
	sectors          []model.SectorInfo
	constituents     []string
	alerts           []model.AlertEvent
	universe         []model.UniverseStock
	poolCalls        int
	sectorCalls      int
	constituentCalls int
	alertCalls       int
	universeCalls    int
}

func (f *fakeHubProvider) Name() string {
	if f.name != "" {
		return f.name
	}
	return "fake_hub"
}

func (f *fakeHubProvider) Health() model.ProviderHealth {
	if f.health.Name == "" {
		return model.ProviderHealth{Name: f.Name(), Status: "ok"}
	}
	return f.health
}

func (f *fakeHubProvider) DetailHealths() []model.ProviderHealth {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]model.ProviderHealth(nil), f.details...)
}

func (f *fakeHubProvider) FetchUniverse(ctx context.Context) ([]model.UniverseStock, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.universeCalls++
	return append([]model.UniverseStock(nil), f.universe...), nil
}

func (f *fakeHubProvider) FetchSectors(ctx context.Context, kind model.SectorKind) ([]model.SectorInfo, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.sectorCalls++
	return append([]model.SectorInfo(nil), f.sectors...), nil
}

func (f *fakeHubProvider) FetchSectorConstituents(ctx context.Context, sectorCode string) ([]string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.constituentCalls++
	return append([]string(nil), f.constituents...), nil
}

func (f *fakeHubProvider) FetchLimitPool(ctx context.Context, tradeDate string, poolType model.PoolType) ([]model.LimitPoolItem, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.poolCalls++
	return append([]model.LimitPoolItem(nil), f.pools...), nil
}

func (f *fakeHubProvider) FetchIntradayAlerts(ctx context.Context, limit int) ([]model.AlertEvent, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.alertCalls++
	return append([]model.AlertEvent(nil), f.alerts...), nil
}

func (f *fakeHubProvider) FetchStockTicks(ctx context.Context, code string, tradeDate string, limit int, largeThreshold float64) ([]model.FocusTick, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.tickCalls++
	if f.ticksErr != nil {
		return nil, f.ticksErr
	}
	return append([]model.FocusTick(nil), f.ticks...), nil
}

func (f *fakeHubProvider) TickCalls() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.tickCalls
}

func healthNames(hs []model.ProviderHealth) []string {
	out := make([]string, 0, len(hs))
	for _, h := range hs {
		out = append(out, h.Name)
	}
	return out
}

func containsString(xs []string, want string) bool {
	for _, x := range xs {
		if x == want {
			return true
		}
	}
	return false
}

func TestFailoverAutoQuoteAndHubT3(t *testing.T) {
	ctx := context.Background()
	srv := startMockTDXServer(t, mockTDXConfig{compress: true})
	tdx := NewTDXProvider([]string{srv.addr}, 2*time.Second)

	// 1) Primary error -> TDX failover for quotes.
	primary := &fakeQuoteProvider{
		name:      "tencent_quote",
		health:    model.ProviderHealth{Name: "tencent_quote", Status: "degraded"},
		quotesErr: errors.New("upstream EOF"),
		details:   []model.ProviderHealth{{Name: "tencent_quote", Status: "degraded"}},
	}
	failoverQuote := NewFailoverQuoteProvider(primary, tdx, FailoverAuto)
	quotes, err := failoverQuote.FetchQuotes(ctx, []string{"000001"})
	if err != nil || len(quotes) != 1 || quotes[0].Price != 12.19 || quotes[0].Code != "000001" {
		t.Fatalf("auto quote failover: err=%v quotes=%+v", err, quotes)
	}
	if primary.QuoteCalls() != 1 {
		t.Fatalf("primary quote calls = %d, want 1", primary.QuoteCalls())
	}
	if srv.QuoteRequests() == 0 {
		t.Fatal("TDX backup was not called on primary quote error")
	}
	if h := tdx.Health(); h.Name != "tdx_tcp" || h.Status != "ok" {
		t.Fatalf("TDX health after failover: %+v", h)
	}

	// 2) Primary empty success with non-empty codes -> TDX failover.
	emptyPrimary := &fakeQuoteProvider{name: "tencent_quote"}
	emptyWrapper := NewFailoverQuoteProvider(emptyPrimary, tdx, FailoverAuto)
	quotes, err = emptyWrapper.FetchQuotes(ctx, []string{"000001"})
	if err != nil || len(quotes) != 1 || quotes[0].Price != 12.19 {
		t.Fatalf("auto empty-quote failover: err=%v quotes=%+v", err, quotes)
	}
	if emptyPrimary.QuoteCalls() != 1 {
		t.Fatalf("empty primary calls = %d", emptyPrimary.QuoteCalls())
	}

	// 3) Primary ErrCircuitOpen -> TDX failover for quotes and indices.
	openPrimary := &fakeQuoteProvider{
		name:       "tencent_quote",
		quotesErr:  ErrCircuitOpen,
		indicesErr: ErrCircuitOpen,
	}
	openWrapper := NewFailoverQuoteProvider(openPrimary, tdx, FailoverAuto)
	quotes, err = openWrapper.FetchQuotes(ctx, []string{"000001", "600519"})
	if err != nil || len(quotes) != 2 {
		t.Fatalf("circuit-open quote failover: err=%v quotes=%+v", err, quotes)
	}
	indices, err := openWrapper.FetchIndices(ctx)
	if err != nil || len(indices) != 5 {
		t.Fatalf("circuit-open index failover: err=%v indices=%+v", err, indices)
	}
	if openPrimary.QuoteCalls() != 1 || openPrimary.IndexCalls() != 1 {
		t.Fatalf("circuit-open primary calls quote=%d index=%d", openPrimary.QuoteCalls(), openPrimary.IndexCalls())
	}

	// 4) Hub ticks failover on ErrCircuitOpen and generic error.
	hub := &fakeHubProvider{
		name:     "eastmoney_hub",
		health:   model.ProviderHealth{Name: "eastmoney_hub", Status: "circuit_open"},
		ticksErr: ErrCircuitOpen,
		details: []model.ProviderHealth{
			{Name: "eastmoney_pools", Status: "ok"},
			{Name: "eastmoney_ticks", Status: "degraded"},
		},
		pools:        []model.LimitPoolItem{{Code: "000001", Name: "平安银行"}},
		sectors:      []model.SectorInfo{{Code: "BK0001", Name: "银行"}},
		constituents: []string{"000001"},
		alerts:       []model.AlertEvent{{ID: "a1"}},
		universe:     []model.UniverseStock{{Code: "000001"}},
	}
	failoverHub := NewFailoverHubProvider(hub, tdx, FailoverAuto)
	ticks, err := failoverHub.FetchStockTicks(ctx, "000001", "2026-12-21", 10, 500000)
	if err != nil || len(ticks) != 4 {
		t.Fatalf("auto tick failover on ErrCircuitOpen: err=%v ticks=%+v", err, ticks)
	}
	if !ticks[2].IsLargeOrder {
		t.Fatalf("expected large tick mark from TDX failover: %+v", ticks[2])
	}
	if hub.TickCalls() != 1 {
		t.Fatalf("hub tick calls = %d, want 1", hub.TickCalls())
	}

	hub.mu.Lock()
	hub.ticksErr = errors.New("unexpected EOF")
	hub.mu.Unlock()
	ticks, err = failoverHub.FetchStockTicks(ctx, "000001", "2026-12-21", 2, 500000)
	if err != nil || len(ticks) != 2 {
		t.Fatalf("auto tick failover on generic error: err=%v ticks=%+v", err, ticks)
	}
	if hub.TickCalls() != 2 {
		t.Fatalf("hub tick calls = %d, want 2", hub.TickCalls())
	}

	// 5) Non-tick hub methods delegate to primary.
	universe, err := failoverHub.FetchUniverse(ctx)
	if err != nil || len(universe) != 1 || universe[0].Code != "000001" {
		t.Fatalf("FetchUniverse delegate: err=%v universe=%+v", err, universe)
	}
	sectors, err := failoverHub.FetchSectors(ctx, model.SectorIndustry)
	if err != nil || len(sectors) != 1 {
		t.Fatalf("FetchSectors delegate: err=%v sectors=%+v", err, sectors)
	}
	constituents, err := failoverHub.FetchSectorConstituents(ctx, "BK0001")
	if err != nil || len(constituents) != 1 || constituents[0] != "000001" {
		t.Fatalf("FetchSectorConstituents delegate: err=%v constituents=%+v", err, constituents)
	}
	pools, err := failoverHub.FetchLimitPool(ctx, "2026-12-21", model.PoolLimitUp)
	if err != nil || len(pools) != 1 || pools[0].Code != "000001" {
		t.Fatalf("FetchLimitPool delegate: err=%v pools=%+v", err, pools)
	}
	alerts, err := failoverHub.FetchIntradayAlerts(ctx, 10)
	if err != nil || len(alerts) != 1 {
		t.Fatalf("FetchIntradayAlerts delegate: err=%v alerts=%+v", err, alerts)
	}
	hub.mu.Lock()
	if hub.universeCalls != 1 || hub.sectorCalls != 1 || hub.constituentCalls != 1 || hub.poolCalls != 1 || hub.alertCalls != 1 {
		t.Fatalf("delegate call counts wrong: %+v", hub)
	}
	hub.mu.Unlock()

	// 6) DetailHealths aggregates primary detail/health + TDX.
	qDetails := failoverQuote.DetailHealths()
	qNames := healthNames(qDetails)
	if len(qDetails) != 2 || !containsString(qNames, "tencent_quote") || !containsString(qNames, "tdx_tcp") {
		t.Fatalf("quote DetailHealths wrong: %+v", qDetails)
	}
	hDetails := failoverHub.DetailHealths()
	hNames := healthNames(hDetails)
	if len(hDetails) != 3 || !containsString(hNames, "eastmoney_pools") ||
		!containsString(hNames, "eastmoney_ticks") || !containsString(hNames, "tdx_tcp") {
		t.Fatalf("hub DetailHealths wrong: %+v", hDetails)
	}
	if failoverHub.Health().Name != "eastmoney_hub" || failoverQuote.Health().Name != "tencent_quote" {
		t.Fatalf("wrapper top-level health wrong: hub=%+v quote=%+v", failoverHub.Health(), failoverQuote.Health())
	}
}

func TestFailoverOffTDXOnlyAndBothFailT4(t *testing.T) {
	ctx := context.Background()
	srv := startMockTDXServer(t, mockTDXConfig{compress: false})
	tdx := NewTDXProvider([]string{srv.addr}, 2*time.Second)

	// OFF: never calls TDX, even on primary error / ErrCircuitOpen.
	offQuotePrimary := &fakeQuoteProvider{
		name:       "tencent_quote",
		quotesErr:  errors.New("primary down"),
		indicesErr: ErrCircuitOpen,
	}
	offQuotes := NewFailoverQuoteProvider(offQuotePrimary, tdx, FailoverOff)
	if _, err := offQuotes.FetchQuotes(ctx, []string{"000001"}); err == nil {
		t.Fatal("off mode must surface primary quote error")
	}
	if _, err := offQuotes.FetchIndices(ctx); !errors.Is(err, ErrCircuitOpen) {
		t.Fatalf("off mode must surface primary ErrCircuitOpen, got %v", err)
	}
	if srv.QuoteRequests() != 0 {
		t.Fatalf("off mode must never call TDX, quote requests=%d", srv.QuoteRequests())
	}

	offHubPrimary := &fakeHubProvider{name: "eastmoney_hub", ticksErr: ErrCircuitOpen}
	offHub := NewFailoverHubProvider(offHubPrimary, tdx, FailoverOff)
	if _, err := offHub.FetchStockTicks(ctx, "000001", "2026-12-21", 10, 500000); !errors.Is(err, ErrCircuitOpen) {
		t.Fatalf("off hub must surface primary ErrCircuitOpen, got %v", err)
	}
	if srv.TickRequests() != 0 {
		t.Fatalf("off mode must never call TDX ticks, tick requests=%d", srv.TickRequests())
	}
	if offHubPrimary.TickCalls() != 1 {
		t.Fatalf("off hub primary calls = %d, want 1", offHubPrimary.TickCalls())
	}

	// TDX_ONLY: bypasses primary completely for quotes, indices, and ticks.
	onlyQuotePrimary := &fakeQuoteProvider{
		name:       "tencent_quote",
		quotesErr:  errors.New("must not be called"),
		indicesErr: errors.New("must not be called"),
	}
	tdxOnlyQuotes := NewFailoverQuoteProvider(onlyQuotePrimary, tdx, FailoverTDXOnly)
	quotes, err := tdxOnlyQuotes.FetchQuotes(ctx, []string{"000001"})
	if err != nil || len(quotes) != 1 || quotes[0].Price != 12.19 {
		t.Fatalf("tdx_only quotes: err=%v quotes=%+v", err, quotes)
	}
	indices, err := tdxOnlyQuotes.FetchIndices(ctx)
	if err != nil || len(indices) != 5 {
		t.Fatalf("tdx_only indices: err=%v indices=%+v", err, indices)
	}
	if onlyQuotePrimary.QuoteCalls() != 0 || onlyQuotePrimary.IndexCalls() != 0 {
		t.Fatalf("tdx_only called primary: quote=%d index=%d", onlyQuotePrimary.QuoteCalls(), onlyQuotePrimary.IndexCalls())
	}

	onlyHubPrimary := &fakeHubProvider{name: "eastmoney_hub", ticksErr: errors.New("must not be called")}
	tdxOnlyHub := NewFailoverHubProvider(onlyHubPrimary, tdx, FailoverTDXOnly)
	ticks, err := tdxOnlyHub.FetchStockTicks(ctx, "000001", "2026-12-21", 10, 500000)
	if err != nil || len(ticks) != 4 {
		t.Fatalf("tdx_only ticks: err=%v ticks=%+v", err, ticks)
	}
	if onlyHubPrimary.TickCalls() != 0 {
		t.Fatalf("tdx_only called primary ticks: %d", onlyHubPrimary.TickCalls())
	}

	// AUTO both sources fail: explicit error, never fabricated empty success.
	deadLn, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	deadAddr := deadLn.Addr().String()
	_ = deadLn.Close()
	deadTDX := NewTDXProvider([]string{deadAddr}, 200*time.Millisecond)

	bothPrimary := &fakeQuoteProvider{name: "tencent_quote", quotesErr: errors.New("primary quote failed")}
	bothQuote := NewFailoverQuoteProvider(bothPrimary, deadTDX, FailoverAuto)
	quotes, err = bothQuote.FetchQuotes(ctx, []string{"000001"})
	if err == nil || quotes != nil {
		t.Fatalf("both quote sources failed: expected nil,err got quotes=%+v err=%v", quotes, err)
	}
	if !strings.Contains(err.Error(), "tencent_quote") || !strings.Contains(err.Error(), "tdx_tcp") {
		t.Fatalf("combined quote error missing provider names: %v", err)
	}

	bothHubPrimary := &fakeHubProvider{name: "eastmoney_hub", ticksErr: ErrCircuitOpen}
	bothHub := NewFailoverHubProvider(bothHubPrimary, deadTDX, FailoverAuto)
	ticks, err = bothHub.FetchStockTicks(ctx, "000001", "2026-12-21", 10, 500000)
	if err == nil || ticks != nil {
		t.Fatalf("both tick sources failed: expected nil,err got ticks=%+v err=%v", ticks, err)
	}
	if !strings.Contains(err.Error(), "eastmoney_hub") || !strings.Contains(err.Error(), "tdx_tcp") {
		t.Fatalf("combined tick error missing provider names: %v", err)
	}
}
