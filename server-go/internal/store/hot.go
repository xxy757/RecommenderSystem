package store

import (
	"fmt"
	"math"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
)

const (
	maxIntradayPoints = 300
	maxHotAlerts      = 300
	maxFocusSealPts   = 600
	maxFocusTicks     = 600
)

// HotStore holds low-memory real-time intraday state protected by an RWMutex.
// Designed for 2C2G hosts: ~5400 full-market L1 quotes + 150 L3 focus stocks use < 25MB RAM.
type HotStore struct {
	mu                sync.RWMutex
	tradeDate         string
	phase             string
	indices           []model.IndexQuote
	quotes            map[string]model.StockQuote
	universeCodes     []string
	moneyFlow         map[string][2]float64 // [main, super_large]
	industries        []model.SectorInfo
	concepts          []model.SectorInfo
	pools             map[model.PoolType][]model.LimitPoolItem
	intradaySentiment []model.SentimentPoint
	alerts            []model.AlertEvent
	alertSeen         map[string]struct{}
	watchlist         map[string]struct{}
	focus             map[string]*model.FocusStockState
	maxFocusStocks    int
	updatedAt         time.Time
}

// NewHotStore initializes an empty in-memory intraday store.
func NewHotStore(tradeDate string, maxFocusStocks int) *HotStore {
	if maxFocusStocks <= 0 {
		maxFocusStocks = 150
	}
	return &HotStore{
		tradeDate:      tradeDate,
		phase:          "closed",
		quotes:         make(map[string]model.StockQuote, 5600),
		moneyFlow:      make(map[string][2]float64, 5600),
		pools:          make(map[model.PoolType][]model.LimitPoolItem),
		alertSeen:      make(map[string]struct{}, maxHotAlerts),
		watchlist:      make(map[string]struct{}),
		focus:          make(map[string]*model.FocusStockState, maxFocusStocks),
		maxFocusStocks: maxFocusStocks,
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
	h.intradaySentiment = nil
	h.alerts = nil
	h.alertSeen = make(map[string]struct{}, maxHotAlerts)
	h.pools = make(map[model.PoolType][]model.LimitPoolItem)
	h.focus = make(map[string]*model.FocusStockState, h.maxFocusStocks)
	for code := range h.watchlist {
		h.focus[code] = &model.FocusStockState{
			Code: code,
			Tags: []string{"watchlist"},
		}
	}
}

func (h *HotStore) SetPhase(tradeDate, phase string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if tradeDate != "" {
		h.tradeDate = tradeDate
	}
	h.phase = phase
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

func (h *HotStore) SetUniverse(stocks []provider.UniverseStock) {
	h.mu.Lock()
	defer h.mu.Unlock()
	codes := make([]string, 0, len(stocks))
	for _, s := range stocks {
		codes = append(codes, s.Code)
		h.moneyFlow[s.Code] = [2]float64{s.MainNetInflow, s.SuperLargeInflow}
		if q, ok := h.quotes[s.Code]; ok {
			q.MainNetInflow = s.MainNetInflow
			q.SuperLargeInflow = s.SuperLargeInflow
			h.quotes[s.Code] = q
		}
	}
	h.universeCodes = codes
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

	now := time.Now()
	nowStr := now.Format("15:04:05")
	if deltaAlertYuan <= 0 {
		deltaAlertYuan = 5_000_000
	}

	var generated []model.AlertEvent
	for _, q := range quotes {
		if mf, ok := h.moneyFlow[q.Code]; ok {
			q.MainNetInflow = mf[0]
			q.SuperLargeInflow = mf[1]
		}

		if prev, existed := h.quotes[q.Code]; existed && prev.Price > 0 && q.Price > 0 {
			wasLU := provider.IsAtLimitUp(prev)
			isLU := provider.IsAtLimitUp(q)
			deltaAmt := q.AmountYuan - prev.AmountYuan

			if !wasLU && isLU {
				generated = append(generated, model.AlertEvent{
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
				})
			} else if wasLU && !isLU {
				generated = append(generated, model.AlertEvent{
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
				})
			} else if deltaAmt >= deltaAlertYuan {
				dir := "大额放量"
				if q.OuterVolLots-prev.OuterVolLots > q.InnerVolLots-prev.InnerVolLots {
					dir = "瞬时大买扫货"
				} else if q.InnerVolLots-prev.InnerVolLots > q.OuterVolLots-prev.OuterVolLots {
					dir = "瞬时大卖砸盘"
				}
				generated = append(generated, model.AlertEvent{
					ID:         fmt.Sprintf("delta-vol-%s-%s", nowStr, q.Code),
					TradeDate:  h.tradeDate,
					EventTime:  nowStr,
					Code:       q.Code,
					Name:       q.Name,
					EventType:  "delta_large_order",
					EventName:  dir,
					Detail:     fmt.Sprintf("增量 %.0f万 @ %.2f (%.2f%%)", deltaAmt/10000, q.Price, q.PctChange),
					AmountYuan: provider.Round2(deltaAmt),
					PctChange:  q.PctChange,
					Source:     "delta",
					CreatedAt:  now,
				})
			}
		}

		h.quotes[q.Code] = q
		if fs, inFocus := h.focus[q.Code]; inFocus {
			qCopy := q
			fs.Quote = &qCopy
			fs.Name = q.Name
			fs.Bid1SealYuan = provider.Round2(q.Bids[0].Price * float64(q.Bids[0].VolumeLots) * 100)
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
	for i := range sectors {
		sectors[i].TradeDate = h.tradeDate
	}
	if kind == model.SectorIndustry {
		h.industries = sectors
	} else {
		h.concepts = sectors
	}
	h.updatedAt = time.Now()
}

func (h *HotStore) SetPool(poolType model.PoolType, items []model.LimitPoolItem) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.pools[poolType] = items
	if poolType == model.PoolLimitUp || poolType == model.PoolBroken {
		h.rebuildFocusLocked()
	}
	h.updatedAt = time.Now()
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

// RecordSentimentMinute appends or replaces the current minute's sentiment point.
func (h *HotStore) RecordSentimentMinute(timeLabel string) model.SentimentPoint {
	h.mu.Lock()
	defer h.mu.Unlock()

	ov := h.computeOverviewLocked()
	pt := model.SentimentPoint{
		TradeDate:      h.tradeDate,
		TimeLabel:      timeLabel,
		UpCount:        ov.UpCount,
		DownCount:      ov.DownCount,
		LimitUpCount:   ov.LimitUpCount,
		LimitDownCount: ov.LimitDownCount,
		BrokenCount:    ov.BrokenCount,
		BlinkRate:      ov.BlinkRate,
		MaxBoardHeight: ov.MaxBoardHeight,
		PrevZTAvgPct:   ov.PrevZTAvgPct,
		TotalAmountYi:  ov.TotalAmountYi,
		SentimentScore: ov.SentimentScore,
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

// UpdateFocusStockData updates L3 5-level seal trajectory + tick-by-tick large orders for one focus stock.
func (h *HotStore) UpdateFocusStockData(code string, q *model.StockQuote, ticks []model.FocusTick) *model.FocusStockState {
	h.mu.Lock()
	defer h.mu.Unlock()

	now := time.Now()
	fs, ok := h.focus[code]
	if !ok {
		fs = &model.FocusStockState{Code: code, Tags: []string{"adhoc"}}
		h.focus[code] = fs
	}
	if q != nil {
		qCopy := *q
		fs.Quote = &qCopy
		if q.Name != "" {
			fs.Name = q.Name
		}
		fs.Bid1SealYuan = provider.Round2(q.Bids[0].Price * float64(q.Bids[0].VolumeLots) * 100)
		if q.FloatMarketCapYuan > 0 {
			fs.SealFloatRatio = math.Round(fs.Bid1SealYuan/q.FloatMarketCapYuan*10000) / 10000
		}
		sp := model.SealPoint{
			Time:           now.Format("15:04:05"),
			Price:          q.Price,
			PctChange:      q.PctChange,
			Bid1Price:      q.Bids[0].Price,
			Bid1VolumeLots: q.Bids[0].VolumeLots,
			Bid1AmountYuan: fs.Bid1SealYuan,
			Ask1Price:      q.Asks[0].Price,
			Ask1VolumeLots: q.Asks[0].VolumeLots,
			IsSealed:       provider.IsAtLimitUp(*q),
		}
		fs.SealHistory = append(fs.SealHistory, sp)
		if len(fs.SealHistory) > maxFocusSealPts {
			fs.SealHistory = fs.SealHistory[len(fs.SealHistory)-maxFocusSealPts:]
		}
		h.quotes[code] = qCopy
	}

	if len(ticks) > 0 {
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
		fs.LargeBuyYuan = provider.Round2(largeBuy)
		fs.LargeSellYuan = provider.Round2(largeSell)
		fs.NetLargeYuan = provider.Round2(largeBuy - largeSell)
		fs.LargeOrderCnt = largeCnt
		if len(ticks) > maxFocusTicks {
			fs.RecentTicks = append([]model.FocusTick(nil), ticks[len(ticks)-maxFocusTicks:]...)
		} else {
			fs.RecentTicks = append([]model.FocusTick(nil), ticks...)
		}
	}

	fs.UpdatedAt = now
	cp := *fs
	return &cp
}

// rebuildFocusLocked refreshes the dynamic L3 focus pool (limit-up + broken + watchlist, capped at maxFocusStocks).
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
		if provider.IsAtLimitUp(q) {
			addTag(code, "limit_up")
			if metaName[code] == "" {
				metaName[code] = q.Name
			}
		} else if provider.TouchedLimitUpButBroken(q) {
			addTag(code, "broken")
			if metaName[code] == "" {
				metaName[code] = q.Name
			}
		}
	}

	// Prioritize watchlist -> multi-board limit-up -> limit-up -> broken, capped at maxFocusStocks.
	codes := make([]string, 0, len(tagMap))
	for code := range tagMap {
		codes = append(codes, code)
	}
	sort.Slice(codes, func(i, j int) bool {
		ci, cj := codes[i], codes[j]
		_, wi := tagMap[ci]["watchlist"]
		_, wj := tagMap[cj]["watchlist"]
		if wi != wj {
			return wi
		}
		if metaBoard[ci] != metaBoard[cj] {
			return metaBoard[ci] > metaBoard[cj]
		}
		_, li := tagMap[ci]["limit_up"]
		_, lj := tagMap[cj]["limit_up"]
		if li != lj {
			return li
		}
		return ci < cj
	})
	if len(codes) > h.maxFocusStocks {
		codes = codes[:h.maxFocusStocks]
	}

	next := make(map[string]*model.FocusStockState, len(codes))
	for _, code := range codes {
		tags := make([]string, 0, len(tagMap[code]))
		for t := range tagMap[code] {
			tags = append(tags, t)
		}
		sort.Strings(tags)

		fs, exists := h.focus[code]
		if !exists {
			fs = &model.FocusStockState{Code: code}
		}
		fs.Tags = tags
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
			fs.Bid1SealYuan = provider.Round2(q.Bids[0].Price * float64(q.Bids[0].VolumeLots) * 100)
			if q.FloatMarketCapYuan > 0 {
				fs.SealFloatRatio = math.Round(fs.Bid1SealYuan/q.FloatMarketCapYuan*10000) / 10000
			}
		}
		next[code] = fs
	}
	h.focus = next
}

// Overview computes the live macro market summary from hot state.
func (h *HotStore) Overview() model.MarketOverview {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return h.computeOverviewLocked()
}

func (h *HotStore) computeOverviewLocked() model.MarketOverview {
	buckets := []model.DistributionBucket{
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

	var up, down, flat, luFromQuotes, ldFromQuotes, brokenFromQuotes int
	var totalAmountYuan float64
	for _, q := range h.quotes {
		if q.Price <= 0 {
			continue
		}
		totalAmountYuan += q.AmountYuan
		isLU := provider.IsAtLimitUp(q)
		isLD := provider.IsAtLimitDown(q)
		if isLU {
			luFromQuotes++
		}
		if isLD {
			ldFromQuotes++
		}
		if provider.TouchedLimitUpButBroken(q) {
			brokenFromQuotes++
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

	// Prefer authoritative EastMoney pools when populated; fall back to live L1 calculations.
	luCount := len(h.pools[model.PoolLimitUp])
	if luCount == 0 {
		luCount = luFromQuotes
	}
	brokenCount := len(h.pools[model.PoolBroken])
	if brokenCount == 0 {
		brokenCount = brokenFromQuotes
	}
	ldCount := len(h.pools[model.PoolLimitDown])
	if ldCount == 0 {
		ldCount = ldFromQuotes
	}

	var maxBoard int
	for _, item := range h.pools[model.PoolLimitUp] {
		if item.BoardHeight > maxBoard {
			maxBoard = item.BoardHeight
		}
	}

	var prevZTAvg float64
	if prevPool := h.pools[model.PoolPrevLimitUp]; len(prevPool) > 0 {
		var sum float64
		for _, item := range prevPool {
			sum += item.PctChange
		}
		prevZTAvg = provider.Round2(sum / float64(len(prevPool)))
	}

	var blinkRate float64
	if luCount+brokenCount > 0 {
		blinkRate = math.Round(float64(brokenCount)/float64(luCount+brokenCount)*10000) / 10000
	}

	// Composite sentiment score [0, 100] combining breadth, limit-up ratio, low blink rate, and prev-ZT premium.
	score := computeSentimentScore(up, down, luCount, ldCount, blinkRate, prevZTAvg)

	indicesCopy := make([]model.IndexQuote, len(h.indices))
	copy(indicesCopy, h.indices)

	return model.MarketOverview{
		TradeDate:      h.tradeDate,
		Phase:          h.phase,
		UpdatedAt:      h.updatedAt,
		Indices:        indicesCopy,
		TotalStocks:    up + down + flat,
		UpCount:        up,
		DownCount:      down,
		FlatCount:      flat,
		LimitUpCount:   luCount,
		LimitDownCount: ldCount,
		BrokenCount:    brokenCount,
		BlinkRate:      blinkRate,
		MaxBoardHeight: maxBoard,
		PrevZTAvgPct:   prevZTAvg,
		TotalAmountYi:  provider.Round2(totalAmountYuan / 1e8),
		SentimentScore: score,
		Distribution:   buckets,
	}
}

func computeSentimentScore(up, down, lu, ld int, blinkRate, prevZTAvg float64) float64 {
	breadthScore := 50.0
	if up+down > 0 {
		breadthScore = float64(up) / float64(up+down) * 100.0
	}
	limitScore := 50.0
	if lu+ld > 0 {
		limitScore = float64(lu) / float64(lu+ld) * 100.0
	}
	sealScore := (1.0 - blinkRate) * 100.0
	prevScore := math.Max(0, math.Min(100, 50.0+prevZTAvg*8.0))

	composite := 0.35*breadthScore + 0.25*limitScore + 0.20*sealScore + 0.20*prevScore
	return provider.Round2(math.Max(0, math.Min(100, composite)))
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
	for c := range h.focus {
		codes = append(codes, c)
	}
	sort.Strings(codes)
	return codes
}

func (h *HotStore) FocusList() []model.FocusStockState {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make([]model.FocusStockState, 0, len(h.focus))
	for _, fs := range h.focus {
		cp := *fs
		// Omit heavy tick arrays from summary list view to keep payload compact.
		cp.RecentTicks = nil
		cp.SealHistory = nil
		out = append(out, cp)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].BoardHeight != out[j].BoardHeight {
			return out[i].BoardHeight > out[j].BoardHeight
		}
		return out[i].Bid1SealYuan > out[j].Bid1SealYuan
	})
	return out
}

func (h *HotStore) FocusDetail(code string) (*model.FocusStockState, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	fs, ok := h.focus[code]
	if !ok {
		return nil, false
	}
	cp := *fs
	cp.SealHistory = append([]model.SealPoint(nil), fs.SealHistory...)
	cp.RecentTicks = append([]model.FocusTick(nil), fs.RecentTicks...)
	return &cp, true
}

func (h *HotStore) Quote(code string) (model.StockQuote, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	q, ok := h.quotes[code]
	return q, ok
}

func (h *HotStore) Stats() (quotesCnt, focusCnt int) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return len(h.quotes), len(h.focus)
}
