package api

import (
	"encoding/json"
	"errors"
	"net/http"
	"runtime"
	"strconv"
	"strings"
	"time"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/config"
	"github.com/stockadvisor/server-go/internal/engine"
	"github.com/stockadvisor/server-go/internal/model"
	"github.com/stockadvisor/server-go/internal/provider"
	"github.com/stockadvisor/server-go/internal/store"
	"github.com/stockadvisor/server-go/internal/worker"
)

// Server aggregates all HTTP/WebSocket handlers for the Go Data Hub.
type Server struct {
	cfg       config.Config
	cal       *calendar.Calendar
	hot       *store.HotStore
	cold      *store.ColdStore
	collector *engine.Collector
	hubProv   provider.HubDataProvider
	quoteProv provider.QuoteProvider
	pyWorker  *worker.PythonWorker
	wsHub     *WSHub
	startedAt time.Time
}

// NewHandler wires all REST + WebSocket routes behind strict CORS and Bearer Token auth.
func NewHandler(
	cfg config.Config,
	cal *calendar.Calendar,
	hot *store.HotStore,
	cold *store.ColdStore,
	collector *engine.Collector,
	quoteProv provider.QuoteProvider,
	hubProv provider.HubDataProvider,
	pyWorker *worker.PythonWorker,
	wsHub *WSHub,
) http.Handler {
	s := &Server{
		cfg:       cfg,
		cal:       cal,
		hot:       hot,
		cold:      cold,
		collector: collector,
		quoteProv: quoteProv,
		hubProv:   hubProv,
		pyWorker:  pyWorker,
		wsHub:     wsHub,
		startedAt: time.Now(),
	}

	mux := http.NewServeMux()

	// Public health check
	mux.HandleFunc("GET /health", s.handleHealth)

	// WebSocket real-time stream (authenticated)
	mux.HandleFunc("GET /ws/v1/stream", s.wsHub.ServeWS)

	// Market overview & quotes (L1)
	mux.HandleFunc("GET /api/v1/market/overview", s.handleMarketOverview)
	mux.HandleFunc("GET /api/v1/market/quote/{code}", s.handleMarketQuote)
	mux.HandleFunc("GET /api/v1/market/minute/{code}", s.handleMarketMinute)
	mux.HandleFunc("GET /api/v1/market/kline/{code}", s.handleMarketKline)

	// Sentiment (intraday 1m + multi-day cycle)
	mux.HandleFunc("GET /api/v1/sentiment/intraday", s.handleSentimentIntraday)
	mux.HandleFunc("GET /api/v1/sentiment/history", s.handleSentimentHistory)

	// Sectors & themes (industry + concept 1:N)
	mux.HandleFunc("GET /api/v1/sectors", s.handleSectors)
	mux.HandleFunc("GET /api/v1/sectors/{code}/stocks", s.handleSectorStocks)

	// Pools & real-time alerts (L2)
	mux.HandleFunc("GET /api/v1/pools/{type}", s.handlePools)
	mux.HandleFunc("GET /api/v1/alerts", s.handleAlerts)

	// Focus pool: limit-up / broken / watchlist full ticks & 5-level book (L3)
	mux.HandleFunc("GET /api/v1/insights/{kind}", s.handleInsights)
	mux.HandleFunc("GET /api/v1/seats/followed", s.handleFollowedSeatsGet)
	mux.HandleFunc("PUT /api/v1/seats/followed/{id}", s.handleFollowedSeatUpsert)
	mux.HandleFunc("DELETE /api/v1/seats/followed/{id}", s.handleFollowedSeatDelete)
	mux.HandleFunc("GET /api/v1/focus", s.handleFocusList)
	mux.HandleFunc("GET /api/v1/focus/{code}", s.handleFocusDetail)
	mux.HandleFunc("GET /api/v1/watchlist", s.handleWatchlistGet)
	mux.HandleFunc("POST /api/v1/watchlist/{code}", s.handleWatchlistAdd)
	mux.HandleFunc("DELETE /api/v1/watchlist/{code}", s.handleWatchlistDelete)

	// Recommender sub-module (read-only view of Python ML/LLM SQLite tables)
	mux.HandleFunc("GET /api/v1/recommendations/today", s.handleRecommendationsToday)
	mux.HandleFunc("GET /api/v1/recommendations/dates", s.handleRecommendationDates)
	mux.HandleFunc("GET /api/v1/recommendations/date/{date}", s.handleRecommendationsByDate)
	mux.HandleFunc("GET /api/v1/predictions/top", s.handlePredictionsTop)
	mux.HandleFunc("GET /api/v1/tracking/performance", s.handleTrackingPerformance)
	mux.HandleFunc("GET /api/v1/backtest/summary", s.handleBacktestSummary)

	// Manual collection, archive, and one-shot Python worker control
	mux.HandleFunc("POST /api/v1/collector/refresh", s.handleCollectorRefresh)
	mux.HandleFunc("POST /api/v1/collector/archive", s.handleCollectorArchive)
	mux.HandleFunc("GET /api/v1/worker/status", s.handleWorkerStatus)
	mux.HandleFunc("POST /api/v1/worker/run", s.handleWorkerRun)

	// Read-only collection coverage telemetry (no upstream fetch or DB write)
	mux.HandleFunc("GET /api/v1/system/coverage", s.handleSystemCoverage)

	return CORSMiddleware(cfg.AllowedOrigins, AuthMiddleware(cfg.APIToken, mux))
}

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	var mem runtime.MemStats
	runtime.ReadMemStats(&mem)
	now := time.Now().In(calendar.ShanghaiLoc)
	quotesCnt, focusCnt := s.hot.Stats()

	var providers []model.ProviderHealth
	if s.collector != nil {
		providers = s.collector.ProviderHealths()
	}

	writeJSON(w, http.StatusOK, model.SystemHealth{
		Service:        "StockAdvisor Data Hub (Go)",
		Version:        "0.5.0",
		Status:         "ok",
		TradeDate:      s.cal.EffectiveTradeDate(now),
		Phase:          string(s.cal.Phase(now)),
		UptimeSec:      int64(time.Since(s.startedAt).Seconds()),
		MemAllocMB:     provider.Round2(float64(mem.Alloc) / (1024 * 1024)),
		MemSysMB:       provider.Round2(float64(mem.Sys) / (1024 * 1024)),
		Goroutines:     runtime.NumGoroutine(),
		WSClients:      s.wsHub.ClientCount(),
		HotQuotesCount: quotesCnt,
		FocusPoolCount: focusCnt,
		Providers:      providers,
	})
}

