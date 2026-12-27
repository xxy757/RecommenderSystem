package store

import (
	"fmt"
	"math"
	"slices"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
)

const (
	maxIntradayPoints = 300
	maxHotAlerts      = 300
	maxFocusSealPts   = 600
	maxFocusTicks     = 600
)

// HotStore holds low-memory real-time intraday state protected by an RWMutex.
type HotStore struct {
	mu                sync.RWMutex
	tradeDate         string
	phase             string
	indices           []model.IndexQuote
	quotes            map[string]model.StockQuote
	universeCodes     []string
	universeST        map[string]bool
	poolST            map[string]bool
	moneyFlow         map[string][2]*float64 // [main, super_large]; nil means unknown
	quoteQuality      *model.QuoteQuality
	poolMeta          map[model.PoolType]model.PoolQuality
	poolKnown         map[model.PoolType]bool
	industries        []model.SectorInfo
	concepts          []model.SectorInfo
	pools             map[model.PoolType][]model.LimitPoolItem
	intradaySentiment []model.SentimentPoint
	alerts            []model.AlertEvent
	alertSeen         map[string]struct{}
	watchlist         map[string]struct{}
	focus             map[string]*model.FocusStockState
	auctionMinutes    map[string]map[string]model.MinutePoint
	rolling           map[string]model.FocusWindow
	computedOverview  model.MarketOverview
	hasOverview       bool
	updatedAt         time.Time
}

// NewHotStore initializes an empty in-memory intraday store.
func NewHotStore(tradeDate string, initialCapacity int) *HotStore {
	if initialCapacity <= 0 {
		initialCapacity = 150
	}
	return &HotStore{
		tradeDate: tradeDate,
		phase:     "closed",
		quotes:    make(map[string]model.StockQuote, 5600),
		moneyFlow: make(map[string][2]*float64, 5600),
		pools:     make(map[model.PoolType][]model.LimitPoolItem),
		poolMeta:  make(map[model.PoolType]model.PoolQuality),
		poolKnown: make(map[model.PoolType]bool),
		alertSeen: make(map[string]struct{}, maxHotAlerts),
		watchlist: make(map[string]struct{}),
		focus:          make(map[string]*model.FocusStockState, initialCapacity),
		auctionMinutes: make(map[string]map[string]model.MinutePoint, initialCapacity),
		rolling:        make(map[string]model.FocusWindow),
	}
}

// ResetForNewDay clears intraday ring buffers and focus pool history at pre-market.
func (h *HotStore) ResetForNewDay(tradeDate string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.tradeDate == tradeDate {
		return
	}
	h.tradeDate = tradeDate
	h.rolling = make(map[string]model.FocusWindow)
	h.quotes = make(map[string]model.StockQuote)
	h.moneyFlow = make(map[string][2]*float64)
	h.quoteQuality = nil
	h.poolMeta = make(map[model.PoolType]model.PoolQuality)
	h.poolKnown = make(map[model.PoolType]bool)
	h.intradaySentiment = nil
	h.computedOverview = model.MarketOverview{}
	h.hasOverview = false
	h.alerts = nil
	h.alertSeen = make(map[string]struct{}, maxHotAlerts)
	h.pools = make(map[model.PoolType][]model.LimitPoolItem)
	h.focus = make(map[string]*model.FocusStockState)
	h.auctionMinutes = make(map[string]map[string]model.MinutePoint)
	h.poolST = nil
	h.rebuildFocusLocked()
}

func (h *HotStore) SetPhase(tradeDate, phase string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if tradeDate != "" {
		h.tradeDate = tradeDate
	}
	h.phase = phase
}

// Phase returns the current market lifecycle phase ("closed", "morning", "afternoon", ...).
func (h *HotStore) Phase() string {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return h.phase
}

func (h *HotStore) SetWatchlist(codes []string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.watchlist = make(map[string]struct{}, len(codes))
	for _, c := range codes {
		c = strings.TrimSpace(c)
		if c == "" {
			continue
		}
		h.watchlist[c] = struct{}{}
	}
	h.rebuildFocusLocked()
}

func (h *HotStore) SetUniverse(stocks []model.UniverseStock) {
	h.mu.Lock()
	defer h.mu.Unlock()
	codes := make([]string, 0, len(stocks))
	h.moneyFlow = make(map[string][2]*float64, len(stocks))
	h.universeST = make(map[string]bool)
	for _, s := range stocks {
		if model.IsSTStock(s.Name) {
			h.universeST[s.Code] = true
		}
		codes = append(codes, s.Code)
		var mainPtr, superPtr *float64
		if s.MainNetInflowKnown {
			v := s.MainNetInflow
			mainPtr = &v
		}
		if s.SuperLargeInflowKnown {
			v := s.SuperLargeInflow
			superPtr = &v
		}
		h.moneyFlow[s.Code] = [2]*float64{mainPtr, superPtr}
		if q, ok := h.quotes[s.Code]; ok {
			applyMoneyFlow(&q, mainPtr, superPtr)
			h.quotes[s.Code] = q
		}
	}
	h.universeCodes = codes
	h.rebuildFocusLocked()
}

func (h *HotStore) UniverseCodes() []string {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make([]string, len(h.universeCodes))
	copy(out, h.universeCodes)
	return out
}

func (h *HotStore) SetIndices(indices []model.IndexQuote) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.indices = indices
	h.updatedAt = time.Now()
}

