package engine

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"slices"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

// Broadcaster pushes real-time events to subscribed WebSocket clients.
type Broadcaster interface {
	Broadcast(channel string, payload any)
}

// Collector orchestrates the 3-tier market monitoring pipeline and post-market archival.
type Collector struct {
	quotes              provider.QuoteProvider
	hub                 provider.HubDataProvider
	hot                 *store.HotStore
	cold                *store.ColdStore
	cal                 *calendar.Calendar
	bus                 Broadcaster
	largeOrderThreshold float64

	Rules         store.FocusRules
	Universe      func(context.Context) ([]provider.UniverseStock, error)
	universeMu    sync.Mutex
	focusCursorMu sync.Mutex
	focusCursor   int
}

// NewCollector wires providers, hot/cold stores, calendar, and optional WS broadcaster.
func NewCollector(
	quotes provider.QuoteProvider,
	hub provider.HubDataProvider,
	hot *store.HotStore,
	cold *store.ColdStore,
	cal *calendar.Calendar,
	bus Broadcaster,
	largeOrderThreshold float64,
) *Collector {
	if largeOrderThreshold <= 0 {
		largeOrderThreshold = 500000
	}
	return &Collector{
		Rules:               store.DefaultRules(),
		Universe:            hub.FetchUniverse,
		quotes:              quotes,
		hub:                 hub,
		hot:                 hot,
		cold:                cold,
		cal:                 cal,
		bus:                 bus,
		largeOrderThreshold: largeOrderThreshold,
	}
}

func (c *Collector) emit(channel string, payload any) {
	if c.bus != nil {
		c.bus.Broadcast(channel, payload)
	}
}

func (c *Collector) StartDay(ctx context.Context, day string) {
	c.hot.ResetForNewDay(day)
	active, err := c.cold.Rolling(ctx, c.cal, day, c.Rules)
	if err != nil {
		slog.Error("restore focus failed", "err", err)
		return
	}
	c.hot.RestoreRolling(day, active)
}

func (c *Collector) touches(ctx context.Context) {
	if err := c.cold.RecordTouches(ctx, c.hot, c.cal, c.Rules.Hold); err != nil {
		slog.Error("save focus trigger", "err", err)
	}
}

// RefreshUniverse loads the full A-share stock list and money-flow metadata into HotStore.
func (c *Collector) RefreshUniverse(ctx context.Context) error {
	if !c.universeMu.TryLock() {
		return fmt.Errorf("universe refresh already running")
	}
	defer c.universeMu.Unlock()
	stocks, err := c.Universe(ctx)
	if err != nil {
		slog.Warn("refresh universe failed", "err", err)
		return err
	}
	if len(stocks) > 0 {
		c.hot.SetUniverse(stocks)
		slog.Info("universe refreshed", "count", len(stocks))
	}
	return nil
}

// RefreshL1 fetches major indices + full-market L1/5-level quotes via Tencent batch provider,
// runs Delta large-order / seal / unseal detection, and broadcasts overview + alerts.
func (c *Collector) RefreshL1(ctx context.Context) error {
	if indices, err := c.quotes.FetchIndices(ctx); err == nil && len(indices) > 0 {
		c.hot.SetIndices(indices)
	} else if err != nil {
		slog.Warn("fetch indices failed", "err", err)
	}

	codes := c.hot.UniverseCodes()
	if len(codes) == 0 {
		if err := c.RefreshUniverse(ctx); err != nil {
			return err
		}
		codes = c.hot.UniverseCodes()
	}
	if len(codes) == 0 {
		return nil
	}

	quotes, err := c.quotes.FetchQuotes(ctx, codes)
	if err != nil {
		slog.Warn("refresh L1 quotes failed", "err", err)
		return err
	}
	day := c.hot.TradeDate()
	quotes = slices.DeleteFunc(quotes, func(q model.StockQuote) bool { return !store.QuoteOn(q, day) })
	deltaAlerts := c.hot.UpdateQuotes(quotes, c.largeOrderThreshold*6)
	c.touches(ctx)
	ov := c.hot.Overview()
	c.emit("market_overview", ov)
	if len(deltaAlerts) > 0 {
		c.emit("alerts", deltaAlerts)
	}
	return nil
}