func (s *Server) handleSystemCoverage(w http.ResponseWriter, r *http.Request) {
	if s.collector != nil {
		writeJSON(w, http.StatusOK, s.collector.CoverageReport())
		return
	}
	now := time.Now()
	tradeDate := ""
	if s.hot != nil {
		tradeDate = s.hot.TradeDate()
	}
	if tradeDate == "" && s.cal != nil {
		tradeDate = s.cal.EffectiveTradeDate(now)
	}
	writeJSON(w, http.StatusOK, store.NewCoverageTracker(tradeDate).Report(now))
}

func isReadOnlyQuery(r *http.Request) bool {
	v := strings.TrimSpace(r.URL.Query().Get("readonly"))
	return v == "true" || v == "1"
}

func isSixDigitStockCode(code string) bool {
	if len(code) != 6 {
		return false
	}
	for i := 0; i < 6; i++ {
		if code[i] < '0' || code[i] > '9' {
			return false
		}
	}
	return true
}

func (s *Server) handleMarketOverview(w http.ResponseWriter, r *http.Request) {
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	if reqDate != "" && reqDate != effDate {
		version := strings.TrimSpace(r.URL.Query().Get("version"))
		stScope := strings.TrimSpace(r.URL.Query().Get("st_scope"))
		ov, err := s.cold.GetMarketOverviewByDate(r.Context(), reqDate, version, stScope)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		writeJSON(w, http.StatusOK, ov)
		return
	}
	writeJSON(w, http.StatusOK, model.LiveMarketOverview{
		MarketOverview: s.hot.Overview(),
		Mode:           "live",
	})
}

