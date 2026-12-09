package calendar

import (
	"testing"
	"time"
)

func TestCalendarPhasesAndHolidays(t *testing.T) {
	cal := New("")

	// 2026-12-08 is a Tuesday (trading day).
	cases := []struct {
		ts     string
		phase  MarketPhase
		active bool
	}{
		{"2026-12-08T09:05:00+08:00", PhaseClosed, false},
		{"2026-12-08T09:12:00+08:00", PhasePreMarket, false},
		{"2026-12-08T09:25:00+08:00", PhaseMorning, true},
		{"2026-12-08T11:30:00+08:00", PhaseMorning, true},
		{"2026-12-08T12:00:00+08:00", PhaseMiddayBreak, false},
		{"2026-12-08T13:00:00+08:00", PhaseAfternoon, true},
		{"2026-12-08T15:00:00+08:00", PhaseAfternoon, true},
		{"2026-12-08T15:30:00+08:00", PhasePostMarket, false},
		{"2026-12-08T19:00:00+08:00", PhaseClosed, false},
		// Weekend (Saturday 2026-12-05)
		{"2026-12-05T10:30:00+08:00", PhaseClosed, false},
		// Statutory National Day holiday (2026-10-01 Thursday)
		{"2026-10-01T10:30:00+08:00", PhaseClosed, false},
	}

	for _, tc := range cases {
		tm, err := time.Parse(time.RFC3339, tc.ts)
		if err != nil {
			t.Fatalf("parse %s: %v", tc.ts, err)
		}
		if got := cal.Phase(tm); got != tc.phase {
			t.Errorf("Phase(%s) = %s, want %s", tc.ts, got, tc.phase)
		}
		if got := cal.IsIntradayActive(tm); got != tc.active {
			t.Errorf("IsIntradayActive(%s) = %v, want %v", tc.ts, got, tc.active)
		}
	}
}

func TestEffectiveTradeDate(t *testing.T) {
	cal := New("")

	// Before 09:10 on Tuesday 2026-12-08 -> Monday 2026-12-07
	earlyTue, _ := time.Parse(time.RFC3339, "2026-12-08T08:50:00+08:00")
	if got := cal.EffectiveTradeDate(earlyTue); got != "2026-12-07" {
		t.Errorf("EffectiveTradeDate(earlyTue) = %s, want 2026-12-07", got)
	}

	// After 09:10 on Tuesday 2026-12-08 -> 2026-12-08
	openTue, _ := time.Parse(time.RFC3339, "2026-12-08T09:15:00+08:00")
	if got := cal.EffectiveTradeDate(openTue); got != "2026-12-08" {
		t.Errorf("EffectiveTradeDate(openTue) = %s, want 2026-12-08", got)
	}

	// Sunday 2026-12-06 -> Friday 2026-12-04
	sun, _ := time.Parse(time.RFC3339, "2026-12-06T14:00:00+08:00")
	if got := cal.EffectiveTradeDate(sun); got != "2026-12-04" {
		t.Errorf("EffectiveTradeDate(sun) = %s, want 2026-12-04", got)
	}
}
