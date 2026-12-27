package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"runtime/debug"
	"sync"
	"syscall"
	"time"
	_ "time/tzdata"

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
	tdxSmoke := flag.Bool("tdx-smoke", false, "Run a one-shot TDX TCP backup provider check and exit")
	configFile := flag.String("config-file", os.Getenv("HUB_CONFIG_FILE"), "Required KEY=VALUE runtime config file (fails closed if missing)")
	flag.Parse()

	if *configFile != "" {
		if err := config.LoadFileRequired(*configFile); err != nil {
			fmt.Fprintf(os.Stderr, "config load failed: %v\n", err)
			os.Exit(1)
		}
	}

	cfg := config.Load()
	logCloser, err := setupLogger(cfg.LogFile, cfg.LogQuietStdout)
	if err != nil {
		fmt.Fprintf(os.Stderr, "logger setup failed: %v\n", err)
		os.Exit(1)
	}
	if logCloser != nil {
		defer logCloser.Close()
	}

	cal := calendar.New(cfg.HolidayFile)
	tencentProv := provider.NewTencentProvider("")
	emProv := provider.NewEastMoneyProvider("", "", time.Duration(cfg.EastMoneyMinIntervalMs)*time.Millisecond)
	// TDXProvider is lazy: construction never dials or blocks startup.
	tdxProv := provider.NewTDXProvider(cfg.TDXHosts, time.Duration(cfg.TDXTimeoutMs)*time.Millisecond)

	if *tdxSmoke {
		runTDXSmoke(cal, tdxProv, cfg.LargeOrderThreshold)
		return
	}
	if *smoke {
		runSmoke(cal, tencentProv, emProv, cfg.LargeOrderThreshold)
		return
	}

	var quoteProv provider.QuoteProvider = tencentProv
	var hubProv provider.HubDataProvider = emProv
	tdxMode := provider.NormalizeFailoverMode(cfg.TDXMode)
	if tdxMode == provider.FailoverAuto || tdxMode == provider.FailoverTDXOnly {
		quoteProv = provider.NewFailoverQuoteProvider(tencentProv, tdxProv, tdxMode)
		hubProv = provider.NewFailoverHubProvider(emProv, tdxProv, tdxMode)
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
	collector := engine.NewCollector(quoteProv, hubProv, hot, cold, cal, wsHub, cfg.LargeOrderThreshold)
	collector.Selected = wsHub.Selected
	if tdxMode != provider.FailoverOff {
		collector.FastTicks = tdxProv
		collector.PriorityTicks = provider.NewTDXProvider(cfg.TDXHosts, time.Duration(cfg.TDXTimeoutMs)*time.Millisecond)
	}
	if tdxMode != provider.FailoverTDXOnly {
		collector.SlowTicks = emProv
		collector.AuctionMinutes = emProv
	}
	collector.Rules = store.FocusRules{RuleVersion: "focus.rolling.v1", Hold: cfg.FocusHold, Gains: []store.GainRule{{Days: cfg.ShortDays, Percent: cfg.ShortGain}, {Days: cfg.LongDays, Percent: cfg.LongGain}}}
	collector.SentimentVersion = cfg.SentimentVersion
	collector.SentimentSTScope = cfg.SentimentSTScope
	if cfg.HiThinkKey != "" {
		collector.Universe = provider.HiThink{Key: cfg.HiThinkKey}.FetchUniverse
	}
	var pyWorker *worker.PythonWorker
	if cfg.EnableWorker {
		pyWorker = worker.NewPythonWorker(cfg.PythonBin, cfg.PipelineScript, time.Duration(cfg.WorkerTimeoutMin)*time.Minute)
		pyWorker.DBPath = cfg.DBPath
		pyWorker.Gate = cold
	}
	sched := scheduler.New(cfg, cal, hot, cold, collector, pyWorker)

	handler := api.NewHandler(cfg, cal, hot, cold, collector, quoteProv, hubProv, pyWorker, wsHub)
	httpSrv := &http.Server{
		Addr:              cfg.ListenAddr,
		Handler:           handler,
		ReadHeaderTimeout: 10 * time.Second,
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	go sched.Run(ctx)

	go func() {
		slog.Info("service listening",
			"addr", cfg.ListenAddr,
			"db_path", cfg.DBPath,
			"trade_date", effDate,
			"scheduler", cfg.EnableScheduler,
			"worker", cfg.EnableWorker,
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

func runTDXSmoke(cal *calendar.Calendar, tdx *provider.TDXProvider, largeThresh float64) {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	tradeDate := cal.EffectiveTradeDate(time.Now())
	report := map[string]any{
		"provider":   tdx.Name(),
		"trade_date": tradeDate,
	}

	host, rtt, err := tdx.SelectFastestHost(ctx)
	if err != nil {
		report["probe_error"] = err.Error()
	} else {
		report["selected_host"] = host
		report["probe_rtt_ms"] = rtt.Milliseconds()
	}

	quotes, qErr := tdx.FetchQuotes(ctx, []string{"000001", "600519"})
	report["quotes_count"] = len(quotes)
	if qErr != nil {
		report["quotes_error"] = qErr.Error()
	}
	if len(quotes) > 0 {
		report["quote_sample"] = quotes[0]
	}

	indices, iErr := tdx.FetchIndices(ctx)
	report["indices_count"] = len(indices)
	if iErr != nil {
		report["indices_error"] = iErr.Error()
	}

	ticks, tErr := tdx.FetchStockTicks(ctx, "000001", tradeDate, 200, largeThresh)
	largeCnt := 0
	for _, tk := range ticks {
		if tk.IsLargeOrder {
			largeCnt++
		}
	}
	report["ticks_count"] = len(ticks)
	report["large_order_count"] = largeCnt
	if tErr != nil {
		report["ticks_error"] = tErr.Error()
	}
	report["health"] = tdx.Health()

	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(report)
}

const (
	maxLogBytes    = 20 * 1024 * 1024
	maxLogArchives = 7
)

type rotatingLogWriter struct {
	mu       sync.Mutex
	path     string
	file     *os.File
	size     int64
	maxBytes int64
	maxKeep  int
}

func (w *rotatingLogWriter) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.file == nil {
		return 0, io.ErrClosedPipe
	}
	if w.maxBytes > 0 && w.size+int64(len(p)) > w.maxBytes {
		if err := w.rotate(); err != nil {
			return 0, err
		}
	}
	n, err := w.file.Write(p)
	w.size += int64(n)
	return n, err
}

func (w *rotatingLogWriter) rotate() error {
	if w.file != nil {
		_ = w.file.Close()
		w.file = nil
	}
	for i := w.maxKeep; i >= 1; i-- {
		src := fmt.Sprintf("%s.%d", w.path, i)
		if i == w.maxKeep {
			_ = os.Remove(src)
			continue
		}
		dst := fmt.Sprintf("%s.%d", w.path, i+1)
		_ = os.Rename(src, dst)
	}
	_ = os.Rename(w.path, fmt.Sprintf("%s.1", w.path))
	f, err := os.OpenFile(w.path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return err
	}
	w.file = f
	w.size = 0
	return nil
}

func (w *rotatingLogWriter) Close() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.file == nil {
		return nil
	}
	err := w.file.Close()
	w.file = nil
	return err
}

func setupLogger(logFile string, quietStdout bool) (io.Closer, error) {
	if logFile == "" {
		var dst io.Writer = os.Stdout
		if quietStdout {
			dst = io.Discard
		}
		slog.SetDefault(slog.New(slog.NewTextHandler(dst, &slog.HandlerOptions{Level: slog.LevelInfo})))
		return nil, nil
	}
	if err := os.MkdirAll(filepath.Dir(logFile), 0o700); err != nil {
		return nil, fmt.Errorf("create log dir: %w", err)
	}
	f, err := os.OpenFile(logFile, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return nil, fmt.Errorf("open log file: %w", err)
	}
	var size int64
	if info, err := f.Stat(); err == nil {
		size = info.Size()
	}
	rot := &rotatingLogWriter{
		path:     logFile,
		file:     f,
		size:     size,
		maxBytes: maxLogBytes,
		maxKeep:  maxLogArchives,
	}
	var dst io.Writer = rot
	if !quietStdout {
		dst = io.MultiWriter(os.Stdout, rot)
	}
	slog.SetDefault(slog.New(slog.NewJSONHandler(dst, &slog.HandlerOptions{Level: slog.LevelInfo})))

	// Capture any unrecoverable Go runtime fatal crash into the same encrypted
	// log directory (mode 0600) so docker logging driver "none" never swallows traces.
	crashPath := filepath.Join(filepath.Dir(logFile), "crash.log")
	if cf, cerr := os.OpenFile(crashPath, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600); cerr == nil {
		if serr := debug.SetCrashOutput(cf, debug.CrashOptions{}); serr != nil {
			slog.Warn("set crash output failed", "err", serr)
		}
		_ = cf.Close()
	}

	return rot, nil
}
