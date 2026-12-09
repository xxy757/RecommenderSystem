package calendar

import (
	"encoding/json"
	"os"
	"time"
)

// MarketPhase describes the current A-share intraday/post-market lifecycle phase.
type MarketPhase string

const (
	PhaseClosed       MarketPhase = "closed"
	PhasePreMarket    MarketPhase = "pre_market"    // 09:10 - 09:15
	PhaseMorning      MarketPhase = "morning"       // 09:15 - 11:32 (incl. call auction)
	PhaseMiddayBreak  MarketPhase = "midday_break"  // 11:32 - 12:58
	PhaseAfternoon    MarketPhase = "afternoon"     // 12:58 - 15:05
	PhasePostMarket   MarketPhase = "post_market"   // 15:05 - 16:30 (archival + worker window)
)

// ShanghaiLoc is the canonical China Standard Time (UTC+8) location.
var ShanghaiLoc = time.FixedZone("Asia/Shanghai", 8*3600)

// Calendar manages A-share trading days and intraday session gating.
type Calendar struct {
	holidays map[string]struct{}
}

// New creates an A-share trading calendar with built-in 2025-2027 mainland China
// market holidays plus an optional JSON override file (array of "YYYY-MM-DD").
func New(overrideFile string) *Calendar {
	c := &Calendar{
		holidays: make(map[string]struct{}),
	}
	for _, d := range builtinHolidays {
		c.holidays[d] = struct{}{}
	}
	if overrideFile != "" {
		if raw, err := os.ReadFile(overrideFile); err == nil {
			var extra []string
			if json.Unmarshal(raw, &extra) == nil {
				for _, d := range extra {
					if len(d) == 10 {
						c.holidays[d] = struct{}{}
					}
				}
			}
		}
	}
	return c
}

// IsTradingDay reports whether the date (in Asia/Shanghai) is an A-share trading day.
func (c *Calendar) IsTradingDay(t time.Time) bool {
	lt := t.In(ShanghaiLoc)
	wd := lt.Weekday()
	if wd == time.Saturday || wd == time.Sunday {
		return false
	}
	_, isHoliday := c.holidays[lt.Format("2006-01-02")]
	return !isHoliday
}

// Phase returns the exact A-share session phase for timestamp t.
func (c *Calendar) Phase(t time.Time) MarketPhase {
	lt := t.In(ShanghaiLoc)
	if !c.IsTradingDay(lt) {
		return PhaseClosed
	}
	hhmm := lt.Hour()*100 + lt.Minute()
	switch {
	case hhmm >= 910 && hhmm < 915:
		return PhasePreMarket
	case hhmm >= 915 && hhmm <= 1132:
		return PhaseMorning
	case hhmm > 1132 && hhmm < 1258:
		return PhaseMiddayBreak
	case hhmm >= 1258 && hhmm <= 1505:
		return PhaseAfternoon
	case hhmm > 1505 && hhmm <= 1630:
		return PhasePostMarket
	default:
		return PhaseClosed
	}
}

// IsIntradayActive reports whether intraday real-time collectors should be running.
func (c *Calendar) IsIntradayActive(t time.Time) bool {
	p := c.Phase(t)
	return p == PhaseMorning || p == PhaseAfternoon
}

// EffectiveTradeDate returns the most relevant trading date for now:
// - If today is a trading day and >= 09:10, returns today;
// - Otherwise walks backward to the most recent trading day.
func (c *Calendar) EffectiveTradeDate(now time.Time) string {
	lt := now.In(ShanghaiLoc)
	if c.IsTradingDay(lt) && (lt.Hour()*100+lt.Minute()) >= 910 {
		return lt.Format("2006-01-02")
	}
	return c.PrevTradingDay(lt).Format("2006-01-02")
}

// PrevTradingDay returns the nearest trading day strictly before t.
func (c *Calendar) PrevTradingDay(t time.Time) time.Time {
	cur := t.In(ShanghaiLoc).AddDate(0, 0, -1)
	for i := 0; i < 30; i++ {
		if c.IsTradingDay(cur) {
			return cur
		}
		cur = cur.AddDate(0, 0, -1)
	}
	return cur
}

// Built-in SSE/SZSE market closure dates (weekdays only; weekends handled automatically).
// Can be extended without recompiling via HUB_HOLIDAY_FILE.
var builtinHolidays = []string{
	// 2025
	"2025-01-01",
	"2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31", "2025-02-03", "2025-02-04",
	"2025-04-04",
	"2025-05-01", "2025-05-02", "2025-05-05",
	"2025-06-02",
	"2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06", "2025-10-07", "2025-10-08",
	// 2026
	"2026-01-01", "2026-01-02",
	"2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
	"2026-04-06",
	"2026-05-01", "2026-05-04", "2026-05-05",
	"2026-06-19",
	"2026-09-25",
	"2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
	// 2027 (statutory baseline; refine with exchange notice via HUB_HOLIDAY_FILE)
	"2027-01-01",
	"2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11",
	"2027-04-05",
	"2027-05-03", "2027-05-04", "2027-05-05",
	"2027-06-09",
	"2027-09-15",
	"2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07",
}
