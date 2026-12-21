package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/stockadvisor/server-go/internal/api"
	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/scheduler"
	"github.com/stockadvisor/server-go/internal/store"
	"github.com/stockadvisor/server-go/internal/worker"
)

func main() {
	smoke := flag.Bool("smoke", false, "Run a one-shot live connectivity check against Tencent & EastMoney providers and exit")
	flag.Parse()

	logger := slog.New(slog.NewTextHandler(os.Stdout, &slog.HandlerOptions{Level: slog.LevelInfo}))
	slog.SetDefault(logger)

	cfg := config.Load()
	cal := calendar.New(cfg.HolidayFile)
	tencentProv := provider.NewTencentProvider("")
	emProv := provider.NewEastMoneyProvider("", "", time.Duration(cfg.EastMoneyMinIntervalMs)*time.Millisecond)

	if *smoke {
		runSmoke(cal, tencentProv, emProv, cfg.LargeOrderThreshold)
		return
	}

	if cfg.APIToken == "" {
		slog.Warn("HUB_API_TOKEN is empty; non-loopback requests will be rejected with 403 (set HUB_API_TOKEN for remote access)")
	}

	cold, err := store.OpenSQLite(cfg.DBPath)
	if err != nil {
		slog.Error("failed to open sqlite store", "db_path", cfg.DBPath, "err", err)
		os.Exit(1)
	}
	defer cold.Close()

	effDate := cal.EffectiveTradeDate(time.Now())
	hot := store.NewHotStore(effDate, 0)
	wsHub := api.NewWSHub(cfg.AllowedOrigins)
	collector := engine.NewCollector(tencentProv, emProv, hot, cold, cal, wsHub, cfg.LargeOrderThreshold)
	collector.Rules = store.FocusRules{RuleVersion: "focus.rolling.v1", Hold: cfg.FocusHold, Gains: []store.GainRule{{Days: cfg.ShortDays, Percent: cfg.ShortGain}, {Days: cfg.LongDays, Percent: cfg.LongGain}}}
	collector.SentimentVersion = cfg.SentimentVersion
	collector.SentimentSTScope = cfg.SentimentSTScope
	if cfg.HiThinkKey != "" {
		collector.Universe = provider.HiThink{Key: cfg.HiThinkKey}.FetchUniverse
	}
	pyWorker := worker.NewPythonWorker(cfg.PythonBin, cfg.PipelineScript, time.Duration(cfg.WorkerTimeoutMin)*time.Minute)
	pyWorker.DBPath = cfg.DBPath
	pyWorker.Gate = cold
	sched := scheduler.New(cfg, cal, hot, cold, collector, pyWorker)

	handler := api.NewHandler(cfg, cal, hot, cold, collector, tencentProv, emProv, pyWorker, wsHub)
	httpSrv := &http.Server{
		Addr:              cfg.ListenAddr,
		Handler:           handler,
		ReadHeaderTimeout: 10 * time.Second,
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	go sched.Run(ctx)

	go func() {
		slog.Info("StockAdvisor Go Data Hub listening",
			"addr", cfg.ListenAddr,
			"db_path", cfg.DBPath,
			"trade_date", effDate,
			"scheduler", cfg.EnableScheduler,
		)
		if err := httpSrv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			slog.Error("http server error", "err", err)
			stop()
		}
	}()

	<-ctx.Done()
	slog.Info("shutting down gracefully...")
	shutCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = httpSrv.Shutdown(shutCtx)
}

func runSmoke(cal *calendar.Calendar, tp *provider.TencentProvider, em *provider.EastMoneyProvider, largeThresh float64) {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	tradeDate := cal.EffectiveTradeDate(time.Now())
	report := map[string]any{
		"trade_date": tradeDate,
		"phase":      string(cal.Phase(time.Now())),
	}

	indices, err := tp.FetchIndices(ctx)
	if err != nil {
		fmt.Fprintf(os.Stderr, "tencent indices failed: %v\n", err)
		os.Exit(1)
	}
	report["indices_count"] = len(indices)

	zt, err := em.FetchLimitPool(ctx, tradeDate, model.PoolLimitUp)
	if err != nil {
		fmt.Fprintf(os.Stderr, "eastmoney ZT pool failed: %v\n", err)
		os.Exit(1)
	}
	zb, err := em.FetchLimitPool(ctx, tradeDate, model.PoolBroken)
	if err != nil {
		fmt.Fprintf(os.Stderr, "eastmoney ZB pool failed: %v\n", err)
		os.Exit(1)
	}
	dt, err := em.FetchLimitPool(ctx, tradeDate, model.PoolLimitDown)
	if err != nil {
		fmt.Fprintf(os.Stderr, "eastmoney DT pool failed: %v\n", err)
		os.Exit(1)
	}
	prevZT, _ := em.FetchLimitPool(ctx, tradeDate, model.PoolPrevLimitUp)
	concepts, err := em.FetchSectors(ctx, model.SectorConcept)
	if err != nil {
		fmt.Fprintf(os.Stderr, "eastmoney concept sectors failed: %v\n", err)
		os.Exit(1)
	}

	report["limit_up_count"] = len(zt)
	report["broken_count"] = len(zb)
	report["limit_down_count"] = len(dt)
	report["prev_limit_up_count"] = len(prevZT)
	report["concept_sectors_count"] = len(concepts)

	if len(zt) > 0 {
		sampleCode := zt[0].Code
		qs, qErr := tp.FetchQuotes(ctx, []string{sampleCode})
		ticks, tErr := em.FetchStockTicks(ctx, sampleCode, tradeDate, 200, largeThresh)
		largeCnt := 0
		for _, tk := range ticks {
			if tk.IsLargeOrder {
				largeCnt++
			}
		}
		report["focus_sample"] = map[string]any{
			"code":              sampleCode,
			"name":              zt[0].Name,
			"quote_ok":          qErr == nil && len(qs) == 1,
			"ticks_count":       len(ticks),
			"large_order_count": largeCnt,
			"ticks_err":         fmt.Sprint(tErr),
		}
	}

	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(report)
}
