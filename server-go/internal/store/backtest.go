package store

import (
	"context"
	"database/sql"
	"math"
	"os"
	"sort"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
)

const (
	btStrategyLLM               = "llm"
	btStrategyModelTop3Filtered = "model_top3_filtered"
	btStrategyModelTop3Raw      = "model_top3_raw"
	btStrategyBenchLimitUp      = "benchmark_limit_up"
	btStrategyBenchCSI300       = "benchmark_csi300"
)

var btStrategyOrder = []string{
	btStrategyLLM,
	btStrategyModelTop3Filtered,
	btStrategyModelTop3Raw,
	btStrategyBenchLimitUp,
	btStrategyBenchCSI300,
}

var btStrategyLabels = map[string]string{
	btStrategyLLM:               "LLM 精选",
	btStrategyModelTop3Filtered: "纯模型 Top-3 (可买过滤)",
	btStrategyModelTop3Raw:      "纯模型 Top-3 (原始)",
	btStrategyBenchLimitUp:      "全买涨停池基准",
	btStrategyBenchCSI300:       "沪深 300 基准",
}

type backtestDailyRow struct {
	RecDate           string
	TrackDate         string
	Strategy          string
	TotalCount        int
	BuyableCount      int
	UnbuyableCount    int
	HitCount          int
	EvaluatedHitCount int
	DailyReturn       *float64
	GrossDailyReturn  *float64
	NAV               float64
	Drawdown          float64
}

func btRound4(v float64) float64 {
	return math.Round(v*10000) / 10000
}

func btRound6(v float64) float64 {
	return math.Round(v*1000000) / 1000000
}

func btFloatPtr(v float64) *float64 {
	x := v
	return &x
}

func computeNavAndMDD(returns []*float64) ([]float64, []float64, float64, float64) {
	nav := 1.0
	peak := 1.0
	minDD := 0.0
	navs := make([]float64, len(returns))
	dds := make([]float64, len(returns))
	for i, ret := range returns {
		if ret != nil {
			nav *= 1.0 + *ret/100.0
			if nav > peak {
				peak = nav
			}
		}
		dd := 0.0
		if peak > 0 {
			dd = (nav/peak - 1.0) * 100.0
		}
		if dd < minDD {
			minDD = dd
		}
		navs[i] = btRound6(nav)
		dds[i] = btRound4(dd)
	}
	return navs, dds, btRound6(nav), btRound4(minDD)
}

func computeStrategyMetrics(
	strategy string,
	rows []backtestDailyRow,
	limitUpCum *float64,
	csi300Cum *float64,
) model.BacktestStrategyMetrics {
	sort.Slice(rows, func(i, j int) bool {
		if rows[i].RecDate == rows[j].RecDate {
			return rows[i].TrackDate < rows[j].TrackDate
		}
		return rows[i].RecDate < rows[j].RecDate
	})

	rets := make([]*float64, len(rows))
	var (
		tradingDays     int
		activeDays      int
		cashDays        int
		totalPicks      int
		buyablePicks    int
		unbuyablePicks  int
		hitCount        int
		evalHitCount    int
		activeSum       float64
		winCount        int
		winSum          float64
		lossCount       int
		lossSum         float64
	)

	for i, r := range rows {
		rets[i] = r.DailyReturn
		totalPicks += r.TotalCount
		buyablePicks += r.BuyableCount
		unbuyablePicks += r.UnbuyableCount
		hitCount += r.HitCount
		evalHitCount += r.EvaluatedHitCount
		if r.DailyReturn != nil {
			tradingDays++
			if r.BuyableCount > 0 {
				activeDays++
				val := *r.DailyReturn
				activeSum += val
				if val > 0 {
					winCount++
					winSum += val
				} else if val < 0 {
					lossCount++
					lossSum += val
				}
			} else if r.UnbuyableCount > 0 {
				cashDays++
			}
		}
	}

	_, _, finalNAV, maxDD := computeNavAndMDD(rets)
	cumRet := btRound4((finalNAV - 1.0) * 100.0)

	m := model.BacktestStrategyMetrics{
		Strategy:            strategy,
		Label:               btStrategyLabels[strategy],
		TradingDays:         tradingDays,
		ActiveDays:          activeDays,
		CashDays:            cashDays,
		TotalPicks:          totalPicks,
		BuyablePicks:        buyablePicks,
		UnbuyablePicks:      unbuyablePicks,
		HitCount:            hitCount,
		EvaluatedHitCount:   evalHitCount,
		FinalNAV:            finalNAV,
		CumulativeReturnPct: cumRet,
		MaxDrawdownPct:      maxDD,
	}
	if m.Label == "" {
		m.Label = strategy
	}
	if evalHitCount > 0 {
		m.HitRate = btFloatPtr(btRound4(float64(hitCount) / float64(evalHitCount)))
	}
	if activeDays > 0 {
		m.WinRate = btFloatPtr(btRound4(float64(winCount) / float64(activeDays)))
		m.AvgDailyReturnPct = btFloatPtr(btRound4(activeSum / float64(activeDays)))
	}
	if winCount > 0 && lossCount > 0 {
		avgWin := winSum / float64(winCount)
		avgLoss := math.Abs(lossSum / float64(lossCount))
		if avgLoss > 0 {
			m.ProfitLossRatio = btFloatPtr(btRound4(avgWin / avgLoss))
		}
	}
	if strategy != btStrategyBenchLimitUp && limitUpCum != nil && tradingDays > 0 {
		m.ExcessVsLimitUpPct = btFloatPtr(btRound4(cumRet - *limitUpCum))
	}
	if strategy != btStrategyBenchCSI300 && csi300Cum != nil && tradingDays > 0 {
		m.ExcessVsCSI300Pct = btFloatPtr(btRound4(cumRet - *csi300Cum))
	}
	return m
}

