package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io/fs"
	"math"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
)

const defaultTradeDate = "2026-12-08"

type benchConfig struct {
	Tiers          []int
	UniverseSize   int
	L1Cycles       int
	L3Cycles       int
	TicksPerStock  int
	TradeDate      string
	BaseDir        string
	SkipArchive    bool
	MissingEvery   int
	QuoteFailEvery int
	TickEmptyEvery int
	TickFailEvery  int
}

type syntheticQuoteProvider struct {
	day          string
	focusMax     int
	missingEvery int
	failEvery    int
	mu           sync.Mutex
	quoteCalls   int
}

func (p *syntheticQuoteProvider) Name() string { return "synthetic_quote" }

func (p *syntheticQuoteProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: p.Name(), Status: "ok"}
}

func (p *syntheticQuoteProvider) DetailHealths() []model.ProviderHealth {
	return []model.ProviderHealth{{Name: "synthetic_quote_primary", Status: "ok"}, {Name: "synthetic_quote_backup", Status: "ok"}}
}

func (p *syntheticQuoteProvider) FetchIndices(context.Context) ([]model.IndexQuote, error) {
	compact := strings.ReplaceAll(p.day, "-", "")
	return []model.IndexQuote{
		{Symbol: "sh000001", Code: "000001", Name: "Synthetic SSE", Price: 3200.0, PreClose: 3180.0, Open: 3190.0, High: 3210.0, Low: 3175.0, PctChange: 0.63, AmountYuan: 450_000_000_000, QuoteTime: compact + "150000"},
		{Symbol: "sz399001", Code: "399001", Name: "Synthetic SZSE", Price: 10100.0, PreClose: 10040.0, Open: 10060.0, High: 10130.0, Low: 10010.0, PctChange: 0.6, AmountYuan: 520_000_000_000, QuoteTime: compact + "150000"},
	}, nil
}

func (p *syntheticQuoteProvider) FetchQuotes(_ context.Context, codes []string) ([]model.StockQuote, error) {
	p.mu.Lock()
	p.quoteCalls++
	call := p.quoteCalls
	p.mu.Unlock()
	if p.failEvery > 0 && call%p.failEvery == 0 {
		return nil, fmt.Errorf("synthetic quote rate limit on call %d", call)
	}
	out := make([]model.StockQuote, 0, len(codes))
	for i, code := range codes {
		seq := sequenceOf(code, i)
		if p.missingEvery > 0 && seq%p.missingEvery == 0 {
			continue
		}
		atLimitUp := p.focusMax > 0 && seq <= p.focusMax
		out = append(out, syntheticQuote(code, seq, atLimitUp, p.day))
	}
	return out, nil
}

type syntheticHubProvider struct {
	day            string
	universe       []model.UniverseStock
	limitPool      []model.LimitPoolItem
	ticksPerStock  int
	tickEmptyEvery int
	tickFailEvery  int
	mu             sync.Mutex
	tickCalls      int
}

func (p *syntheticHubProvider) Name() string { return "synthetic_hub" }

func (p *syntheticHubProvider) Health() model.ProviderHealth {
	return model.ProviderHealth{Name: p.Name(), Status: "ok"}
}

func (p *syntheticHubProvider) DetailHealths() []model.ProviderHealth {
	return []model.ProviderHealth{{Name: "synthetic_hub_pools", Status: "ok"}, {Name: "synthetic_hub_ticks", Status: "ok"}}
}

func (p *syntheticHubProvider) FetchUniverse(context.Context) ([]provider.UniverseStock, error) {
	out := make([]provider.UniverseStock, len(p.universe))
	copy(out, p.universe)
	return out, nil
}

func (p *syntheticHubProvider) FetchSectors(_ context.Context, kind model.SectorKind) ([]model.SectorInfo, error) {
	out := make([]model.SectorInfo, 0, 3)
	for i := 1; i <= 3; i++ {
		prefix := "BK7"
		namePrefix := "IND"
		if kind == model.SectorConcept {
			prefix = "BK8"
			namePrefix = "CON"
		}
		out = append(out, model.SectorInfo{
			TradeDate: p.day, Code: fmt.Sprintf("%s%03d", prefix, i), Name: fmt.Sprintf("%s_%d", namePrefix, i),
			Kind: kind, Price: 1000 + float64(i), PctChange: float64(i) * 0.5,
			MainNetInflow: 100_000_000, UpCount: 20, DownCount: 5, LimitUpCount: i,
			LeaderCode: fmt.Sprintf("%06d", i), LeaderName: fmt.Sprintf("SYN%06d", i), LeaderPct: 10,
			UpdatedAt: time.Now(),
		})
	}
	return out, nil
}

