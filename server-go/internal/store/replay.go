package store

import (
	"context"
	"encoding/json"
	"fmt"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	defaultSentimentVersion = "market.sentiment.v2"
	defaultSentimentSTScope = "include_st"
	legacySentimentVersion  = "market.sentiment.v1"
)

func resolveSentimentVersion(version string) string {
	if v := strings.TrimSpace(version); v != "" {
		return v
	}
	return defaultSentimentVersion
}

func resolveSentimentSTScope(scope string) string {
	if v := strings.TrimSpace(scope); v != "" {
		return v
	}
	return defaultSentimentSTScope
}

// GetMarketOverviewByDate reads only cold SQLite slices for one exact historical date.
func (s *ColdStore) GetMarketOverviewByDate(ctx context.Context, tradeDate, version, stScope string) (model.ReplayMarketOverview, error) {
	version = resolveSentimentVersion(version)
	stScope = resolveSentimentSTScope(stScope)

	ov := model.ReplayMarketOverview{
		Mode:                    "replay",
		TradeDate:               tradeDate,
		Indices:                 []model.IndexQuote{},
		Distribution:            []model.DistributionBucket{},
		FormulaVersion:          version,
		SentimentSTScope:        stScope,
		SentimentMissingReasons: []string{},
		MissingFields:           []string{"distribution"},
	}

	if s.tableExists(ctx, "hub_indices_daily") {
		rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_indices_daily WHERE trade_date = ? ORDER BY symbol ASC`, tradeDate)
		if err != nil {
			return ov, err
		}
		for _, row := range rows {
			updatedAt, _ := rowString(row, "updated_at")
			ov.Indices = append(ov.Indices, model.IndexQuote{
				Symbol:     rowStringValue(row, "symbol"),
				Code:       rowStringValue(row, "code"),
				Name:       rowStringValue(row, "name"),
				Price:      rowFloat(row, "price"),
				PreClose:   rowFloat(row, "pre_close"),
				Open:       rowFloat(row, "open_price", "open"),
				High:       rowFloat(row, "high_price", "high"),
				Low:        rowFloat(row, "low_price", "low"),
				Change:     rowFloat(row, "change_val", "change"),
				PctChange:  rowFloat(row, "pct_change"),
				AmountYuan: rowFloat(row, "amount_yuan"),
				QuoteTime:  updatedAt,
			})
		}
	}
	if len(ov.Indices) == 0 {
		ov.MissingFields = append(ov.MissingFields, "indices")
	}

	usedSentiment := false
	if s.tableExists(ctx, "hub_indicator_sentiment_daily") {
		rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_indicator_sentiment_daily WHERE trade_date = ?`, tradeDate)
		if err != nil {
			return ov, err
		}
		for _, row := range rows {
			if !rowMatchesVersionScope(row, version, stScope) {
				continue
			}
			pt := mapSentimentRow(row, version, stScope, tradeDate, tradeDate, true)
			applySentimentPointToOverview(&ov, pt, row)
			usedSentiment = true
			break
		}
	}
	if !usedSentiment && s.tableExists(ctx, "hub_sentiment_daily") {
		rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_sentiment_daily WHERE trade_date = ? LIMIT 1`, tradeDate)
		if err != nil {
			return ov, err
		}
		if len(rows) > 0 {
			row := rows[0]
			pt := mapSentimentRow(row, legacySentimentVersion, stScope, tradeDate, tradeDate, true)
			applySentimentPointToOverview(&ov, pt, row)
			ov.FormulaVersion = legacySentimentVersion
			usedSentiment = true
		}
	}
	if !usedSentiment {
		ov.SentimentScore = nil
		ov.SentimentStage = "unavailable"
		ov.SentimentStageLabel = "暂无数据"
		ov.SentimentQuality = "missing"
		ov.SentimentMissingReasons = []string{"sentiment_unavailable"}
		ov.MissingFields = append(ov.MissingFields, "sentiment")

		counts, err := s.limitPoolCounts(ctx, tradeDate)
		if err != nil {
			return ov, err
		}
		ov.LimitUpCount = counts[model.PoolLimitUp]
		ov.BrokenCount = counts[model.PoolBroken]
		ov.LimitDownCount = counts[model.PoolLimitDown]
	}

	return ov, nil
}

func applySentimentPointToOverview(ov *model.ReplayMarketOverview, pt model.ReplaySentimentPoint, row map[string]any) {
	ov.UpCount = pt.UpCount
	ov.DownCount = pt.DownCount
	ov.LimitUpCount = pt.LimitUpCount
	ov.LimitDownCount = pt.LimitDownCount
	ov.BrokenCount = pt.BrokenCount
	ov.BlinkRate = pt.BlinkRate
	ov.MaxBoardHeight = pt.MaxBoardHeight
	ov.PrevZTAvgPct = pt.PrevZTAvgPct
	ov.TotalAmountYi = pt.TotalAmountYi
	ov.SentimentScore = pt.SentimentScore
	ov.FormulaVersion = pt.FormulaVersion
	ov.SentimentStage = pt.SentimentStage
	ov.SentimentStageLabel = pt.SentimentStageLabel
	ov.SentimentQuality = pt.SentimentQuality
	ov.SentimentSTScope = pt.SentimentSTScope
	ov.SentimentComponents = pt.SentimentComponents
	ov.SentimentMissingReasons = pt.SentimentMissingReasons
	ov.SnapshotID = pt.SnapshotID

	flat := rowInt(row, "flat_count")
	ov.FlatCount = flat
	total := rowInt(row, "total_stocks")
	if total == 0 && (ov.UpCount+ov.DownCount+flat) > 0 {
		total = ov.UpCount + ov.DownCount + flat
	}
	ov.TotalStocks = total
	if upd, ok := rowString(row, "updated_at"); ok && upd != "" {
		if ts, err := time.Parse(time.RFC3339Nano, upd); err == nil {
			ov.UpdatedAt = ts
		} else if ts, err := time.Parse(time.RFC3339, upd); err == nil {
			ov.UpdatedAt = ts
		}
	}
}

func (s *ColdStore) limitPoolCounts(ctx context.Context, tradeDate string) (map[model.PoolType]int, error) {
	out := map[model.PoolType]int{}
	if !s.tableExists(ctx, "hub_limit_pools") {
		return out, nil
	}
	rows, err := s.queryMapRows(ctx, `SELECT pool_type, COUNT(*) AS cnt FROM hub_limit_pools WHERE trade_date = ? GROUP BY pool_type`, tradeDate)
	if err != nil {
		return out, err
	}
	for _, row := range rows {
		pt := model.PoolType(rowStringValue(row, "pool_type"))
		out[pt] = rowInt(row, "cnt", "count")
	}
	return out, nil
}

// GetSentimentHistoryUntil returns chronological daily sentiment points ending at endDate.
func (s *ColdStore) GetSentimentHistoryUntil(ctx context.Context, days int, endDate, version, stScope string) ([]model.ReplaySentimentPoint, error) {
	if days <= 0 {
		days = 60
	}
	version = resolveSentimentVersion(version)
	stScope = resolveSentimentSTScope(stScope)

	if s.tableExists(ctx, "hub_indicator_sentiment_daily") {
		query := `SELECT * FROM hub_indicator_sentiment_daily`
		var args []any
		if strings.TrimSpace(endDate) != "" {
			query += ` WHERE trade_date <= ?`
			args = append(args, endDate)
		}
		rows, err := s.queryMapRows(ctx, query, args...)
		if err != nil {
			return nil, err
		}
		pts := make([]model.ReplaySentimentPoint, 0, len(rows))
		for _, row := range rows {
			if !rowMatchesVersionScope(row, version, stScope) {
				continue
			}
			date := rowStringValue(row, "trade_date")
			if date == "" {
				continue
			}
			if endDate != "" && date > endDate {
				continue
			}
			pts = append(pts, mapSentimentRow(row, version, stScope, date, date, true))
		}
		if len(pts) > 0 {
			sort.Slice(pts, func(i, j int) bool { return pts[i].TradeDate < pts[j].TradeDate })
			if len(pts) > days {
				pts = pts[len(pts)-days:]
			}
			return nonNilReplaySentimentPoints(pts), nil
		}
	}

	if !s.tableExists(ctx, "hub_sentiment_daily") {
		return []model.ReplaySentimentPoint{}, nil
	}
	query := `SELECT * FROM hub_sentiment_daily`
	var args []any
	if strings.TrimSpace(endDate) != "" {
		query += ` WHERE trade_date <= ?`
		args = append(args, endDate)
	}
	query += ` ORDER BY trade_date DESC LIMIT ?`
	args = append(args, days)
	rows, err := s.queryMapRows(ctx, query, args...)
	if err != nil {
		return nil, err
	}
	pts := make([]model.ReplaySentimentPoint, 0, len(rows))
	for _, row := range rows {
		date := rowStringValue(row, "trade_date")
		pts = append(pts, mapSentimentRow(row, legacySentimentVersion, stScope, date, date, true))
	}
	for i, j := 0, len(pts)-1; i < j; i, j = i+1, j-1 {
		pts[i], pts[j] = pts[j], pts[i]
	}
	return nonNilReplaySentimentPoints(pts), nil
}

// GetIntradaySentimentVersioned returns one exact date's archived minute sentiment points.
func (s *ColdStore) GetIntradaySentimentVersioned(ctx context.Context, tradeDate, version, stScope string) ([]model.ReplaySentimentPoint, error) {
	version = resolveSentimentVersion(version)
	stScope = resolveSentimentSTScope(stScope)

	if s.tableExists(ctx, "hub_indicator_sentiment_1m") {
		rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_indicator_sentiment_1m WHERE trade_date = ?`, tradeDate)
		if err != nil {
			return nil, err
		}
		pts := make([]model.ReplaySentimentPoint, 0, len(rows))
		for _, row := range rows {
			if !rowMatchesVersionScope(row, version, stScope) {
				continue
			}
			pts = append(pts, mapSentimentRow(row, version, stScope, tradeDate, "", false))
		}
		if len(pts) > 0 {
			sort.Slice(pts, func(i, j int) bool { return pts[i].TimeLabel < pts[j].TimeLabel })
			return nonNilReplaySentimentPoints(pts), nil
		}
	}

	if !s.tableExists(ctx, "hub_intraday_sentiment_1m") {
		return []model.ReplaySentimentPoint{}, nil
	}
	rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_intraday_sentiment_1m WHERE trade_date = ? ORDER BY time_label ASC`, tradeDate)
	if err != nil {
		return nil, err
	}
	pts := make([]model.ReplaySentimentPoint, 0, len(rows))
	for _, row := range rows {
		pts = append(pts, mapSentimentRow(row, legacySentimentVersion, stScope, tradeDate, "", false))
	}
	return nonNilReplaySentimentPoints(pts), nil
}

// GetFocusListByDate returns focus stocks strictly from archived tables for tradeDate.
func (s *ColdStore) GetFocusListByDate(ctx context.Context, tradeDate string) ([]model.FocusStockState, error) {
	codeSet := map[string]struct{}{}
	tagsByCode := map[string]map[string]struct{}{}
	addTag := func(code, tag string) {
		code = strings.TrimSpace(code)
		if code == "" {
			return
		}
		codeSet[code] = struct{}{}
		if _, ok := tagsByCode[code]; !ok {
			tagsByCode[code] = map[string]struct{}{}
		}
		if tag != "" {
			tagsByCode[code][tag] = struct{}{}
		}
	}

	if s.tableExists(ctx, "hub_focus_signals") {
		rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_focus_signals WHERE trade_date = ?`, tradeDate)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			code := rowStringValue(row, "stock_code")
			reason := strings.ToLower(rowStringValue(row, "reason"))
			switch reason {
			case "limit_up", "broken":
				addTag(code, reason)
			case "":
				addTag(code, "")
			default:
				addTag(code, "rolling")
			}
		}
	}

	excluded := map[string]bool{}
	if s.tableExists(ctx, "hub_st_daily") {
		rows, err := s.queryMapRows(ctx, "SELECT code FROM hub_st_daily WHERE trade_date = ?", tradeDate)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			excluded[rowStringValue(row, "code")] = true
		}
	}
	// The universe is replaceable. Only use names observed on the replay date.
	if s.tableExists(ctx, "hub_stock_universe") {
		rows, err := s.queryMapRows(ctx, "SELECT code,name FROM hub_stock_universe WHERE date(updated_at,'+8 hours') = ?", tradeDate)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if model.IsSTStock(rowStringValue(row, "name")) {
				excluded[rowStringValue(row, "code")] = true
			}
		}
	}
	poolByCode := map[string]map[string]any{}
	if s.tableExists(ctx, "hub_limit_pools") {
		rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_limit_pools WHERE trade_date = ?`, tradeDate)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if model.IsSTStock(rowStringValue(row, "stock_name", "name")) {
				excluded[rowStringValue(row, "stock_code")] = true
			}
			poolType := rowStringValue(row, "pool_type")
			if poolType != string(model.PoolLimitUp) && poolType != string(model.PoolBroken) {
				continue
			}
			code := rowStringValue(row, "stock_code")
			addTag(code, poolType)
			prev, exists := poolByCode[code]
			// Prefer the limit_up row over broken when both exist.
			if !exists || poolType == string(model.PoolLimitUp) || rowStringValue(prev, "pool_type") != string(model.PoolLimitUp) {
				poolByCode[code] = row
			}
		}
	}

	if s.tableExists(ctx, "hub_focus_ticks") {
		rows, err := s.queryMapRows(ctx, `SELECT DISTINCT stock_code FROM hub_focus_ticks WHERE trade_date = ?`, tradeDate)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			addTag(rowStringValue(row, "stock_code"), "")
		}
	}

	codes := make([]string, 0, len(codeSet))
	for code := range codeSet {
		if excluded[code] {
			continue
		}
		codes = append(codes, code)
	}
	sort.Strings(codes)
	if len(codes) == 0 {
		return []model.FocusStockState{}, nil
	}

	bars, err := s.GetDailyBarsByDateCodes(ctx, tradeDate, codes)
	if err != nil {
		return nil, err
	}
	barByCode := make(map[string]model.DailyBar, len(bars))
	for _, bar := range bars {
		barByCode[bar.Code] = bar
	}

	out := make([]model.FocusStockState, 0, len(codes))
	for _, code := range codes {
		state := model.FocusStockState{
			Code:      code,
			Tags:      []string{},
			UpdatedAt: time.Time{},
		}
		for tag := range tagsByCode[code] {
			state.Tags = append(state.Tags, tag)
		}
		sort.Strings(state.Tags)

		var q model.StockQuote
		hasQuote := false
		if bar, ok := barByCode[code]; ok {
			hasQuote = true
			q.Open = bar.Open
			q.High = bar.High
			q.Low = bar.Low
			q.Price = bar.Close
			q.VolumeLots = bar.VolumeShares / 100
			q.AmountYuan = bar.AmountYuan
		}
		if pool, ok := poolByCode[code]; ok {
			hasQuote = true
			state.Name = rowStringValue(pool, "stock_name", "name")
			state.Industry = rowStringValue(pool, "industry")
			state.BoardHeight = rowInt(pool, "board_height")
			state.OpenCount = rowInt(pool, "open_count")
			state.Bid1SealYuan = rowFloat(pool, "seal_amount_yuan")
			floatCap := rowFloat(pool, "float_market_cap")
			if floatCap > 0 && state.Bid1SealYuan > 0 {
				state.SealFloatRatio = round4(state.Bid1SealYuan / floatCap)
			}
			if q.Price <= 0 {
				q.Price = rowFloat(pool, "price")
			}
			q.Code = code
			q.Name = state.Name
			q.Market = rowStringValue(pool, "market")
			q.PctChange = rowFloat(pool, "pct_change")
			q.TurnoverRate = rowFloat(pool, "turnover_rate")
			q.FloatMarketCapYuan = floatCap
			q.LimitUpPrice = rowFloat(pool, "limit_price")
		}
		if hasQuote {
			q.Code = code
			state.Quote = &q
		}
		out = append(out, state)
	}

	sort.Slice(out, func(i, j int) bool {
		if out[i].BoardHeight != out[j].BoardHeight {
			return out[i].BoardHeight > out[j].BoardHeight
		}
		if out[i].Bid1SealYuan != out[j].Bid1SealYuan {
			return out[i].Bid1SealYuan > out[j].Bid1SealYuan
		}
		return out[i].Code < out[j].Code
	})
	return out, nil
}

// GetFocusNameByDate reads the archived stock name from the daily pool slice.
func (s *ColdStore) GetFocusNameByDate(ctx context.Context, tradeDate, code string) (string, error) {
	if !s.tableExists(ctx, "hub_limit_pools") {
		return "", nil
	}
	rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_limit_pools WHERE trade_date = ? AND stock_code = ?`, tradeDate, code)
	if err != nil {
		return "", err
	}
	for _, row := range rows {
		if name := rowStringValue(row, "stock_name", "name"); name != "" {
			return name, nil
		}
	}
	return "", nil
}

