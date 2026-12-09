package scheduler

import (
	"context"
	"log/slog"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/store"
	"github.com/stockadvisor/server-go/internal/worker"
)

// Scheduler is the single trading-calendar-aware orchestration loop for the entire platform.
// Replaces both legacy scheduler.py and FastAPI's embedded BackgroundScheduler.
type Scheduler struct {
	cfg       config.Config
	cal       *calendar.Calendar
	hot       *store.HotStore
	cold      *store.ColdStore
	collector *engine.Collector
	pyWorker  *worker.PythonWorker
}

// New constructs the single hub scheduler.
func New(
	cfg config.Config,
	cal *calendar.Calendar,
	hot *store.HotStore,
	cold *store.ColdStore,
	collector *engine.Collector,
	pyWorker *worker.PythonWorker,
) *Scheduler {
	return &Scheduler{
		cfg:       cfg,
		cal:       cal,
		hot:       hot,
		cold:      cold,
		collector: collector,
		pyWorker:  pyWorker,
	}
}

// Run executes startup warm-up and the continuous calendar-gated schedule until ctx is canceled.
func (s *Scheduler) Run(ctx context.Context) {
	// Load persisted watchlist into HotStore on startup.
	if wl, err := s.cold.GetWatchlist(ctx); err == nil && len(wl) > 0 {
		s.hot.SetWatchlist(wl)
	}

	now := time.Now().In(calendar.ShanghaiLoc)
	effDate := s.cal.EffectiveTradeDate(now)
	s.hot.SetPhase(effDate, string(s.cal.Phase(now)))

	// Run one non-blocking initial warm-up snapshot so desktop clients have fresh data immediately.
	go func() {
		warmCtx, cancel := context.WithTimeout(ctx, 45*time.Second)
		defer cancel()
		_ = s.collector.RefreshL1(warmCtx)
		s.collector.RefreshL2(warmCtx, effDate)
		s.collector.RefreshL3Focus(warmCtx, effDate)
	}()

	if !s.cfg.EnableScheduler {
		slog.Info("scheduler disabled by config (initial warm-up only)")
		<-ctx.Done()
		return
	}

	ticker := time.NewTicker(1 * time.Second)
	defer ticker.Stop()

	var (
		lastResetDay    string
		lastArchiveDay  string
		lastWorkerDay   string
		lastL1          time.Time
		lastL2          time.Time
		lastL3          time.Time
		lastUniverse    time.Time
	)

	l1Every := time.Duration(s.cfg.L1IntervalSec) * time.Second
	l2Every := time.Duration(s.cfg.L2IntervalSec) * time.Second
	l3Every := time.Duration(s.cfg.L3IntervalSec) * time.Second

	for {
		select {
		case <-ctx.Done():
			slog.Info("scheduler stopped")
			return
		case t := <-ticker.C:
			lt := t.In(calendar.ShanghaiLoc)
			today := lt.Format("2006-01-02")
			phase := s.cal.Phase(lt)
			eff := s.cal.EffectiveTradeDate(lt)
			s.hot.SetPhase(eff, string(phase))

			if !s.cal.IsTradingDay(lt) {
				continue
			}

			hhmm := lt.Hour()*100 + lt.Minute()

			// 09:10 Pre-market reset
			if phase == calendar.PhasePreMarket && lastResetDay != today {
				lastResetDay = today
				s.hot.ResetForNewDay(today)
				go func(d string) {
					rCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
					defer cancel()
					_ = s.collector.RefreshUniverse(rCtx)
				}(today)
				slog.Info("pre-market day reset done", "trade_date", today)
			}

			// Intraday tiered loops (09:15-11:32 & 12:58-15:05)
			if s.cal.IsIntradayActive(lt) {
				if time.Since(lastUniverse) >= 3*time.Minute {
					lastUniverse = time.Now()
					go func() {
						uCtx, cancel := context.WithTimeout(ctx, 25*time.Second)
						defer cancel()
						_ = s.collector.RefreshUniverse(uCtx)
					}()
				}
				if time.Since(lastL1) >= l1Every {
					lastL1 = time.Now()
					go func() {
						cCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
						defer cancel()
						_ = s.collector.RefreshL1(cCtx)
					}()
				}
				if time.Since(lastL2) >= l2Every {
					lastL2 = time.Now()
					go func(d string) {
						cCtx, cancel := context.WithTimeout(ctx, 25*time.Second)
						defer cancel()
						s.collector.RefreshL2(cCtx, d)
					}(today)
				}
				if time.Since(lastL3) >= l3Every {
					lastL3 = time.Now()
					go func(d string) {
						cCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
						defer cancel()
						s.collector.RefreshL3Focus(cCtx, d)
					}(today)
				}
			}

			// 15:15 Post-market full archival (indices, sentiment, sectors, 4 pools, L3 focus ticks)
			if hhmm >= 1515 && hhmm < 1545 && lastArchiveDay != today {
				lastArchiveDay = today
				go func(d string) {
					aCtx, cancel := context.WithTimeout(ctx, 10*time.Minute)
					defer cancel()
					_ = s.collector.ArchivePostMarket(aCtx, d)
				}(today)
			}

			// 15:45 One-shot Python ML/LLM recommendation worker
			if hhmm >= 1545 && hhmm <= 1630 && lastWorkerDay != today {
				lastWorkerDay = today
				if err := s.pyWorker.TriggerAsync(today); err != nil {
					slog.Warn("scheduled python worker trigger skipped", "err", err)
				}
			}
		}
	}
}
