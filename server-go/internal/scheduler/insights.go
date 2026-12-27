package scheduler

import (
	"context"
	"fmt"
	"log/slog"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/store"
)

// The host only reacts to jobs. Trading-day and retry decisions live here.
func insightSlot(t time.Time) (string, string) {
	t = t.In(calendar.ShanghaiLoc)
	m := t.Hour()*60 + t.Minute()
	switch {
	case m >= 555 && m < 565:
		return "live", fmt.Sprintf("live-%d", t.Unix()/10)
	case m >= 565 && m < 570:
		if m == 565 && t.Second() < 5 {
			return "", ""
		}
		if m < 567 {
			return "final", "final-925"
		}
		return "final", "final-927"
	case m >= 570 && m < 930:
		return "final", "final-930"
	case m >= 930:
		for _, minute := range []int{1290, 1140, 1020, 960, 930} {
			if m >= minute {
				return "close", fmt.Sprintf("close-%d", minute)
			}
		}
	}
	return "", ""
}

func (s *Scheduler) syncInsights(t time.Time) {
	dir := s.cfg.InsightsDir
	if dir == "" {
		return
	}
	if v := store.InsightVersion(dir); v != "" && v != s.viewVersion {
		s.viewVersion = v
		s.collector.NotifyInsights(v)
	}
	if !s.cal.IsTradingDay(t) {
		return
	}
	phase, slot := insightSlot(t)
	day := t.In(calendar.ShanghaiLoc).Format(time.DateOnly)
	if slot == "" || day+slot == s.lastInsight {
		return
	}
	var codes []string
	var seats []string
	if phase == "live" {
		for _, code := range s.hot.FocusCodes() {
			codes = append(codes, code+map[string]string{"sh": ".SH", "sz": ".SZ", "bj": ".BJ"}[model.MarketPrefix(code)])
		}
		if len(codes) == 0 {
			return
		}
	} else if phase == "close" && s.cold != nil {
		if followed, err := s.cold.GetFollowedSeats(context.Background()); err == nil {
			for _, f := range followed {
				if f.SeatKind == "dept" && f.SeatID != "" {
					seats = append(seats, f.SeatID)
				}
			}
		}
	}
	if err := store.RequestInsights(dir, day, phase, codes, seats...); err != nil {
		slog.Warn("cannot dispatch insights", "phase", phase, "err", err)
	}
	s.lastInsight = day + slot
}
