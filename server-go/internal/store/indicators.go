package store

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

var indicatorSchema = []string{
	`CREATE TABLE IF NOT EXISTS hub_indicator_sentiment_daily (
		trade_date TEXT NOT NULL,
		formula_version TEXT NOT NULL,
		st_scope TEXT NOT NULL,
		snapshot_id TEXT NOT NULL DEFAULT '',
		sentiment_score REAL,
		sentiment_stage TEXT NOT NULL,
		sentiment_stage_label TEXT NOT NULL,
		sentiment_quality TEXT NOT NULL,
		breadth_score REAL,
		limit_strength_score REAL,
		seal_success_score REAL,
		prev_zt_premium_score REAL,
		blink_rate REAL,
		prev_zt_avg_pct REAL,
		up_count INTEGER,
		down_count INTEGER,
		flat_count INTEGER,
		limit_up_count INTEGER,
		limit_down_count INTEGER,
		broken_count INTEGER,
		max_board_height INTEGER,
		total_amount_yi REAL,
		missing_reasons_json TEXT NOT NULL DEFAULT '[]',
		updated_at TEXT NOT NULL,
		PRIMARY KEY (trade_date, formula_version, st_scope)
	)`,
	`CREATE TABLE IF NOT EXISTS hub_indicator_sentiment_1m (
		trade_date TEXT NOT NULL,
		time_label TEXT NOT NULL,
		formula_version TEXT NOT NULL,
		st_scope TEXT NOT NULL,
		snapshot_id TEXT NOT NULL DEFAULT '',
		sentiment_score REAL,
		sentiment_stage TEXT NOT NULL,
		sentiment_stage_label TEXT NOT NULL,
		sentiment_quality TEXT NOT NULL,
		breadth_score REAL,
		limit_strength_score REAL,
		seal_success_score REAL,
		prev_zt_premium_score REAL,
		blink_rate REAL,
		prev_zt_avg_pct REAL,
		up_count INTEGER,
		down_count INTEGER,
		limit_up_count INTEGER,
		limit_down_count INTEGER,
		broken_count INTEGER,
		max_board_height INTEGER,
		total_amount_yi REAL,
		missing_reasons_json TEXT NOT NULL DEFAULT '[]',
		updated_at TEXT NOT NULL,
		PRIMARY KEY (trade_date, time_label, formula_version, st_scope)
	)`,
}

func indicatorScope(scope string) string {
	if strings.TrimSpace(scope) == "" {
		return "include_st"
	}
	return scope
}

func nullableFloat(p *float64) any {
	if p == nil {
		return nil
	}
	return *p
}

func floatFromNull(v sql.NullFloat64) *float64 {
	if !v.Valid {
		return nil
	}
	out := v.Float64
	return &out
}

func marshalReasons(reasons []string) string {
	if reasons == nil {
		return "[]"
	}
	raw, err := json.Marshal(reasons)
	if err != nil {
		return "[]"
	}
	return string(raw)
}