func (s *Server) handleMarketQuote(w http.ResponseWriter, r *http.Request) {
	code := strings.TrimSpace(r.PathValue("code"))
	if code == "" {
		writeJSONError(w, http.StatusBadRequest, "missing stock code")
		return
	}
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	if reqDate != "" && reqDate != effDate {
		bar, err := s.cold.GetDailyBarByDateCode(r.Context(), reqDate, code)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		if bar == nil {
			writeJSONError(w, http.StatusNotFound, "daily bar not found for date")
			return
		}
		writeJSON(w, http.StatusOK, bar)
		return
	}
	if isReadOnlyQuery(r) {
		q, ok := s.hot.Quote(code)
		if !ok {
			writeJSONError(w, http.StatusNotFound, "quote not found in cache")
			return
		}
		writeJSON(w, http.StatusOK, q)
		return
	}
	if r.URL.Query().Get("refresh") != "true" {
		if q, ok := s.hot.Quote(code); ok {
			writeJSON(w, http.StatusOK, q)
			return
		}
	}
	if s.quoteProv == nil {
		writeJSONError(w, http.StatusNotFound, "quote not found in cache")
		return
	}
	qs, err := s.quoteProv.FetchQuotes(r.Context(), []string{code})
	if err != nil || len(qs) == 0 {
		writeJSONError(w, http.StatusBadGateway, "failed to fetch live quote")
		return
	}
	writeJSON(w, http.StatusOK, qs[0])
}

func (s *Server) handleMarketMinute(w http.ResponseWriter, r *http.Request) {
	code := strings.TrimSpace(r.PathValue("code"))
	if !isSixDigitStockCode(code) {
		writeJSONError(w, http.StatusBadRequest, "stock code must be 6 digits")
		return
	}
	if s.collector == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "collector unavailable")
		return
	}
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	resp, err := s.collector.GetIntradayMinute(r.Context(), code, reqDate, isReadOnlyQuery(r))
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, resp)
}

func (s *Server) handleMarketKline(w http.ResponseWriter, r *http.Request) {
	code := strings.TrimSpace(r.PathValue("code"))
	if !isSixDigitStockCode(code) {
		writeJSONError(w, http.StatusBadRequest, "stock code must be 6 digits")
		return
	}
	if s.collector == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "collector unavailable")
		return
	}
	days := parseQueryInt(r, "days", 320)
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	adjust := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("adjust")))
	if adjust == "" {
		adjust = "qfq"
	}
	if adjust != "qfq" && adjust != "none" {
		writeJSONError(w, http.StatusBadRequest, "invalid adjust (use qfq|none)")
		return
	}
	resp, err := s.collector.GetDailyKline(r.Context(), code, reqDate, days, adjust, isReadOnlyQuery(r))
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, resp)
}

func (s *Server) handleSentimentIntraday(w http.ResponseWriter, r *http.Request) {
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	version := strings.TrimSpace(r.URL.Query().Get("version"))
	stScope := strings.TrimSpace(r.URL.Query().Get("st_scope"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	if reqDate != "" && reqDate != effDate {
		pts, err := s.cold.GetIntradaySentimentVersioned(r.Context(), reqDate, version, stScope)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		formulaVersion := version
		if len(pts) > 0 && pts[0].FormulaVersion != "" {
			formulaVersion = pts[0].FormulaVersion
		}
		if formulaVersion == "" {
			formulaVersion = "market.sentiment.v2"
		}
		missing := []string{}
		if len(pts) == 0 {
			missing = append(missing, "intraday_sentiment")
		}
		writeJSON(w, http.StatusOK, map[string]any{
			"mode":            "replay",
			"trade_date":      reqDate,
			"formula_version": formulaVersion,
			"points":          nonNilSlice(pts),
			"missing_fields":  missing,
		})
		return
	}
	if reqDate == "" || reqDate == effDate {
		if hotPts := s.hot.IntradaySentiment(); len(hotPts) > 0 {
			writeJSON(w, http.StatusOK, map[string]any{
				"mode":       "live",
				"trade_date": effDate,
				"points":     hotPts,
			})
			return
		}
		reqDate = effDate
	}
	pts, err := s.cold.GetIntradaySentiment(r.Context(), reqDate)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"mode":       "live",
		"trade_date": reqDate,
		"points":     nonNilSlice(pts),
	})
}