// UpdateQuotes merges fresh L1 quotes, applies money-flow metadata, detects Delta large-order /
// seal / unseal alerts, and refreshes the L3 focus pool membership.
func (h *HotStore) UpdateQuotes(quotes []model.StockQuote, deltaAlertYuan float64) []model.AlertEvent {
	h.mu.Lock()
	defer h.mu.Unlock()

	now := time.Now().In(calendar.ShanghaiLoc)

	if deltaAlertYuan <= 0 {
		deltaAlertYuan = 5_000_000
	}

	var generated []model.AlertEvent
	for _, q := range quotes {
		if staleQuote(h.quotes[q.Code], q) {
			continue
		}
		if prev, existed := h.quotes[q.Code]; existed {
			if q.Name == "" && prev.Name != "" {
				q.Name = prev.Name
			}
			if q.FloatMarketCapYuan <= 0 && prev.FloatMarketCapYuan > 0 {
				q.FloatMarketCapYuan = prev.FloatMarketCapYuan
			}
			if q.TotalMarketCapYuan <= 0 && prev.TotalMarketCapYuan > 0 {
				q.TotalMarketCapYuan = prev.TotalMarketCapYuan
			}
			if q.TurnoverRate <= 0 && prev.TurnoverRate > 0 {
				q.TurnoverRate = prev.TurnoverRate
			}
			if q.LimitUpPrice <= 0 && prev.LimitUpPrice > 0 {
				q.LimitUpPrice = prev.LimitUpPrice
			}
			if q.LimitDownPrice <= 0 && prev.LimitDownPrice > 0 {
				q.LimitDownPrice = prev.LimitDownPrice
			}
		}
		if mf, ok := h.moneyFlow[q.Code]; ok {
			applyMoneyFlow(&q, mf[0], mf[1])
		} else {
			q.MainNetInflow = nil
			q.SuperLargeInflow = nil
			q.MoneyFlowStatus = "unknown"
		}

		if ev := h.quoteAlertLocked(q, deltaAlertYuan, now); ev != nil {
			generated = append(generated, *ev)
		}

		h.quotes[q.Code] = q
		if fs, inFocus := h.focus[q.Code]; inFocus {
			qCopy := q
			fs.Quote = &qCopy
			fs.Name = q.Name
			fs.Bid1SealYuan = model.Round2(q.Bids[0].Price * float64(q.Bids[0].VolumeLots) * 100)
			if q.FloatMarketCapYuan > 0 {
				fs.SealFloatRatio = math.Round(fs.Bid1SealYuan/q.FloatMarketCapYuan*10000) / 10000
			}
			fs.UpdatedAt = now
		}
	}

	if len(generated) > 0 {
		h.appendAlertsLocked(generated)
	}
	h.rebuildFocusLocked()
	h.updatedAt = now
	return generated
}

func (h *HotStore) SetSectors(kind model.SectorKind, sectors []model.SectorInfo) {
	h.mu.Lock()
	defer h.mu.Unlock()
	cp := append([]model.SectorInfo(nil), sectors...)
	for i := range cp {
		cp[i].TradeDate = h.tradeDate
	}
	if kind == model.SectorIndustry {
		h.industries = cp
	} else {
		h.concepts = cp
	}
	h.updatedAt = time.Now()
}

func (h *HotStore) SetPool(poolType model.PoolType, items []model.LimitPoolItem) {
	h.SetPoolResult(poolType, items, "complete", time.Now(), "realtime")
}

// SetPoolResult records a successful authoritative observation, including a valid empty pool.
func (h *HotStore) SetPoolResult(poolType model.PoolType, items []model.LimitPoolItem, quality string, observedAt time.Time, source string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	cp := append([]model.LimitPoolItem(nil), items...)
	h.pools[poolType] = cp
	h.poolMeta[poolType] = model.PoolQuality{
		ObservedAt: observedAt, Quality: quality, Stale: quality != "complete", Count: len(cp), Source: source,
	}
	if quality == "complete" {
		h.poolKnown[poolType] = true
	}
	if poolType == model.PoolLimitUp || poolType == model.PoolBroken {
		h.poolST = make(map[string]bool)
		for _, kind := range []model.PoolType{model.PoolLimitUp, model.PoolBroken} {
			for _, item := range h.pools[kind] {
				if model.IsSTStock(item.Name) {
					h.poolST[item.Code] = true
				}
			}
		}
		h.rebuildFocusLocked()
	}
	h.updatedAt = time.Now()
}

// MarkPoolFailure keeps the last observation timestamp and items, but marks the pool stale.
func (h *HotStore) MarkPoolFailure(poolType model.PoolType, observedAt time.Time, source string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	meta, ok := h.poolMeta[poolType]
	if !ok {
		meta = model.PoolQuality{ObservedAt: observedAt, Count: len(h.pools[poolType])}
	}
	meta.Quality = "failed"
	meta.Stale = true
	meta.Source = source
	h.poolMeta[poolType] = meta
	h.updatedAt = time.Now()
}

// PoolKnown reports whether an authoritative observation (including empty) is available.
func (h *HotStore) PoolKnown(poolType model.PoolType) bool {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return h.poolKnown[poolType]
}

// PoolQuality returns metadata for one pool observation.
func (h *HotStore) PoolQuality(poolType model.PoolType) (model.PoolQuality, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	q, ok := h.poolMeta[poolType]
	return q, ok
}

// SetQuoteQuality stores coverage metadata for the latest quote request.
func (h *HotStore) SetQuoteQuality(q model.QuoteQuality) {
	h.mu.Lock()
	defer h.mu.Unlock()
	cp := q
	cp.Missing = append([]string(nil), q.Missing...)
	h.quoteQuality = &cp
}

// QuoteQuality returns coverage metadata for the latest quote request.
func (h *HotStore) QuoteQuality() (model.QuoteQuality, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	if h.quoteQuality == nil {
		return model.QuoteQuality{}, false
	}
	cp := *h.quoteQuality
	cp.Missing = append([]string(nil), h.quoteQuality.Missing...)
	return cp, true
}

func (h *HotStore) AppendAlerts(events []model.AlertEvent) []model.AlertEvent {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.appendAlertsLocked(events)
}

func (h *HotStore) appendAlertsLocked(events []model.AlertEvent) []model.AlertEvent {
	var added []model.AlertEvent
	for _, ev := range events {
		if ev.TradeDate == "" {
			ev.TradeDate = h.tradeDate
		}
		if _, exists := h.alertSeen[ev.ID]; exists {
			continue
		}
		h.alertSeen[ev.ID] = struct{}{}
		added = append(added, ev)
		h.alerts = append([]model.AlertEvent{ev}, h.alerts...)
	}
	if len(h.alerts) > maxHotAlerts {
		h.alerts = h.alerts[:maxHotAlerts]
	}
	return added
}