// UpsertVersionedSentimentDaily persists one versioned daily sentiment row, allowing v1/v2 coexistence.
func (s *ColdStore) UpsertVersionedSentimentDaily(ctx context.Context, ov model.MarketOverview) error {
	if strings.TrimSpace(ov.TradeDate) == "" {
		return nil
	}
	if strings.TrimSpace(ov.FormulaVersion) == "" {
		return fmt.Errorf("formula_version is required")
	}
	scope := indicatorScope(ov.SentimentSTScope)
	var breadth, limit, seal, prev any
	if ov.SentimentComponents != nil {
		breadth = nullableFloat(ov.SentimentComponents.BreadthScore)
		limit = nullableFloat(ov.SentimentComponents.LimitStrengthScore)
		seal = nullableFloat(ov.SentimentComponents.SealSuccessScore)
		prev = nullableFloat(ov.SentimentComponents.PrevZTPremiumScore)
	}
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO hub_indicator_sentiment_daily
			(trade_date, formula_version, st_scope, snapshot_id, sentiment_score,
			 sentiment_stage, sentiment_stage_label, sentiment_quality,
			 breadth_score, limit_strength_score, seal_success_score, prev_zt_premium_score,
			 blink_rate, prev_zt_avg_pct, up_count, down_count, flat_count,
			 limit_up_count, limit_down_count, broken_count, max_board_height,
			 total_amount_yi, missing_reasons_json, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(trade_date, formula_version, st_scope) DO UPDATE SET
			snapshot_id=excluded.snapshot_id, sentiment_score=excluded.sentiment_score,
			sentiment_stage=excluded.sentiment_stage, sentiment_stage_label=excluded.sentiment_stage_label,
			sentiment_quality=excluded.sentiment_quality, breadth_score=excluded.breadth_score,
			limit_strength_score=excluded.limit_strength_score, seal_success_score=excluded.seal_success_score,
			prev_zt_premium_score=excluded.prev_zt_premium_score, blink_rate=excluded.blink_rate,
			prev_zt_avg_pct=excluded.prev_zt_avg_pct, up_count=excluded.up_count,
			down_count=excluded.down_count, flat_count=excluded.flat_count,
			limit_up_count=excluded.limit_up_count, limit_down_count=excluded.limit_down_count,
			broken_count=excluded.broken_count, max_board_height=excluded.max_board_height,
			total_amount_yi=excluded.total_amount_yi, missing_reasons_json=excluded.missing_reasons_json,
			updated_at=excluded.updated_at
	`, ov.TradeDate, ov.FormulaVersion, scope, ov.SnapshotID, nullableFloat(ov.SentimentScore),
		ov.SentimentStage, ov.SentimentStageLabel, ov.SentimentQuality,
		breadth, limit, seal, prev, ov.BlinkRate, ov.PrevZTAvgPct,
		ov.UpCount, ov.DownCount, ov.FlatCount, ov.LimitUpCount, ov.LimitDownCount,
		ov.BrokenCount, ov.MaxBoardHeight, ov.TotalAmountYi,
		marshalReasons(ov.SentimentMissingReasons), time.Now().UTC().Format(time.RFC3339))
	return err
}

// UpsertVersionedSentiment1m persists one versioned minute sentiment row.
func (s *ColdStore) UpsertVersionedSentiment1m(ctx context.Context, pt model.SentimentPoint) error {
	if strings.TrimSpace(pt.TradeDate) == "" || strings.TrimSpace(pt.TimeLabel) == "" {
		return nil
	}
	if strings.TrimSpace(pt.FormulaVersion) == "" {
		return fmt.Errorf("formula_version is required")
	}
	scope := indicatorScope(pt.SentimentSTScope)
	var breadth, limit, seal, prev any
	if pt.SentimentComponents != nil {
		breadth = nullableFloat(pt.SentimentComponents.BreadthScore)
		limit = nullableFloat(pt.SentimentComponents.LimitStrengthScore)
		seal = nullableFloat(pt.SentimentComponents.SealSuccessScore)
		prev = nullableFloat(pt.SentimentComponents.PrevZTPremiumScore)
	}
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO hub_indicator_sentiment_1m
			(trade_date, time_label, formula_version, st_scope, snapshot_id, sentiment_score,
			 sentiment_stage, sentiment_stage_label, sentiment_quality,
			 breadth_score, limit_strength_score, seal_success_score, prev_zt_premium_score,
			 blink_rate, prev_zt_avg_pct, up_count, down_count,
			 limit_up_count, limit_down_count, broken_count, max_board_height,
			 total_amount_yi, missing_reasons_json, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(trade_date, time_label, formula_version, st_scope) DO UPDATE SET
			snapshot_id=excluded.snapshot_id, sentiment_score=excluded.sentiment_score,
			sentiment_stage=excluded.sentiment_stage, sentiment_stage_label=excluded.sentiment_stage_label,
			sentiment_quality=excluded.sentiment_quality, breadth_score=excluded.breadth_score,
			limit_strength_score=excluded.limit_strength_score, seal_success_score=excluded.seal_success_score,
			prev_zt_premium_score=excluded.prev_zt_premium_score, blink_rate=excluded.blink_rate,
			prev_zt_avg_pct=excluded.prev_zt_avg_pct, up_count=excluded.up_count,
			down_count=excluded.down_count, limit_up_count=excluded.limit_up_count,
			limit_down_count=excluded.limit_down_count, broken_count=excluded.broken_count,
			max_board_height=excluded.max_board_height, total_amount_yi=excluded.total_amount_yi,
			missing_reasons_json=excluded.missing_reasons_json, updated_at=excluded.updated_at
	`, pt.TradeDate, pt.TimeLabel, pt.FormulaVersion, scope, pt.SnapshotID, nullableFloat(pt.SentimentScore),
		pt.SentimentStage, pt.SentimentStageLabel, pt.SentimentQuality,
		breadth, limit, seal, prev, pt.BlinkRate, pt.PrevZTAvgPct,
		pt.UpCount, pt.DownCount, pt.LimitUpCount, pt.LimitDownCount,
		pt.BrokenCount, pt.MaxBoardHeight, pt.TotalAmountYi,
		marshalReasons(pt.SentimentMissingReasons), time.Now().UTC().Format(time.RFC3339))
	return err
}

