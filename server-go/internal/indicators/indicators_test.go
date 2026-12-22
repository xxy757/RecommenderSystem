package indicators

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
)

type fixtureExpectedResult struct {
	FormulaVersion          string                    `json:"formula_version"`
	SentimentScore          *float64                  `json:"sentiment_score"`
	SentimentStage          string                    `json:"sentiment_stage"`
	SentimentStageLabel     string                    `json:"sentiment_stage_label"`
	SentimentQuality        string                    `json:"sentiment_quality"`
	SentimentSTScope        string                    `json:"sentiment_st_scope"`
	SnapshotID              string                    `json:"snapshot_id"`
	BlinkRate               *float64                  `json:"blink_rate"`
	PrevZTAvgPct            *float64                  `json:"prev_zt_avg_pct"`
	SentimentComponents     model.SentimentComponents `json:"sentiment_components"`
	SentimentMissingReasons []string                  `json:"sentiment_missing_reasons"`
}

type fixtureOverviewExpected struct {
	UpCount                 int                        `json:"up_count"`
	DownCount               int                        `json:"down_count"`
	FlatCount               int                        `json:"flat_count"`
	TotalStocks             int                        `json:"total_stocks"`
	LimitUpCount            int                        `json:"limit_up_count"`
	LimitDownCount          int                        `json:"limit_down_count"`
	BrokenCount             int                        `json:"broken_count"`
	BlinkRate               float64                    `json:"blink_rate"`
	MaxBoardHeight          int                        `json:"max_board_height"`
	PrevZTAvgPct            float64                    `json:"prev_zt_avg_pct"`
	TotalAmountYi           float64                    `json:"total_amount_yi"`
	SentimentScore          *float64                   `json:"sentiment_score"`
	SentimentStage          string                     `json:"sentiment_stage"`
	SentimentStageLabel     string                     `json:"sentiment_stage_label"`
	SentimentQuality        string                     `json:"sentiment_quality"`
	SentimentSTScope        string                     `json:"sentiment_st_scope"`
	SnapshotID              string                     `json:"snapshot_id"`
	FormulaVersion          string                     `json:"formula_version"`
	SentimentComponents     model.SentimentComponents  `json:"sentiment_components"`
	SentimentMissingReasons []string                   `json:"sentiment_missing_reasons"`
	Distribution            []model.DistributionBucket `json:"distribution"`
}

type fixture struct {
	SentimentCases []struct {
		ID         string                `json:"id"`
		Inputs     model.SentimentInputs `json:"inputs"`
		ExpectedV1 fixtureExpectedResult `json:"expected_v1"`
		ExpectedV2 fixtureExpectedResult `json:"expected_v2"`
	} `json:"sentiment_cases"`
	StageBoundaries []struct {
		Score      *float64 `json:"score"`
		Stage      string   `json:"stage"`
		StageLabel string   `json:"stage_label"`
	} `json:"stage_boundaries"`
	STNameCases []struct {
		Name string `json:"name"`
		IsST bool   `json:"is_st"`
	} `json:"st_name_cases"`
	STScopeCase struct {
		OverviewInputs    model.OverviewInputs    `json:"overview_inputs"`
		ExpectedInclude   fixtureOverviewExpected `json:"expected_include_st"`
		ExpectedExcludeST fixtureOverviewExpected `json:"expected_exclude_st"`
	} `json:"st_scope_case"`
	RollingCase struct {
		TradeDate   string                    `json:"trade_date"`
		TradingDays []string                  `json:"trading_days"`
		Signals     []model.RollingSignal     `json:"signals"`
		Bars        []model.RollingBar        `json:"bars"`
		Adjustments []model.RollingAdjustment `json:"adjustments"`
		Rules       []struct {
			ID          string      `json:"id"`
			HoldDays    int         `json:"hold_days"`
			Gains       [][]float64 `json:"gains"`
			RuleVersion string      `json:"rule_version"`
			Expected    map[string]struct {
				LastTriggerDate string `json:"last_trigger_date"`
				ExpiresOn       string `json:"expires_on"`
				TriggerReason   string `json:"trigger_reason"`
			} `json:"expected"`
		} `json:"rules"`
	} `json:"rolling_case"`
}