func (s *Server) handleSentimentHistory(w http.ResponseWriter, r *http.Request) {
	days := parseQueryInt(r, "days", 60)
	endDate := strings.TrimSpace(r.URL.Query().Get("end_date"))
	if endDate == "" {
		endDate = strings.TrimSpace(r.URL.Query().Get("date"))
	}
	if endDate == "" {
		endDate = strings.TrimSpace(r.URL.Query().Get("as_of"))
	}
	version := strings.TrimSpace(r.URL.Query().Get("version"))
	stScope := strings.TrimSpace(r.URL.Query().Get("st_scope"))
	pts, err := s.cold.GetSentimentHistoryUntil(r.Context(), days, endDate, version, stScope)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	formulaVersion := version
	if len(pts) > 0 && pts[0].FormulaVersion != "" {
		formulaVersion = pts[0].FormulaVersion
	}
	if formulaVersion == "" {
		formulaVersion = "market.sentiment.v2"
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"days":            days,
		"end_date":        endDate,
		"formula_version": formulaVersion,
		"points":          nonNilSlice(pts),
	})
}

func (s *Server) handleSectors(w http.ResponseWriter, r *http.Request) {
	kind := model.SectorIndustry
	if strings.EqualFold(r.URL.Query().Get("kind"), "concept") {
		kind = model.SectorConcept
	}
	limit := parseQueryInt(r, "limit", 50)
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	replay := reqDate != "" && reqDate != effDate

	if !replay {
		if items := s.hot.Sectors(kind, limit); len(items) > 0 {
			writeJSON(w, http.StatusOK, map[string]any{
				"mode":       "live",
				"trade_date": effDate,
				"kind":       kind,
				"items":      items,
			})
			return
		}
		reqDate = effDate
	}

	items, err := s.cold.GetSectorsByDate(r.Context(), reqDate, kind, limit)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	mode := "live"
	if replay {
		mode = "replay"
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"mode":       mode,
		"trade_date": reqDate,
		"kind":       kind,
		"items":      nonNilSlice(items),
	})
}

func (s *Server) handleSectorStocks(w http.ResponseWriter, r *http.Request) {
	code := strings.TrimSpace(r.PathValue("code"))
	if code == "" {
		writeJSONError(w, http.StatusBadRequest, "missing sector code")
		return
	}
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	replay := reqDate != "" && reqDate != effDate
	readonly := isReadOnlyQuery(r)

	stocks, err := s.cold.GetSectorStocks(r.Context(), code)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	if len(stocks) == 0 && !replay && !readonly && s.hubProv != nil {
		if fetched, ferr := s.hubProv.FetchSectorConstituents(r.Context(), code); ferr == nil && len(fetched) > 0 {
			stocks = fetched
			_ = s.cold.UpsertStockSectorMappings(r.Context(), code, code, model.SectorConcept, fetched)
		}
	}

	if replay {
		bars, err := s.cold.GetDailyBarsByDateCodes(r.Context(), reqDate, stocks)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		missing := []string{"quotes"}
		if len(bars) == 0 {
			missing = append(missing, "daily_bars")
		}
		writeJSON(w, http.StatusOK, model.SectorStocksReplayResp{
			Mode:          "replay",
			TradeDate:     reqDate,
			SectorCode:    code,
			StockCodes:    nonNilSlice(stocks),
			Quotes:        []model.StockQuote{},
			DailyBars:     nonNilSlice(bars),
			MissingFields: missing,
		})
		return
	}

	// Enrich with live hot quotes when available (read-only live view).
	quotes := make([]model.StockQuote, 0, len(stocks))
	for _, sc := range stocks {
		if q, ok := s.hot.Quote(sc); ok {
			quotes = append(quotes, q)
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"mode":        "live",
		"trade_date":  effDate,
		"sector_code": code,
		"stock_codes": nonNilSlice(stocks),
		"quotes":      quotes,
	})
}

