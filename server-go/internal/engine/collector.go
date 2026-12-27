package engine

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"slices"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/indicators"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

// Broadcaster pushes real-time events to subscribed WebSocket clients.
type Broadcaster interface {
	Broadcast(channel string, payload any)
}

// MinuteSource fetches intraday minute bars (typically EastMoney trends2 with iscr=1 call auctions).
type MinuteSource interface {
	FetchMinute(ctx context.Context, code string) (points []model.MinutePoint, preClose float64, tradeDate string, source string, err error)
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

	Rules            store.FocusRules
	Coverage         *store.CoverageTracker
	SentimentVersion string
	SentimentSTScope string
	Now              func() time.Time
	Universe         func(context.Context) ([]provider.UniverseStock, error)
	universeMu       sync.Mutex
	focusCursorMu    sync.Mutex
	focusCursor      int
	live             liveState
	FastTicks        TickSource
	PriorityTicks    TickSource
	SlowTicks        TickSource
	AuctionMinutes   MinuteSource
	Selected         func() []string

	chartMu     sync.Mutex
	minuteCache map[string]minuteCacheEntry
	klineCache  map[string]klineCacheEntry
}

type minuteCacheEntry struct {
	resp      model.IntradayMinuteResp
	fetchedAt time.Time
}

type klineCacheEntry struct {
	resp      model.DailyKlineResp
	fetchedAt time.Time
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
	tradeDate := ""
	if hot != nil {
		tradeDate = hot.TradeDate()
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
		Coverage:            store.NewCoverageTracker(tradeDate),
		minuteCache:         make(map[string]minuteCacheEntry),
		klineCache:          make(map[string]klineCacheEntry),
	}
}

func (c *Collector) now() time.Time {
	if c.Now != nil {
		return c.Now()
	}
	return time.Now()
}

func (c *Collector) emit(channel string, payload any) {
	if c.bus != nil {
		c.bus.Broadcast(channel, payload)
	}
}

func (c *Collector) NotifyInsights(version string) { c.emit("insights_changed", version) }

func (c *Collector) StartDay(ctx context.Context, day string) {
	if c.Coverage != nil && c.Coverage.TradeDate() != day {
		c.Coverage.Reset(day)
	}
	c.hot.ResetForNewDay(day)
	active, err := c.RollingWindows(ctx, day)
	if err != nil {
		slog.Error("restore focus failed", "err", err)
		return
	}
	c.hot.RestoreRolling(day, active)
}

// RollingWindows uses only archived inputs at or before day, including for replay.
func (c *Collector) RollingWindows(ctx context.Context, day string) (map[string]model.FocusWindow, error) {
	signals, bars, adjustments, err := c.cold.LoadRollingInputs(ctx, c.cal, day, c.Rules)
	if err != nil {
		return nil, err
	}
	return indicators.EvaluateRolling(c.cal, day, c.Rules, signals, bars, adjustments)
}

func (c *Collector) sentimentVersion() string {
	if v := strings.TrimSpace(c.SentimentVersion); v != "" {
		return v
	}
	return indicators.DefaultSentimentVersion
}

func (c *Collector) sentimentSTScope() string {
	if s := strings.TrimSpace(c.SentimentSTScope); s != "" {
		return s
	}
	return indicators.STScopeInclude
}

func (c *Collector) overviewInputs() model.OverviewInputs {
	day := c.hot.TradeDate()
	scope := c.sentimentSTScope()
	base := c.hot.OverviewInputs(scope, "")
	raw, err := json.Marshal(base)
	snapshotID := ""
	if err == nil {
		snapshotID = store.MakeSnapshotID("market_overview", day, string(raw))
	}
	return c.hot.OverviewInputs(scope, snapshotID)
}

func (c *Collector) refreshComputedOverview() (model.MarketOverview, model.OverviewInputs) {
	inputs := c.overviewInputs()
	ov := indicators.BuildOverview(inputs, c.sentimentVersion())
	c.hot.SetComputedOverview(ov)
	return ov, inputs
}

func versionedOverviews(inputs model.OverviewInputs) map[string]model.MarketOverview {
	return map[string]model.MarketOverview{
		indicators.VersionSentimentV1: indicators.BuildOverview(inputs, indicators.VersionSentimentV1),
		indicators.VersionSentimentV2: indicators.BuildOverview(inputs, indicators.VersionSentimentV2),
	}
}

func sentimentPointFromOverview(ov model.MarketOverview, timeLabel string) model.SentimentPoint {
	pt := model.SentimentPoint{
		TradeDate:               ov.TradeDate,
		TimeLabel:               timeLabel,
		UpCount:                 ov.UpCount,
		DownCount:               ov.DownCount,
		LimitUpCount:            ov.LimitUpCount,
		LimitDownCount:          ov.LimitDownCount,
		BrokenCount:             ov.BrokenCount,
		BlinkRate:               ov.BlinkRate,
		MaxBoardHeight:          ov.MaxBoardHeight,
		PrevZTAvgPct:            ov.PrevZTAvgPct,
		TotalAmountYi:           ov.TotalAmountYi,
		SentimentScore:          ov.SentimentScore,
		FormulaVersion:          ov.FormulaVersion,
		SentimentStage:          ov.SentimentStage,
		SentimentStageLabel:     ov.SentimentStageLabel,
		SentimentQuality:        ov.SentimentQuality,
		SentimentSTScope:        ov.SentimentSTScope,
		SentimentMissingReasons: append([]string(nil), ov.SentimentMissingReasons...),
		SnapshotID:              ov.SnapshotID,
	}
	if ov.SentimentComponents != nil {
		comp := *ov.SentimentComponents
		pt.SentimentComponents = &comp
	}
	return pt
}