func computeABDiff(
	llmByDate map[string]backtestDailyRow,
	baseByDate map[string]backtestDailyRow,
	baseline string,
) model.BacktestABDiff {
	var overlap []string
	for d, lr := range llmByDate {
		if br, ok := baseByDate[d]; ok && lr.DailyReturn != nil && br.DailyReturn != nil {
			overlap = append(overlap, d)
		}
	}
	sort.Strings(overlap)
	diff := model.BacktestABDiff{
		BaselineStrategy: baseline,
		OverlapDays:      len(overlap),
	}
	if len(overlap) == 0 {
		return diff
	}

	llmRets := make([]*float64, len(overlap))
	baseRets := make([]*float64, len(overlap))
	var (
		llmSum, baseSum          float64
		llmAct, llmWin           int
		baseAct, baseWin         int
		llmHit, llmEvalHit       int
		baseHit, baseEvalHit     int
	)
	for i, d := range overlap {
		lr := llmByDate[d]
		br := baseByDate[d]
		llmRets[i] = lr.DailyReturn
		baseRets[i] = br.DailyReturn
		llmSum += *lr.DailyReturn
		baseSum += *br.DailyReturn
		if lr.BuyableCount > 0 {
			llmAct++
			if *lr.DailyReturn > 0 {
				llmWin++
			}
		}
		if br.BuyableCount > 0 {
			baseAct++
			if *br.DailyReturn > 0 {
				baseWin++
			}
		}
		llmHit += lr.HitCount
		llmEvalHit += lr.EvaluatedHitCount
		baseHit += br.HitCount
		baseEvalHit += br.EvaluatedHitCount
	}

	_, _, llmNAV, llmMDD := computeNavAndMDD(llmRets)
	_, _, baseNAV, baseMDD := computeNavAndMDD(baseRets)
	llmCum := btRound4((llmNAV - 1.0) * 100.0)
	baseCum := btRound4((baseNAV - 1.0) * 100.0)

	diff.LLMCumulativeReturnPct = btFloatPtr(llmCum)
	diff.BaselineCumulativeRetPct = btFloatPtr(baseCum)
	diff.CumulativeReturnDiffPct = btFloatPtr(btRound4(llmCum - baseCum))
	diff.AvgDailyReturnDiffPct = btFloatPtr(btRound4((llmSum/float64(len(overlap))) - (baseSum/float64(len(overlap)))))
	diff.MaxDrawdownDiffPct = btFloatPtr(btRound4(llmMDD - baseMDD))

	if llmAct > 0 && baseAct > 0 {
		diff.WinRateDiff = btFloatPtr(btRound4(float64(llmWin)/float64(llmAct) - float64(baseWin)/float64(baseAct)))
	}
	if llmEvalHit > 0 && baseEvalHit > 0 {
		diff.HitRateDiff = btFloatPtr(btRound4(float64(llmHit)/float64(llmEvalHit) - float64(baseHit)/float64(baseEvalHit)))
	}
	return diff
}