func (p *syntheticHubProvider) FetchSectorConstituents(_ context.Context, _ string) ([]string, error) {
	return []string{"000001", "000002", "000003", "000004", "000005"}, nil
}

func (p *syntheticHubProvider) FetchLimitPool(_ context.Context, _ string, poolType model.PoolType) ([]model.LimitPoolItem, error) {
	if poolType == model.PoolLimitUp {
		return p.limitPool, nil
	}
	return []model.LimitPoolItem{}, nil
}

func (p *syntheticHubProvider) FetchIntradayAlerts(context.Context, int) ([]model.AlertEvent, error) {
	return nil, nil
}

func (p *syntheticHubProvider) FetchStockTicks(_ context.Context, code, tradeDate string, limit int, _ float64) ([]model.FocusTick, error) {
	p.mu.Lock()
	p.tickCalls++
	p.mu.Unlock()
	seq := sequenceOf(code, len(code))
	if p.tickFailEvery > 0 && seq%p.tickFailEvery == 0 {
		return nil, fmt.Errorf("synthetic tick error for %s", code)
	}
	if p.tickEmptyEvery > 0 && seq%p.tickEmptyEvery == 0 {
		return []model.FocusTick{}, nil
	}
	n := p.ticksPerStock
	if n < 0 {
		n = 0
	}
	if limit > 0 && n > limit {
		n = limit
	}
	basePrice := model.Round2(10 + float64(seq%100)*0.01)
	ticks := make([]model.FocusTick, 0, n)
	for i := 0; i < n; i++ {
		minutes := 9*60 + 30 + i/60
		seconds := i % 60
		tickTime := fmt.Sprintf("%02d:%02d:%02d", minutes/60, minutes%60, seconds)
		vol := int64(10 + i)
		side := "B"
		if i%2 == 1 {
			side = "S"
		}
		ticks = append(ticks, model.FocusTick{
			TradeDate: tradeDate, Code: code, TickTime: tickTime,
			Price: basePrice, VolumeLots: vol, AmountYuan: model.Round2(basePrice * float64(vol) * 100),
			TradeCount: 1 + i%3, Side: side, IsLargeOrder: i%4 == 0,
		})
	}
	return ticks, nil
}

type syntheticUniverse struct {
	codes []string
	items []model.UniverseStock
}

func buildSyntheticUniverse(size int, day string) syntheticUniverse {
	codes := make([]string, 0, size)
	items := make([]model.UniverseStock, 0, size)
	for i := 1; i <= size; i++ {
		code := fmt.Sprintf("%06d", i)
		codes = append(codes, code)
		items = append(items, model.UniverseStock{
			Code: code, Market: model.MarketPrefix(code), Name: "SYN" + code,
		})
	}
	_ = day
	return syntheticUniverse{codes: codes, items: items}
}

func sequenceOf(code string, fallback int) int {
	if seq, err := strconv.Atoi(code); err == nil && seq > 0 {
		return seq
	}
	return fallback + 1
}

func syntheticQuote(code string, seq int, atLimitUp bool, day string) model.StockQuote {
	preClose := model.Round2(10 + float64(seq%1000)*0.01)
	limitUp := model.Round2(preClose * 1.1)
	limitDown := model.Round2(preClose * 0.9)
	price := model.Round2(preClose * 1.01)
	high := model.Round2(preClose * 1.02)
	low := model.Round2(preClose * 0.99)
	open := preClose
	if atLimitUp {
		price = limitUp
		high = limitUp
		open = model.Round2(preClose * 1.02)
		low = open
	}
	q := model.StockQuote{
		Code: code, Market: model.MarketPrefix(code), Name: "SYN" + code,
		Price: price, PreClose: preClose, Open: open, High: high, Low: low,
		Change:     model.Round2(price - preClose),
		PctChange:  model.Round2((price - preClose) / preClose * 100),
		VolumeLots: int64(1000 + seq%5000), AmountYuan: float64(1_000_000 + seq*1000),
		OuterVolLots: 500, InnerVolLots: 400, TurnoverRate: 3.5, VolumeRatio: 1.2,
		FloatMarketCapYuan: 8_000_000_000, TotalMarketCapYuan: 10_000_000_000,
		LimitUpPrice: limitUp, LimitDownPrice: limitDown,
		QuoteTime: strings.ReplaceAll(day, "-", "") + "150000",
		UpdatedAt: time.Now(),
	}
	for i := 0; i < 5; i++ {
		q.Bids[i] = model.OrderLevel{Price: model.Round2(price - float64(i)*0.01), VolumeLots: int64(100 + i*10)}
		q.Asks[i] = model.OrderLevel{Price: model.Round2(price + float64(i)*0.01), VolumeLots: int64(100 + i*10)}
	}
	return q
}