// RefreshL2 fetches industry & concept sectors, all 4 authoritative pools (limit-up, broken,
// limit-down, prev-limit-up), and EastMoney intraday alert stream, then records 1m sentiment.
func (c *Collector) RefreshL2(ctx context.Context, tradeDate string) {
	pools := []model.PoolType{
		model.PoolLimitUp,
		model.PoolBroken,
		model.PoolLimitDown,
		model.PoolPrevLimitUp,
	}
	for _, pt := range pools {
		items, err := c.hub.FetchLimitPool(ctx, tradeDate, pt)
		if err != nil {
			slog.Warn("fetch pool failed", "pool", pt, "err", err)
			continue
		}
		if len(items) > 0 && tradeDate == c.hot.TradeDate() {
			c.hot.SetPool(pt, items)
		}
	}

	c.touches(ctx)
	if ind, err := c.hub.FetchSectors(ctx, model.SectorIndustry); err == nil && len(ind) > 0 {
		c.hot.SetSectors(model.SectorIndustry, ind)
		c.emit("sectors_industry", ind[:min(30, len(ind))])
	} else if err != nil {
		slog.Warn("fetch industry sectors failed", "err", err)
	}

	if con, err := c.hub.FetchSectors(ctx, model.SectorConcept); err == nil && len(con) > 0 {
		c.hot.SetSectors(model.SectorConcept, con)
		c.emit("sectors_concept", con[:min(30, len(con))])
	} else if err != nil {
		slog.Warn("fetch concept sectors failed", "err", err)
	}

	if alerts, err := c.hub.FetchIntradayAlerts(ctx, 40); err == nil && len(alerts) > 0 {
		if added := c.hot.AppendAlerts(alerts); len(added) > 0 {
			c.emit("alerts", added)
		}
	} else if err != nil {
		slog.Warn("fetch intraday alerts failed", "err", err)
	}

	// Record minute-level sentiment curve in both hot RingBuffer and cold SQLite table.
	nowLabel := time.Now().In(calendar.ShanghaiLoc).Format("15:04")
	pt := c.hot.RecordSentimentMinute(nowLabel)
	if err := c.cold.UpsertIntradaySentiment(ctx, pt); err != nil {
		slog.Warn("persist 1m sentiment failed", "err", err)
	}
	c.emit("sentiment", pt)
}

// RefreshL3Focus updates high-frequency 5-level quotes for the entire L3 focus pool
// and round-robins intraday tick fetches in small slices to stay friendly to upstream rate limits.
func (c *Collector) RefreshL3Focus(ctx context.Context, tradeDate string) {
	codes := c.hot.FocusCodes()
	if len(codes) == 0 {
		return
	}

	// Collect the five-level book for all active members.
	quotes, err := c.quotes.FetchQuotes(ctx, codes)
	if err != nil {
		slog.Warn("refresh L3 quotes failed", "err", err)
		return
	}
	if tradeDate != c.hot.TradeDate() {
		return
	}
	quotes = slices.DeleteFunc(quotes, func(q model.StockQuote) bool { return !store.QuoteOn(q, tradeDate) })
	if err := c.cold.AppendBooks(tradeDate, quotes); err != nil {
		slog.Error("save focus books", "err", err)
	}

	for _, q := range quotes {
		qCopy := q
		c.hot.UpdateFocusStockData(q.Code, &qCopy, nil)
	}

	c.touches(ctx)
	// 2. Round-robin intraday tick-by-tick large-order monitoring for 6 focus stocks per cycle.
	const ticksPerCycle = 6
	c.focusCursorMu.Lock()
	start := c.focusCursor
	if start >= len(codes) {
		start = 0
	}
	end := start + ticksPerCycle
	if end > len(codes) {
		end = len(codes)
	}
	slice := codes[start:end]
	c.focusCursor = end % len(codes)
	c.focusCursorMu.Unlock()

	for _, code := range slice {
		ticks, err := c.hub.FetchStockTicks(ctx, code, tradeDate, 300, c.largeOrderThreshold)
		if err != nil {
			slog.Debug("fetch focus ticks skipped", "code", code, "err", err)
			continue
		}
		if tradeDate != c.hot.TradeDate() {
			return
		}
		if err := c.cold.SaveFocusTicks(ctx, ticks); err != nil {
			slog.Warn("persist ticks", "err", err)
		}
		state := c.hot.UpdateFocusStockData(code, nil, ticks)
		c.emit("focus:"+code, state)
	}
}

// FetchFocusOnDemand immediately loads fresh 5-level quote + full intraday ticks for any stock clicked by the user.
func (c *Collector) FetchFocusOnDemand(ctx context.Context, code, tradeDate string) (*model.FocusStockState, error) {
	var qPtr *model.StockQuote
	if qs, err := c.quotes.FetchQuotes(ctx, []string{code}); err == nil && len(qs) > 0 {
		qCopy := qs[0]
		qPtr = &qCopy
	}
	ticks, err := c.hub.FetchStockTicks(ctx, code, tradeDate, 1000, c.largeOrderThreshold)
	if err != nil && qPtr == nil {
		return nil, err
	}
	state := c.hot.UpdateFocusStockData(code, qPtr, ticks)
	return state, nil
}

