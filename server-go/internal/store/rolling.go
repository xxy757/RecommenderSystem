package store

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
)

type GainRule struct {
	Days    int
	Percent float64
}
type FocusRules struct {
	Hold  int
	Gains []GainRule
}

func DefaultRules() FocusRules {
	return FocusRules{10, []GainRule{{5, 20}, {10, 30}}}
}

func window(cal *calendar.Calendar, date, reason string, hold int) model.FocusWindow {
	t, _ := time.ParseInLocation(time.DateOnly, date, calendar.ShanghaiLoc)
	for hold > 0 {
		t = t.AddDate(0, 0, 1)
		if cal.IsTradingDay(t) {
			hold--
		}
	}
	return model.FocusWindow{LastTriggerDate: date, ExpiresOn: t.Format(time.DateOnly), TriggerReason: reason}
}

// Evaluate only complete exchange sessions, including the close before the first return.
func (s *ColdStore) Rolling(ctx context.Context, cal *calendar.Calendar, date string, rules FocusRules) (map[string]model.FocusWindow, error) {
	t, err := time.ParseInLocation(time.DateOnly, date, calendar.ShanghaiLoc)
	if err != nil {
		return nil, err
	}
	n := 0
	for _, r := range rules.Gains {
		n = max(n, r.Days)
	}
	days := make([]string, rules.Hold+n+1)
	idx := map[string]int{}
	for i := len(days) - 1; i >= 0; i-- {
		days[i] = t.Format(time.DateOnly)
		idx[days[i]] = i
		t = cal.PrevTradingDay(t)
	}
	result := map[string]model.FocusWindow{}
	put := func(code, day, reason string) {
		if _, ok := idx[day]; ok && day > result[code].LastTriggerDate {
			result[code] = window(cal, day, reason, rules.Hold)
		}
	}
	query := `SELECT stock_code,trade_date,reason FROM hub_focus_signals WHERE trade_date BETWEEN ?1 AND ?2
 UNION ALL SELECT stock_code,trade_date,pool_type FROM hub_limit_pools WHERE trade_date BETWEEN ?1 AND ?2 AND pool_type IN ('limit_up','broken')`
	if s.tableExists(ctx, "daily_limit_up") {
		query += ` UNION ALL SELECT stock_code,trade_date,'limit_up' FROM daily_limit_up WHERE trade_date BETWEEN ?1 AND ?2`
	}
	rows, err := s.db.QueryContext(ctx, query, days[n], date)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var code, day, reason string
		if err := rows.Scan(&code, &day, &reason); err != nil {
			return nil, err
		}
		put(code, day, reason)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	rows, err = s.db.QueryContext(ctx, `SELECT stock_code,trade_date,close_price,
 coalesce(dividend,0),coalesce(new_shares,0),coalesce(payment,0)
 FROM hub_daily_bars LEFT JOIN hub_adjustments USING(trade_date,stock_code)
 WHERE trade_date BETWEEN ? AND ? AND close_price>0 ORDER BY trade_date`, days[0], date)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	type price struct{ close, factor float64 }
	prices := map[string][]price{}
	for rows.Next() {
		var code, day string
		var closePrice, dividend, shares, payment float64
		if err := rows.Scan(&code, &day, &closePrice, &dividend, &shares, &payment); err != nil {
			return nil, err
		}
		i, ok := idx[day]
		if !ok {
			continue
		}
		if prices[code] == nil {
			prices[code] = make([]price, len(days))
		}
		p := prices[code]
		p[i].close = closePrice
		if i > 0 && p[i-1].close > 0 {
			base := (p[i-1].close - dividend + payment) / (1 + shares)
			if base > 0 {
				p[i].factor = closePrice / base
			}
		}
		if i < n {
			continue
		}
		for _, r := range rules.Gains {
			gain := 1.0
			for _, v := range p[i-r.Days+1 : i+1] {
				gain *= v.factor
			}
			if (gain-1)*100 >= r.Percent-1e-9 {
				put(code, day, fmt.Sprintf("gain_%dd", r.Days))
				break
			}
		}
	}
	return result, rows.Err()
}

func (h *HotStore) RestoreRolling(day string, active map[string]model.FocusWindow) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.tradeDate != day {
		return
	}
	for code, w := range h.rolling {
		if w.LastTriggerDate > active[code].LastTriggerDate {
			active[code] = w
		}
	}
	h.rolling = active
	h.rebuildFocusLocked()
}

func (h *HotStore) TradeDate() string {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return h.tradeDate
}

// Persist new touches once, not every time a snapshot repeats the same trade.
func (s *ColdStore) RecordTouches(ctx context.Context, h *HotStore, cal *calendar.Calendar, hold int) error {
	h.mu.RLock()
	day := h.tradeDate
	pending := map[string]model.FocusWindow{}
	for code, fs := range h.focus {
		if h.rolling[code].LastTriggerDate == day || (len(fs.Tags) == 1 && fs.Tags[0] == "adhoc") {
			continue
		}
		if q := fs.Quote; q != nil && QuoteOn(*q, day) {
			if provider.IsAtLimitUp(*q) {
				pending[code] = window(cal, day, "limit_up", hold)
				continue
			}
			if provider.TouchedLimitUpButBroken(*q) {
				pending[code] = window(cal, day, "broken", hold)
				continue
			}
		}
		for _, tag := range fs.Tags {
			if tag == "limit_up" || tag == "broken" {
				pending[code] = window(cal, day, tag, hold)
				break
			}
		}
	}
	h.mu.RUnlock()
	if len(pending) == 0 {
		return nil
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	for code, w := range pending {
		if _, err := tx.ExecContext(ctx, "INSERT OR IGNORE INTO hub_focus_signals VALUES(?,?,?)", day, code, w.TriggerReason); err != nil {
			return err
		}
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.tradeDate == day {
		for code, w := range pending {
			h.rolling[code] = w
		}
		h.rebuildFocusLocked()
	}
	return nil
}

func QuoteOn(q model.StockQuote, day string) bool {
	return strings.HasPrefix(q.QuoteTime, strings.ReplaceAll(day, "-", ""))
}

func (s *ColdStore) SaveCloses(ctx context.Context, h *HotStore, day string) error {
	h.mu.RLock()
	bars := make(map[string]model.StockQuote, len(h.quotes))
	collect := func(q model.StockQuote) {
		if QuoteOn(q, day) && len(q.QuoteTime) >= 12 && q.QuoteTime[8:12] >= "1500" && q.Price > 0 {
			if q.QuoteTime > bars[q.Code].QuoteTime {
				bars[q.Code] = q
			}
		}
	}
	for _, q := range h.quotes {
		collect(q)
	}
	for _, fs := range h.focus {
		if fs.Quote != nil {
			collect(*fs.Quote)
		}
	}
	h.mu.RUnlock()
	if len(bars) == 0 {
		return fmt.Errorf("no closing quotes for %s", day)
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	stmt, err := tx.PrepareContext(ctx, "INSERT OR REPLACE INTO hub_daily_bars VALUES(?,?,?,?,?,?,?,?)")
	if err != nil {
		return err
	}
	defer stmt.Close()
	for _, q := range bars {
		if _, err = stmt.ExecContext(ctx, day, q.Code, q.Open, q.High, q.Low, q.Price, q.VolumeLots*100, q.AmountYuan); err != nil {
			return err
		}
	}
	return tx.Commit()
}