func (s *Server) handlePools(w http.ResponseWriter, r *http.Request) {
	poolType := model.PoolType(strings.TrimSpace(r.PathValue("type")))
	switch poolType {
	case model.PoolLimitUp, model.PoolBroken, model.PoolLimitDown, model.PoolPrevLimitUp:
	default:
		writeJSONError(w, http.StatusBadRequest, "invalid pool type (use limit_up|broken|limit_down|prev_limit_up)")
		return
	}

	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	if reqDate == "" || reqDate == effDate {
		if s.hot.PoolKnown(poolType) {
			items := s.hot.Pool(poolType)
			writeJSON(w, http.StatusOK, map[string]any{"trade_date": effDate, "pool_type": poolType, "count": len(items), "items": nonNilSlice(items)})
			return
		}
		reqDate = effDate
	}

	items, err := s.cold.GetLimitPool(r.Context(), reqDate, poolType)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"trade_date": reqDate, "pool_type": poolType, "count": len(items), "items": nonNilSlice(items)})
}

func (s *Server) handleAlerts(w http.ResponseWriter, r *http.Request) {
	limit := parseQueryInt(r, "limit", 60)
	alerts := s.hot.Alerts(limit)
	writeJSON(w, http.StatusOK, map[string]any{"count": len(alerts), "items": nonNilSlice(alerts)})
}

func (s *Server) handleFocusList(w http.ResponseWriter, r *http.Request) {
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	if reqDate != "" && reqDate != effDate {
		items, err := s.cold.GetFocusListByDate(r.Context(), reqDate)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		if len(items) > 0 && s.collector != nil {
			windows, err := s.collector.RollingWindows(r.Context(), reqDate)
			if err != nil {
				writeJSONError(w, http.StatusInternalServerError, err.Error())
				return
			}
			for i := range items {
				items[i].FocusWindow = windows[items[i].Code]
			}
		}
		writeJSON(w, http.StatusOK, map[string]any{
			"mode":           "replay",
			"trade_date":     reqDate,
			"count":          len(items),
			"items":          nonNilSlice(items),
			"missing_fields": []string{"orderbook"},
		})
		return
	}
	list := s.hot.FocusList()
	writeJSON(w, http.StatusOK, map[string]any{
		"mode":       "live",
		"trade_date": effDate,
		"count":      len(list),
		"items":      nonNilSlice(list),
	})
}

func (s *Server) handleFocusDetail(w http.ResponseWriter, r *http.Request) {
	code := strings.TrimSpace(r.PathValue("code"))
	if code == "" {
		writeJSONError(w, http.StatusBadRequest, "missing stock code")
		return
	}
	reqDate := strings.TrimSpace(r.URL.Query().Get("date"))
	effDate := s.cal.EffectiveTradeDate(time.Now())
	largeOnly := r.URL.Query().Get("large_only") == "true"

	// Historical replay from cold archive only: ignore refresh and never touch HotStore.
	if reqDate != "" && reqDate != effDate {
		ticks, err := s.cold.GetFocusTicks(r.Context(), reqDate, code, largeOnly)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		sealHistory, err := s.cold.GetFocusSealHistory(r.Context(), reqDate, code)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		dailyBar, err := s.cold.GetDailyBarByDateCode(r.Context(), reqDate, code)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		name, err := s.cold.GetFocusNameByDate(r.Context(), reqDate, code)
		if err != nil {
			writeJSONError(w, http.StatusInternalServerError, err.Error())
			return
		}
		missing := []string{"orderbook"}
		if len(ticks) == 0 {
			missing = append(missing, "ticks")
		}
		if len(sealHistory) == 0 {
			missing = append(missing, "seal_history")
		}
		if dailyBar == nil {
			missing = append(missing, "daily_bar")
		}
		writeJSON(w, http.StatusOK, model.FocusReplayDetail{
			Mode:               "replay",
			TradeDate:          reqDate,
			Code:               code,
			Name:               name,
			Ticks:              nonNilSlice(ticks),
			SealHistory:        nonNilSlice(sealHistory),
			DailyBar:           dailyBar,
			OrderbookAvailable: false,
			MissingFields:      missing,
		})
		return
	}

	// Live read-only query: read hot projection only, never trigger on-demand fetch.
	if isReadOnlyQuery(r) {
		state, ok := s.hot.FocusDetail(code)
		if !ok {
			writeJSONError(w, http.StatusNotFound, "focus stock not found in cache")
			return
		}
		if largeOnly {
			state.RecentTicks = filterLargeTicks(state.RecentTicks)
		}
		writeJSON(w, http.StatusOK, state)
		return
	}

	// Live / on-demand refresh
	if r.URL.Query().Get("refresh") == "true" && s.collector != nil {
		state, err := s.collector.FetchFocusOnDemand(r.Context(), code, effDate)
		if err != nil {
			writeJSONError(w, http.StatusBadGateway, err.Error())
			return
		}
		if largeOnly {
			state.RecentTicks = filterLargeTicks(state.RecentTicks)
		}
		writeJSON(w, http.StatusOK, state)
		return
	}

	state, ok := s.hot.FocusDetail(code)
	if !ok {
		if s.collector != nil {
			var err error
			state, err = s.collector.FetchFocusOnDemand(r.Context(), code, effDate)
			if err != nil {
				writeJSONError(w, http.StatusNotFound, "focus stock not cached and live fetch failed")
				return
			}
		} else {
			writeJSONError(w, http.StatusNotFound, "focus stock not found")
			return
		}
	}
	if largeOnly {
		state.RecentTicks = filterLargeTicks(state.RecentTicks)
	}
	writeJSON(w, http.StatusOK, state)
}