// GetFocusSealHistory returns archived seal samples for one exact date and code.
func (s *ColdStore) GetFocusSealHistory(ctx context.Context, tradeDate, code string) ([]model.SealPoint, error) {
	if !s.tableExists(ctx, "hub_focus_seal_history") {
		return []model.SealPoint{}, nil
	}
	rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_focus_seal_history WHERE trade_date = ? AND stock_code = ? ORDER BY sample_time ASC`, tradeDate, code)
	if err != nil {
		return nil, err
	}
	out := make([]model.SealPoint, 0, len(rows))
	for _, row := range rows {
		out = append(out, model.SealPoint{
			Time:           rowStringValue(row, "sample_time", "time"),
			Price:          rowFloat(row, "price"),
			PctChange:      rowFloat(row, "pct_change"),
			Bid1Price:      rowFloat(row, "bid1_price"),
			Bid1VolumeLots: rowInt64(row, "bid1_volume_lots"),
			Bid1AmountYuan: rowFloat(row, "bid1_amount_yuan"),
			Ask1Price:      rowFloat(row, "ask1_price"),
			Ask1VolumeLots: rowInt64(row, "ask1_volume_lots"),
			IsSealed:       rowBool(row, "is_sealed"),
		})
	}
	return out, nil
}

// GetDailyBarByDateCode returns one archived daily bar for an exact date and code.
func (s *ColdStore) GetDailyBarByDateCode(ctx context.Context, tradeDate, code string) (*model.DailyBar, error) {
	if !s.tableExists(ctx, "hub_daily_bars") {
		return nil, nil
	}
	rows, err := s.queryMapRows(ctx, `SELECT * FROM hub_daily_bars WHERE trade_date = ? AND stock_code = ? LIMIT 1`, tradeDate, code)
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	bar := mapDailyBar(rows[0], tradeDate)
	return &bar, nil
}

// GetDailyBarsByDateCodes returns archived daily bars for exact date and requested codes.
func (s *ColdStore) GetDailyBarsByDateCodes(ctx context.Context, tradeDate string, codes []string) ([]model.DailyBar, error) {
	if len(codes) == 0 || !s.tableExists(ctx, "hub_daily_bars") {
		return []model.DailyBar{}, nil
	}
	seen := map[string]struct{}{}
	unique := make([]string, 0, len(codes))
	for _, code := range codes {
		code = strings.TrimSpace(code)
		if code == "" {
			continue
		}
		if _, ok := seen[code]; ok {
			continue
		}
		seen[code] = struct{}{}
		unique = append(unique, code)
	}
	out := make([]model.DailyBar, 0, len(unique))
	const chunk = 400
	for start := 0; start < len(unique); start += chunk {
		end := start + chunk
		if end > len(unique) {
			end = len(unique)
		}
		part := unique[start:end]
		placeholders := make([]string, len(part))
		args := make([]any, 0, len(part)+1)
		args = append(args, tradeDate)
		for i, code := range part {
			placeholders[i] = "?"
			args = append(args, code)
		}
		query := fmt.Sprintf("SELECT * FROM hub_daily_bars WHERE trade_date = ? AND stock_code IN (%s) ORDER BY stock_code ASC", strings.Join(placeholders, ","))
		rows, err := s.queryMapRows(ctx, query, args...)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			out = append(out, mapDailyBar(row, tradeDate))
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Code < out[j].Code })
	return out, nil
}

func mapDailyBar(row map[string]any, fallbackDate string) model.DailyBar {
	date := rowStringValue(row, "trade_date")
	if date == "" {
		date = fallbackDate
	}
	return model.DailyBar{
		TradeDate:    date,
		Code:         rowStringValue(row, "stock_code", "code"),
		Open:         rowFloat(row, "open_price", "open"),
		High:         rowFloat(row, "high_price", "high"),
		Low:          rowFloat(row, "low_price", "low"),
		Close:        rowFloat(row, "close_price", "close"),
		VolumeShares: rowInt64(row, "volume_shares"),
		AmountYuan:   rowFloat(row, "amount_yuan"),
	}
}

func mapSentimentRow(row map[string]any, defaultVersion, defaultScope, fallbackDate, fallbackTime string, isDaily bool) model.ReplaySentimentPoint {
	pt := model.ReplaySentimentPoint{
		TradeDate:               fallbackDate,
		TimeLabel:               fallbackTime,
		UpCount:                 rowInt(row, "up_count"),
		DownCount:               rowInt(row, "down_count"),
		LimitUpCount:            rowInt(row, "limit_up_count"),
		LimitDownCount:          rowInt(row, "limit_down_count"),
		BrokenCount:             rowInt(row, "broken_count"),
		BlinkRate:               rowFloat(row, "blink_rate"),
		MaxBoardHeight:          rowInt(row, "max_board_height"),
		PrevZTAvgPct:            rowFloat(row, "prev_zt_avg_pct"),
		TotalAmountYi:           rowFloat(row, "total_amount_yi"),
		SentimentScore:          rowFloatPtr(row, "sentiment_score", "score"),
		FormulaVersion:          firstNonEmpty(rowStringValue(row, "formula_version", "version"), defaultVersion),
		SentimentStage:          rowStringValue(row, "sentiment_stage", "stage"),
		SentimentStageLabel:     rowStringValue(row, "sentiment_stage_label", "stage_label"),
		SentimentQuality:        rowStringValue(row, "sentiment_quality", "quality"),
		SentimentSTScope:        firstNonEmpty(rowStringValue(row, "sentiment_st_scope", "st_scope"), defaultScope),
		SentimentComponents:     mapSentimentComponents(row),
		SentimentMissingReasons: rowStringSlice(row, "sentiment_missing_reasons", "missing_reasons", "missing_reasons_json", "sentiment_missing_reasons_json"),
		SnapshotID:              rowStringValue(row, "snapshot_id"),
	}
	if date := rowStringValue(row, "trade_date"); date != "" {
		pt.TradeDate = date
	}
	if isDaily {
		pt.TimeLabel = pt.TradeDate
	} else {
		if label := rowStringValue(row, "time_label", "minute"); label != "" {
			pt.TimeLabel = label
		}
	}
	if pt.SentimentStage == "" || pt.SentimentStageLabel == "" {
		stage, label := stageForScore(pt.SentimentScore)
		if pt.SentimentStage == "" {
			pt.SentimentStage = stage
		}
		if pt.SentimentStageLabel == "" {
			pt.SentimentStageLabel = label
		}
	}
	if pt.SentimentQuality == "" {
		if pt.SentimentScore != nil {
			pt.SentimentQuality = "complete"
		} else {
			pt.SentimentQuality = "missing"
		}
	}
	if pt.SentimentMissingReasons == nil {
		pt.SentimentMissingReasons = []string{}
	}
	return pt
}

func mapSentimentComponents(row map[string]any) *model.ReplaySentimentComponents {
	for _, key := range []string{"sentiment_components", "components_json", "sentiment_components_json", "components"} {
		if raw, ok := row[key]; ok && raw != nil {
			var parsed map[string]any
			if err := json.Unmarshal([]byte(toStringValue(raw)), &parsed); err == nil && len(parsed) > 0 {
				comp := &model.ReplaySentimentComponents{
					BreadthScore:       rowFloatPtr(parsed, "breadth_score", "breadth"),
					LimitStrengthScore: rowFloatPtr(parsed, "limit_strength_score", "limit_strength"),
					SealSuccessScore:   rowFloatPtr(parsed, "seal_success_score", "seal_success"),
					PrevZTPremiumScore: rowFloatPtr(parsed, "prev_zt_premium_score", "prev_zt_premium"),
				}
				return comp
			}
		}
	}
	hasAny := false
	for _, key := range []string{"breadth_score", "limit_strength_score", "seal_success_score", "prev_zt_premium_score"} {
		if _, ok := row[key]; ok {
			hasAny = true
			break
		}
	}
	if !hasAny {
		return nil
	}
	return &model.ReplaySentimentComponents{
		BreadthScore:       rowFloatPtr(row, "breadth_score", "breadth"),
		LimitStrengthScore: rowFloatPtr(row, "limit_strength_score", "limit_strength"),
		SealSuccessScore:   rowFloatPtr(row, "seal_success_score", "seal_success"),
		PrevZTPremiumScore: rowFloatPtr(row, "prev_zt_premium_score", "prev_zt_premium"),
	}
}

func rowMatchesVersionScope(row map[string]any, version, scope string) bool {
	if v, ok := rowString(row, "formula_version", "version"); ok {
		if v != version {
			return false
		}
	}
	if v, ok := rowString(row, "sentiment_st_scope", "st_scope"); ok {
		if v != scope {
			return false
		}
	}
	return true
}

func stageForScore(score *float64) (string, string) {
	if score == nil {
		return "unavailable", "暂无数据"
	}
	s := *score
	switch {
	case s < 30:
		return "freezing", "冰点"
	case s < 50:
		return "repair", "修复"
	case s < 70:
		return "ferment", "发酵"
	default:
		return "climax", "高潮"
	}
}

func nonNilReplaySentimentPoints(pts []model.ReplaySentimentPoint) []model.ReplaySentimentPoint {
	if pts == nil {
		return []model.ReplaySentimentPoint{}
	}
	return pts
}

func round4(v float64) float64 {
	return float64(int64(v*10000+0.5)) / 10000
}

// ===========================================================================
// Dynamic cold SQLite row readers (schema-evolution tolerant)
// ===========================================================================

func (s *ColdStore) queryMapRows(ctx context.Context, query string, args ...any) ([]map[string]any, error) {
	rows, err := s.db.QueryContext(ctx, query, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	cols, err := rows.Columns()
	if err != nil {
		return nil, err
	}
	out := []map[string]any{}
	for rows.Next() {
		vals := make([]any, len(cols))
		ptrs := make([]any, len(cols))
		for i := range vals {
			ptrs[i] = &vals[i]
		}
		if err := rows.Scan(ptrs...); err != nil {
			return nil, err
		}
		row := make(map[string]any, len(cols))
		for i, c := range cols {
			row[strings.ToLower(c)] = vals[i]
		}
		out = append(out, row)
	}
	return out, rows.Err()
}

func toStringValue(v any) string {
	switch x := v.(type) {
	case nil:
		return ""
	case string:
		return x
	case []byte:
		return string(x)
	case time.Time:
		return x.Format(time.RFC3339Nano)
	case float64:
		return strconv.FormatFloat(x, 'f', -1, 64)
	case int64:
		return strconv.FormatInt(x, 10)
	case int:
		return strconv.Itoa(x)
	case bool:
		return strconv.FormatBool(x)
	default:
		return fmt.Sprint(x)
	}
}

func rowString(row map[string]any, names ...string) (string, bool) {
	for _, name := range names {
		if v, ok := row[strings.ToLower(name)]; ok {
			if v == nil {
				return "", true
			}
			return strings.TrimSpace(toStringValue(v)), true
		}
	}
	return "", false
}

func rowStringValue(row map[string]any, names ...string) string {
	v, _ := rowString(row, names...)
	return v
}

func rowFloatPtr(row map[string]any, names ...string) *float64 {
	for _, name := range names {
		v, ok := row[strings.ToLower(name)]
		if !ok || v == nil {
			continue
		}
		var f float64
		switch x := v.(type) {
		case float64:
			f = x
		case int64:
			f = float64(x)
		case int:
			f = float64(x)
		case []byte:
			parsed, err := strconv.ParseFloat(strings.TrimSpace(string(x)), 64)
			if err != nil {
				continue
			}
			f = parsed
		case string:
			s := strings.TrimSpace(x)
			if s == "" {
				continue
			}
			parsed, err := strconv.ParseFloat(s, 64)
			if err != nil {
				continue
			}
			f = parsed
		default:
			continue
		}
		val := f
		return &val
	}
	return nil
}

func rowFloat(row map[string]any, names ...string) float64 {
	if p := rowFloatPtr(row, names...); p != nil {
		return *p
	}
	return 0
}

func rowInt64(row map[string]any, names ...string) int64 {
	if p := rowFloatPtr(row, names...); p != nil {
		return int64(*p)
	}
	return 0
}

func rowInt(row map[string]any, names ...string) int {
	if p := rowFloatPtr(row, names...); p != nil {
		return int(*p)
	}
	return 0
}

func rowBool(row map[string]any, names ...string) bool {
	for _, name := range names {
		v, ok := row[strings.ToLower(name)]
		if !ok || v == nil {
			continue
		}
		switch x := v.(type) {
		case bool:
			return x
		case int64:
			return x != 0
		case int:
			return x != 0
		case float64:
			return x != 0
		case string:
			s := strings.ToLower(strings.TrimSpace(x))
			return s == "1" || s == "true" || s == "yes"
		case []byte:
			s := strings.ToLower(strings.TrimSpace(string(x)))
			return s == "1" || s == "true" || s == "yes"
		}
	}
	return false
}

func rowStringSlice(row map[string]any, names ...string) []string {
	for _, name := range names {
		raw, ok := row[strings.ToLower(name)]
		if !ok || raw == nil {
			continue
		}
		text := strings.TrimSpace(toStringValue(raw))
		if text == "" {
			continue
		}
		var arr []string
		if err := json.Unmarshal([]byte(text), &arr); err == nil {
			if arr == nil {
				return []string{}
			}
			return arr
		}
		parts := strings.Split(text, ",")
		out := make([]string, 0, len(parts))
		for _, p := range parts {
			if trimmed := strings.TrimSpace(p); trimmed != "" {
				out = append(out, trimmed)
			}
		}
		return out
	}
	return []string{}
}

func firstNonEmpty(values ...string) string {
	for _, v := range values {
		if strings.TrimSpace(v) != "" {
			return strings.TrimSpace(v)
		}
	}
	return ""
}