func loadGolden(t *testing.T) fixture {
	t.Helper()
	path := filepath.Join("..", "..", "..", "tests", "fixtures", "indicator_golden.json")
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var fx fixture
	if err := json.Unmarshal(raw, &fx); err != nil {
		t.Fatal(err)
	}
	return fx
}

func assertFloatPtr(t *testing.T, label string, got, want *float64) {
	t.Helper()
	if (got == nil) != (want == nil) {
		t.Fatalf("%s: got %v want %v", label, got, want)
	}
	if got != nil && *got != *want {
		t.Fatalf("%s: got %v want %v", label, *got, *want)
	}
}

func assertReasonsEqual(t *testing.T, label string, got, want []string) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("%s: got %v want %v", label, got, want)
	}
	for i := range got {
		if got[i] != want[i] {
			t.Fatalf("%s: got %v want %v", label, got, want)
		}
	}
}

func assertResult(t *testing.T, label string, got model.SentimentResult, want fixtureExpectedResult) {
	t.Helper()
	if got.FormulaVersion != want.FormulaVersion {
		t.Fatalf("%s formula_version: got %q want %q", label, got.FormulaVersion, want.FormulaVersion)
	}
	assertFloatPtr(t, label+" sentiment_score", got.Score, want.SentimentScore)
	if got.Stage != want.SentimentStage || got.StageLabel != want.SentimentStageLabel {
		t.Fatalf("%s stage: got %s/%s want %s/%s", label, got.Stage, got.StageLabel, want.SentimentStage, want.SentimentStageLabel)
	}
	if got.Quality != want.SentimentQuality {
		t.Fatalf("%s quality: got %s want %s", label, got.Quality, want.SentimentQuality)
	}
	if got.STScope != want.SentimentSTScope || got.SnapshotID != want.SnapshotID {
		t.Fatalf("%s scope/snapshot: got %s/%s want %s/%s", label, got.STScope, got.SnapshotID, want.SentimentSTScope, want.SnapshotID)
	}
	assertFloatPtr(t, label+" blink_rate", got.BlinkRate, want.BlinkRate)
	assertFloatPtr(t, label+" prev_zt_avg_pct", got.PrevZTAvgPct, want.PrevZTAvgPct)
	assertFloatPtr(t, label+" breadth_score", got.Components.BreadthScore, want.SentimentComponents.BreadthScore)
	assertFloatPtr(t, label+" limit_strength_score", got.Components.LimitStrengthScore, want.SentimentComponents.LimitStrengthScore)
	assertFloatPtr(t, label+" seal_success_score", got.Components.SealSuccessScore, want.SentimentComponents.SealSuccessScore)
	assertFloatPtr(t, label+" prev_zt_premium_score", got.Components.PrevZTPremiumScore, want.SentimentComponents.PrevZTPremiumScore)
	assertReasonsEqual(t, label+" reasons", got.MissingReasons, want.SentimentMissingReasons)
}

func TestGoldenSentimentCasesV1V2(t *testing.T) {
	fx := loadGolden(t)
	if len(fx.SentimentCases) == 0 {
		t.Fatal("empty fixture")
	}
	for _, c := range fx.SentimentCases {
		assertResult(t, c.ID+" v1", ComputeSentiment(c.Inputs, VersionSentimentV1), c.ExpectedV1)
		assertResult(t, c.ID+" v2", ComputeSentiment(c.Inputs, VersionSentimentV2), c.ExpectedV2)
	}
}

func TestGoldenStageBoundariesAndSTNames(t *testing.T) {
	fx := loadGolden(t)
	for _, row := range fx.StageBoundaries {
		stage, label := ClassifyStage(row.Score)
		if stage != row.Stage || label != row.StageLabel {
			t.Fatalf("score %v: got %s/%s want %s/%s", row.Score, stage, label, row.Stage, row.StageLabel)
		}
	}
	for _, row := range fx.STNameCases {
		if got := IsSTStock(row.Name); got != row.IsST {
			t.Fatalf("IsSTStock(%q) = %v want %v", row.Name, got, row.IsST)
		}
	}
}