// GetVersionedSentimentDaily returns one versioned daily summary or nil when absent.
func (s *ColdStore) GetVersionedSentimentDaily(ctx context.Context, tradeDate, version, stScope string) (*model.MarketOverview, error) {
	scope := indicatorScope(stScope)
	row := s.db.QueryRowContext(ctx, `
		SELECT trade_date, formula_version, st_scope, snapshot_id, sentiment_score,
		       sentiment_stage, sentiment_stage_label, sentiment_quality,
		       breadth_score, limit_strength_score, seal_success_score, prev_zt_premium_score,
		       COALESCE(blink_rate,0), COALESCE(prev_zt_avg_pct,0),
		       COALESCE(up_count,0), COALESCE(down_count,0), COALESCE(flat_count,0),
		       COALESCE(limit_up_count,0), COALESCE(limit_down_count,0), COALESCE(broken_count,0),
		       COALESCE(max_board_height,0), COALESCE(total_amount_yi,0), missing_reasons_json
		FROM hub_indicator_sentiment_daily
		WHERE trade_date = ? AND formula_version = ? AND st_scope = ?
	`, tradeDate, version, scope)
	var ov model.MarketOverview
	var score, breadth, limit, seal, prev sql.NullFloat64
	var reasonsJSON string
	err := row.Scan(&ov.TradeDate, &ov.FormulaVersion, &ov.SentimentSTScope, &ov.SnapshotID, &score,
		&ov.SentimentStage, &ov.SentimentStageLabel, &ov.SentimentQuality,
		&breadth, &limit, &seal, &prev,
		&ov.BlinkRate, &ov.PrevZTAvgPct,
		&ov.UpCount, &ov.DownCount, &ov.FlatCount,
		&ov.LimitUpCount, &ov.LimitDownCount, &ov.BrokenCount,
		&ov.MaxBoardHeight, &ov.TotalAmountYi, &reasonsJSON)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	ov.SentimentScore = floatFromNull(score)
	ov.SentimentComponents = &model.SentimentComponents{
		BreadthScore:       floatFromNull(breadth),
		LimitStrengthScore: floatFromNull(limit),
		SealSuccessScore:   floatFromNull(seal),
		PrevZTPremiumScore: floatFromNull(prev),
	}
	if reasonsJSON != "" && reasonsJSON != "[]" {
		_ = json.Unmarshal([]byte(reasonsJSON), &ov.SentimentMissingReasons)
	}
	ov.Distribution = emptyDistributionSafe()
	return &ov, nil
}

func emptyDistributionSafe() []model.DistributionBucket {
	return []model.DistributionBucket{
		{Label: "跌停"}, {Label: "<-7%"}, {Label: "-7~-5%"}, {Label: "-5~-3%"},
		{Label: "-3~0%"}, {Label: "平"}, {Label: "0~3%"}, {Label: "3~5%"},
		{Label: "5~7%"}, {Label: ">7%"}, {Label: "涨停"},
	}
}

