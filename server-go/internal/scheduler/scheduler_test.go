package scheduler

import (
	"context"
	"fmt"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

type startupMarket struct {
	mu            sync.Mutex
	universeCalls int
	quotesCalls   int
	quoted        chan struct{}
	once          sync.Once
}

func newStartupMarket() *startupMarket {
	return &startupMarket{quoted: make(chan struct{})}
}

func (m *startupMarket) Name() string { return "startup_market" }
func (m *startupMarket) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: m.Name(), Status: "ok"}
}
func (m *startupMarket) FetchUniverse(context.Context) ([]provider.UniverseStock, error) {
	m.mu.Lock()
	m.universeCalls++
	m.mu.Unlock()
	return nil, nil
}
func (m *startupMarket) FetchSectors(context.Context, model.SectorKind) ([]model.SectorInfo, error) {
	return nil, nil
}
func (m *startupMarket) FetchSectorConstituents(context.Context, string) ([]string, error) {
	return nil, nil
}
func (m *startupMarket) FetchLimitPool(context.Context, string, model.PoolType) ([]model.LimitPoolItem, error) {
	return nil, nil
}
func (m *startupMarket) FetchIntradayAlerts(context.Context, int) ([]model.AlertEvent, error) {
	return nil, nil
}
func (m *startupMarket) FetchStockTicks(context.Context, string, string, int, float64) ([]model.FocusTick, error) {
	return nil, nil
}
func (m *startupMarket) FetchIndices(context.Context) ([]model.IndexQuote, error) {
	return nil, nil
}
func (m *startupMarket) FetchQuotes(_ context.Context, codes []string) ([]model.StockQuote, error) {
	m.mu.Lock()
	m.quotesCalls++
	qc := len(codes)
	m.mu.Unlock()
	if qc > 0 {
		m.once.Do(func() { close(m.quoted) })
	}
	return nil, nil
}
func (m *startupMarket) universeCallCount() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.universeCalls
}

func ptr(v float64) *float64 { return &v }

func TestSchedulerRunRestoresUniverseBeforeWarmupWithoutUpstreamUniverseFetch(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "scheduler.db")
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()
	ctx := context.Background()

	records := make([]store.UniverseRecord, 0, 5400)
	for i := 0; i < 5400; i++ {
		rec := store.UniverseRecord{
			Code: fmt.Sprintf("%06d", i+1), Market: "SZ", Name: "股票", UpdatedAt: "2026-12-18T08:00:00Z",
		}
		switch i {
		case 0:
			rec.MainNetInflow = ptr(0)
		case 1:
			rec.SuperLargeInflow = ptr(-3.5)
		}
		records = append(records, rec)
	}
	if err := cold.SaveUniverse(ctx, records); err != nil {
		t.Fatal(err)
	}

	market := newStartupMarket()
	cal := calendar.New("")
	hot := store.NewHotStore("2026-12-18", 10)
	collector := engine.NewCollector(market, market, hot, cold, cal, nil, 0)
	s := New(config.Config{EnableScheduler: false}, cal, hot, cold, collector, nil)

	runCtx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	started := time.Now()
	go func() {
		defer close(done)
		s.Run(runCtx)
	}()

	select {
	case <-market.quoted:
	case <-time.After(3 * time.Second):
		cancel()
		<-done
		t.Fatal("initial L1 warm-up did not start within 3s after restart")
	}
	elapsed := time.Since(started)
	if elapsed >= 3*time.Second {
		t.Fatalf("startup restore + warm-up took %v, expected <3s", elapsed)
	}
	if got := len(hot.UniverseCodes()); got != 5400 {
		cancel()
		<-done
		t.Fatalf("expected 5400 restored universe codes, got %d", got)
	}
	if got := market.universeCallCount(); got != 0 {
		cancel()
		<-done
		t.Fatalf("upstream FetchUniverse was called %d times during startup restore", got)
	}
	cancel()
	<-done
}

func TestRunSafeRecoversPanic(t *testing.T) {
	recovered := false
	func() {
		defer func() {
			if r := recover(); r != nil {
				t.Fatalf("runSafe leaked panic: %v", r)
			}
		}()
		runSafe("unit_test_panic", func() {
			recovered = true
			panic("synthetic scheduler panic")
		})
	}()
	if !recovered {
		t.Fatal("expected inner callback to execute before panicking")
	}
}
