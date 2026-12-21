package indicators

import (
	"math"
	"strings"

	"github.com/stockadvisor/server-go/internal/model"
)

const (
	VersionSentimentV1      = "market.sentiment.v1"
	VersionSentimentV2      = "market.sentiment.v2"
	DefaultSentimentVersion = VersionSentimentV2
	STScopeInclude          = "include_st"
	STScopeExclude          = "exclude_st"
)

// IsSTStock reports whether a stock name belongs to the ST / *ST / SST / S*ST risk-warning family.
func IsSTStock(name string) bool {
	upper := strings.ToUpper(strings.TrimSpace(name))
	return strings.HasPrefix(upper, "ST") ||
		strings.HasPrefix(upper, "*ST") ||
		strings.HasPrefix(upper, "SST") ||
		strings.HasPrefix(upper, "S*ST")
}

// ClassifyStage maps a composite sentiment score to the fixed cycle stage vocabulary.
// A nil score is unavailable, while a real zero score is freezing.
func ClassifyStage(score *float64) (stage, label string) {
	if score == nil {
		return "unavailable", "暂无数据"
	}
	switch {
	case *score < 30:
		return "freezing", "冰点"
	case *score < 50:
		return "repair", "修复"
	case *score < 70:
		return "ferment", "发酵"
	default:
		return "climax", "高潮"
	}
}

func normalizeScope(scope string) string {
	if strings.TrimSpace(scope) == STScopeExclude {
		return STScopeExclude
	}
	return STScopeInclude
}

func round4(v float64) float64 {
	return math.Round(v*10000) / 10000
}

func clampScore(v float64) float64 {
	return math.Max(0, math.Min(100, v))
}

func floatPtr(v float64) *float64 {
	return &v
}

// ComputeSentiment evaluates one versioned sentiment formula over explicit value inputs.
func ComputeSentiment(in model.SentimentInputs, version string) model.SentimentResult {
	if strings.TrimSpace(version) == "" {
		version = DefaultSentimentVersion
	}
	scope := normalizeScope(in.STScope)
	if version == VersionSentimentV1 {
		return computeSentimentV1(in, scope)
	}
	return computeSentimentV2(in, scope)
}

func computeSentimentV1(in model.SentimentInputs, scope string) model.SentimentResult {
	breadth := 50.0
	if in.BreadthKnown && in.UpCount+in.DownCount > 0 {
		breadth = float64(in.UpCount) / float64(in.UpCount+in.DownCount) * 100.0
	}
	limit := 50.0
	if in.LimitUpKnown && in.LimitDownKnown && in.LimitUpCount+in.LimitDownCount > 0 {
		limit = float64(in.LimitUpCount) / float64(in.LimitUpCount+in.LimitDownCount) * 100.0
	}
	blinkRate := 0.0
	if in.LimitUpKnown && in.BrokenKnown && in.LimitUpCount+in.BrokenCount > 0 {
		blinkRate = round4(float64(in.BrokenCount) / float64(in.LimitUpCount+in.BrokenCount))
	}
	seal := (1.0 - blinkRate) * 100.0
	prevAvg := 0.0
	if in.PrevZTKnown && in.PrevZTAvgPct != nil {
		prevAvg = *in.PrevZTAvgPct
	}
	prev := clampScore(50.0 + prevAvg*8.0)
	composite := 0.35*breadth + 0.25*limit + 0.20*seal + 0.20*prev
	score := model.Round2(clampScore(composite))
	stage, label := ClassifyStage(&score)
	return model.SentimentResult{
		FormulaVersion: VersionSentimentV1,
		Score:          &score,
		Stage:          stage,
		StageLabel:     label,
		Quality:        "complete",
		STScope:        scope,
		SnapshotID:     in.SnapshotID,
		BlinkRate:      floatPtr(blinkRate),
		PrevZTAvgPct:   floatPtr(prevAvg),
		Components: model.SentimentComponents{
			BreadthScore:       floatPtr(breadth),
			LimitStrengthScore: floatPtr(limit),
			SealSuccessScore:   floatPtr(seal),
			PrevZTPremiumScore: floatPtr(prev),
		},
	}
}