func main() {
	tiersFlag := flag.String("tiers", "1000,1700,4600", "Comma-separated focus pool sizes to benchmark")
	universeFlag := flag.Int("universe", 5587, "Synthetic full-market universe size")
	l1CyclesFlag := flag.Int("l1-cycles", 2, "Number of L1 full-market refresh cycles per tier")
	l3CyclesFlag := flag.Int("l3-cycles", 3, "Number of L3 focus quote refresh cycles per tier")
	ticksPerStockFlag := flag.Int("ticks-per-stock", 20, "Synthetic ticks returned per focus stock")
	formatFlag := flag.String("format", "json", "Output format: json or markdown")
	skipArchiveFlag := flag.Bool("skip-archive", false, "Skip the post-market archive phase")
	flag.Parse()

	tiers, err := parseTiers(*tiersFlag)
	if err != nil {
		fmt.Fprintf(os.Stderr, "capbench: %v\n", err)
		os.Exit(1)
	}
	format := strings.ToLower(strings.TrimSpace(*formatFlag))
	if format != "json" && format != "markdown" {
		fmt.Fprintf(os.Stderr, "capbench: unsupported format %q (use json or markdown)\n", *formatFlag)
		os.Exit(1)
	}
	cfg := benchConfig{
		Tiers:         tiers,
		UniverseSize:  *universeFlag,
		L1Cycles:      *l1CyclesFlag,
		L3Cycles:      *l3CyclesFlag,
		TicksPerStock: *ticksPerStockFlag,
		TradeDate:     defaultTradeDate,
		SkipArchive:   *skipArchiveFlag,
	}
	report, err := runBenchmark(cfg)
	if err != nil {
		fmt.Fprintf(os.Stderr, "capbench: %v\n", err)
		os.Exit(1)
	}
	if format == "markdown" {
		fmt.Print(formatMarkdown(report))
		return
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	if err := enc.Encode(report); err != nil {
		fmt.Fprintf(os.Stderr, "capbench: encode report: %v\n", err)
		os.Exit(1)
	}
}

func parseTiers(raw string) ([]int, error) {
	parts := strings.Split(raw, ",")
	tiers := make([]int, 0, len(parts))
	for _, part := range parts {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		n, err := strconv.Atoi(part)
		if err != nil || n <= 0 {
			return nil, fmt.Errorf("invalid tier %q", part)
		}
		tiers = append(tiers, n)
	}
	if len(tiers) == 0 {
		return nil, fmt.Errorf("at least one tier is required")
	}
	return tiers, nil
}

func runBenchmark(cfg benchConfig) (model.CapacityBenchmarkReport, error) {
	report := model.CapacityBenchmarkReport{
		GeneratedAt: time.Now(),
		GoVersion:   runtime.Version(),
		NumCPU:      runtime.NumCPU(),
		Tiers:       make([]model.CapacityTierResult, 0, len(cfg.Tiers)),
	}
	if len(cfg.Tiers) == 0 {
		return report, fmt.Errorf("at least one tier is required")
	}
	if cfg.UniverseSize <= 0 {
		return report, fmt.Errorf("universe size must be positive")
	}
	if cfg.L1Cycles < 0 || cfg.L3Cycles < 0 {
		return report, fmt.Errorf("cycle counts must be non-negative")
	}
	if cfg.TradeDate == "" {
		cfg.TradeDate = defaultTradeDate
	}
	for _, tier := range cfg.Tiers {
		if tier <= 0 {
			return report, fmt.Errorf("tier must be positive: %d", tier)
		}
		if tier > cfg.UniverseSize {
			return report, fmt.Errorf("tier %d exceeds universe size %d", tier, cfg.UniverseSize)
		}
	}
	baseDir := cfg.BaseDir
	if baseDir == "" {
		dir, err := os.MkdirTemp("", "stockadvisor-capbench-")
		if err != nil {
			return report, fmt.Errorf("create temp dir: %w", err)
		}
		defer os.RemoveAll(dir)
		baseDir = dir
	}
	for _, tier := range cfg.Tiers {
		result, err := runTier(cfg, tier, baseDir)
		if err != nil {
			return report, fmt.Errorf("tier %d: %w", tier, err)
		}
		report.Tiers = append(report.Tiers, result)
	}
	report.GeneratedAt = time.Now()
	report.Recommendations = buildRecommendations(report.Tiers)
	return report, nil
}

func runTier(cfg benchConfig, tier int, baseDir string) (model.CapacityTierResult, error) {
	var zero model.CapacityTierResult
	day := cfg.TradeDate
	if day == "" {
		day = defaultTradeDate
	}
	cal := calendar.New("")
	tierDir := filepath.Join(baseDir, fmt.Sprintf("tier-%d", tier))
	dbPath := filepath.Join(tierDir, "state.db")

	cpuStart := readCPUTimeMs()
	cold, err := store.OpenSQLite(dbPath)
	if err != nil {
		return zero, fmt.Errorf("open sqlite: %w", err)
	}
	defer cold.Close()

	universe := buildSyntheticUniverse(cfg.UniverseSize, day)
	focusMax := tier
	quotesProv := &syntheticQuoteProvider{
		day: day, focusMax: focusMax, missingEvery: cfg.MissingEvery, failEvery: cfg.QuoteFailEvery,
	}
	limitPool := make([]model.LimitPoolItem, 0, minInt(50, tier))
	for i := 0; i < tier && i < 50; i++ {
		code := universe.codes[i]
		q := syntheticQuote(code, i+1, true, day)
		limitPool = append(limitPool, model.LimitPoolItem{
			TradeDate: day, PoolType: model.PoolLimitUp, Code: code, Market: q.Market,
			Name: q.Name, Price: q.Price, PctChange: q.PctChange, LimitPrice: q.LimitUpPrice,
			AmountYuan: q.AmountYuan, FloatMarketCap: q.FloatMarketCapYuan, TurnoverRate: q.TurnoverRate,
			BoardHeight: 1 + i%4, FirstBoardTime: "09:31:00", LastBoardTime: "09:31:00",
			SealAmountYuan: 20_000_000, OpenCount: i % 2, Industry: "synthetic", StatDays: 1, StatBoards: 1,
		})
	}
	hubProv := &syntheticHubProvider{
		day: day, universe: universe.items, limitPool: limitPool,
		ticksPerStock: cfg.TicksPerStock, tickEmptyEvery: cfg.TickEmptyEvery, tickFailEvery: cfg.TickFailEvery,
	}
	hot := store.NewHotStore(day, tier)
	collector := engine.NewCollector(quotesProv, hubProv, hot, cold, cal, nil, 500000)
	ctx := context.Background()

	limitations := make([]string, 0, 4)
	l1Latencies := make([]float64, 0, cfg.L1Cycles)
	for i := 0; i < cfg.L1Cycles; i++ {
		started := time.Now()
		err := collector.RefreshL1(ctx)
		l1Latencies = append(l1Latencies, elapsedMs(started))
		if err != nil {
			limitations = append(limitations, fmt.Sprintf("L1 cycle %d error: %v", i+1, err))
		}
	}
	l3Latencies := make([]float64, 0, cfg.L3Cycles)
	for i := 0; i < cfg.L3Cycles; i++ {
		started := time.Now()
		collector.RefreshL3Focus(ctx, day)
		l3Latencies = append(l3Latencies, elapsedMs(started))
	}

	archiveDurationMs := 0.0
	archiveErr := error(nil)
	if !cfg.SkipArchive {
		started := time.Now()
		archiveErr = collector.ArchivePostMarket(ctx, day)
		archiveDurationMs = elapsedMs(started)
		if archiveErr != nil {
			limitations = append(limitations, fmt.Sprintf("archive error: %v", archiveErr))
		}
	}

	runtime.GC()
	var mem runtime.MemStats
	runtime.ReadMemStats(&mem)
	cpuMs := readCPUTimeMs() - cpuStart
	if cpuMs < 0 {
		cpuMs = 0
	}
	coverage := collector.CoverageReport()
	sqliteBytes := sqliteDiskBytes(dbPath)
	booksBytes := dirBytes(filepath.Join(tierDir, "focus"))

	limitations = append(limitations,
		"synthetic in-memory providers exclude real network latency, upstream throttling, and TLS overhead",
		"single-process offline benchmark does not model OS page cache pressure or multi-process contention",
		"tick completeness is reported as unverified_no_ground_truth because no independent tick ground truth exists",
	)
	if cfg.SkipArchive {
		limitations = append(limitations, "post-market archive skipped by flag")
	}

	l1P50, l1P95, l1Max := percentiles(l1Latencies)
	l3P50, l3P95, l3Max := percentiles(l3Latencies)
	result := model.CapacityTierResult{
		TierStocks:        tier,
		UniverseSize:      cfg.UniverseSize,
		L1Cycles:          cfg.L1Cycles,
		L3Cycles:          cfg.L3Cycles,
		L1LatencyP50Ms:    l1P50,
		L1LatencyP95Ms:    l1P95,
		L1LatencyMaxMs:    l1Max,
		L3LatencyP50Ms:    l3P50,
		L3LatencyP95Ms:    l3P95,
		L3LatencyMaxMs:    l3Max,
		ArchiveDurationMs: archiveDurationMs,
		HeapAllocMB:       round2(float64(mem.HeapAlloc) / (1024 * 1024)),
		HeapSysMB:         round2(float64(mem.HeapSys) / (1024 * 1024)),
		TotalAllocMB:      round2(float64(mem.TotalAlloc) / (1024 * 1024)),
		CPUTimeMs:         round2(cpuMs),
		SQLiteBytes:       sqliteBytes,
		BooksDirBytes:     booksBytes,
		Coverage:          coverage,
		Limitations:       limitations,
	}
	result.Passed2C2GBudget = passesBudget(result, budgetProfile{heapMB: 1536, archiveMs: 60000, l3P95Ms: 1000, skipArchive: cfg.SkipArchive})
	result.Passed4C8GBudget = passesBudget(result, budgetProfile{heapMB: 6144, archiveMs: 180000, l3P95Ms: 3000, skipArchive: cfg.SkipArchive})
	return result, nil
}

type budgetProfile struct {
	heapMB      float64
	archiveMs   float64
	l3P95Ms     float64
	skipArchive bool
}

func passesBudget(result model.CapacityTierResult, profile budgetProfile) bool {
	if result.HeapSysMB > profile.heapMB {
		return false
	}
	if !profile.skipArchive && result.ArchiveDurationMs > profile.archiveMs {
		return false
	}
	if !profile.skipArchive && result.L3Cycles > 0 && result.L3LatencyP95Ms > profile.l3P95Ms {
		return false
	}
	return true
}

func buildRecommendations(tiers []model.CapacityTierResult) []string {
	if len(tiers) == 0 {
		return []string{"No benchmark tiers were executed."}
	}
	max2C := 0
	max4C := 0
	failed2C := make([]int, 0)
	failed4C := make([]int, 0)
	for _, t := range tiers {
		if t.Passed2C2GBudget {
			if t.TierStocks > max2C {
				max2C = t.TierStocks
			}
		} else {
			failed2C = append(failed2C, t.TierStocks)
		}
		if t.Passed4C8GBudget {
			if t.TierStocks > max4C {
				max4C = t.TierStocks
			}
		} else {
			failed4C = append(failed4C, t.TierStocks)
		}
	}
	recs := make([]string, 0, 4)
	if max2C > 0 {
		recs = append(recs, fmt.Sprintf("2C2G budget: validated up to %d focus stocks under offline synthetic load (failed tiers: %v).", max2C, failed2C))
	} else {
		recs = append(recs, fmt.Sprintf("2C2G budget: no tested tier passed (failed tiers: %v); use 4C8G or larger.", failed2C))
	}
	if max4C > 0 {
		recs = append(recs, fmt.Sprintf("4C8G budget: validated up to %d focus stocks under offline synthetic load (failed tiers: %v).", max4C, failed4C))
	} else {
		recs = append(recs, fmt.Sprintf("4C8G budget: no tested tier passed (failed tiers: %v); revisit provider pacing and archive batching.", failed4C))
	}
	recs = append(recs, fmt.Sprintf("Quote coverage target is provisional at 99%%; tick completeness remains %q until an independent tick ground truth exists.", tiers[0].Coverage.TickCompletenessStatus))
	recs = append(recs, "Re-run capbench on target deployment hardware against real provider pacing before finalizing production sizing.")
	return recs
}

func percentiles(values []float64) (float64, float64, float64) {
	if len(values) == 0 {
		return 0, 0, 0
	}
	sorted := append([]float64(nil), values...)
	sort.Float64s(sorted)
	return round3(nearestRank(sorted, 0.50)), round3(nearestRank(sorted, 0.95)), round3(sorted[len(sorted)-1])
}

func nearestRank(sorted []float64, q float64) float64 {
	idx := int(math.Ceil(q*float64(len(sorted)))) - 1
	if idx < 0 {
		idx = 0
	}
	if idx >= len(sorted) {
		idx = len(sorted) - 1
	}
	return sorted[idx]
}

func elapsedMs(start time.Time) float64 {
	return round3(float64(time.Since(start)) / float64(time.Millisecond))
}

func round2(v float64) float64 {
	return math.Round(v*100) / 100
}

func round3(v float64) float64 {
	return math.Round(v*1000) / 1000
}

func readCPUTimeMs() float64 {
	var ru syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &ru); err != nil {
		return 0
	}
	user := float64(ru.Utime.Sec) + float64(ru.Utime.Usec)/1e6
	sys := float64(ru.Stime.Sec) + float64(ru.Stime.Usec)/1e6
	return (user + sys) * 1000
}