func (s *ColdStore) queryBacktestDailyRows(
	ctx context.Context,
	startDate, endDate string,
	costBps float64,
) ([]backtestDailyRow, error) {
	query := `
		SELECT CAST(rec_date AS TEXT), CAST(track_date AS TEXT), strategy,
		       total_count, buyable_count, unbuyable_count,
		       hit_count, evaluated_hit_count,
		       daily_return, gross_daily_return, nav, drawdown
		FROM backtest_daily
		WHERE cost_bps = ?
	`
	args := []any{costBps}
	if startDate != "" {
		query += ` AND rec_date >= ?`
		args = append(args, startDate)
	}
	if endDate != "" {
		query += ` AND rec_date <= ?`
		args = append(args, endDate)
	}
	query += ` ORDER BY rec_date ASC, strategy ASC`

	rows, err := s.db.QueryContext(ctx, query, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	cal := calendar.New(os.Getenv("HUB_HOLIDAY_FILE"))
	var out []backtestDailyRow
	for rows.Next() {
		var (
			r           backtestDailyRow
			dailyRet    sql.NullFloat64
			grossRet    sql.NullFloat64
		)
		if err := rows.Scan(
			&r.RecDate, &r.TrackDate, &r.Strategy,
			&r.TotalCount, &r.BuyableCount, &r.UnbuyableCount,
			&r.HitCount, &r.EvaluatedHitCount,
			&dailyRet, &grossRet, &r.NAV, &r.Drawdown,
		); err != nil {
			return nil, err
		}
		r.RecDate = normalizeDateOnly(r.RecDate)
		r.TrackDate = normalizeDateOnly(r.TrackDate)
		if r.TrackDate != nextTradingDate(cal, r.RecDate) {
			continue
		}
		if dailyRet.Valid {
			v := dailyRet.Float64
			r.DailyReturn = &v
		}
		if grossRet.Valid {
			v := grossRet.Float64
			r.GrossDailyReturn = &v
		}
		out = append(out, r)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return out, nil
}

// GetBacktestSummary returns read-only portfolio backtest NAV curves, dual benchmarks,
// and LLM vs pure-model Top-3 A/B comparison from backtest_daily.
func (s *ColdStore) GetBacktestSummary(
	ctx context.Context,
	startDate, endDate string,
	costBps float64,
) (model.BacktestSummary, error) {
	empty := model.BacktestSummary{
		StartDate: startDate,
		EndDate:   endDate,
		CostBps:   costBps,
		TotalDays: 0,
		Strategies: []model.BacktestStrategyMetrics{},
		ABComparison: model.BacktestABComparison{
			LLMVsModelTop3Filtered: model.BacktestABDiff{BaselineStrategy: btStrategyModelTop3Filtered},
			LLMVsModelTop3Raw:      model.BacktestABDiff{BaselineStrategy: btStrategyModelTop3Raw},
		},
		Points: []model.BacktestPoint{},
	}
	if !s.tableExists(ctx, "backtest_daily") {
		return empty, nil
	}

	rawRows, err := s.queryBacktestDailyRows(ctx, startDate, endDate, costBps)
	if err != nil {
		return empty, err
	}
	derived := false
	if len(rawRows) == 0 && costBps != 0 {
		rawRows, err = s.queryBacktestDailyRows(ctx, startDate, endDate, 0)
		if err != nil {
			return empty, err
		}
		derived = true
	}
	if len(rawRows) == 0 {
		return empty, nil
	}

	byStrategy := make(map[string]map[string]backtestDailyRow, len(btStrategyOrder))
	for _, st := range btStrategyOrder {
		byStrategy[st] = make(map[string]backtestDailyRow)
	}
	dateToTrack := make(map[string]string)

	for _, r := range rawRows {
		if derived {
			if r.Strategy == btStrategyBenchCSI300 {
				r.DailyReturn = r.GrossDailyReturn
			} else if r.BuyableCount > 0 && r.GrossDailyReturn != nil {
				r.DailyReturn = btFloatPtr(btRound4(*r.GrossDailyReturn - costBps/100.0))
			} else if r.UnbuyableCount > 0 {
				r.DailyReturn = btFloatPtr(0.0)
			} else {
				r.DailyReturn = nil
			}
		}
		dateToTrack[r.RecDate] = r.TrackDate
		if m, ok := byStrategy[r.Strategy]; ok {
			m[r.RecDate] = r
		}
	}

	allDates := make([]string, 0, len(dateToTrack))
	for d := range dateToTrack {
		allDates = append(allDates, d)
	}
	sort.Strings(allDates)
	if len(allDates) == 0 {
		return empty, nil
	}

	recomputed := make(map[string]map[string]backtestDailyRow, len(btStrategyOrder))
	for _, st := range btStrategyOrder {
		var seq []backtestDailyRow
		var rets []*float64
		for _, d := range allDates {
			if r, ok := byStrategy[st][d]; ok {
				seq = append(seq, r)
				rets = append(rets, r.DailyReturn)
			}
		}
		navs, dds, _, _ := computeNavAndMDD(rets)
		m := make(map[string]backtestDailyRow, len(seq))
		for i, r := range seq {
			r.NAV = navs[i]
			r.Drawdown = dds[i]
			m[r.RecDate] = r
		}
		recomputed[st] = m
	}

	var luCum, csiCum *float64
	if m := recomputed[btStrategyBenchLimitUp]; len(m) > 0 {
		var lastNAV float64
		hasEval := false
		for _, d := range allDates {
			if r, ok := m[d]; ok {
				lastNAV = r.NAV
				if r.DailyReturn != nil {
					hasEval = true
				}
			}
		}
		if hasEval {
			luCum = btFloatPtr(btRound4((lastNAV - 1.0) * 100.0))
		}
	}
	if m := recomputed[btStrategyBenchCSI300]; len(m) > 0 {
		var lastNAV float64
		hasEval := false
		for _, d := range allDates {
			if r, ok := m[d]; ok {
				lastNAV = r.NAV
				if r.DailyReturn != nil {
					hasEval = true
				}
			}
		}
		if hasEval {
			csiCum = btFloatPtr(btRound4((lastNAV - 1.0) * 100.0))
		}
	}

	strategies := make([]model.BacktestStrategyMetrics, 0, len(btStrategyOrder))
	for _, st := range btStrategyOrder {
		var seq []backtestDailyRow
		for _, d := range allDates {
			if r, ok := recomputed[st][d]; ok {
				seq = append(seq, r)
			}
		}
		strategies = append(strategies, computeStrategyMetrics(st, seq, luCum, csiCum))
	}

	ab := model.BacktestABComparison{
		LLMVsModelTop3Filtered: computeABDiff(
			recomputed[btStrategyLLM],
			recomputed[btStrategyModelTop3Filtered],
			btStrategyModelTop3Filtered,
		),
		LLMVsModelTop3Raw: computeABDiff(
			recomputed[btStrategyLLM],
			recomputed[btStrategyModelTop3Raw],
			btStrategyModelTop3Raw,
		),
	}

	points := make([]model.BacktestPoint, 0, len(allDates))
	for _, d := range allDates {
		pt := model.BacktestPoint{
			RecDate:   d,
			TrackDate: dateToTrack[d],
		}
		if r, ok := recomputed[btStrategyLLM][d]; ok {
			pt.LLMReturn = r.DailyReturn
			pt.LLMBuyable = r.BuyableCount
			pt.LLMUnbuyable = r.UnbuyableCount
			if r.DailyReturn != nil {
				pt.LLMNAV = btFloatPtr(r.NAV)
			}
		}
		if r, ok := recomputed[btStrategyModelTop3Filtered][d]; ok {
			pt.ModelTop3Return = r.DailyReturn
			pt.ModelTop3Buyable = r.BuyableCount
			if r.DailyReturn != nil {
				pt.ModelTop3NAV = btFloatPtr(r.NAV)
			}
		}
		if r, ok := recomputed[btStrategyModelTop3Raw][d]; ok {
			pt.ModelTop3RawRet = r.DailyReturn
			if r.DailyReturn != nil {
				pt.ModelTop3RawNAV = btFloatPtr(r.NAV)
			}
		}
		if r, ok := recomputed[btStrategyBenchLimitUp][d]; ok {
			pt.LimitUpReturn = r.DailyReturn
			if r.DailyReturn != nil {
				pt.LimitUpNAV = btFloatPtr(r.NAV)
			}
		}
		if r, ok := recomputed[btStrategyBenchCSI300][d]; ok {
			pt.CSI300Return = r.DailyReturn
			if r.DailyReturn != nil {
				pt.CSI300NAV = btFloatPtr(r.NAV)
			}
		}
		points = append(points, pt)
	}

	return model.BacktestSummary{
		StartDate:    allDates[0],
		EndDate:      allDates[len(allDates)-1],
		CostBps:      costBps,
		TotalDays:    len(allDates),
		Strategies:   strategies,
		ABComparison: ab,
		Points:       points,
	}, nil
}