func (s *Server) handleWatchlistGet(w http.ResponseWriter, r *http.Request) {
	codes, err := s.cold.GetWatchlist(r.Context())
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"codes": nonNilSlice(codes)})
}

func (s *Server) handleWatchlistAdd(w http.ResponseWriter, r *http.Request) {
	code := strings.TrimSpace(r.PathValue("code"))
	if len(code) != 6 {
		writeJSONError(w, http.StatusBadRequest, "stock code must be 6 digits")
		return
	}
	note := strings.TrimSpace(r.URL.Query().Get("note"))
	if err := s.cold.AddWatchlist(r.Context(), code, note); err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	if wl, err := s.cold.GetWatchlist(r.Context()); err == nil {
		s.hot.SetWatchlist(wl)
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": "added", "code": code})
}

func (s *Server) handleWatchlistDelete(w http.ResponseWriter, r *http.Request) {
	code := strings.TrimSpace(r.PathValue("code"))
	if err := s.cold.RemoveWatchlist(r.Context(), code); err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	if wl, err := s.cold.GetWatchlist(r.Context()); err == nil {
		s.hot.SetWatchlist(wl)
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": "removed", "code": code})
}

// Recommender sub-module read endpoints
func (s *Server) handleRecommendationsToday(w http.ResponseWriter, r *http.Request) {
	items, err := s.cold.GetRecommendationsByDate(r.Context(), "")
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	tradeDate := ""
	if len(items) > 0 {
		tradeDate = items[0].TradeDate
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"trade_date":      tradeDate,
		"recommendations": nonNilSlice(items),
	})
}

func (s *Server) handleRecommendationDates(w http.ResponseWriter, r *http.Request) {
	dates, err := s.cold.GetRecommendationDates(r.Context())
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, nonNilSlice(dates))
}

func (s *Server) handleRecommendationsByDate(w http.ResponseWriter, r *http.Request) {
	d := strings.TrimSpace(r.PathValue("date"))
	items, err := s.cold.GetRecommendationsByDate(r.Context(), d)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, nonNilSlice(items))
}

func (s *Server) handlePredictionsTop(w http.ResponseWriter, r *http.Request) {
	d := strings.TrimSpace(r.URL.Query().Get("date"))
	topN := parseQueryInt(r, "top_n", 20)
	items, err := s.cold.GetTopPredictions(r.Context(), d, topN)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	tradeDate := d
	if tradeDate == "" && len(items) > 0 {
		tradeDate = items[0].TradeDate
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"trade_date":      tradeDate,
		"top_predictions": nonNilSlice(items),
	})
}