func sqliteDiskBytes(dbPath string) int64 {
	var total int64
	for _, path := range []string{dbPath, dbPath + "-wal", dbPath + "-shm"} {
		info, err := os.Stat(path)
		if err == nil && !info.IsDir() {
			total += info.Size()
		}
	}
	return total
}

func dirBytes(root string) int64 {
	var total int64
	_ = filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil || d == nil || d.IsDir() {
			return nil
		}
		if info, ierr := d.Info(); ierr == nil {
			total += info.Size()
		}
		return nil
	})
	return total
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func formatMarkdown(report model.CapacityBenchmarkReport) string {
	var b strings.Builder
	fmt.Fprintf(&b, "# Capacity Benchmark Report\n\n")
	fmt.Fprintf(&b, "- generated_at: %s\n", report.GeneratedAt.Format(time.RFC3339))
	fmt.Fprintf(&b, "- go_version: %s\n", report.GoVersion)
	fmt.Fprintf(&b, "- num_cpu: %d\n\n", report.NumCPU)
	fmt.Fprintf(&b, "| Tier | Universe | L1 p50/p95/max ms | L3 p50/p95/max ms | Archive ms | HeapAlloc MB | HeapSys MB | CPU ms | SQLite KB | Books KB | Quote cov %% | 2C2G | 4C8G |\n")
	fmt.Fprintf(&b, "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|:---:|\n")
	for _, t := range report.Tiers {
		fmt.Fprintf(&b, "| %d | %d | %.3f / %.3f / %.3f | %.3f / %.3f / %.3f | %.3f | %.2f | %.2f | %.2f | %.1f | %.1f | %.2f | %v | %v |\n",
			t.TierStocks, t.UniverseSize,
			t.L1LatencyP50Ms, t.L1LatencyP95Ms, t.L1LatencyMaxMs,
			t.L3LatencyP50Ms, t.L3LatencyP95Ms, t.L3LatencyMaxMs,
			t.ArchiveDurationMs, t.HeapAllocMB, t.HeapSysMB, t.CPUTimeMs,
			float64(t.SQLiteBytes)/1024, float64(t.BooksDirBytes)/1024,
			t.Coverage.QuoteCoveragePct, t.Passed2C2GBudget, t.Passed4C8GBudget)
	}
	fmt.Fprintf(&b, "\n## Coverage\n\n")
	fmt.Fprintf(&b, "| Tier | ActiveFocus | L1 success %% | L3 success %% | Quote exp/obs | Tick att/succ/err/rows | Tick status | Archive runs/missing/last ms | Gap stocks |\n")
	fmt.Fprintf(&b, "|---:|---:|---:|---:|---:|---:|---|---:|---:|\n")
	for _, t := range report.Tiers {
		c := t.Coverage
		fmt.Fprintf(&b, "| %d | %d | %.2f | %.2f | %d/%d | %d/%d/%d/%d | %s | %d/%d/%.3f | %d |\n",
			t.TierStocks, c.ActiveFocusCount, c.L1PollSuccessRate, c.L3PollSuccessRate,
			c.QuoteExpectedSamples, c.QuoteObservedSamples,
			c.TickAttempts, c.TickSuccesses, c.TickErrors, c.TickRowsSaved,
			c.TickCompletenessStatus, c.Archive.Runs, c.Archive.LastMissingTicks, c.Archive.LastDurationMs,
			c.TotalGapStocks)
	}
	if len(report.Recommendations) > 0 {
		fmt.Fprintf(&b, "\n## Recommendations\n\n")
		for _, rec := range report.Recommendations {
			fmt.Fprintf(&b, "- %s\n", rec)
		}
	}
	return b.String()
}
