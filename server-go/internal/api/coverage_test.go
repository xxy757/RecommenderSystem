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

type coverageCountingQuoteProvider struct {
	quotesCalls  int
	indicesCalls int
}

func (p *coverageCountingQuoteProvider) Name() string { return "coverage-quote" }
func (p *coverageCountingQuoteProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: p.Name(), Status: "ok"}
}
func (p *coverageCountingQuoteProvider) FetchQuotes(context.Context, []string) ([]model.StockQuote, error) {
	p.quotesCalls++
	return nil, nil
}
func (p *coverageCountingQuoteProvider) FetchIndices(context.Context) ([]model.IndexQuote, error) {
	p.indicesCalls++
	return nil, nil
}

type coverageCountingHubProvider struct {
	universeCalls    int
	sectorsCalls     int
	constituentCalls int
	poolCalls        int
	alertsCalls      int
	tickCalls        int
}

func (p *coverageCountingHubProvider) Name() string { return "coverage-hub" }
func (p *coverageCountingHubProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: p.Name(), Status: "ok"}
}
func (p *coverageCountingHubProvider) FetchUniverse(context.Context) ([]provider.UniverseStock, error) {
	p.universeCalls++
	return nil, nil
}
func (p *coverageCountingHubProvider) FetchSectors(context.Context, model.SectorKind) ([]model.SectorInfo, error) {
	p.sectorsCalls++
	return nil, nil
}
func (p *coverageCountingHubProvider) FetchSectorConstituents(context.Context, string) ([]string, error) {
	p.constituentCalls++
	return nil, nil
}
func (p *coverageCountingHubProvider) FetchLimitPool(context.Context, string, model.PoolType) ([]model.LimitPoolItem, error) {
	p.poolCalls++
	return nil, nil
}
func (p *coverageCountingHubProvider) FetchIntradayAlerts(context.Context, int) ([]model.AlertEvent, error) {
	p.alertsCalls++
	return nil, nil
}
func (p *coverageCountingHubProvider) FetchStockTicks(context.Context, string, string, int, float64) ([]model.FocusTick, error) {
	p.tickCalls++
	return nil, nil
}

func (p *coverageCountingHubProvider) total() int {
	return p.universeCalls + p.sectorsCalls + p.constituentCalls + p.poolCalls + p.alertsCalls + p.tickCalls
}

func TestSystemCoverageReadOnlyWithCollector(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "coverage_test.db")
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

	cal := calendar.New("")
	day := "2026-12-08"
	hot := store.NewHotStore(day, 10)
	quotes := &coverageCountingQuoteProvider{}
	hub := &coverageCountingHubProvider{}
	collector := engine.NewCollector(quotes, hub, hot, cold, cal, nil, 0)
	collector.Coverage.RecordL1Poll(2, 2, nil, 2*time.Millisecond)
	collector.Coverage.RecordL3QuotePoll([]string{"000001", "000002"}, []string{"000001"}, nil, time.Millisecond)
	collector.Coverage.RecordL3TickFetch("000001", 4, nil)
	collector.Coverage.RecordArchive(day, 2, 1, 10*time.Millisecond, nil)

	cfg := config.Config{APIToken: "coverage-token", AllowedOrigins: []string{"tauri://localhost"}}
	wsHub := NewWSHub(cfg.AllowedOrigins)
	handler := NewHandler(cfg, cal, hot, cold, collector, quotes, hub, nil, wsHub)
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)

	var beforeVersion int
	if err := db.QueryRow(`PRAGMA data_version`).Scan(&beforeVersion); err != nil {
		t.Fatalf("read data_version before: %v", err)
	}

	req, _ := http.NewRequest(http.MethodGet, srv.URL+"/api/v1/system/coverage", nil)
	req.Header.Set("Authorization", "Bearer coverage-token")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET coverage: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("coverage status = %d", resp.StatusCode)
	}
	var report model.CoverageReport
	if err := json.NewDecoder(resp.Body).Decode(&report); err != nil {
		t.Fatalf("decode coverage: %v", err)
	}
	if report.TradeDate != day || report.ActiveFocusCount != 2 {
		t.Fatalf("unexpected coverage identity: %+v", report)
	}
	if report.L1PollAttempts != 1 || report.L1PollSuccessRate != 100 || report.L3PollAttempts != 1 {
		t.Fatalf("unexpected poll stats: %+v", report)
	}
	if report.QuoteExpectedSamples != 2 || report.QuoteObservedSamples != 1 || report.QuoteCoveragePct != 50 {
		t.Fatalf("unexpected quote coverage: %+v", report)
	}
	if report.QuoteTarget.Metric != "l3_5level_quote_coverage" || report.QuoteTarget.TargetPct != 99.0 || !report.QuoteTarget.Provisional {
		t.Fatalf("unexpected quote target: %+v", report.QuoteTarget)
	}
	if report.TickCompletenessStatus != "unverified_no_ground_truth" || report.TickAttempts != 1 || report.TickRowsSaved != 4 {
		t.Fatalf("unexpected tick telemetry: %+v", report)
	}
	if report.Archive.Runs != 1 || report.Archive.LastFocusCount != 2 || report.TotalGapStocks != 1 || len(report.TopGaps) != 1 {
		t.Fatalf("unexpected archive/gaps: %+v", report)
	}
	if report.TopGaps[0].Code != "000002" || report.TopGaps[0].MissingReason != "quote_missing" {
		t.Fatalf("unexpected top gap: %+v", report.TopGaps[0])
	}

	if quotes.quotesCalls != 0 || quotes.indicesCalls != 0 || hub.total() != 0 {
		t.Fatalf("coverage endpoint called upstream providers: quotes=%+v hub=%+v", quotes, hub)
	}
	var afterVersion int
	if err := db.QueryRow(`PRAGMA data_version`).Scan(&afterVersion); err != nil {
		t.Fatalf("read data_version after: %v", err)
	}
	if afterVersion != beforeVersion {
		t.Fatalf("coverage endpoint wrote to sqlite: data_version %d -> %d", beforeVersion, afterVersion)
	}
}

func TestSystemCoverageWithoutCollectorAndAuth(t *testing.T) {
	srv, hot, _, _ := newTestServer(t, "coverage-token")

	// Unauthenticated request must be rejected.
	resp, err := http.Get(srv.URL + "/api/v1/system/coverage")
	if err != nil {
		t.Fatalf("unauth GET coverage: %v", err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("unauth coverage status = %d, want 401", resp.StatusCode)
	}

	req, _ := http.NewRequest(http.MethodGet, srv.URL+"/api/v1/system/coverage", nil)
	req.Header.Set("Authorization", "Bearer coverage-token")
	resp, err = http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET coverage: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("coverage status = %d", resp.StatusCode)
	}
	var report model.CoverageReport
	if err := json.NewDecoder(resp.Body).Decode(&report); err != nil {
		t.Fatalf("decode coverage: %v", err)
	}
	if report.TradeDate != hot.TradeDate() {
		t.Fatalf("trade date = %q, want %q", report.TradeDate, hot.TradeDate())
	}
	if report.QuoteTarget.Metric != "l3_5level_quote_coverage" || !report.QuoteTarget.Provisional || report.TickCompletenessStatus != "unverified_no_ground_truth" {
		t.Fatalf("empty report defaults wrong: %+v", report)
	}
	if report.TopGaps == nil || len(report.TopGaps) != 0 {
		t.Fatalf("empty report top_gaps must be []: %#v", report.TopGaps)
	}
}