// ArchivePostMarket performs the complete post-market cold archive for tradeDate:
// indices, accurate daily sentiment, industry & concept sectors, all 4 pools,
// sector mappings and available ticks for active focus members.
func (c *Collector) ArchivePostMarket(ctx context.Context, tradeDate string) error {
	if tradeDate != c.hot.TradeDate() {
		return fmt.Errorf("live archive requires active trading date")
	}
	slog.Info("starting post-market archive", "trade_date", tradeDate)

	marketErr := c.RefreshL1(ctx)
	c.RefreshL2(ctx, tradeDate)
	closeErr := c.cold.SaveCloses(ctx, c.hot, tradeDate)
	if closeErr == nil {
		c.StartDay(ctx, tradeDate)
	}
	ov := c.hot.Overview()
	ov.TradeDate = tradeDate

	if err := c.cold.UpsertIndicesDaily(ctx, tradeDate, ov.Indices); err != nil {
		slog.Warn("archive indices failed", "err", err)
	}
	if err := c.cold.UpsertSentimentDaily(ctx, ov); err != nil {
		slog.Warn("archive sentiment failed", "err", err)
	}

	industries := c.hot.Sectors(model.SectorIndustry, 0)
	if err := c.cold.UpsertSectorsDaily(ctx, tradeDate, industries); err != nil {
		slog.Warn("archive industry sectors failed", "err", err)
	}
	concepts := c.hot.Sectors(model.SectorConcept, 0)
	if err := c.cold.UpsertSectorsDaily(ctx, tradeDate, concepts); err != nil {
		slog.Warn("archive concept sectors failed", "err", err)
	}

	for _, pt := range []model.PoolType{
		model.PoolLimitUp,
		model.PoolBroken,
		model.PoolLimitDown,
		model.PoolPrevLimitUp,
	} {
		items := c.hot.Pool(pt)
		if err := c.cold.ReplaceLimitPool(ctx, tradeDate, pt, items); err != nil {
			slog.Warn("archive pool failed", "pool", pt, "err", err)
		}
	}

	// Archive 1:N constituents for top 15 leading concept & industry boards (rate-limited gracefully).
	archiveTopConstituents := func(list []model.SectorInfo, limit int) {
		for i := 0; i < len(list) && i < limit; i++ {
			sec := list[i]
			codes, err := c.hub.FetchSectorConstituents(ctx, sec.Code)
			if err != nil {
				slog.Debug("archive sector constituents skipped", "sector", sec.Code, "err", err)
				continue
			}
			_ = c.cold.UpsertStockSectorMappings(ctx, sec.Code, sec.Name, sec.Kind, codes)
		}
	}
	archiveTopConstituents(concepts, 15)
	archiveTopConstituents(industries, 10)

	// Archive available intraday ticks + seal trajectories for L3 focus pool.
	focusCodes := c.hot.FocusCodes()
	archivedTicks := 0
	missing := 0
	for _, code := range focusCodes {
		if ctx.Err() != nil {
			break
		}
		ticks, err := c.hub.FetchStockTicks(ctx, code, tradeDate, 5000, c.largeOrderThreshold)
		if err != nil {
			missing++
			slog.Debug("archive focus ticks skipped", "code", code, "err", err)
		}
		if err == nil && len(ticks) == 0 {
			missing++
		}
		if len(ticks) > 0 {
			if err := c.cold.SaveFocusTicks(ctx, ticks); err == nil {
				archivedTicks += len(ticks)
			} else {
				missing++
			}
		}
		if fs, ok := c.hot.FocusDetail(code); ok && len(fs.SealHistory) > 0 {
			_ = c.cold.SaveFocusSealHistory(ctx, tradeDate, code, fs.SealHistory)
		}
	}

	slog.Info("post-market archive finished",
		"trade_date", tradeDate,
		"focus_stocks", len(focusCodes),
		"archived_ticks", archivedTicks, "missing", missing,
	)
	if closeErr != nil || marketErr != nil {
		return errors.Join(marketErr, closeErr)
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if missing > 0 {
		return fmt.Errorf("missing focus ticks for %d stocks", missing)
	}
	return nil
}

// ProviderHealths returns live health summaries for all upstream data providers.
func (c *Collector) ProviderHealths() []model.ProviderHealth {
	health := []model.ProviderHealth{c.quotes.Health(), c.hub.Health()}
	if em, ok := c.hub.(*provider.EastMoneyProvider); ok {
		health = append(health, em.DetailHealths()...)
	}
	return health
}