func assertOverview(t *testing.T, label string, got model.MarketOverview, want fixtureOverviewExpected) {
	t.Helper()
	if got.UpCount != want.UpCount || got.DownCount != want.DownCount || got.FlatCount != want.FlatCount || got.TotalStocks != want.TotalStocks {
		t.Fatalf("%s counts: got %+v want %+v", label, got, want)
	}
	if got.LimitUpCount != want.LimitUpCount || got.LimitDownCount != want.LimitDownCount || got.BrokenCount != want.BrokenCount {
		t.Fatalf("%s limit counts: got %+v want %+v", label, got, want)
	}
	if got.BlinkRate != want.BlinkRate || got.MaxBoardHeight != want.MaxBoardHeight || got.PrevZTAvgPct != want.PrevZTAvgPct || got.TotalAmountYi != want.TotalAmountYi {
		t.Fatalf("%s metrics: got %+v want %+v", label, got, want)
	}
	assertFloatPtr(t, label+" sentiment_score", got.SentimentScore, want.SentimentScore)
	if got.SentimentStage != want.SentimentStage || got.SentimentStageLabel != want.SentimentStageLabel || got.SentimentQuality != want.SentimentQuality {
		t.Fatalf("%s stage/quality: got %+v want %+v", label, got, want)
	}
	if got.SentimentSTScope != want.SentimentSTScope || got.SnapshotID != want.SnapshotID || got.FormulaVersion != want.FormulaVersion {
		t.Fatalf("%s metadata: got %s/%s/%s want %s/%s/%s", label, got.SentimentSTScope, got.SnapshotID, got.FormulaVersion, want.SentimentSTScope, want.SnapshotID, want.FormulaVersion)
	}
	if got.SentimentComponents == nil {
		t.Fatalf("%s missing components pointer", label)
	}
	assertFloatPtr(t, label+" breadth", got.SentimentComponents.BreadthScore, want.SentimentComponents.BreadthScore)
	assertFloatPtr(t, label+" limit", got.SentimentComponents.LimitStrengthScore, want.SentimentComponents.LimitStrengthScore)
	assertFloatPtr(t, label+" seal", got.SentimentComponents.SealSuccessScore, want.SentimentComponents.SealSuccessScore)
	assertFloatPtr(t, label+" prev", got.SentimentComponents.PrevZTPremiumScore, want.SentimentComponents.PrevZTPremiumScore)
	assertReasonsEqual(t, label+" reasons", got.SentimentMissingReasons, want.SentimentMissingReasons)
	if len(got.Distribution) != len(want.Distribution) {
		t.Fatalf("%s distribution len: got %d want %d", label, len(got.Distribution), len(want.Distribution))
	}
	for i := range want.Distribution {
		if got.Distribution[i] != want.Distribution[i] {
			t.Fatalf("%s distribution[%d]: got %+v want %+v", label, i, got.Distribution[i], want.Distribution[i])
		}
	}
}

func TestGoldenSTScopeOverview(t *testing.T) {
	fx := loadGolden(t)
	in := fx.STScopeCase.OverviewInputs
	in.STScope = STScopeInclude
	include := BuildOverview(in, VersionSentimentV2)
	assertOverview(t, "include_st", include, fx.STScopeCase.ExpectedInclude)
	in.STScope = STScopeExclude
	exclude := BuildOverview(in, VersionSentimentV2)
	assertOverview(t, "exclude_st", exclude, fx.STScopeCase.ExpectedExcludeST)
}

