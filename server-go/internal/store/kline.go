package store

import (
	"context"
	"strings"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

// klineSchema owns the forward-adjusted daily K-line table. It is intentionally
// separate from hub_daily_bars (unadjusted facts used by rolling rules).
var klineSchema = []string{
	`CREATE TABLE IF NOT EXISTS hub_kline_daily (
		code TEXT NOT NULL,
		trade_date TEXT NOT NULL,
		adjust TEXT NOT NULL DEFAULT 'qfq',
		open REAL NOT NULL,
		high REAL NOT NULL,
		low REAL NOT NULL,
		close REAL NOT NULL,
		volume_lots INTEGER NOT NULL,
		amount_yuan REAL NOT NULL,
		pct_change REAL NOT NULL,
		source TEXT NOT NULL,
		updated_at TEXT NOT NULL,
		PRIMARY KEY (code, trade_date, adjust)
	)`,
	`CREATE INDEX IF NOT EXISTS idx_hub_kline_daily_code_adjust_date ON hub_kline_daily(code, adjust, trade_date)`,
}

// KlineCoverageStat summarizes persisted daily K-line coverage for one stock.
type KlineCoverageStat struct {
	Count      int
	LatestDate string
}

func normalizeKlineAdjust(adjust string) string {
	adjust = strings.ToLower(strings.TrimSpace(adjust))
	if adjust == "" {
		return "qfq"
	}
	return adjust
}

// UpsertDailyKlines persists daily K-line bars into hub_kline_daily.
func (s *ColdStore) UpsertDailyKlines(ctx context.Context, code, adjust, source string, bars []model.KlineBar) error {
	if len(bars) == 0 {
		return nil
	}
	code = strings.TrimSpace(code)
	if code == "" {
		return nil
	}
	adjust = normalizeKlineAdjust(adjust)
	source = strings.TrimSpace(source)
	if source == "" {
		source = "unknown"
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	now := time.Now().UTC().Format(time.RFC3339)
	stmt, err := tx.PrepareContext(ctx, `
		INSERT INTO hub_kline_daily
			(code, trade_date, adjust, open, high, low, close, volume_lots, amount_yuan, pct_change, source, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(code, trade_date, adjust) DO UPDATE SET
			open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
			volume_lots=excluded.volume_lots, amount_yuan=excluded.amount_yuan, pct_change=excluded.pct_change,
			source=excluded.source, updated_at=excluded.updated_at
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, bar := range bars {
		tradeDate := strings.TrimSpace(bar.TradeDate)
		if tradeDate == "" {
			continue
		}
		if _, err := stmt.ExecContext(ctx, code, tradeDate, adjust,
			bar.Open, bar.High, bar.Low, bar.Close,
			bar.VolumeLots, bar.AmountYuan, bar.PctChange, source, now); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// GetDailyKlines returns ascending bars with trade_date <= endDate, capped at limit.
func (s *ColdStore) GetDailyKlines(ctx context.Context, code, adjust, endDate string, limit int) ([]model.KlineBar, error) {
	adjust = normalizeKlineAdjust(adjust)
	if limit <= 0 {
		limit = 640
	}
	query := `SELECT trade_date, open, high, low, close, volume_lots, amount_yuan, pct_change
		FROM hub_kline_daily WHERE code = ? AND adjust = ?`
	args := []any{strings.TrimSpace(code), adjust}
	if end := strings.TrimSpace(endDate); end != "" {
		query += ` AND trade_date <= ?`
		args = append(args, end)
	}
	query += ` ORDER BY trade_date DESC LIMIT ?`
	args = append(args, limit)

	rows, err := s.db.QueryContext(ctx,
		`SELECT trade_date, open, high, low, close, volume_lots, amount_yuan, pct_change FROM (`+query+`) AS recent ORDER BY trade_date ASC`,
		args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	bars := make([]model.KlineBar, 0, limit)
	for rows.Next() {
		var bar model.KlineBar
		if err := rows.Scan(&bar.TradeDate, &bar.Open, &bar.High, &bar.Low, &bar.Close,
			&bar.VolumeLots, &bar.AmountYuan, &bar.PctChange); err != nil {
			return nil, err
		}
		bars = append(bars, bar)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return bars, nil
}

// CountDailyKlinesByCodes returns per-code bar count and latest trade date.
func (s *ColdStore) CountDailyKlinesByCodes(ctx context.Context, codes []string, adjust string) (map[string]KlineCoverageStat, error) {
	adjust = normalizeKlineAdjust(adjust)
	out := make(map[string]KlineCoverageStat, len(codes))
	cleaned := make([]string, 0, len(codes))
	for _, raw := range codes {
		code := strings.TrimSpace(raw)
		if code == "" {
			continue
		}
		if _, dup := out[code]; dup {
			continue
		}
		out[code] = KlineCoverageStat{}
		cleaned = append(cleaned, code)
	}
	if len(cleaned) == 0 {
		return out, nil
	}

	const chunkSize = 400
	for start := 0; start < len(cleaned); start += chunkSize {
		end := start + chunkSize
		if end > len(cleaned) {
			end = len(cleaned)
		}
		part := cleaned[start:end]
		placeholders := strings.TrimSuffix(strings.Repeat("?,", len(part)), ",")
		args := make([]any, 0, len(part)+1)
		args = append(args, adjust)
		for _, code := range part {
			args = append(args, code)
		}
		rows, err := s.db.QueryContext(ctx,
			`SELECT code, COUNT(*), COALESCE(MAX(trade_date), '') FROM hub_kline_daily
			 WHERE adjust = ? AND code IN (`+placeholders+`) GROUP BY code`, args...)
		if err != nil {
			return nil, err
		}
		for rows.Next() {
			var code string
			var count int
			var latest string
			if err := rows.Scan(&code, &count, &latest); err != nil {
				rows.Close()
				return nil, err
			}
			out[code] = KlineCoverageStat{Count: count, LatestDate: latest}
		}
		if err := rows.Err(); err != nil {
			rows.Close()
			return nil, err
		}
		rows.Close()
	}
	return out, nil
}
