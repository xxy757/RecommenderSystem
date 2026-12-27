package engine

import (
	"context"
	"log/slog"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

type TickSource interface {
	FetchStockTicks(context.Context, string, string, int, float64) ([]model.FocusTick, error)
}

type liveState struct {
	mu                                   sync.Mutex
	active                               map[string]time.Time
	fast, slow, priority, view, slowView int
	last                                 map[string]focusRow
	fullAt                               time.Time
	archivedAt                           time.Time
}

type focusRow struct {
	Code  string  `json:"code"`
	Price float64 `json:"price"`
	Pct   float64 `json:"pct"`
	Seal  float64 `json:"seal"`
	Net   float64 `json:"net"`
	Open  int     `json:"open"`
	Tags  string  `json:"tags"`
}

func (c *Collector) markActive(code string) {
	l := &c.live
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.active == nil {
		l.active = map[string]time.Time{}
	}
	l.active[code] = c.now().Add(12 * time.Second)
}
func (c *Collector) selected() []string {
	if c.Selected != nil {
		return c.Selected()
	}
	return nil
}

// Rotate priority separately so a busy stock cannot starve the pool.
func (l *liveState) batch(now time.Time, codes, selected []string, slow, emOnly bool) []string {
	l.mu.Lock()
	defer l.mu.Unlock()
	var eligible, viewed, active []string
	for _, code := range codes {
		if slow != (emOnly || model.MarketPrefix(code) == "bj") {
			continue
		}
		eligible = append(eligible, code)
		if slices.Contains(selected, code) {
			viewed = append(viewed, code)
		}
		if until, ok := l.active[code]; ok {
			if now.Before(until) {
				active = append(active, code)
			} else {
				delete(l.active, code)
			}
		}
	}
	var result []string
	take := func(pool []string, pos *int, limit int) {
		for n := 0; n < len(pool) && len(result) < limit; n++ {
			*pos %= len(pool)
			code := pool[*pos]
			*pos++
			if !slices.Contains(result, code) {
				result = append(result, code)
			}
		}
	}
	if slow {
		if len(viewed) > 0 && l.slow%2 == 0 {
			// Alternate the selected security with the regular rotation.
			take(viewed, &l.slowView, 1)
			l.slow++
		} else if len(eligible) > 0 {
			result = append(result, eligible[(l.slow/2)%len(eligible)])
			l.slow += 2 - l.slow%2
		}
		return result
	}
	take(viewed, &l.view, 6)
	take(active, &l.priority, 6)
	take(eligible, &l.fast, 22)
	return result
}

func (c *Collector) RefreshLiveTicks(ctx context.Context, day string, slow bool) {
	src := c.FastTicks
	if slow {
		src = c.SlowTicks
	}
	if src == nil || day != c.hot.TradeDate() {
		return
	}
	batch := c.live.batch(c.now(), c.hot.FocusCodes(), c.selected(), slow, c.FastTicks == nil)
	// Keep the first six positions (viewed and active) on a separate connection.
	// Split at eleven to keep either connection below the measured serial budget.
	if !slow && c.PriorityTicks != nil && len(batch) > 11 {
		var jobs sync.WaitGroup
		jobs.Add(1)
		go func(priority []string) {
			defer jobs.Done()
			defer func() {
				if err := recover(); err != nil {
					slog.Error("priority ticks panic", "error", err)
				}
			}()
			c.collectTicks(ctx, day, c.PriorityTicks, priority)
		}(batch[:11])
		defer jobs.Wait()
		batch = batch[11:]
	}
	c.collectTicks(ctx, day, src, batch)
}

func (c *Collector) collectTicks(ctx context.Context, day string, src TickSource, codes []string) {
	fetchCtx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	var save []model.FocusTick
	selected := c.selected()
	for _, code := range codes {
		if fetchCtx.Err() != nil || day != c.hot.TradeDate() {
			break
		}
		if !c.hot.IsFocus(code) {
			continue
		}
		ticks, err := src.FetchStockTicks(fetchCtx, code, day, 300, c.largeOrderThreshold)
		if day != c.hot.TradeDate() {
			return
		}
		if c.Coverage != nil {
			c.Coverage.RecordL3TickFetch(code, len(ticks), err)
		}
		if err != nil || len(ticks) == 0 {
			continue
		}
		state, changed := c.hot.ApplyLiveTicks(day, code, ticks, slices.Contains(selected, code))
		if !changed {
			continue
		}
		save = append(save, ticks...)
		if state != nil {
			c.emit("focus:"+code, state)
		}
	}
	if len(save) > 0 {
		if err := c.cold.SaveFocusTicks(ctx, save); err != nil {
			slog.Warn("persist ticks", "err", err)
		}
	}
}

// Keep the prior approximate archive cadence independent of faster WS refreshes.
func (l *liveState) archiveDue(now time.Time) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	if now.Sub(l.archivedAt) < 5*time.Second {
		return false
	}
	l.archivedAt = now
	return true
}

func (c *Collector) pushFocusUpdates(day string) {
	selected := c.selected()
	for _, code := range selected {
		if state, ok := c.hot.FocusDetail(code); ok {
			c.emit("focus:"+code, state)
		}
	}
	if c.bus == nil {
		return
	}
	list := c.hot.FocusList()
	now := c.now()
	l := &c.live
	l.mu.Lock()
	full := now.Sub(l.fullAt) >= 30*time.Second
	if full {
		l.fullAt = now
	}
	current := make(map[string]focusRow, len(list))
	updates := make([]focusRow, 0, len(list))
	membership := len(l.last) != len(list)
	for _, s := range list {
		r := focusRow{Code: s.Code, Seal: s.Bid1SealYuan, Net: s.NetLargeYuan, Open: s.OpenCount, Tags: strings.Join(s.Tags, ",")}
		if s.Quote != nil {
			r.Price = s.Quote.Price
			r.Pct = s.Quote.PctChange
		}
		prior, ok := l.last[s.Code]
		if !ok || prior.Tags != r.Tags {
			membership = true
		}
		if full || prior != r {
			updates = append(updates, r)
		}
		current[s.Code] = r
	}
	l.last = current
	l.mu.Unlock()
	if len(updates) > 0 || membership {
		c.emit("focus_updates", map[string]any{"trade_date": day, "items": updates, "membership": membership, "count": len(list)})
	}
}