func emptyOverviewLocked(h *HotStore) model.MarketOverview {
	return model.MarketOverview{
		TradeDate:           h.tradeDate,
		Phase:               h.phase,
		UpdatedAt:           h.updatedAt,
		FormulaVersion:      "market.sentiment.v2",
		SentimentStage:      "unavailable",
		SentimentStageLabel: "暂无数据",
		SentimentQuality:    "missing",
		SentimentSTScope:    "include_st",
		SentimentComponents: &model.SentimentComponents{},
		Distribution:        emptyDistribution(),
	}
}

func emptyDistribution() []model.DistributionBucket {
	return []model.DistributionBucket{
		{Label: "跌停"},
		{Label: "<-7%"},
		{Label: "-7~-5%"},
		{Label: "-5~-3%"},
		{Label: "-3~0%"},
		{Label: "平"},
		{Label: "0~3%"},
		{Label: "3~5%"},
		{Label: "5~7%"},
		{Label: ">7%"},
		{Label: "涨停"},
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
		SentimentScore:          cloneFloatPtr(ov.SentimentScore),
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
		comp.BreadthScore = cloneFloatPtr(comp.BreadthScore)
		comp.LimitStrengthScore = cloneFloatPtr(comp.LimitStrengthScore)
		comp.SealSuccessScore = cloneFloatPtr(comp.SealSuccessScore)
		comp.PrevZTPremiumScore = cloneFloatPtr(comp.PrevZTPremiumScore)
		pt.SentimentComponents = &comp
	}
	return pt
}

// RecordSentimentPoint appends or replaces the current minute's computed sentiment point.
func (h *HotStore) RecordSentimentPoint(pt model.SentimentPoint) model.SentimentPoint {
	h.mu.Lock()
	defer h.mu.Unlock()
	if n := len(h.intradaySentiment); n > 0 && h.intradaySentiment[n-1].TimeLabel == pt.TimeLabel {
		h.intradaySentiment[n-1] = pt
	} else {
		h.intradaySentiment = append(h.intradaySentiment, pt)
		if len(h.intradaySentiment) > maxIntradayPoints {
			h.intradaySentiment = h.intradaySentiment[len(h.intradaySentiment)-maxIntradayPoints:]
		}
	}
	return pt
}

// RecordSentimentMinute builds a point from the stored computed overview and records it.
func (h *HotStore) RecordSentimentMinute(timeLabel string) model.SentimentPoint {
	h.mu.Lock()
	defer h.mu.Unlock()
	ov := h.computedOverview
	if !h.hasOverview {
		ov = emptyOverviewLocked(h)
	}
	pt := sentimentPointFromOverview(ov, timeLabel)
	if pt.TradeDate == "" {
		pt.TradeDate = h.tradeDate
	}
	if n := len(h.intradaySentiment); n > 0 && h.intradaySentiment[n-1].TimeLabel == timeLabel {
		h.intradaySentiment[n-1] = pt
	} else {
		h.intradaySentiment = append(h.intradaySentiment, pt)
		if len(h.intradaySentiment) > maxIntradayPoints {
			h.intradaySentiment = h.intradaySentiment[len(h.intradaySentiment)-maxIntradayPoints:]
		}
	}
	return pt
}

// sealPointTime extracts HH:MM:SS from a quote timestamp when available,
// otherwise falls back to the Shanghai wall clock.
func sealPointTime(quoteTime string, now time.Time) string {
	raw := strings.TrimSpace(quoteTime)
	if len(raw) >= 14 {
		head := raw[:14]
		allDigits := true
		for i := 0; i < len(head); i++ {
			if head[i] < '0' || head[i] > '9' {
				allDigits = false
				break
			}
		}
		if allDigits {
			return head[8:10] + ":" + head[10:12] + ":" + head[12:14]
		}
	}
	// Support "YYYY-MM-DD HHMMSS" or "YYYY-MM-DD HH:MM:SS" legacy quote timestamps.
	if len(raw) >= 17 && (raw[10] == ' ' || raw[10] == 'T') {
		rest := raw[11:]
		if len(rest) >= 8 && rest[2] == ':' && rest[5] == ':' {
			return rest[:8]
		}
		if len(rest) >= 6 {
			digits := rest[:6]
			ok := true
			for i := 0; i < len(digits); i++ {
				if digits[i] < '0' || digits[i] > '9' {
					ok = false
					break
				}
			}
			if ok {
				return digits[0:2] + ":" + digits[2:4] + ":" + digits[4:6]
			}
		}
	}
	return now.Format("15:04:05")
}

// Quotes can arrive out of order across the market and focus pollers.
func staleQuote(prev, q model.StockQuote) bool {
	if len(prev.QuoteTime) < 8 || len(q.QuoteTime) < 8 {
		return false
	}
	return q.QuoteTime < prev.QuoteTime || (q.QuoteTime[:8] == prev.QuoteTime[:8] && q.VolumeLots < prev.VolumeLots)
}

