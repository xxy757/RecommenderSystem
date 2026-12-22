package store

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
)

// GainRule and FocusRules are retained as store aliases for backward-compatible callers.
type GainRule = model.GainRule
type FocusRules = model.FocusRules

// DefaultRules returns the default rolling focus rules without duplicating decision logic.
func DefaultRules() FocusRules {
	return FocusRules{
		RuleVersion: "focus.rolling.v1",
		Hold:        10,
		Gains:       []GainRule{{Days: 5, Percent: 20}, {Days: 10, Percent: 30}},
	}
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

func rollingWindowDays(cal *calendar.Calendar, date string, rules model.FocusRules) ([]string, int, error) {
	t, err := time.ParseInLocation(time.DateOnly, date, calendar.ShanghaiLoc)
	if err != nil {
		return nil, 0, err
	}
	n := 0
	for _, r := range rules.Gains {
		if r.Days > n {
			n = r.Days
		}
	}
	length := rules.Hold + n + 1
	if length <= 0 {
		length = 1
	}
	days := make([]string, length)
	for i := len(days) - 1; i >= 0; i-- {
		days[i] = t.Format(time.DateOnly)
		t = cal.PrevTradingDay(t)
	}
	return days, n, nil
}

// LoadRollingInputs performs only SQL reads for the pure indicators.EvaluateRolling evaluator.
func (s *ColdStore) LoadRollingInputs(ctx context.Context, cal *calendar.Calendar, date string, rules model.FocusRules) ([]model.RollingSignal, []model.RollingBar, []model.RollingAdjustment, error) {
	days, n, err := rollingWindowDays(cal, date, rules)
	if err != nil {
		return nil, nil, nil, err
	}
	signalQuery := `SELECT stock_code,trade_date,reason FROM hub_focus_signals WHERE trade_date BETWEEN ?1 AND ?2
 UNION ALL SELECT stock_code,trade_date,pool_type FROM hub_limit_pools WHERE trade_date BETWEEN ?1 AND ?2 AND pool_type IN ('limit_up','broken')`
	if s.tableExists(ctx, "daily_limit_up") {
		signalQuery += ` UNION ALL SELECT stock_code,trade_date,'limit_up' FROM daily_limit_up WHERE trade_date BETWEEN ?1 AND ?2`
	}
	rows, err := s.db.QueryContext(ctx, signalQuery, days[n], date)
	if err != nil {
		return nil, nil, nil, err
	}
	var signals []model.RollingSignal
	for rows.Next() {
		var sig model.RollingSignal
		if err := rows.Scan(&sig.Code, &sig.TradeDate, &sig.Reason); err != nil {
			rows.Close()
			return nil, nil, nil, err
		}
		signals = append(signals, sig)
	}
	if err := rows.Err(); err != nil {
		rows.Close()
		return nil, nil, nil, err
	}
	rows.Close()

	barRows, err := s.db.QueryContext(ctx, `
		SELECT stock_code, trade_date, close_price
		FROM hub_daily_bars
		WHERE trade_date BETWEEN ? AND ? AND close_price > 0
		ORDER BY trade_date`, days[0], date)
	if err != nil {
		return nil, nil, nil, err
	}
	var bars []model.RollingBar
	for barRows.Next() {
		var bar model.RollingBar
		if err := barRows.Scan(&bar.Code, &bar.TradeDate, &bar.ClosePrice); err != nil {
			barRows.Close()
			return nil, nil, nil, err
		}
		bars = append(bars, bar)
	}
	if err := barRows.Err(); err != nil {
		barRows.Close()
		return nil, nil, nil, err
	}
	barRows.Close()

	adjRows, err := s.db.QueryContext(ctx, `
		SELECT stock_code, trade_date, COALESCE(dividend,0), COALESCE(new_shares,0), COALESCE(payment,0)
		FROM hub_adjustments
		WHERE trade_date BETWEEN ? AND ?
		ORDER BY trade_date`, days[0], date)
	if err != nil {
		return nil, nil, nil, err
	}
	var adjustments []model.RollingAdjustment
	for adjRows.Next() {
		var adj model.RollingAdjustment
		if err := adjRows.Scan(&adj.Code, &adj.TradeDate, &adj.Dividend, &adj.NewShares, &adj.Payment); err != nil {
			adjRows.Close()
			return nil, nil, nil, err
		}
		adjustments = append(adjustments, adj)
	}
	if err := adjRows.Err(); err != nil {
		adjRows.Close()
		return nil, nil, nil, err
	}
	adjRows.Close()
	return signals, bars, adjustments, nil
}

func (h *HotStore) RestoreRolling(day string, active map[string]model.FocusWindow) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.tradeDate != day {
		return
	}
	for code, w := range h.rolling {
		if w.LastTriggerDate > active[code].LastTriggerDate {
			w.MergeTriggers(active[code])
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
			if model.IsAtLimitUp(*q) {
				pending[code] = window(cal, day, "limit_up", hold)
				continue
			}
			if model.TouchedLimitUpButBroken(*q) {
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
			w.MergeTriggers(h.rolling[code])
			w.RecordTouch(day, w.TriggerReason)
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