func (s *Server) handleTrackingPerformance(w http.ResponseWriter, r *http.Request) {
	start := strings.TrimSpace(r.URL.Query().Get("start"))
	end := strings.TrimSpace(r.URL.Query().Get("end"))
	summary, err := s.cold.GetTrackingSummary(r.Context(), start, end)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	summary.Details = nonNilSlice(summary.Details)
	writeJSON(w, http.StatusOK, summary)
}

func (s *Server) handleBacktestSummary(w http.ResponseWriter, r *http.Request) {
	start := strings.TrimSpace(r.URL.Query().Get("start"))
	end := strings.TrimSpace(r.URL.Query().Get("end"))
	costBps := 0.0
	if raw := strings.TrimSpace(r.URL.Query().Get("cost_bps")); raw != "" {
		parsed, err := strconv.ParseFloat(raw, 64)
		if err != nil || parsed < 0 || parsed > 200 {
			writeJSONError(w, http.StatusBadRequest, "invalid cost_bps (expected 0..200)")
			return
		}
		costBps = parsed
	}
	summary, err := s.cold.GetBacktestSummary(r.Context(), start, end, costBps)
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	summary.Strategies = nonNilSlice(summary.Strategies)
	summary.Points = nonNilSlice(summary.Points)
	writeJSON(w, http.StatusOK, summary)
}

func (s *Server) handleCollectorRefresh(w http.ResponseWriter, r *http.Request) {
	if s.collector == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "collector unavailable")
		return
	}
	effDate := s.cal.EffectiveTradeDate(time.Now())
	_ = s.collector.RefreshL1(r.Context())
	s.collector.RefreshL2(r.Context(), effDate)
	s.collector.RefreshL3Focus(r.Context(), effDate)
	writeJSON(w, http.StatusOK, map[string]any{
		"status":     "refreshed",
		"trade_date": effDate,
		"overview":   s.hot.Overview(),
	})
}

func (s *Server) handleCollectorArchive(w http.ResponseWriter, r *http.Request) {
	if s.collector == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "collector unavailable")
		return
	}
	targetDate := strings.TrimSpace(r.URL.Query().Get("date"))
	if targetDate == "" {
		targetDate = s.cal.EffectiveTradeDate(time.Now())
	}
	if err := s.collector.ArchivePostMarket(r.Context(), targetDate); err != nil {
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"status":     "archived",
		"trade_date": targetDate,
	})
}

func (s *Server) handleWorkerStatus(w http.ResponseWriter, r *http.Request) {
	if s.pyWorker == nil {
		writeJSON(w, http.StatusOK, model.WorkerStatus{LastStatus: "disabled"})
		return
	}
	writeJSON(w, http.StatusOK, s.pyWorker.Status())
}

func (s *Server) handleWorkerRun(w http.ResponseWriter, r *http.Request) {
	if s.pyWorker == nil {
		writeJSONError(w, http.StatusServiceUnavailable, "python worker unavailable")
		return
	}
	targetDate := strings.TrimSpace(r.URL.Query().Get("date"))
	if targetDate == "" {
		targetDate = s.cal.EffectiveTradeDate(time.Now())
	}
	if err := s.pyWorker.TriggerAsync(targetDate); err != nil {
		if errors.Is(err, worker.ErrWorkerAlreadyRunning) {
			writeJSONError(w, http.StatusConflict, err.Error())
			return
		}
		writeJSONError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]any{
		"status":     "started",
		"trade_date": targetDate,
	})
}

func filterLargeTicks(ticks []model.FocusTick) []model.FocusTick {
	out := make([]model.FocusTick, 0, len(ticks))
	for _, tk := range ticks {
		if tk.IsLargeOrder {
			out = append(out, tk)
		}
	}
	return out
}

func parseQueryInt(r *http.Request, key string, def int) int {
	raw := strings.TrimSpace(r.URL.Query().Get(key))
	if raw == "" {
		return def
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n <= 0 {
		return def
	}
	return n
}

func nonNilSlice[T any](s []T) []T {
	if s == nil {
		return make([]T, 0)
	}
	return s
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeJSONError(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, map[string]string{"error": msg})
}