func (h *HotStore) quoteAlertLocked(q model.StockQuote, deltaAlertYuan float64, now time.Time) *model.AlertEvent {
	nowStr := now.Format("15:04:05")
	if prev, existed := h.quotes[q.Code]; existed && prev.Price > 0 && q.Price > 0 {
		wasLU := model.IsAtLimitUp(prev)
		isLU := model.IsAtLimitUp(q)
		deltaAmt := q.AmountYuan - prev.AmountYuan

		if !wasLU && isLU {
			return &model.AlertEvent{
				ID:         fmt.Sprintf("delta-lu-%s-%s", nowStr, q.Code),
				TradeDate:  h.tradeDate,
				EventTime:  nowStr,
				Code:       q.Code,
				Name:       q.Name,
				EventType:  "delta_limit_up",
				EventName:  "实时封涨停",
				Detail:     fmt.Sprintf("现价 %.2f (%.2f%%)", q.Price, q.PctChange),
				AmountYuan: q.Bids[0].Price * float64(q.Bids[0].VolumeLots) * 100,
				PctChange:  q.PctChange,
				Source:     "delta",
				CreatedAt:  now,
			}
		} else if wasLU && !isLU {
			return &model.AlertEvent{
				ID:         fmt.Sprintf("delta-zb-%s-%s", nowStr, q.Code),
				TradeDate:  h.tradeDate,
				EventTime:  nowStr,
				Code:       q.Code,
				Name:       q.Name,
				EventType:  "delta_broken",
				EventName:  "实时炸板",
				Detail:     fmt.Sprintf("现价 %.2f (%.2f%%)", q.Price, q.PctChange),
				AmountYuan: deltaAmt,
				PctChange:  q.PctChange,
				Source:     "delta",
				CreatedAt:  now,
			}
		} else if deltaAmt >= deltaAlertYuan {
			dir := "大额放量"
			if q.OuterVolLots-prev.OuterVolLots > q.InnerVolLots-prev.InnerVolLots {
				dir = "瞬时大买扫货"
			} else if q.InnerVolLots-prev.InnerVolLots > q.OuterVolLots-prev.OuterVolLots {
				dir = "瞬时大卖砸盘"
			}
			return &model.AlertEvent{
				ID:         fmt.Sprintf("delta-vol-%s-%s", nowStr, q.Code),
				TradeDate:  h.tradeDate,
				EventTime:  nowStr,
				Code:       q.Code,
				Name:       q.Name,
				EventType:  "delta_large_order",
				EventName:  dir,
				Detail:     fmt.Sprintf("增量 %.0f万 @ %.2f (%.2f%%)", deltaAmt/10000, q.Price, q.PctChange),
				AmountYuan: model.Round2(deltaAmt),
				PctChange:  q.PctChange,
				Source:     "delta",
				CreatedAt:  now,
			}
		}
	}

	return nil
}

// AuctionMinuteUpdate represents one changed call-auction minute point ready to persist.
type AuctionMinuteUpdate struct {
	Code  string
	Point model.MinutePoint
}

// RecordAuctionMinutes captures morning (09:15-09:29) and closing (14:57-15:00) call-auction
// minute trajectories from live L3/L1 quote snapshots so auction curves remain available even
// if an upstream chart endpoint is degraded.
func (h *HotStore) RecordAuctionMinutes(day string, quotes []model.StockQuote) []AuctionMinuteUpdate {
	if len(quotes) == 0 {
		return nil
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.tradeDate != day {
		return nil
	}
	if h.auctionMinutes == nil {
		h.auctionMinutes = make(map[string]map[string]model.MinutePoint)
	}
	var updates []AuctionMinuteUpdate
	for _, q := range quotes {
		if q.Code == "" || !QuoteOn(q, day) {
			continue
		}
		hhmm := quoteHHMM(q.QuoteTime)
		if hhmm == "" {
			continue
		}
		phase := model.MinutePhase(hhmm)
		if phase != "open_auction" && phase != "close_auction" {
			continue
		}
		price := q.Price
		var avgPrice float64
		var volLots int64
		var amtYuan float64
		if phase == "open_auction" {
			if hhmm <= "09:24" {
				// Before 09:25 actual match, Bid1 carries the live indicative call-auction price.
				if q.Bids[0].Price > 0 {
					price = q.Bids[0].Price
				}
				avgPrice = 0
				volLots = 0
				amtYuan = 0
			} else {
				if q.Open > 0 {
					price = q.Open
				} else if price <= 0 && q.Bids[0].Price > 0 {
					price = q.Bids[0].Price
				}
				if hhmm == "09:25" || hhmm == "09:26" {
					// Attribute opening match volume once (only if no earlier slot already recorded it).
					hasPrevVol := false
					if slots := h.auctionMinutes[q.Code]; slots != nil {
						for t, sp := range slots {
							if t < hhmm && sp.VolumeLots > 0 {
								hasPrevVol = true
								break
							}
						}
					}
					if !hasPrevVol && q.VolumeLots > 0 {
						volLots = q.VolumeLots
						amtYuan = model.Round2(q.AmountYuan)
					}
				}
				if q.VolumeLots > 0 && q.AmountYuan > 0 {
					avgPrice = model.Round2(q.AmountYuan / (float64(q.VolumeLots) * 100.0))
				} else if price > 0 {
					avgPrice = price
				}
			}
		} else {
			// Closing call auction 14:57-15:00
			if hhmm < "15:00" && q.Bids[0].Price > 0 && q.Bids[0].Price == q.Asks[0].Price {
				price = q.Bids[0].Price
			}
			if q.VolumeLots > 0 && q.AmountYuan > 0 {
				avgPrice = model.Round2(q.AmountYuan / (float64(q.VolumeLots) * 100.0))
			} else if price > 0 {
				avgPrice = price
			}
		}
		if price <= 0 {
			continue
		}
		pt := model.MinutePoint{
			Time:       hhmm,
			Price:      model.Round2(price),
			AvgPrice:   avgPrice,
			VolumeLots: volLots,
			AmountYuan: amtYuan,
			Phase:      phase,
		}
		slots := h.auctionMinutes[q.Code]
		if slots == nil {
			slots = make(map[string]model.MinutePoint, 20)
			h.auctionMinutes[q.Code] = slots
		}
		if prev, ok := slots[hhmm]; ok && prev == pt {
			continue
		}
		slots[hhmm] = pt
		updates = append(updates, AuctionMinuteUpdate{Code: q.Code, Point: pt})
	}
	return updates
}

// AuctionMinutePoints returns all self-captured call-auction minute points for code, sorted by HH:MM.
func (h *HotStore) AuctionMinutePoints(code string) []model.MinutePoint {
	h.mu.RLock()
	defer h.mu.RUnlock()
	slots := h.auctionMinutes[code]
	if len(slots) == 0 {
		return nil
	}
	out := make([]model.MinutePoint, 0, len(slots))
	for _, pt := range slots {
		out = append(out, pt)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Time < out[j].Time })
	return out
}