func scanVersionedPoints(rows *sql.Rows) ([]model.SentimentPoint, error) {
	var out []model.SentimentPoint
	for rows.Next() {
		var pt model.SentimentPoint
		var score, breadth, limit, seal, prev sql.NullFloat64
		var reasonsJSON string
		if err := rows.Scan(
			&pt.TradeDate, &pt.TimeLabel, &pt.FormulaVersion, &pt.SentimentSTScope,
			&pt.SnapshotID, &score, &pt.SentimentStage, &pt.SentimentStageLabel,
			&pt.SentimentQuality, &breadth, &limit, &seal, &prev,
			&pt.BlinkRate, &pt.PrevZTAvgPct, &pt.UpCount, &pt.DownCount,
			&pt.LimitUpCount, &pt.LimitDownCount, &pt.BrokenCount,
			&pt.MaxBoardHeight, &pt.TotalAmountYi, &reasonsJSON,
		); err != nil {
			return nil, err
		}
		pt.SentimentScore = floatFromNull(score)
		pt.SentimentComponents = &model.SentimentComponents{
			BreadthScore:       floatFromNull(breadth),
			LimitStrengthScore: floatFromNull(limit),
			SealSuccessScore:   floatFromNull(seal),
			PrevZTPremiumScore: floatFromNull(prev),
		}
		if reasonsJSON != "" && reasonsJSON != "[]" {
			_ = json.Unmarshal([]byte(reasonsJSON), &pt.SentimentMissingReasons)
		}
		out = append(out, pt)
	}
	return out, rows.Err()
}

// GetVersionedSentimentHistory returns daily history for one version/scope in ascending date order.
func (s *ColdStore) GetVersionedSentimentHistory(ctx context.Context, days int, version, stScope string) ([]model.SentimentPoint, error) {
	if days <= 0 {
		days = 60
	}
	scope := indicatorScope(stScope)
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, trade_date AS time_label, formula_version, st_scope, snapshot_id,
		       sentiment_score, sentiment_stage, sentiment_stage_label, sentiment_quality,
		       breadth_score, limit_strength_score, seal_success_score, prev_zt_premium_score,
		       COALESCE(blink_rate,0), COALESCE(prev_zt_avg_pct,0),
		       COALESCE(up_count,0), COALESCE(down_count,0), COALESCE(limit_up_count,0),
		       COALESCE(limit_down_count,0), COALESCE(broken_count,0),
		       COALESCE(max_board_height,0), COALESCE(total_amount_yi,0), missing_reasons_json
		FROM hub_indicator_sentiment_daily
		WHERE formula_version = ? AND st_scope = ?
		ORDER BY trade_date DESC
		LIMIT ?
	`, version, scope, days)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out, err := scanVersionedPoints(rows)
	if err != nil {
		return nil, err
	}
	for i, j := 0, len(out)-1; i < j; i, j = i+1, j-1 {
		out[i], out[j] = out[j], out[i]
	}
	return out, nil
}

// GetVersionedIntradaySentiment returns one versioned minute curve for a date.
func (s *ColdStore) GetVersionedIntradaySentiment(ctx context.Context, tradeDate, version, stScope string) ([]model.SentimentPoint, error) {
	scope := indicatorScope(stScope)
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, time_label, formula_version, st_scope, snapshot_id,
		       sentiment_score, sentiment_stage, sentiment_stage_label, sentiment_quality,
		       breadth_score, limit_strength_score, seal_success_score, prev_zt_premium_score,
		       COALESCE(blink_rate,0), COALESCE(prev_zt_avg_pct,0),
		       COALESCE(up_count,0), COALESCE(down_count,0), COALESCE(limit_up_count,0),
		       COALESCE(limit_down_count,0), COALESCE(broken_count,0),
		       COALESCE(max_board_height,0), COALESCE(total_amount_yi,0), missing_reasons_json
		FROM hub_indicator_sentiment_1m
		WHERE trade_date = ? AND formula_version = ? AND st_scope = ?
		ORDER BY time_label ASC
	`, tradeDate, version, scope)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	return scanVersionedPoints(rows)
}
