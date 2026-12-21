package engine

import (
	"context"
	"log/slog"
	"time"

	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

// RestoreUniverseCache loads the persisted full-market stock universe into HotStore on startup.
func (c *Collector) RestoreUniverseCache(ctx context.Context) (int, error) {
	if c.cold == nil {
		return 0, nil
	}
	started := time.Now()
	records, err := c.cold.LoadUniverse(ctx)
	if err != nil {
		return 0, err
	}
	if len(records) == 0 {
		slog.Info("universe cache restore", "count", 0, "elapsed_ms", time.Since(started).Milliseconds())
		return 0, nil
	}
	stocks := make([]provider.UniverseStock, 0, len(records))
	for _, rec := range records {
		stock := provider.UniverseStock{
			Code:   rec.Code,
			Market: rec.Market,
			Name:   rec.Name,
		}
		if rec.MainNetInflow != nil {
			stock.MainNetInflow = *rec.MainNetInflow
			stock.MainNetInflowKnown = true
		}
		if rec.SuperLargeInflow != nil {
			stock.SuperLargeInflow = *rec.SuperLargeInflow
			stock.SuperLargeInflowKnown = true
		}
		stocks = append(stocks, stock)
	}
	c.hot.SetUniverse(stocks)
	slog.Info("universe cache restored", "count", len(stocks), "elapsed_ms", time.Since(started).Milliseconds())
	return len(stocks), nil
}

// PersistUniverseCache saves the full-market stock universe plus optional money-flow metadata.
func (c *Collector) PersistUniverseCache(ctx context.Context, stocks []provider.UniverseStock) error {
	if c.cold == nil {
		return nil
	}
	updatedAt := c.now().UTC().Format(time.RFC3339)
	records := make([]store.UniverseRecord, 0, len(stocks))
	for _, stock := range stocks {
		rec := store.UniverseRecord{
			Code:      stock.Code,
			Market:    stock.Market,
			Name:      stock.Name,
			UpdatedAt: updatedAt,
		}
		if stock.MainNetInflowKnown {
			v := stock.MainNetInflow
			rec.MainNetInflow = &v
		}
		if stock.SuperLargeInflowKnown {
			v := stock.SuperLargeInflow
			rec.SuperLargeInflow = &v
		}
		records = append(records, rec)
	}
	return c.cold.SaveUniverse(ctx, records)
}