func quoteHHMM(quoteTime string) string {
	raw := strings.TrimSpace(quoteTime)
	if len(raw) >= 12 {
		allDigits := true
		for i := 0; i < 12; i++ {
			if raw[i] < '0' || raw[i] > '9' {
				allDigits = false
				break
			}
		}
		if allDigits {
			return raw[8:10] + ":" + raw[10:12]
		}
	}
	if len(raw) >= 16 && (raw[10] == ' ' || raw[10] == 'T') && raw[13] == ':' {
		return raw[11:16]
	}
	return ""
}

// ApplyFocusBook checks the previous quote and updates the book under one lock.
func (h *HotStore) ApplyFocusBook(day string, q model.StockQuote, threshold float64) (bool, bool, *model.AlertEvent) {
	h.mu.Lock()
	defer h.mu.Unlock()
	prev := h.quotes[q.Code]
	if h.tradeDate != day || h.focus[q.Code] == nil || q.Price <= 0 || staleQuote(prev, q) {
		return false, false, nil
	}
	ev := h.quoteAlertLocked(q, threshold, time.Now().In(calendar.ShanghaiLoc))
	active := ev != nil || (prev.Price > 0 && math.Abs(q.Price/prev.Price-1) >= 0.005) || (q.LimitUpPrice > 0 && q.Price >= q.LimitUpPrice*0.99 && q.Price < q.LimitUpPrice)
	h.updateFocusLocked(q.Code, &q, nil, false)
	if h.focus[q.Code] == nil {
		return false, false, nil
	}
	if ev != nil {
		h.appendAlertsLocked([]model.AlertEvent{*ev})
	}
	return true, active, ev
}

// UpdateFocusStockData updates L3 5-level seal trajectory + tick-by-tick large orders for one focus stock.
func (h *HotStore) UpdateFocusStockData(code string, q *model.StockQuote, ticks []model.FocusTick) *model.FocusStockState {
	h.mu.Lock()
	defer h.mu.Unlock()

	return h.updateFocusLocked(code, q, ticks, true)
}

func (h *HotStore) updateFocusLocked(code string, q *model.StockQuote, ticks []model.FocusTick, detail bool) *model.FocusStockState {
	if q != nil && staleQuote(h.quotes[code], *q) {
		q = nil
	}
	now := time.Now().In(calendar.ShanghaiLoc)
	fs, ok := h.focus[code]
	if !ok {
		fs = &model.FocusStockState{Code: code, Tags: []string{"adhoc"}}
		h.focus[code] = fs
	}
	if q != nil {
		qCopy := *q
		if prev, existed := h.quotes[code]; existed {
			if qCopy.Name == "" && prev.Name != "" {
				qCopy.Name = prev.Name
			}
			if qCopy.FloatMarketCapYuan <= 0 && prev.FloatMarketCapYuan > 0 {
				qCopy.FloatMarketCapYuan = prev.FloatMarketCapYuan
			}
			if qCopy.TotalMarketCapYuan <= 0 && prev.TotalMarketCapYuan > 0 {
				qCopy.TotalMarketCapYuan = prev.TotalMarketCapYuan
			}
			if qCopy.TurnoverRate <= 0 && prev.TurnoverRate > 0 {
				qCopy.TurnoverRate = prev.TurnoverRate
			}
			if qCopy.LimitUpPrice <= 0 && prev.LimitUpPrice > 0 {
				qCopy.LimitUpPrice = prev.LimitUpPrice
			}
			if qCopy.LimitDownPrice <= 0 && prev.LimitDownPrice > 0 {
				qCopy.LimitDownPrice = prev.LimitDownPrice
			}
		}
		fs.Quote = &qCopy
		if q.Name != "" {
			fs.Name = q.Name
		}
		fs.Bid1SealYuan = model.Round2(q.Bids[0].Price * float64(q.Bids[0].VolumeLots) * 100)
		if q.FloatMarketCapYuan > 0 {
			fs.SealFloatRatio = math.Round(fs.Bid1SealYuan/q.FloatMarketCapYuan*10000) / 10000
		}
		sp := model.SealPoint{
			Time:           sealPointTime(q.QuoteTime, now),
			Price:          q.Price,
			PctChange:      q.PctChange,
			Bid1Price:      q.Bids[0].Price,
			Bid1VolumeLots: q.Bids[0].VolumeLots,
			Bid1AmountYuan: fs.Bid1SealYuan,
			Ask1Price:      q.Asks[0].Price,
			Ask1VolumeLots: q.Asks[0].VolumeLots,
			IsSealed:       model.IsAtLimitUp(*q),
		}
		shouldAppend := true
		if h.phase == "closed" && len(fs.SealHistory) > 0 {
			// Post-close manual refreshes must update the latest book/ticks but
			// never append evening wall-clock points to the intraday trajectory.
			shouldAppend = false
		} else if n := len(fs.SealHistory); n > 0 {
			last := fs.SealHistory[n-1]
			if last.Time == sp.Time && last.Bid1AmountYuan == sp.Bid1AmountYuan && last.Price == sp.Price {
				shouldAppend = false
			}
		}
		if shouldAppend {
			fs.SealHistory = append(fs.SealHistory, sp)
			if len(fs.SealHistory) > maxFocusSealPts {
				fs.SealHistory = fs.SealHistory[len(fs.SealHistory)-maxFocusSealPts:]
			}
		}
		h.quotes[code] = qCopy
	}

	if len(ticks) > 0 {
		fs.TicksFetchedAt = now.Format(time.RFC3339Nano)
		var largeBuy, largeSell float64
		var largeCnt int
		for _, tk := range ticks {
			if tk.IsLargeOrder {
				largeCnt++
				switch tk.Side {
				case "B":
					largeBuy += tk.AmountYuan
				case "S":
					largeSell += tk.AmountYuan
				}
			}
		}
		fs.LargeBuyYuan = model.Round2(largeBuy)
		fs.LargeSellYuan = model.Round2(largeSell)
		fs.NetLargeYuan = model.Round2(largeBuy - largeSell)
		fs.LargeOrderCnt = largeCnt
		if len(ticks) > maxFocusTicks {
			fs.RecentTicks = append([]model.FocusTick(nil), ticks[len(ticks)-maxFocusTicks:]...)
		} else {
			fs.RecentTicks = append([]model.FocusTick(nil), ticks...)
		}
	}

	// A direct lookup can return a quote without enrolling it in L3.
	if h.excludedFromFocusLocked(code) {
		delete(h.focus, code)
	}
	fs.UpdatedAt = now
	if !detail {
		return nil
	}
	cp := cloneFocusState(fs, true)
	return &cp
}

