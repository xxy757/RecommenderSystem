package scheduler

import (
	"context"
	"log/slog"
	"runtime/debug"
	"sync/atomic"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/store"
	"github.com/stockadvisor/server-go/internal/worker"
)

func runSafe(name string, fn func()) {
	defer func() {
		if r := recover(); r != nil {
			slog.Error("scheduler task panic recovered",
				"task", name,
				"panic", r,
				"stack", string(debug.Stack()),
			)
		}
	}()
	fn()
}

// Scheduler is the single trading-calendar-aware orchestration loop for the entire platform.
// Replaces both legacy scheduler.py and FastAPI's embedded BackgroundScheduler.
type Scheduler struct {
	lastInsight, viewVersion string
	cfg                      config.Config
	cal                      *calendar.Calendar
	hot                      *store.HotStore
	cold                     *store.ColdStore
	collector                *engine.Collector
	pyWorker                 *worker.PythonWorker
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
	s.collector.StartDay(ctx, effDate)
	s.hot.SetPhase(effDate, string(s.cal.Phase(now)))
	if _, err := s.collector.RestoreUniverseCache(ctx); err != nil {
		slog.Warn("restore universe cache failed", "err", err)
	}

	var (
		l1Running                 atomic.Bool
		l2Running                 atomic.Bool
		l3Running                 atomic.Bool
		ticksRunning, slowRunning atomic.Bool
	)

	// Run one non-blocking initial warm-up snapshot so desktop clients have fresh data immediately.
	go runSafe("startup_warmup", func() {
		day := effDate
		warmCtx, cancel := context.WithTimeout(ctx, 180*time.Second)
		defer cancel()
		if l1Running.CompareAndSwap(false, true) {
			func() {
				defer l1Running.Store(false)
				_ = s.collector.RefreshL1(warmCtx)
			}()
		}
		if day == s.hot.TradeDate() {
			if l2Running.CompareAndSwap(false, true) {
				func() {
					defer l2Running.Store(false)
					s.collector.RefreshL2(warmCtx, day)
				}()
			}
			if l3Running.CompareAndSwap(false, true) {
				func() {
					defer l3Running.Store(false)
					if s.cfg.EnableScheduler && s.cal.IsIntradayActive(now) {
						s.collector.RefreshFocusBooks(warmCtx, day)
					} else {
						s.collector.RefreshL3Focus(warmCtx, day)
					}
				}()
			}
			fetched, skipped, errs := s.collector.BackfillFocusKlines(warmCtx, 320)
			if fetched > 0 || skipped > 0 || errs > 0 {
				slog.Info("startup focus kline backfill finished",
					"trade_date", day, "fetched", fetched, "skipped", skipped, "errors", errs)
			}
		}
	})

	if !s.cfg.EnableScheduler {
		slog.Info("scheduler disabled by config (initial warm-up only)")
		<-ctx.Done()
		return
	}

	ticker := time.NewTicker(1 * time.Second)
	defer ticker.Stop()

	startupAt := time.Now().Truncate(time.Second)
	var (
		lastArchiveDay string
		lastWorkerDay  string
		lastL1         = startupAt
		lastL2         = startupAt
		lastL3         = startupAt
		lastUniverse   time.Time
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
			lt := t.In(calendar.ShanghaiLoc).Truncate(time.Second)
			today := lt.Format("2006-01-02")
			phase := s.cal.Phase(lt)
			eff := s.cal.EffectiveTradeDate(lt)
			if eff != effDate {
				s.collector.StartDay(ctx, eff)
				effDate = eff
			}
			s.hot.SetPhase(eff, string(phase))

			s.syncInsights(lt)
			if !s.cal.IsTradingDay(lt) {
				continue
			}

			hhmm := lt.Hour()*100 + lt.Minute()

			if (phase == calendar.PhasePreMarket || s.cal.IsIntradayActive(lt)) && time.Since(lastUniverse) >= 3*time.Minute {
				lastUniverse = time.Now()
				go runSafe("refresh_universe", func() {
					uCtx, cancel := context.WithTimeout(ctx, 160*time.Second)
					defer cancel()
					_ = s.collector.RefreshUniverse(uCtx)
				})
			}
			if s.cal.IsIntradayActive(lt) {
				for _, slow := range []bool{false, true} {
					running := &ticksRunning
					if slow {
						if lt.Second()%2 != 0 {
							continue
						}
						running = &slowRunning
					}
					if running.CompareAndSwap(false, true) {
						go runSafe("live_ticks", func() {
							defer running.Store(false)
							sub, cancel := context.WithTimeout(ctx, 5*time.Second)
							defer cancel()
							s.collector.RefreshLiveTicks(sub, eff, slow)
						})
					}
				}
				if lt.Sub(lastL1) >= l1Every && l1Running.CompareAndSwap(false, true) {
					lastL1 = lt
					go runSafe("refresh_l1", func() {
						defer l1Running.Store(false)
						cCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
						defer cancel()
						_ = s.collector.RefreshL1(cCtx)
					})
				}
				if lt.Sub(lastL2) >= l2Every && l2Running.CompareAndSwap(false, true) {
					lastL2 = lt
					day := today
					go runSafe("refresh_l2", func() {
						defer l2Running.Store(false)
						cCtx, cancel := context.WithTimeout(ctx, 25*time.Second)
						defer cancel()
						s.collector.RefreshL2(cCtx, day)
					})
				}
				if lt.Sub(lastL3) >= l3Every && l3Running.CompareAndSwap(false, true) {
					lastL3 = lt
					day := today
					go runSafe("refresh_l3_focus", func() {
						defer l3Running.Store(false)
						cCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
						defer cancel()
						s.collector.RefreshFocusBooks(cCtx, day)
					})
				}
			}

			// 15:15 Post-market full archival (indices, sentiment, sectors, 4 pools, L3 focus ticks)
			if hhmm >= 1515 && hhmm < 1545 && lastArchiveDay != today {
				lastArchiveDay = today
				deadline := time.Date(lt.Year(), lt.Month(), lt.Day(), 15, 45, 0, 0, calendar.ShanghaiLoc)
				day := today
				go runSafe("post_market_archive", func() {
					aCtx, cancel := context.WithDeadline(ctx, deadline)
					defer cancel()
					if err := s.collector.ArchivePostMarket(aCtx, day); err != nil {
						slog.Error("archive incomplete", "err", err)
					}
					if s.cfg.BackupDir != "" {
						if path, err := s.cold.BackupTo(aCtx, s.cfg.BackupDir, day, s.cfg.BackupKeepDays); err != nil {
							slog.Error("daily sqlite backup failed", "trade_date", day, "err", err)
						} else {
							slog.Info("daily sqlite backup completed", "trade_date", day, "path", path)
						}
					}
				})
			}

			// 15:45 One-shot Python ML/LLM recommendation worker
			if hhmm >= 1545 && hhmm <= 1630 && lastWorkerDay != today {
				lastWorkerDay = today
				if !s.cfg.EnableWorker {
					slog.Info("python worker disabled by config (collector-only mode)", "trade_date", today)
					continue
				}
				if err := s.pyWorker.TriggerAsync(today); err != nil {
					slog.Warn("scheduled python worker trigger skipped", "err", err)
				}
			}
		}
	}
}