func computeSentimentV2(in model.SentimentInputs, scope string) model.SentimentResult {
	var reasons []string
	var components model.SentimentComponents
	var blinkPtr *float64
	var prevPtr *float64

	if !in.BreadthKnown {
		reasons = append(reasons, "breadth_missing")
	} else if in.UpCount+in.DownCount <= 0 {
		reasons = append(reasons, "breadth_zero_denominator")
	} else {
		breadth := float64(in.UpCount) / float64(in.UpCount+in.DownCount) * 100.0
		components.BreadthScore = floatPtr(breadth)
	}

	if !in.LimitUpKnown || !in.LimitDownKnown {
		reasons = append(reasons, "limit_pool_missing")
	} else if in.LimitUpCount+in.LimitDownCount <= 0 {
		reasons = append(reasons, "limit_pool_zero_denominator")
	} else {
		limit := float64(in.LimitUpCount) / float64(in.LimitUpCount+in.LimitDownCount) * 100.0
		components.LimitStrengthScore = floatPtr(limit)
	}

	if !in.LimitUpKnown || !in.BrokenKnown {
		reasons = append(reasons, "seal_pool_missing")
	} else if in.LimitUpCount+in.BrokenCount <= 0 {
		reasons = append(reasons, "seal_pool_zero_denominator")
	} else {
		blinkRate := round4(float64(in.BrokenCount) / float64(in.LimitUpCount+in.BrokenCount))
		blinkPtr = floatPtr(blinkRate)
		components.SealSuccessScore = floatPtr((1.0 - blinkRate) * 100.0)
	}

	if !in.PrevZTKnown || in.PrevZTAvgPct == nil {
		reasons = append(reasons, "prev_zt_missing")
	} else {
		avg := model.Round2(*in.PrevZTAvgPct)
		prevPtr = floatPtr(avg)
		components.PrevZTPremiumScore = floatPtr(clampScore(50.0 + 8.0*avg))
	}

	valid := 0
	if components.BreadthScore != nil {
		valid++
	}
	if components.LimitStrengthScore != nil {
		valid++
	}
	if components.SealSuccessScore != nil {
		valid++
	}
	if components.PrevZTPremiumScore != nil {
		valid++
	}

	res := model.SentimentResult{
		FormulaVersion: VersionSentimentV2,
		Stage:          "unavailable",
		StageLabel:     "暂无数据",
		Quality:        "missing",
		STScope:        scope,
		SnapshotID:     in.SnapshotID,
		BlinkRate:      blinkPtr,
		PrevZTAvgPct:   prevPtr,
		Components:     components,
		MissingReasons: reasons,
	}
	if valid == 4 {
		composite := 0.35*(*components.BreadthScore) +
			0.25*(*components.LimitStrengthScore) +
			0.20*(*components.SealSuccessScore) +
			0.20*(*components.PrevZTPremiumScore)
		score := model.Round2(clampScore(composite))
		stage, label := ClassifyStage(&score)
		res.Score = &score
		res.Stage = stage
		res.StageLabel = label
		res.Quality = "complete"
		res.MissingReasons = nil
	} else if valid > 0 {
		res.Quality = "partial"
	}
	return res
}