func (h *HotStore) excludedFromFocusLocked(code string) bool {
	return h.universeST[code] || h.poolST[code] || model.IsSTStock(h.quotes[code].Name)
}

// rebuildFocusLocked refreshes the dynamic L3 focus pool (limit-up + broken + watchlist + rolling).
func (h *HotStore) rebuildFocusLocked() {
	tagMap := make(map[string]map[string]struct{})
	metaBoard := make(map[string]int)
	metaOpen := make(map[string]int)
	metaInd := make(map[string]string)
	metaName := make(map[string]string)

	addTag := func(code, tag string) {
		if _, ok := tagMap[code]; !ok {
			tagMap[code] = make(map[string]struct{})
		}
		tagMap[code][tag] = struct{}{}
	}

	for code := range h.watchlist {
		addTag(code, "watchlist")
	}
	for _, item := range h.pools[model.PoolLimitUp] {
		addTag(item.Code, "limit_up")
		metaBoard[item.Code] = item.BoardHeight
		metaOpen[item.Code] = item.OpenCount
		metaInd[item.Code] = item.Industry
		metaName[item.Code] = item.Name
	}
	for _, item := range h.pools[model.PoolBroken] {
		addTag(item.Code, "broken")
		if metaOpen[item.Code] < item.OpenCount {
			metaOpen[item.Code] = item.OpenCount
		}
		if metaInd[item.Code] == "" {
			metaInd[item.Code] = item.Industry
		}
		if metaName[item.Code] == "" {
			metaName[item.Code] = item.Name
		}
	}
	// Also detect live limit-up / broken stocks directly from L1 quotes before EastMoney pool updates.
	for code, q := range h.quotes {
		if model.IsAtLimitUp(q) {
			addTag(code, "limit_up")
			if metaName[code] == "" {
				metaName[code] = q.Name
			}
		} else if model.TouchedLimitUpButBroken(q) {
			addTag(code, "broken")
			if metaName[code] == "" {
				metaName[code] = q.Name
			}
		}
	}

	for code := range h.rolling {
		addTag(code, "rolling")
	}
	next := make(map[string]*model.FocusStockState, len(tagMap))
	for code, group := range tagMap {
		if h.excludedFromFocusLocked(code) {
			continue
		}
		tags := make([]string, 0, len(group))
		for tag := range group {
			tags = append(tags, tag)
		}
		sort.Strings(tags)
		fs, exists := h.focus[code]
		if !exists {
			fs = &model.FocusStockState{Code: code}
		}
		fs.Tags = tags
		fs.FocusWindow = h.rolling[code]
		if metaName[code] != "" {
			fs.Name = metaName[code]
		}
		if metaInd[code] != "" {
			fs.Industry = metaInd[code]
		}
		if metaBoard[code] > 0 {
			fs.BoardHeight = metaBoard[code]
		}
		if metaOpen[code] > 0 {
			fs.OpenCount = metaOpen[code]
		}
		if q, ok := h.quotes[code]; ok {
			qCopy := q
			fs.Quote = &qCopy
			if fs.Name == "" {
				fs.Name = q.Name
			}
			fs.Bid1SealYuan = model.Round2(q.Bids[0].Price * float64(q.Bids[0].VolumeLots) * 100)
			if q.FloatMarketCapYuan > 0 {
				fs.SealFloatRatio = math.Round(fs.Bid1SealYuan/q.FloatMarketCapYuan*10000) / 10000
			}
		}
		next[code] = fs
	}
	h.focus = next
}

// Overview returns the last pure-computed market overview stored in hot state.
// Before an explicit computation it returns a raw projection whose sentiment is explicitly
// unavailable (nil score), never a fabricated 60.0 default.
func (h *HotStore) Overview() model.MarketOverview {
	h.mu.RLock()
	defer h.mu.RUnlock()
	if !h.hasOverview {
		return h.rawOverviewLocked()
	}
	return cloneOverview(h.computedOverview)
}

