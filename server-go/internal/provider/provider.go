package provider

import (
	"context"
	"errors"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

// ErrCircuitOpen is returned when a provider is temporarily paused due to consecutive errors.
var ErrCircuitOpen = errors.New("provider circuit breaker open")

// QuoteProvider fetches real-time L1 + 5-level quotes and major indices.
// Designed as a clean interface so TDX TCP / miniQMT / paid L2 plugins can drop in.
type QuoteProvider interface {
	Name() string
	Health() model.ProviderHealth
	FetchQuotes(ctx context.Context, codes []string) ([]model.StockQuote, error)
	FetchIndices(ctx context.Context) ([]model.IndexQuote, error)
}

// UniverseStock is retained as a type alias for callers in the provider package.
// The value struct itself lives in model so persistence stays provider-independent.
type UniverseStock = model.UniverseStock

// HubDataProvider fetches market universe, sectors, pools, intraday alerts, and focus ticks.
type HubDataProvider interface {
	Name() string
	Health() model.ProviderHealth
	FetchUniverse(ctx context.Context) ([]UniverseStock, error)
	FetchSectors(ctx context.Context, kind model.SectorKind) ([]model.SectorInfo, error)
	FetchSectorConstituents(ctx context.Context, sectorCode string) ([]string, error)
	FetchLimitPool(ctx context.Context, tradeDate string, poolType model.PoolType) ([]model.LimitPoolItem, error)
	FetchIntradayAlerts(ctx context.Context, limit int) ([]model.AlertEvent, error)
	FetchStockTicks(ctx context.Context, code string, tradeDate string, limit int, largeThreshold float64) ([]model.FocusTick, error)
}

// ChartDataProvider is the optional capability for intraday minute charts and daily K-lines.
// Implementations may be primary (Tencent) or backup (TDX TCP).
type ChartDataProvider interface {
	FetchMinute(ctx context.Context, code string) (points []model.MinutePoint, preClose float64, tradeDate string, source string, err error)
	FetchDailyKline(ctx context.Context, code string, days int, adjust string) (bars []model.KlineBar, source string, err error)
}

// CircuitBreaker tracks provider health and backs off when upstream rate-limits or fails.
type CircuitBreaker struct {
	mu               sync.Mutex
	name             string
	failureThreshold int
	cooldown         time.Duration
	openUntil        time.Time
	health           model.ProviderHealth
}

// NewCircuitBreaker constructs a health tracker + breaker for one upstream source.
func NewCircuitBreaker(name string, failureThreshold int, cooldown time.Duration) *CircuitBreaker {
	if failureThreshold <= 0 {
		failureThreshold = 3
	}
	if cooldown <= 0 {
		cooldown = 60 * time.Second
	}
	return &CircuitBreaker{
		name:             name,
		failureThreshold: failureThreshold,
		cooldown:         cooldown,
		health: model.ProviderHealth{
			Name:   name,
			Status: "idle",
		},
	}
}

// Allow checks whether requests may proceed.
func (cb *CircuitBreaker) Allow() error {
	cb.mu.Lock()
	defer cb.mu.Unlock()
	if !cb.openUntil.IsZero() && time.Now().Before(cb.openUntil) {
		cb.health.Status = "circuit_open"
		return ErrCircuitOpen
	}
	return nil
}

// RecordSuccess marks a successful call and resets error counters.
func (cb *CircuitBreaker) RecordSuccess(latency time.Duration) {
	cb.mu.Lock()
	defer cb.mu.Unlock()
	cb.openUntil = time.Time{}
	cb.health.Status = "ok"
	cb.health.ConsecutiveErrs = 0
	cb.health.LastError = ""
	cb.health.LastSuccessAt = time.Now()
	cb.health.LastLatencyMs = latency.Milliseconds()
}

// RecordFailure records an error and trips the breaker if threshold is reached.
func (cb *CircuitBreaker) RecordFailure(err error, latency time.Duration) {
	cb.mu.Lock()
	defer cb.mu.Unlock()
	cb.health.ConsecutiveErrs++
	cb.health.LastErrorAt = time.Now()
	cb.health.LastLatencyMs = latency.Milliseconds()
	if err != nil {
		cb.health.LastError = err.Error()
	}
	if cb.health.ConsecutiveErrs >= cb.failureThreshold {
		cb.openUntil = time.Now().Add(cb.cooldown)
		cb.health.Status = "circuit_open"
	} else {
		cb.health.Status = "degraded"
	}
}

// Health returns a snapshot of provider health.
func (cb *CircuitBreaker) Health() model.ProviderHealth {
	cb.mu.Lock()
	defer cb.mu.Unlock()
	h := cb.health
	if !cb.openUntil.IsZero() && time.Now().After(cb.openUntil) && h.Status == "circuit_open" {
		h.Status = "degraded"
	}
	return h
}
