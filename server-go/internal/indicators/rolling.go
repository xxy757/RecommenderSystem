package indicators

import (
	"fmt"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
)

const VersionRollingV1 = "focus.rolling.v1"

// DefaultFocusRules returns the canonical rolling focus rule set.
func DefaultFocusRules() model.FocusRules {
	return model.FocusRules{
		RuleVersion: VersionRollingV1,
		Hold:        10,
		Gains:       []model.GainRule{{Days: 5, Percent: 20}, {Days: 10, Percent: 30}},
	}
}

// Window computes the trigger window expiry after hold complete exchange sessions.
func Window(cal *calendar.Calendar, date, reason string, hold int) model.FocusWindow {
	t, _ := time.ParseInLocation(time.DateOnly, date, calendar.ShanghaiLoc)
	for hold > 0 {
		t = t.AddDate(0, 0, 1)
		if cal.IsTradingDay(t) {
			hold--
		}
	}
	return model.FocusWindow{
		LastTriggerDate: date,
		ExpiresOn:       t.Format(time.DateOnly),
		TriggerReason:   reason,
	}
}

// EvaluateRolling is the pure rolling membership evaluator shared with Python history replay.
// It only consumes explicit signal/bar/adjustment values and never touches SQL, files or clocks.
func EvaluateRolling(
	cal *calendar.Calendar,
	date string,
	rules model.FocusRules,
	signals []model.RollingSignal,
	bars []model.RollingBar,
	adjustments []model.RollingAdjustment,
) (map[string]model.FocusWindow, error) {
	t, err := time.ParseInLocation(time.DateOnly, date, calendar.ShanghaiLoc)
	if err != nil {
		return nil, err
	}
	maxGainDays := 0
	for _, r := range rules.Gains {
		if r.Days > maxGainDays {
			maxGainDays = r.Days
		}
	}
	lenDays := rules.Hold + maxGainDays + 1
	if lenDays <= 0 {
		lenDays = 1
	}
	days := make([]string, lenDays)
	idx := make(map[string]int, lenDays)
	for i := len(days) - 1; i >= 0; i-- {
		days[i] = t.Format(time.DateOnly)
		idx[days[i]] = i
		t = cal.PrevTradingDay(t)
	}
	result := make(map[string]model.FocusWindow)
	put := func(code, day, reason string) {
		i, ok := idx[day]
		if !ok || i < maxGainDays {
			return
		}
		w := result[code]
		if day > w.LastTriggerDate {
			next := Window(cal, day, reason, rules.Hold)
			next.MergeTriggers(w)
			w = next
		}
		w.RecordTouch(day, reason)
		result[code] = w
	}
	for _, sig := range signals {
		put(sig.Code, sig.TradeDate, sig.Reason)
	}

	type adjKey struct{ day, code string }
	adj := make(map[adjKey]model.RollingAdjustment)
	for _, a := range adjustments {
		if _, ok := idx[a.TradeDate]; ok {
			adj[adjKey{a.TradeDate, a.Code}] = a
		}
	}

	type price struct{ close, factor float64 }
	prices := make(map[string][]price)
	for _, bar := range bars {
		i, ok := idx[bar.TradeDate]
		if !ok || bar.ClosePrice <= 0 {
			continue
		}
		if prices[bar.Code] == nil {
			prices[bar.Code] = make([]price, len(days))
		}
		p := prices[bar.Code]
		p[i].close = bar.ClosePrice
		if i > 0 && p[i-1].close > 0 {
			a := adj[adjKey{bar.TradeDate, bar.Code}]
			base := (p[i-1].close - a.Dividend + a.Payment) / (1 + a.NewShares)
			if base > 0 {
				p[i].factor = bar.ClosePrice / base
			}
		}
		if i < maxGainDays {
			continue
		}
		for _, r := range rules.Gains {
			if r.Days <= 0 || i-r.Days+1 < 0 {
				continue
			}
			gain := 1.0
			for _, v := range p[i-r.Days+1 : i+1] {
				gain *= v.factor
			}
			if (gain-1)*100 >= r.Percent-1e-9 {
				put(bar.Code, bar.TradeDate, fmt.Sprintf("gain_%dd", r.Days))
				// The primary reason can be a touch even when both gains qualify.
				w := result[bar.Code]
				hit := model.GainTrigger{GainRule: r, TradeDate: bar.TradeDate}
				found := false
				for j, prev := range w.GainTriggers {
					if prev.GainRule == r {
						w.GainTriggers[j] = hit
						found = true
						break
					}
				}
				if !found {
					w.GainTriggers = append(w.GainTriggers, hit)
				}
				result[bar.Code] = w
			}
		}
	}
	return result, nil
}