func (h *HotStore) rawOverviewLocked() model.MarketOverview {
	indicesCopy := make([]model.IndexQuote, len(h.indices))
	copy(indicesCopy, h.indices)
	buckets := emptyDistribution()
	var up, down, flat, luQuotes, ldQuotes, brQuotes int
	var totalAmountYuan float64
	for _, q := range h.quotes {
		if q.Price <= 0 {
			continue
		}
		totalAmountYuan += q.AmountYuan
		isLU := model.IsAtLimitUp(q)
		isLD := model.IsAtLimitDown(q)
		if isLU {
			luQuotes++
		}
		if isLD {
			ldQuotes++
		}
		if model.TouchedLimitUpButBroken(q) {
			brQuotes++
		}
		switch {
		case q.PctChange > 0.001:
			up++
		case q.PctChange < -0.001:
			down++
		default:
			flat++
		}
		switch {
		case isLD:
			buckets[0].Count++
		case q.PctChange < -7:
			buckets[1].Count++
		case q.PctChange < -5:
			buckets[2].Count++
		case q.PctChange < -3:
			buckets[3].Count++
		case q.PctChange < -0.001:
			buckets[4].Count++
		case q.PctChange <= 0.001:
			buckets[5].Count++
		case isLU:
			buckets[10].Count++
		case q.PctChange <= 3:
			buckets[6].Count++
		case q.PctChange <= 5:
			buckets[7].Count++
		case q.PctChange <= 7:
			buckets[8].Count++
		default:
			buckets[9].Count++
		}
	}
	luCount := len(h.pools[model.PoolLimitUp])
	if !h.poolKnown[model.PoolLimitUp] {
		luCount = luQuotes
	}
	brCount := len(h.pools[model.PoolBroken])
	if !h.poolKnown[model.PoolBroken] {
		brCount = brQuotes
	}
	ldCount := len(h.pools[model.PoolLimitDown])
	if !h.poolKnown[model.PoolLimitDown] {
		ldCount = ldQuotes
	}
	var maxBoard int
	for _, item := range h.pools[model.PoolLimitUp] {
		if item.BoardHeight > maxBoard {
			maxBoard = item.BoardHeight
		}
	}
	var prevAvg float64
	if prevPool := h.pools[model.PoolPrevLimitUp]; len(prevPool) > 0 {
		var sum float64
		for _, item := range prevPool {
			sum += item.PctChange
		}
		prevAvg = model.Round2(sum / float64(len(prevPool)))
	}
	blinkRate := 0.0
	if luCount+brCount > 0 {
		blinkRate = math.Round(float64(brCount)/float64(luCount+brCount)*10000) / 10000
	}
	ov := model.MarketOverview{
		TradeDate:           h.tradeDate,
		Phase:               h.phase,
		UpdatedAt:           h.updatedAt,
		Indices:             indicesCopy,
		TotalStocks:         up + down + flat,
		UpCount:             up,
		DownCount:           down,
		FlatCount:           flat,
		LimitUpCount:        luCount,
		LimitDownCount:      ldCount,
		BrokenCount:         brCount,
		BlinkRate:           blinkRate,
		MaxBoardHeight:      maxBoard,
		PrevZTAvgPct:        prevAvg,
		TotalAmountYi:       model.Round2(totalAmountYuan / 1e8),
		SentimentScore:      nil,
		FormulaVersion:      "market.sentiment.v2",
		SentimentStage:      "unavailable",
		SentimentStageLabel: "暂无数据",
		SentimentQuality:    "missing",
		SentimentSTScope:    "include_st",
		SentimentComponents: &model.SentimentComponents{},
		Distribution:        buckets,
	}
	if h.quoteQuality != nil {
		q := *h.quoteQuality
		q.Missing = append([]string(nil), h.quoteQuality.Missing...)
		ov.QuoteQuality = &q
	}
	if len(h.poolMeta) > 0 {
		ov.PoolQuality = make(map[string]model.PoolQuality, len(h.poolMeta))
		for pt, meta := range h.poolMeta {
			ov.PoolQuality[string(pt)] = meta
		}
	}
	return ov
}

// SetComputedOverview stores the pure-computed overview for the current hot state.
func (h *HotStore) SetComputedOverview(ov model.MarketOverview) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.computedOverview = cloneOverview(ov)
	h.hasOverview = true
}

// OverviewInputs snapshots raw hot state values for pure indicator computation.
func (h *HotStore) OverviewInputs(stScope, snapshotID string) model.OverviewInputs {
	h.mu.RLock()
	defer h.mu.RUnlock()
	if stScope == "" {
		stScope = "include_st"
	}
	indices := append([]model.IndexQuote(nil), h.indices...)
	quotes := make([]model.StockQuote, 0, len(h.quotes))
	codes := make([]string, 0, len(h.quotes))
	for code := range h.quotes {
		codes = append(codes, code)
	}
	sort.Strings(codes)
	for _, code := range codes {
		quotes = append(quotes, cloneQuote(h.quotes[code]))
	}
	pools := make(map[model.PoolType][]model.LimitPoolItem, len(h.pools))
	for pt, items := range h.pools {
		cp := make([]model.LimitPoolItem, len(items))
		copy(cp, items)
		pools[pt] = cp
	}
	poolKnown := make(map[model.PoolType]bool, len(h.poolKnown))
	for pt, known := range h.poolKnown {
		poolKnown[pt] = known
	}
	var quoteQuality *model.QuoteQuality
	if h.quoteQuality != nil {
		q := *h.quoteQuality
		q.Missing = append([]string(nil), h.quoteQuality.Missing...)
		quoteQuality = &q
	}
	var poolQuality map[string]model.PoolQuality
	if len(h.poolMeta) > 0 {
		poolQuality = make(map[string]model.PoolQuality, len(h.poolMeta))
		for pt, meta := range h.poolMeta {
			poolQuality[string(pt)] = meta
		}
	}
	return model.OverviewInputs{
		TradeDate:    h.tradeDate,
		Phase:        h.phase,
		UpdatedAt:    h.updatedAt,
		Indices:      indices,
		Quotes:       quotes,
		Pools:        pools,
		PoolKnown:    poolKnown,
		QuoteQuality: quoteQuality,
		PoolQuality:  poolQuality,
		STScope:      stScope,
		SnapshotID:   snapshotID,
	}
}

func cloneQuote(q model.StockQuote) model.StockQuote {
	cp := q
	cp.MainNetInflow = cloneFloatPtr(q.MainNetInflow)
	cp.SuperLargeInflow = cloneFloatPtr(q.SuperLargeInflow)
	return cp
}

func cloneOverview(ov model.MarketOverview) model.MarketOverview {
	cp := ov
	cp.Indices = append([]model.IndexQuote(nil), ov.Indices...)
	cp.Distribution = append([]model.DistributionBucket(nil), ov.Distribution...)
	cp.SentimentScore = cloneFloatPtr(ov.SentimentScore)
	cp.SentimentMissingReasons = append([]string(nil), ov.SentimentMissingReasons...)
	if ov.SentimentComponents != nil {
		comp := *ov.SentimentComponents
		comp.BreadthScore = cloneFloatPtr(comp.BreadthScore)
		comp.LimitStrengthScore = cloneFloatPtr(comp.LimitStrengthScore)
		comp.SealSuccessScore = cloneFloatPtr(comp.SealSuccessScore)
		comp.PrevZTPremiumScore = cloneFloatPtr(comp.PrevZTPremiumScore)
		cp.SentimentComponents = &comp
	}
	if ov.QuoteQuality != nil {
		q := *ov.QuoteQuality
		q.Missing = append([]string(nil), ov.QuoteQuality.Missing...)
		cp.QuoteQuality = &q
	}
	if len(ov.PoolQuality) > 0 {
		cp.PoolQuality = make(map[string]model.PoolQuality, len(ov.PoolQuality))
		for k, v := range ov.PoolQuality {
			cp.PoolQuality[k] = v
		}
	}
	return cp
}

