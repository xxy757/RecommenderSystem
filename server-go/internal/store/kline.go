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
	`CREATE TABLE IF NOT EXISTS hub_intraday_minutes (
		trade_date TEXT NOT NULL,
		stock_code TEXT NOT NULL,
		minute_time TEXT NOT NULL,
		price REAL NOT NULL,
		avg_price REAL NOT NULL,
		volume_lots INTEGER NOT NULL,
		amount_yuan REAL NOT NULL,
		phase TEXT NOT NULL DEFAULT 'continuous',
		source TEXT NOT NULL DEFAULT '',
		updated_at TEXT NOT NULL,
		PRIMARY KEY (trade_date, stock_code, minute_time)
	)`,
	`CREATE INDEX IF NOT EXISTS idx_hub_intraday_minutes_date_code ON hub_intraday_minutes(trade_date, stock_code)`,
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

// UpsertIntradayMinutes stores intraday minute bars (including 09:15-09:29 and 14:57-15:00 call auctions).
// Live-quote snapshots never overwrite richer exchange/eastmoney bars for the same minute slot.
func (s *ColdStore) UpsertIntradayMinutes(ctx context.Context, tradeDate, code, source string, points []model.MinutePoint) error {
	tradeDate = strings.TrimSpace(tradeDate)
	code = strings.TrimSpace(code)
	if tradeDate == "" || code == "" || len(points) == 0 {
		return nil
	}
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
		INSERT INTO hub_intraday_minutes
			(trade_date, stock_code, minute_time, price, avg_price, volume_lots, amount_yuan, phase, source, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(trade_date, stock_code, minute_time) DO UPDATE SET
			price = CASE WHEN excluded.source != 'live_quote' OR hub_intraday_minutes.source = 'live_quote' THEN excluded.price ELSE hub_intraday_minutes.price END,
			avg_price = CASE WHEN excluded.source != 'live_quote' OR hub_intraday_minutes.source = 'live_quote' THEN excluded.avg_price ELSE hub_intraday_minutes.avg_price END,
			volume_lots = CASE WHEN excluded.source != 'live_quote' OR hub_intraday_minutes.source = 'live_quote' THEN excluded.volume_lots ELSE hub_intraday_minutes.volume_lots END,
			amount_yuan = CASE WHEN excluded.source != 'live_quote' OR hub_intraday_minutes.source = 'live_quote' THEN excluded.amount_yuan ELSE hub_intraday_minutes.amount_yuan END,
			phase = excluded.phase,
			source = CASE WHEN excluded.source != 'live_quote' OR hub_intraday_minutes.source = 'live_quote' THEN excluded.source ELSE hub_intraday_minutes.source END,
			updated_at = excluded.updated_at
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, pt := range points {
		t := strings.TrimSpace(pt.Time)
		if len(t) != 5 || t < "09:15" || t > "15:00" || pt.Price <= 0 {
			continue
		}
		phase := pt.Phase
		if phase == "" {
			phase = model.MinutePhase(t)
		}
		if _, err := stmt.ExecContext(ctx, tradeDate, code, t, pt.Price, pt.AvgPrice, pt.VolumeLots, pt.AmountYuan, phase, source, now); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// GetIntradayMinutes returns archived ascending minute bars for (tradeDate, code).
func (s *ColdStore) GetIntradayMinutes(ctx context.Context, tradeDate, code string) ([]model.MinutePoint, string, error) {
	tradeDate = strings.TrimSpace(tradeDate)
	code = strings.TrimSpace(code)
	if tradeDate == "" || code == "" {
		return nil, "", nil
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT minute_time, price, avg_price, volume_lots, amount_yuan, phase, source
		FROM hub_intraday_minutes
		WHERE trade_date = ? AND stock_code = ?
		ORDER BY minute_time ASC
	`, tradeDate, code)
	if err != nil {
		return nil, "", err
	}
	defer rows.Close()

	points := make([]model.MinutePoint, 0, 256)
	source := ""
	for rows.Next() {
		var pt model.MinutePoint
		var src string
		if err := rows.Scan(&pt.Time, &pt.Price, &pt.AvgPrice, &pt.VolumeLots, &pt.AmountYuan, &pt.Phase, &src); err != nil {
			return nil, "", err
		}
		if pt.Phase == "" {
			pt.Phase = model.MinutePhase(pt.Time)
		}
		if src != "" && (source == "" || source == "live_quote") {
			source = src
		}
		points = append(points, pt)
	}
	if err := rows.Err(); err != nil {
		return nil, "", err
	}
	return points, source, nil
}

// GetPrevCloseForDate looks up the previous trading day's close from cold daily bars/klines for replay charts.
func (s *ColdStore) GetPrevCloseForDate(ctx context.Context, code, tradeDate string) float64 {
	code = strings.TrimSpace(code)
	tradeDate = strings.TrimSpace(tradeDate)
	if code == "" || tradeDate == "" {
		return 0
	}
	var closePrice float64
	if err := s.db.QueryRowContext(ctx, `
		SELECT close FROM hub_daily_bars
		WHERE stock_code = ? AND trade_date < ? AND close > 0
		ORDER BY trade_date DESC LIMIT 1
	`, code, tradeDate).Scan(&closePrice); err == nil && closePrice > 0 {
		return closePrice
	}
	if err := s.db.QueryRowContext(ctx, `
		SELECT close FROM hub_kline_daily
		WHERE code = ? AND adjust = 'qfq' AND trade_date < ? AND close > 0
		ORDER BY trade_date DESC LIMIT 1
	`, code, tradeDate).Scan(&closePrice); err == nil && closePrice > 0 {
		return closePrice
	}
	return 0
}