func (c *Collector) persistVersioned1m(ctx context.Context, inputs model.OverviewInputs, timeLabel string) {
	for version, ov := range versionedOverviews(inputs) {
		ov.TradeDate = inputs.TradeDate
		pt := sentimentPointFromOverview(ov, timeLabel)
		if err := c.cold.UpsertVersionedSentiment1m(ctx, pt); err != nil {
			slog.Warn("persist versioned 1m sentiment failed", "version", version, "err", err)
		}
	}
}

func (c *Collector) persistVersionedDaily(ctx context.Context, inputs model.OverviewInputs) {
	for version, ov := range versionedOverviews(inputs) {
		ov.TradeDate = inputs.TradeDate
		if err := c.cold.UpsertVersionedSentimentDaily(ctx, ov); err != nil {
			slog.Warn("persist versioned daily sentiment failed", "version", version, "err", err)
		}
	}
}

func (c *Collector) touches(ctx context.Context) {
	if err := c.cold.RecordTouches(ctx, c.hot, c.cal, c.Rules.Hold); err != nil {
		slog.Error("save focus trigger", "err", err)
	}
}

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
	stocks := make([]model.UniverseStock, 0, len(records))
	for _, rec := range records {
		stock := model.UniverseStock{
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
func (c *Collector) PersistUniverseCache(ctx context.Context, stocks []model.UniverseStock) error {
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
		if err := c.PersistUniverseCache(ctx, stocks); err != nil {
			slog.Warn("persist universe cache failed", "err", err)
		}
		slog.Info("universe refreshed", "count", len(stocks))
	}
	return nil
}

// RefreshL1 fetches major indices + full-market L1/5-level quotes via Tencent batch provider,
// runs Delta large-order / seal / unseal detection, and broadcasts overview + alerts.
func (c *Collector) RefreshL1(ctx context.Context) error {
	started := time.Now()
	if indices, err := c.quotes.FetchIndices(ctx); err == nil && len(indices) > 0 {
		c.hot.SetIndices(indices)
	} else if err != nil {
		slog.Warn("fetch indices failed", "err", err)
	}

	day := c.hot.TradeDate()
	codes := c.hot.UniverseCodes()
	if len(codes) == 0 {
		if err := c.RefreshUniverse(ctx); err != nil {
			c.recordQuoteQuality(day, codes, nil, err, time.Now())
			c.recordL1Coverage(codes, nil, err, started)
			return err
		}
		codes = c.hot.UniverseCodes()
	}
	if len(codes) == 0 {
		err := fmt.Errorf("empty universe for quote request")
		c.recordQuoteQuality(day, codes, nil, err, time.Now())
		c.recordL1Coverage(codes, nil, err, started)
		return nil
	}

	quotes, err := c.quotes.FetchQuotes(ctx, codes)
	if err != nil {
		slog.Warn("refresh L1 quotes failed", "err", err)
		c.recordQuoteQuality(day, codes, nil, err, time.Now())
		c.recordL1Coverage(codes, nil, err, started)
		return err
	}
	quotes = slices.DeleteFunc(quotes, func(q model.StockQuote) bool { return !store.QuoteOn(q, day) })
	c.recordQuoteQuality(day, codes, quotes, nil, time.Now())
	c.recordL1Coverage(codes, quotes, nil, started)
	deltaAlerts := c.hot.UpdateQuotes(quotes, c.largeOrderThreshold*6)
	c.touches(ctx)
	ov, _ := c.refreshComputedOverview()
	c.emit("market_overview", ov)
	if len(deltaAlerts) > 0 {
		for _, ev := range deltaAlerts {
			if c.hot.IsFocus(ev.Code) {
				c.markActive(ev.Code)
			}
		}
		c.emit("alerts", deltaAlerts)
	}
	return nil
}

func (c *Collector) recordL1Coverage(expected []string, quotes []model.StockQuote, reqErr error, started time.Time) {
	if c.Coverage == nil {
		return
	}
	validSet := map[string]bool{}
	if reqErr == nil {
		for _, q := range quotes {
			if q.Price > 0 {
				validSet[q.Code] = true
			}
		}
	}
	seen := map[string]bool{}
	valid := 0
	for _, code := range expected {
		if seen[code] {
			continue
		}
		seen[code] = true
		if validSet[code] {
			valid++
		}
	}
	c.Coverage.RecordL1Poll(len(seen), valid, reqErr, time.Since(started))
}

func (c *Collector) recordQuoteQuality(tradeDate string, expected []string, quotes []model.StockQuote, reqErr error, at time.Time) {
	validSet := map[string]bool{}
	if reqErr == nil {
		for _, q := range quotes {
			if q.Price > 0 {
				validSet[q.Code] = true
			}
		}
	}
	missing := make([]string, 0)
	valid := 0
	seen := map[string]bool{}
	for _, code := range expected {
		if seen[code] {
			continue
		}
		seen[code] = true
		if validSet[code] {
			valid++
		} else {
			missing = append(missing, code)
		}
	}
	sort.Strings(missing)
	quality := "failed"
	if reqErr == nil && len(seen) > 0 && len(missing) == 0 {
		quality = "complete"
	} else if reqErr == nil && valid > 0 {
		quality = "partial"
	}
	c.hot.SetQuoteQuality(model.QuoteQuality{
		TradeDate: tradeDate, RequestedAt: at, Expected: len(seen), Valid: valid, Missing: missing, Quality: quality,
	})
}

func isSixDigitCode(code string) bool {
	if len(code) != 6 {
		return false
	}
	for _, r := range code {
		if r < '0' || r > '9' {
			return false
		}
	}
	return true
}

func poolIsFinal(tradeDate string, now time.Time) bool {
	lt := now.In(calendar.ShanghaiLoc)
	today := lt.Format("2006-01-02")
	if tradeDate < today {
		return true
	}
	if tradeDate > today {
		return false
	}
	return lt.Hour()*100+lt.Minute() >= 1500
}

func poolSnapshotPayload(items []model.LimitPoolItem, isFinal bool) (string, []string, error) {
	codes := make([]string, 0, len(items))
	seen := map[string]bool{}
	cp := append([]model.LimitPoolItem(nil), items...)
	for _, it := range cp {
		if !isSixDigitCode(it.Code) {
			return "", nil, fmt.Errorf("invalid pool code %q", it.Code)
		}
		if seen[it.Code] {
			continue
		}
		seen[it.Code] = true
		codes = append(codes, it.Code)
	}
	sort.Strings(codes)
	sort.Slice(cp, func(i, j int) bool { return cp[i].Code < cp[j].Code })
	payload, err := json.Marshal(map[string]any{"codes": codes, "items": cp, "is_final": isFinal})
	if err != nil {
		return "", nil, err
	}
	return string(payload), codes, nil
}

func (c *Collector) publishCompleteSnapshot(ctx context.Context, dataset, tradeDate, payload string, at time.Time, source string) error {
	if c.cold == nil {
		return nil
	}
	if source == "" {
		source = "unknown"
	}
	id := store.MakeSnapshotID(dataset, tradeDate, payload)
	err := c.cold.PublishSnapshot(ctx, store.Snapshot{
		Dataset: dataset, TradeDate: tradeDate, SnapshotID: id, Source: source,
		AvailableAt: at.Format(time.RFC3339Nano), Quality: "complete", PayloadJSON: payload,
	})
	if err != nil {
		return err
	}
	_, stale, err := c.cold.SnapshotStatus(ctx, dataset, tradeDate)
	if err == nil && stale {
		// Recovery of the same content after a later failed observation needs a fresh revision.
		return c.cold.PublishSnapshot(ctx, store.Snapshot{
			Dataset: dataset, TradeDate: tradeDate, SnapshotID: fmt.Sprintf("%s-r%d", id, at.UnixNano()), Source: source,
			AvailableAt: at.Format(time.RFC3339Nano), Quality: "complete", PayloadJSON: payload,
		})
	}
	return nil
}

func (c *Collector) publishFailedSnapshot(ctx context.Context, dataset, tradeDate string, at time.Time, source string, payload any) {
	if c.cold == nil {
		return
	}
	if source == "" {
		source = "unknown"
	}
	raw, _ := json.Marshal(payload)
	id := fmt.Sprintf("%s-%s-failed-%d", dataset, tradeDate, at.UnixNano())
	if err := c.cold.PublishSnapshot(ctx, store.Snapshot{
		Dataset: dataset, TradeDate: tradeDate, SnapshotID: id, Source: source,
		AvailableAt: at.Format(time.RFC3339Nano), Quality: "failed", PayloadJSON: string(raw),
	}); err != nil {
		slog.Warn("publish failed snapshot", "dataset", dataset, "err", err)
	}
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
	source := c.hub.Name()
	for _, pt := range pools {
		now := c.now()
		isFinal := poolIsFinal(tradeDate, now)
		items, err := c.hub.FetchLimitPool(ctx, tradeDate, pt)
		if err != nil {
			slog.Warn("fetch pool failed", "pool", pt, "err", err)
			if tradeDate == c.hot.TradeDate() {
				c.hot.MarkPoolFailure(pt, now, source)
			}
			c.publishFailedSnapshot(ctx, string(pt), tradeDate, now, source, map[string]any{"codes": []string{}, "is_final": isFinal, "error": err.Error()})
			continue
		}
		payload, codes, verr := poolSnapshotPayload(items, isFinal)
		if verr != nil {
			slog.Warn("invalid pool payload", "pool", pt, "err", verr)
			if tradeDate == c.hot.TradeDate() {
				c.hot.MarkPoolFailure(pt, now, source)
			}
			c.publishFailedSnapshot(ctx, string(pt), tradeDate, now, source, map[string]any{"codes": codes, "is_final": isFinal, "error": verr.Error()})
			continue
		}
		if err := c.publishCompleteSnapshot(ctx, string(pt), tradeDate, payload, now, source); err != nil {
			slog.Warn("publish pool snapshot failed", "pool", pt, "err", err)
		}
		if tradeDate == c.hot.TradeDate() {
			c.hot.SetPoolResult(pt, items, "complete", now, source)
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

	// Record minute-level sentiment curve in hot RingBuffer, legacy cold table, and versioned indicator tables.
	_, inputs := c.refreshComputedOverview()
	nowLabel := time.Now().In(calendar.ShanghaiLoc).Format("15:04")
	pt := c.hot.RecordSentimentMinute(nowLabel)
	if err := c.cold.UpsertIntradaySentiment(ctx, pt); err != nil {
		slog.Warn("persist 1m sentiment failed", "err", err)
	}
	c.persistVersioned1m(ctx, inputs, nowLabel)
	c.emit("sentiment", pt)
}

// RefreshL3Focus preserves the bounded one-shot refresh used by manual jobs.
func (c *Collector) RefreshL3Focus(ctx context.Context, tradeDate string) {
	if !c.refreshBooks(ctx, tradeDate, true) {
		return
	}
	codes := c.hot.FocusCodes()
	if len(codes) == 0 {
		return
	}
	c.focusCursorMu.Lock()
	if c.focusCursor >= len(codes) {
		c.focusCursor = 0
	}
	end := min(c.focusCursor+6, len(codes))
	batch := codes[c.focusCursor:end]
	c.focusCursor = end % len(codes)
	c.focusCursorMu.Unlock()
	c.collectTicks(ctx, tradeDate, c.hub, batch)
}

func (c *Collector) RefreshFocusBooks(ctx context.Context, tradeDate string) {
	c.refreshBooks(ctx, tradeDate, false)
}

func (c *Collector) refreshBooks(ctx context.Context, tradeDate string, manual bool) bool {
	codes := c.hot.FocusCodes()
	if len(codes) == 0 {
		return false
	}
	started := time.Now()

	// Collect the five-level book for all active members.
	quotes, err := c.quotes.FetchQuotes(ctx, codes)
	if err != nil {
		if c.Coverage != nil {
			c.Coverage.RecordL3QuotePoll(codes, nil, err, time.Since(started))
		}
		slog.Warn("refresh L3 quotes failed", "err", err)
		return false
	}
	if tradeDate != c.hot.TradeDate() {
		return false
	}
	quotes = slices.DeleteFunc(quotes, func(q model.StockQuote) bool { return !store.QuoteOn(q, tradeDate) })
	auctionUpdates := c.hot.RecordAuctionMinutes(tradeDate, quotes)
	if c.Coverage != nil {
		observed := make([]string, 0, len(quotes))
		for _, q := range quotes {
			if q.Price > 0 {
				observed = append(observed, q.Code)
			}
		}
		c.Coverage.RecordL3QuotePoll(codes, observed, nil, time.Since(started))
	}
	var alerts []model.AlertEvent
	accepted := quotes[:0]
	for _, q := range quotes {
		ok, active, ev := c.hot.ApplyFocusBook(tradeDate, q, c.largeOrderThreshold*6)
		if !ok {
			continue
		}
		accepted = append(accepted, q)
		if active {
			c.markActive(q.Code)
		}
		if ev != nil {
			alerts = append(alerts, *ev)
		}
	}
	if tradeDate != c.hot.TradeDate() {
		return false
	}
	if len(alerts) > 0 {
		c.emit("alerts", alerts)
	}
	c.pushFocusUpdates(tradeDate)
	if manual || c.live.archiveDue(c.now()) {
		if err := c.cold.AppendBooks(tradeDate, accepted); err != nil {
			slog.Error("save focus books", "err", err)
		}
		if len(auctionUpdates) > 0 && c.cold != nil {
			byCode := make(map[string][]model.MinutePoint, len(auctionUpdates))
			for _, u := range auctionUpdates {
				byCode[u.Code] = append(byCode[u.Code], u.Point)
			}
			for code, pts := range byCode {
				if err := c.cold.UpsertIntradayMinutes(ctx, tradeDate, code, "live_quote", pts); err != nil {
					slog.Warn("save auction minutes", "code", code, "err", err)
				}
			}
		}
	}
	c.touches(ctx)
	return true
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

// PublishDailyBars verifies closing quote coverage and publishes the daily_bars snapshot.
// Partial quote coverage is recorded as partial and never switches hub_current.
func (c *Collector) PublishDailyBars(ctx context.Context, tradeDate string) error {
	if c.cold == nil {
		return nil
	}
	expected := c.hot.UniverseCodes()
	closing := map[string]model.StockQuote{}
	for _, q := range c.hot.SnapshotQuotes() {
		if store.QuoteOn(q, tradeDate) && len(q.QuoteTime) >= 12 && q.QuoteTime[8:12] >= "1500" && q.Price > 0 {
			if prev, ok := closing[q.Code]; !ok || q.QuoteTime > prev.QuoteTime {
				closing[q.Code] = q
			}
		}
	}
	bars := make([][]any, 0, len(expected))
	missingCodes := make([]string, 0)
	seen := map[string]bool{}
	requestMissing := map[string]bool{}
	forceIncomplete := true
	if qq, ok := c.hot.QuoteQuality(); ok {
		for _, code := range qq.Missing {
			requestMissing[code] = true
		}
		expectedUnique := map[string]bool{}
		for _, code := range expected {
			expectedUnique[code] = true
		}
		forceIncomplete = qq.Quality != "complete" || qq.Expected != len(expectedUnique) || len(requestMissing) > 0
	}
	for _, code := range expected {
		if seen[code] {
			continue
		}
		seen[code] = true
		if requestMissing[code] {
			missingCodes = append(missingCodes, code)
			continue
		}
		q, ok := closing[code]
		if !ok {
			missingCodes = append(missingCodes, code)
			continue
		}
		bars = append(bars, []any{code, q.Open, q.High, q.Low, q.Price, q.VolumeLots * 100, q.AmountYuan})
	}
	sort.Strings(missingCodes)
	sort.Slice(bars, func(i, j int) bool { return bars[i][0].(string) < bars[j][0].(string) })
	quality := "failed"
	if !forceIncomplete && len(seen) > 0 && len(missingCodes) == 0 {
		quality = "complete"
	} else if len(bars) > 0 {
		quality = "partial"
	}
	now := c.now()
	raw, _ := json.Marshal(map[string]any{
		"bars": bars, "expected": len(seen), "valid": len(bars),
		"missing_codes": missingCodes, "observed_at": now.Format(time.RFC3339Nano), "quality": quality,
	})
	source := c.quotes.Name()
	if source == "" {
		source = "unknown"
	}
	if quality == "complete" {
		if err := c.publishCompleteSnapshot(ctx, "daily_bars", tradeDate, string(raw), now, source); err != nil {
			return err
		}
		return nil
	}
	id := fmt.Sprintf("daily_bars-%s-%s-%d", tradeDate, quality, now.UnixNano())
	if err := c.cold.PublishSnapshot(ctx, store.Snapshot{
		Dataset: "daily_bars", TradeDate: tradeDate, SnapshotID: id, Source: source,
		AvailableAt: now.Format(time.RFC3339Nano), Quality: quality, PayloadJSON: string(raw),
	}); err != nil {
		return err
	}
	return fmt.Errorf("daily_bars %s: missing %d of %d stocks", quality, len(missingCodes), len(seen))
}

// ArchivePostMarket performs the complete post-market cold archive for tradeDate:
// indices, accurate daily sentiment, industry & concept sectors, all 4 pools,
// sector mappings and available ticks for active focus members.
func (c *Collector) ArchivePostMarket(ctx context.Context, tradeDate string) (err error) {
	if tradeDate != c.hot.TradeDate() {
		return fmt.Errorf("live archive requires active trading date")
	}
	started := time.Now()
	missing := 0
	focusCount := 0
	defer func() {
		if c.Coverage == nil {
			return
		}
		if focusCount == 0 {
			focusCount = len(c.hot.FocusCodes())
		}
		c.Coverage.RecordArchive(tradeDate, focusCount, missing, time.Since(started), err)
	}()
	slog.Info("starting post-market archive", "trade_date", tradeDate)

	marketErr := c.RefreshL1(ctx)
	c.RefreshL2(ctx, tradeDate)
	publishErr := c.PublishDailyBars(ctx, tradeDate)
	if publishErr == nil {
		c.StartDay(ctx, tradeDate)
	}
	inputs := c.overviewInputs()
	ov := indicators.BuildOverview(inputs, c.sentimentVersion())
	c.hot.SetComputedOverview(ov)
	ov.TradeDate = tradeDate

	if err := c.cold.UpsertIndicesDaily(ctx, tradeDate, ov.Indices); err != nil {
		slog.Warn("archive indices failed", "err", err)
	}
	if err := c.cold.UpsertSentimentDaily(ctx, ov); err != nil {
		slog.Warn("archive sentiment failed", "err", err)
	}
	c.persistVersionedDaily(ctx, inputs)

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
	focusCount = len(focusCodes)
	archivedTicks := 0
	for _, code := range focusCodes {
		if ctx.Err() != nil {
			break
		}
		ticks, err := c.hub.FetchStockTicks(ctx, code, tradeDate, 5000, c.largeOrderThreshold)
		if c.Coverage != nil {
			c.Coverage.RecordL3TickFetch(code, len(ticks), err)
		}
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

	// Ensure active focus-pool members have ~1 year of qfq daily K-lines in cold storage.
	// Bounded by ctx; partial interruption is non-fatal for the archive result.
	if ctx.Err() == nil {
		if bf, bs, be := c.BackfillFocusKlines(ctx, 320); bf > 0 || be > 0 {
			slog.Info("focus kline backfill finished",
				"trade_date", tradeDate, "fetched", bf, "skipped", bs, "errors", be)
		}
	}

	// Archive intraday minute curves (including morning & closing call auction) for focus stocks.
	if ctx.Err() == nil {
		if mf, me := c.ArchiveFocusMinutes(ctx, tradeDate, focusCodes); mf > 0 || me > 0 {
			slog.Info("focus minute archive finished",
				"trade_date", tradeDate, "archived", mf, "errors", me)
		}
	}

	slog.Info("post-market archive finished",
		"trade_date", tradeDate,
		"focus_stocks", len(focusCodes),
		"archived_ticks", archivedTicks, "missing", missing,
	)
	if marketErr != nil || publishErr != nil {
		return errors.Join(marketErr, publishErr)
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if missing > 0 {
		return fmt.Errorf("missing focus ticks for %d stocks", missing)
	}
	return nil
}

func (c *Collector) chartProvider() (provider.ChartDataProvider, bool) {
	if c == nil || c.quotes == nil {
		return nil, false
	}
	cp, ok := c.quotes.(provider.ChartDataProvider)
	return cp, ok
}

func (c *Collector) chartCacheTTL() time.Duration {
	if c.hot != nil && c.hot.Phase() == "closed" {
		return 10 * time.Minute
	}
	return 15 * time.Second
}

func (c *Collector) stockMeta(code string) (market, name string) {
	market = provider.MarketPrefix(code)
	if c.hot == nil {
		return market, name
	}
	if q, ok := c.hot.Quote(code); ok {
		if q.Market != "" {
			market = q.Market
		}
		if q.Name != "" {
			name = q.Name
		}
	}
	if name == "" {
		if fs, ok := c.hot.FocusDetail(code); ok && fs.Name != "" {
			name = fs.Name
		}
	}
	return market, name
}

func (c *Collector) getMinuteCache(key string) (model.IntradayMinuteResp, bool) {
	c.chartMu.Lock()
	defer c.chartMu.Unlock()
	entry, ok := c.minuteCache[key]
	if !ok {
		return model.IntradayMinuteResp{}, false
	}
	if time.Since(entry.fetchedAt) > c.chartCacheTTL() {
		delete(c.minuteCache, key)
		return model.IntradayMinuteResp{}, false
	}
	return entry.resp, true
}

func (c *Collector) putMinuteCache(key string, resp model.IntradayMinuteResp) {
	c.chartMu.Lock()
	defer c.chartMu.Unlock()
	if c.minuteCache == nil {
		c.minuteCache = make(map[string]minuteCacheEntry)
	}
	c.minuteCache[key] = minuteCacheEntry{resp: resp, fetchedAt: time.Now()}
}

func (c *Collector) getKlineCache(key string) (model.DailyKlineResp, bool) {
	c.chartMu.Lock()
	defer c.chartMu.Unlock()
	entry, ok := c.klineCache[key]
	if !ok {
		return model.DailyKlineResp{}, false
	}
	if time.Since(entry.fetchedAt) > c.chartCacheTTL() {
		delete(c.klineCache, key)
		return model.DailyKlineResp{}, false
	}
	return entry.resp, true
}

func (c *Collector) putKlineCache(key string, resp model.DailyKlineResp) {
	c.chartMu.Lock()
	defer c.chartMu.Unlock()
	if c.klineCache == nil {
		c.klineCache = make(map[string]klineCacheEntry)
	}
	c.klineCache[key] = klineCacheEntry{resp: resp, fetchedAt: time.Now()}
}

// mergeMinutePoints overlays missing call-auction slots (09:15-09:29, 14:57-15:00) from secondary
// sources onto primary points, clamps to 09:15..15:00, ensures Phase is populated, and sorts ascending.
func mergeMinutePoints(primary []model.MinutePoint, overlays ...[]model.MinutePoint) []model.MinutePoint {
	byTime := make(map[string]model.MinutePoint, len(primary)+20)
	add := func(pt model.MinutePoint, allowOverwrite bool) {
		t := strings.TrimSpace(pt.Time)
		if len(t) != 5 || t < "09:15" || t > "15:00" || pt.Price <= 0 {
			return
		}
		pt.Time = t
		if pt.Phase == "" {
			pt.Phase = model.MinutePhase(t)
		}
		if _, exists := byTime[t]; !exists || allowOverwrite {
			byTime[t] = pt
		}
	}
	for _, pt := range primary {
		add(pt, true)
	}
	for _, ov := range overlays {
		for _, pt := range ov {
			add(pt, false)
		}
	}
	if len(byTime) == 0 {
		return nil
	}
	out := make([]model.MinutePoint, 0, len(byTime))
	for _, pt := range byTime {
		out = append(out, pt)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Time < out[j].Time })
	return out
}

func (c *Collector) fetchLiveMinuteUpstream(ctx context.Context, code, liveDate string) ([]model.MinutePoint, float64, string, string, error) {
	if c.AuctionMinutes != nil {
		points, preClose, tradeDate, source, err := c.AuctionMinutes.FetchMinute(ctx, code)
		if err == nil && len(points) > 0 && (liveDate == "" || tradeDate == "" || tradeDate == liveDate) {
			return points, preClose, tradeDate, source, nil
		}
		if err != nil {
			slog.Debug("auction minute source failed, falling back to chart provider", "code", code, "err", err)
		}
	}
	cp, ok := c.chartProvider()
	if !ok {
		return nil, 0, "", "", errors.New("chart_provider_unavailable")
	}
	return cp.FetchMinute(ctx, code)
}

// ArchiveFocusMinutes persists full intraday minute bars (including call auctions) for focus stocks.
func (c *Collector) ArchiveFocusMinutes(ctx context.Context, tradeDate string, codes []string) (archived, errs int) {
	if c.cold == nil || len(codes) == 0 {
		return 0, 0
	}
	for _, code := range codes {
		if ctx.Err() != nil {
			break
		}
		points, _, fetchedDate, source, err := c.fetchLiveMinuteUpstream(ctx, code, tradeDate)
		if err != nil || len(points) == 0 || (fetchedDate != "" && fetchedDate != tradeDate) {
			errs++
			continue
		}
		var hotOverlay []model.MinutePoint
		if c.hot != nil {
			hotOverlay = c.hot.AuctionMinutePoints(code)
		}
		merged := mergeMinutePoints(points, hotOverlay)
		if err := c.cold.UpsertIntradayMinutes(ctx, tradeDate, code, source, merged); err != nil {
			errs++
			continue
		}
		archived++
	}
	return archived, errs
}

// GetIntradayMinute returns the current trading day's minute chart (with morning & closing call
// auction slots) or archived cold minutes for historical replay.
// Historical replay or readonly requests never call upstream providers or write to SQLite.
func (c *Collector) GetIntradayMinute(ctx context.Context, code, tradeDate string, readonly bool) (model.IntradayMinuteResp, error) {
	code = strings.TrimSpace(code)
	liveDate := ""
	if c.hot != nil {
		liveDate = c.hot.TradeDate()
	}
	market, name := c.stockMeta(code)
	historical := tradeDate != "" && tradeDate != liveDate
	mode := "live"
	if historical {
		mode = "replay"
	}
	respDate := tradeDate
	if respDate == "" {
		respDate = liveDate
	}
	preClose := 0.0
	if !historical && c.hot != nil {
		if q, ok := c.hot.Quote(code); ok {
			preClose = q.PreClose
		}
	}
	base := model.IntradayMinuteResp{
		Code:      code,
		Market:    market,
		Name:      name,
		TradeDate: respDate,
		PreClose:  preClose,
		Mode:      mode,
		Available: false,
		Points:    []model.MinutePoint{},
	}
	if historical {
		if c.cold != nil {
			if pts, src, err := c.cold.GetIntradayMinutes(ctx, respDate, code); err == nil && len(pts) > 0 {
				if pc := c.cold.GetPrevCloseForDate(ctx, code, respDate); pc > 0 {
					base.PreClose = pc
				}
				base.Source = src
				if base.Source == "" {
					base.Source = "hub_intraday_minutes"
				}
				base.Available = true
				base.Points = pts
				return base, nil
			}
		}
		base.MissingReason = "historical_minute_unavailable"
		return base, nil
	}

	cacheKey := code + "|" + liveDate
	if cached, ok := c.getMinuteCache(cacheKey); ok {
		return cached, nil
	}
	if readonly {
		base.MissingReason = "readonly_cache_miss"
		return base, nil
	}

	var hotOverlay, coldOverlay []model.MinutePoint
	if c.hot != nil {
		hotOverlay = c.hot.AuctionMinutePoints(code)
	}
	if c.cold != nil && respDate != "" {
		if pts, _, err := c.cold.GetIntradayMinutes(ctx, respDate, code); err == nil {
			coldOverlay = pts
		}
	}

	points, fetchedPreClose, fetchedDate, source, err := c.fetchLiveMinuteUpstream(ctx, code, liveDate)
	if err != nil {
		slog.Debug("fetch minute failed", "code", code, "err", err)
		mergedFallback := mergeMinutePoints(nil, hotOverlay, coldOverlay)
		if len(mergedFallback) == 0 {
			if err.Error() == "chart_provider_unavailable" {
				base.MissingReason = "chart_provider_unavailable"
			} else {
				base.MissingReason = "minute_fetch_failed"
			}
			return base, nil
		}
		base.Source = "live_quote"
		base.Available = true
		base.Points = mergedFallback
		c.putMinuteCache(cacheKey, base)
		return base, nil
	}
	merged := mergeMinutePoints(points, hotOverlay, coldOverlay)
	if len(merged) == 0 {
		base.MissingReason = "minute_unavailable"
		return base, nil
	}
	if fetchedPreClose > 0 {
		base.PreClose = fetchedPreClose
	}
	if fetchedDate != "" {
		base.TradeDate = fetchedDate
	}
	base.Source = source
	base.Available = true
	base.Points = merged
	base.MissingReason = ""
	c.putMinuteCache(cacheKey, base)
	return base, nil
}

// GetDailyKline returns daily K-lines (default 320, clamped 1..640, default qfq).
// Historical replay or readonly requests only read hub_kline_daily with <= date truncation.
func (c *Collector) GetDailyKline(ctx context.Context, code, endDate string, days int, adjust string, readonly bool) (model.DailyKlineResp, error) {
	code = strings.TrimSpace(code)
	if days <= 0 {
		days = 320
	}
	if days > 640 {
		days = 640
	}
	adjust = strings.ToLower(strings.TrimSpace(adjust))
	if adjust == "" {
		adjust = "qfq"
	}
	liveDate := ""
	if c.hot != nil {
		liveDate = c.hot.TradeDate()
	}
	market, name := c.stockMeta(code)
	historical := endDate != "" && endDate != liveDate
	mode := "live"
	if historical {
		mode = "replay"
	}
	effectiveEnd := endDate
	if effectiveEnd == "" {
		effectiveEnd = liveDate
	}
	base := model.DailyKlineResp{
		Code:     code,
		Market:   market,
		Name:     name,
		Adjust:   adjust,
		AsOfDate: effectiveEnd,
		Mode:     mode,
		Bars:     []model.KlineBar{},
	}
	if c.cold == nil {
		base.MissingReason = "cold_store_unavailable"
		return base, nil
	}

	if historical || readonly {
		bars, err := c.cold.GetDailyKlines(ctx, code, adjust, effectiveEnd, days)
		if err != nil {
			return base, err
		}
		base.Bars = bars
		if len(bars) > 0 {
			base.Source = "hub_kline_daily"
		} else if historical {
			base.MissingReason = "historical_kline_unavailable"
		} else {
			base.MissingReason = "readonly_cache_miss"
		}
		return base, nil
	}

	cacheKey := fmt.Sprintf("%s|%s|%s|%d", code, adjust, liveDate, days)
	if cached, ok := c.getKlineCache(cacheKey); ok {
		return cached, nil
	}

	cached, err := c.cold.GetDailyKlines(ctx, code, adjust, liveDate, days)
	if err != nil {
		return base, err
	}
	phaseClosed := c.hot != nil && c.hot.Phase() == "closed"
	if len(cached) > 0 {
		latest := cached[len(cached)-1].TradeDate
		sufficient := len(cached) >= days || len(cached) >= 240
		if sufficient && latest >= liveDate && phaseClosed {
			base.Bars = cached
			base.Source = "hub_kline_daily"
			return base, nil
		}
	}

	cp, ok := c.chartProvider()
	if !ok {
		if len(cached) > 0 {
			base.Bars = cached
			base.Source = "hub_kline_daily"
			return base, nil
		}
		base.MissingReason = "chart_provider_unavailable"
		return base, nil
	}
	bars, source, err := cp.FetchDailyKline(ctx, code, days, adjust)
	if err != nil {
		slog.Debug("fetch daily kline failed", "code", code, "err", err)
		if len(cached) > 0 {
			base.Bars = cached
			base.Source = "hub_kline_daily"
			return base, nil
		}
		base.MissingReason = "kline_fetch_failed"
		return base, nil
	}
	filtered := make([]model.KlineBar, 0, len(bars))
	for _, bar := range bars {
		if liveDate != "" && bar.TradeDate > liveDate {
			continue
		}
		filtered = append(filtered, bar)
	}
	if len(filtered) > days {
		filtered = filtered[len(filtered)-days:]
	}
	if len(filtered) > 0 {
		if err := c.cold.UpsertDailyKlines(ctx, code, adjust, source, filtered); err != nil {
			slog.Warn("persist daily kline failed", "code", code, "err", err)
		}
	}
	base.Bars = filtered
	base.Source = source
	if len(filtered) == 0 {
		base.MissingReason = "kline_unavailable"
		return base, nil
	}
	c.putKlineCache(cacheKey, base)
	return base, nil
}

func sleepContext(ctx context.Context, d time.Duration) bool {
	if d <= 0 {
		return ctx.Err() == nil
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-timer.C:
		return true
	}
}

// BackfillFocusKlines ensures every active focus-pool stock has ~1 year of qfq
// daily K-lines in hub_kline_daily, skipping stocks with >=240 bars up to date.
func (c *Collector) BackfillFocusKlines(ctx context.Context, targetDays int) (fetched int, skipped int, errs int) {
	if targetDays <= 0 {
		targetDays = 320
	}
	if targetDays > 640 {
		targetDays = 640
	}
	if c.hot == nil || c.cold == nil {
		return 0, 0, 0
	}
	codes := c.hot.FocusCodes()
	if len(codes) == 0 {
		return 0, 0, 0
	}
	stats, err := c.cold.CountDailyKlinesByCodes(ctx, codes, "qfq")
	if err != nil {
		slog.Warn("backfill focus klines coverage count failed", "err", err)
		return 0, 0, len(codes)
	}
	tradeDate := c.hot.TradeDate()
	cp, hasChart := c.chartProvider()
	const pace = 60 * time.Millisecond
	for i, code := range codes {
		if ctx.Err() != nil {
			break
		}
		stat := stats[code]
		if stat.Count >= 240 && (tradeDate == "" || stat.LatestDate >= tradeDate) {
			skipped++
			continue
		}
		if !hasChart {
			errs++
			continue
		}
		bars, source, ferr := cp.FetchDailyKline(ctx, code, targetDays, "qfq")
		if ferr != nil || len(bars) == 0 {
			errs++
			slog.Debug("backfill focus kline fetch failed", "code", code, "err", ferr)
		} else {
			if tradeDate != "" {
				filtered := make([]model.KlineBar, 0, len(bars))
				for _, bar := range bars {
					if bar.TradeDate <= tradeDate {
						filtered = append(filtered, bar)
					}
				}
				bars = filtered
			}
			if len(bars) == 0 {
				errs++
			} else if uerr := c.cold.UpsertDailyKlines(ctx, code, "qfq", source, bars); uerr != nil {
				errs++
				slog.Warn("backfill focus kline persist failed", "code", code, "err", uerr)
			} else {
				fetched++
			}
		}
		if i < len(codes)-1 && !sleepContext(ctx, pace) {
			break
		}
	}
	return fetched, skipped, errs
}

// CoverageReport returns a read-only snapshot of in-memory collection coverage telemetry.
func (c *Collector) CoverageReport() model.CoverageReport {
	now := c.now()
	if c.Coverage == nil {
		return store.NewCoverageTracker(c.hot.TradeDate()).Report(now)
	}
	return c.Coverage.Report(now)
}

type detailHealthProvider interface {
	DetailHealths() []model.ProviderHealth
}

// ProviderHealths returns live health summaries for all upstream data providers.
func (c *Collector) ProviderHealths() []model.ProviderHealth {
	health := make([]model.ProviderHealth, 0, 4)
	seen := map[string]bool{}
	appendHealth := func(h model.ProviderHealth) {
		if h.Name != "" {
			if seen[h.Name] {
				return
			}
			seen[h.Name] = true
		}
		health = append(health, h)
	}
	appendHealth(c.quotes.Health())
	appendHealth(c.hub.Health())
	for _, source := range []any{c.quotes, c.hub} {
		if detailed, ok := source.(detailHealthProvider); ok {
			for _, h := range detailed.DetailHealths() {
				appendHealth(h)
			}
		}
	}
	return health
}