func (h *HotStore) Sectors(kind model.SectorKind, limit int) []model.SectorInfo {
	h.mu.RLock()
	defer h.mu.RUnlock()
	src := h.industries
	if kind == model.SectorConcept {
		src = h.concepts
	}
	if limit > 0 && len(src) > limit {
		src = src[:limit]
	}
	out := make([]model.SectorInfo, len(src))
	copy(out, src)
	return out
}

func (h *HotStore) Pool(poolType model.PoolType) []model.LimitPoolItem {
	h.mu.RLock()
	defer h.mu.RUnlock()
	src := h.pools[poolType]
	out := make([]model.LimitPoolItem, len(src))
	copy(out, src)
	return out
}

func (h *HotStore) IntradaySentiment() []model.SentimentPoint {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make([]model.SentimentPoint, len(h.intradaySentiment))
	copy(out, h.intradaySentiment)
	return out
}

func (h *HotStore) Alerts(limit int) []model.AlertEvent {
	h.mu.RLock()
	defer h.mu.RUnlock()
	src := h.alerts
	if limit > 0 && len(src) > limit {
		src = src[:limit]
	}
	out := make([]model.AlertEvent, len(src))
	copy(out, src)
	return out
}

func (h *HotStore) FocusCodes() []string {
	h.mu.RLock()
	defer h.mu.RUnlock()
	codes := make([]string, 0, len(h.focus))
	for c, fs := range h.focus {
		if len(fs.Tags) == 1 && fs.Tags[0] == "adhoc" {
			continue
		}
		codes = append(codes, c)
	}
	sort.Strings(codes)
	return codes
}

func cloneFocusState(fs *model.FocusStockState, includeHistory bool) model.FocusStockState {
	cp := *fs
	cp.GainTriggers = append([]model.GainTrigger(nil), fs.GainTriggers...)
	if len(fs.Tags) > 0 {
		cp.Tags = append([]string(nil), fs.Tags...)
	}
	if fs.Quote != nil {
		q := cloneQuote(*fs.Quote)
		cp.Quote = &q
	}
	if includeHistory {
		if len(fs.SealHistory) > 0 {
			cp.SealHistory = append([]model.SealPoint(nil), fs.SealHistory...)
		}
		if len(fs.RecentTicks) > 0 {
			cp.RecentTicks = append([]model.FocusTick(nil), fs.RecentTicks...)
		}
	} else {
		cp.RecentTicks = nil
		cp.SealHistory = nil
	}
	return cp
}

func (h *HotStore) FocusList() []model.FocusStockState {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make([]model.FocusStockState, 0, len(h.focus))
	for _, fs := range h.focus {
		// Omit heavy tick arrays from summary list view to keep payload compact.
		out = append(out, cloneFocusState(fs, false))
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].BoardHeight != out[j].BoardHeight {
			return out[i].BoardHeight > out[j].BoardHeight
		}
		return out[i].Bid1SealYuan > out[j].Bid1SealYuan
	})
	return out
}

func (h *HotStore) IsFocus(code string) bool {
	h.mu.RLock()
	defer h.mu.RUnlock()
	_, ok := h.focus[code]
	return ok
}

func (h *HotStore) FocusDetail(code string) (*model.FocusStockState, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	fs, ok := h.focus[code]
	if !ok {
		return nil, false
	}
	cp := cloneFocusState(fs, true)
	return &cp, true
}

func (h *HotStore) Quote(code string) (model.StockQuote, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	q, ok := h.quotes[code]
	return q, ok
}

func cloneFloatPtr(v *float64) *float64 {
	if v == nil {
		return nil
	}
	cp := *v
	return &cp
}

func applyMoneyFlow(q *model.StockQuote, main, super *float64) {
	q.MainNetInflow = cloneFloatPtr(main)
	q.SuperLargeInflow = cloneFloatPtr(super)
	switch {
	case main != nil && super != nil:
		q.MoneyFlowStatus = "ok"
	case main != nil || super != nil:
		q.MoneyFlowStatus = "partial"
	default:
		q.MoneyFlowStatus = "unknown"
	}
}

// SnapshotQuotes returns a copy of all live quotes for verification and publishing.
func (h *HotStore) SnapshotQuotes() []model.StockQuote {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make([]model.StockQuote, 0, len(h.quotes))
	for _, q := range h.quotes {
		out = append(out, q)
	}
	return out
}

func (h *HotStore) Stats() (quotesCnt, focusCnt int) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return len(h.quotes), len(h.focus)
}

// ApplyLiveTicks only clones the full detail for an actual subscriber.
func (h *HotStore) ApplyLiveTicks(day, code string, ticks []model.FocusTick, detail bool) (*model.FocusStockState, bool) {
	h.mu.Lock()
	defer h.mu.Unlock()
	fs := h.focus[code]
	if day != h.tradeDate || fs == nil || len(ticks) == 0 {
		return nil, false
	}
	if old := fs.RecentTicks; len(old) > 0 && old[len(old)-1].TickTime > ticks[len(ticks)-1].TickTime {
		return nil, false
	}
	if slices.Equal(fs.RecentTicks, ticks) {
		fs.TicksFetchedAt = time.Now().In(calendar.ShanghaiLoc).Format(time.RFC3339Nano)
		return nil, false
	}
	return h.updateFocusLocked(code, nil, ticks, detail), true
}