// BuildOverview derives the full market overview from raw snapshot inputs using the pure rules.
func BuildOverview(in model.OverviewInputs, version string) model.MarketOverview {
	if strings.TrimSpace(version) == "" {
		version = DefaultSentimentVersion
	}
	scope := normalizeScope(in.STScope)

	names := map[string]string{}
	for _, q := range in.Quotes {
		if q.Code != "" {
			names[q.Code] = q.Name
		}
	}
	for _, items := range in.Pools {
		for _, it := range items {
			if names[it.Code] == "" {
				names[it.Code] = it.Name
			}
		}
	}
	allowed := func(code, fallback string) bool {
		if scope != STScopeExclude {
			return true
		}
		name := fallback
		if name == "" {
			name = names[code]
		}
		return !IsSTStock(name)
	}

	buckets := []model.DistributionBucket{
		{Label: "跌停"},
		{Label: "<-7%"},
		{Label: "-7~-5%"},
		{Label: "-5~-3%"},
		{Label: "-3~0%"},
		{Label: "平"},
		{Label: "0~3%"},
		{Label: "3~5%"},
		{Label: "5~7%"},
		{Label: ">7%"},
		{Label: "涨停"},
	}

	quoteByCode := make(map[string]model.StockQuote, len(in.Quotes))
	for _, q := range in.Quotes {
		quoteByCode[q.Code] = q
	}

	var up, down, flat int
	var totalAmountYuan float64
	var quoteValid int
	luQuotes := map[string]bool{}
	ldQuotes := map[string]bool{}
	brQuotes := map[string]bool{}
	for code, q := range quoteByCode {
		if !allowed(code, q.Name) || q.Price <= 0 {
			continue
		}
		quoteValid++
		totalAmountYuan += q.AmountYuan
		isLU := model.IsAtLimitUp(q)
		isLD := model.IsAtLimitDown(q)
		if isLU {
			luQuotes[code] = true
		}
		if isLD {
			ldQuotes[code] = true
		}
		if model.TouchedLimitUpButBroken(q) {
			brQuotes[code] = true
		}
		switch {
		case q.PctChange > 0.001:
			up++
		case q.PctChange < -0.001:
			down++
		default:
			flat++
		}
		switch {
		case isLD:
			buckets[0].Count++
		case q.PctChange < -7:
			buckets[1].Count++
		case q.PctChange < -5:
			buckets[2].Count++
		case q.PctChange < -3:
			buckets[3].Count++
		case q.PctChange < -0.001:
			buckets[4].Count++
		case q.PctChange <= 0.001:
			buckets[5].Count++
		case isLU:
			buckets[10].Count++
		case q.PctChange <= 3:
			buckets[6].Count++
		case q.PctChange <= 5:
			buckets[7].Count++
		case q.PctChange <= 7:
			buckets[8].Count++
		default:
			buckets[9].Count++
		}
	}

	filteredPool := func(pt model.PoolType) []model.LimitPoolItem {
		items := in.Pools[pt]
		out := make([]model.LimitPoolItem, 0, len(items))
		seen := map[string]bool{}
		for _, it := range items {
			if seen[it.Code] || !allowed(it.Code, it.Name) {
				continue
			}
			seen[it.Code] = true
			out = append(out, it)
		}
		return out
	}
	luItems := filteredPool(model.PoolLimitUp)
	brItems := filteredPool(model.PoolBroken)
	ldItems := filteredPool(model.PoolLimitDown)
	prevItems := filteredPool(model.PoolPrevLimitUp)

	poolKnown := func(pt model.PoolType) bool {
		if in.PoolKnown != nil && in.PoolKnown[pt] {
			return true
		}
		return len(in.Pools[pt]) > 0
	}
	luPoolKnown := poolKnown(model.PoolLimitUp)
	ldPoolKnown := poolKnown(model.PoolLimitDown)
	brPoolKnown := poolKnown(model.PoolBroken)

	luSet := map[string]bool{}
	ldSet := map[string]bool{}
	brSet := map[string]bool{}
	if luPoolKnown {
		for _, it := range luItems {
			luSet[it.Code] = true
		}
	} else {
		for c := range luQuotes {
			luSet[c] = true
		}
	}
	if ldPoolKnown {
		for _, it := range ldItems {
			ldSet[it.Code] = true
		}
	} else {
		for c := range ldQuotes {
			ldSet[c] = true
		}
	}
	if brPoolKnown {
		for _, it := range brItems {
			brSet[it.Code] = true
		}
	} else {
		for c := range brQuotes {
			brSet[c] = true
		}
	}
	// A conflicting code present in both limit-up and broken pools is treated once as broken.
	for code := range brSet {
		delete(luSet, code)
	}

	var maxBoard int
	if luPoolKnown {
		for _, it := range luItems {
			if luSet[it.Code] && it.BoardHeight > maxBoard {
				maxBoard = it.BoardHeight
			}
		}
	}

	var prevAvg float64
	var prevPtr *float64
	prevCount := len(prevItems)
	if prevCount > 0 {
		var sum float64
		for _, it := range prevItems {
			sum += it.PctChange
		}
		prevAvg = model.Round2(sum / float64(prevCount))
		prevPtr = floatPtr(prevAvg)
	}

	luCount := len(luSet)
	ldCount := len(ldSet)
	brCount := len(brSet)
	blinkRate := 0.0
	if luCount+brCount > 0 {
		blinkRate = round4(float64(brCount) / float64(luCount+brCount))
	}

	stInputs := model.SentimentInputs{
		UpCount:        up,
		DownCount:      down,
		FlatCount:      flat,
		BreadthKnown:   quoteValid > 0,
		LimitUpCount:   luCount,
		LimitDownCount: ldCount,
		BrokenCount:    brCount,
		LimitUpKnown:   luPoolKnown || quoteValid > 0,
		LimitDownKnown: ldPoolKnown || quoteValid > 0,
		BrokenKnown:    brPoolKnown || quoteValid > 0,
		PrevZTAvgPct:   prevPtr,
		PrevZTKnown:    prevCount > 0,
		PrevZTCount:    prevCount,
		STScope:        scope,
		SnapshotID:     in.SnapshotID,
		TradeDate:      in.TradeDate,
	}
	res := ComputeSentiment(stInputs, version)
	components := res.Components

	indicesCopy := append([]model.IndexQuote(nil), in.Indices...)
	ov := model.MarketOverview{
		TradeDate:               in.TradeDate,
		Phase:                   in.Phase,
		UpdatedAt:               in.UpdatedAt,
		Indices:                 indicesCopy,
		TotalStocks:             up + down + flat,
		UpCount:                 up,
		DownCount:               down,
		FlatCount:               flat,
		LimitUpCount:            luCount,
		LimitDownCount:          ldCount,
		BrokenCount:             brCount,
		BlinkRate:               blinkRate,
		MaxBoardHeight:          maxBoard,
		PrevZTAvgPct:            prevAvg,
		TotalAmountYi:           model.Round2(totalAmountYuan / 1e8),
		SentimentScore:          res.Score,
		FormulaVersion:          res.FormulaVersion,
		SentimentStage:          res.Stage,
		SentimentStageLabel:     res.StageLabel,
		SentimentQuality:        res.Quality,
		SentimentSTScope:        res.STScope,
		SentimentComponents:     &components,
		SentimentMissingReasons: res.MissingReasons,
		SnapshotID:              in.SnapshotID,
		Distribution:            buckets,
	}
	if in.QuoteQuality != nil {
		q := *in.QuoteQuality
		q.Missing = append([]string(nil), in.QuoteQuality.Missing...)
		ov.QuoteQuality = &q
	}
	if len(in.PoolQuality) > 0 {
		ov.PoolQuality = make(map[string]model.PoolQuality, len(in.PoolQuality))
		for k, v := range in.PoolQuality {
			ov.PoolQuality[k] = v
		}
	}
	return ov
}