func TestGoldenRollingRulesDefaultAndNonDefault(t *testing.T) {
	fx := loadGolden(t)
	caseData := fx.RollingCase
	cal := calendar.New("")
	for _, ruleCase := range caseData.Rules {
		rules := model.FocusRules{RuleVersion: ruleCase.RuleVersion, Hold: ruleCase.HoldDays}
		for _, gain := range ruleCase.Gains {
			rules.Gains = append(rules.Gains, model.GainRule{Days: int(gain[0]), Percent: gain[1]})
		}
		got, err := EvaluateRolling(cal, caseData.TradeDate, rules, caseData.Signals, caseData.Bars, caseData.Adjustments)
		if err != nil {
			t.Fatal(err)
		}
		if len(got) != len(ruleCase.Expected) {
			t.Fatalf("%s windows: got %+v want %+v", ruleCase.ID, got, ruleCase.Expected)
		}
		for code, want := range ruleCase.Expected {
			w, ok := got[code]
			if !ok {
				t.Fatalf("%s missing code %s (got %+v)", ruleCase.ID, code, got)
			}
			if w.LastTriggerDate != want.LastTriggerDate || w.ExpiresOn != want.ExpiresOn || w.TriggerReason != want.TriggerReason {
				t.Fatalf("%s %s: got %+v want %+v", ruleCase.ID, code, w, want)
			}
		}
	}
	defaultExpected := caseData.Rules[0].Expected
	nonDefaultExpected := caseData.Rules[1].Expected
	if _, ok := defaultExpected["000001"]; !ok {
		t.Fatal("default rules should include 000001 22% 5d gain")
	}
	if _, ok := nonDefaultExpected["000001"]; ok {
		t.Fatal("non-default rules should exclude 000001 22% 5d gain")
	}
}

func TestGainTriggersWithTouch(t *testing.T) {
	cal := calendar.New("")
	const day = "2026-12-22"
	dates := []string{"2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21", day}
	var bars []model.RollingBar
	for i, d := range dates {
		price := 10.0
		if i == 10 {
			price = 13
		}
		bars = append(bars, model.RollingBar{TradeDate: d, Code: "000001", ClosePrice: price})
	}
	check := func(n int) {
		t.Helper()
		windows, err := EvaluateRolling(cal, day, DefaultFocusRules(), []model.RollingSignal{{Code: "000001", TradeDate: day, Reason: "broken"}}, bars, nil)
		w := windows["000001"]
		if err != nil || w.TriggerReason != "broken" || w.LastBrokenDate != day || len(w.GainTriggers) != n {
			t.Fatalf("%+v %v", w, err)
		}
		for i, g := range w.GainTriggers {
			if g.TradeDate != day || g.GainRule != DefaultFocusRules().Gains[i] {
				t.Fatal(g)
			}
		}
	}
	check(2)
	bars = bars[1:]
	check(1)
	bars = bars[5:]
	check(0)
}

func TestRollingIndependentTouchDates(t *testing.T) {
	signals := []model.RollingSignal{
		{Code: "000001", TradeDate: "2026-12-18", Reason: "broken"},
		{Code: "000001", TradeDate: "2026-12-17", Reason: "limit_up"},
		{Code: "000001", TradeDate: "2026-12-16", Reason: "broken"},
		{Code: "000001", TradeDate: "2026-12-23", Reason: "limit_up"},
	}
	rules := DefaultFocusRules()
	rules.Hold = 3
	eval := func(day string) model.FocusWindow {
		t.Helper()
		got, err := EvaluateRolling(calendar.New(""), day, rules, signals, nil, nil)
		if err != nil {
			t.Fatal(err)
		}
		return got["000001"]
	}
	if w := eval("2026-12-22"); w.LastLimitUpDate != "2026-12-17" || w.LastBrokenDate != "2026-12-18" || w.TriggerReason != "broken" {
		t.Fatal(w)
	}
	signals = signals[:3]
	if w := eval("2026-12-23"); w.LastLimitUpDate != "" || w.LastBrokenDate != "2026-12-18" {
		t.Fatal(w)
	}
	if w := eval("2026-12-24"); w.LastTriggerDate != "" {
		t.Fatal(w)
	}
}
