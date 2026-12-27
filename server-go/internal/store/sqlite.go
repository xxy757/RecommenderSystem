package store

import (
	"context"
	"database/sql"
	_ "embed"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"

	_ "modernc.org/sqlite"

	"github.com/stockadvisor/server-go/internal/calendar"
	"github.com/stockadvisor/server-go/internal/model"
)

// ColdStore wraps the shared SQLite WAL database (pure Go, zero CGO).
// Owns all `hub_*` tables and reads legacy Python recommender tables cleanly.
type ColdStore struct {
	db         *sql.DB
	archiveDir string
	bookMu     sync.Mutex
}

// OpenSQLite opens (or creates) the SQLite WAL database and migrates hub_* tables.
func OpenSQLite(dbPath string) (*ColdStore, error) {
	if dbPath != ":memory:" && !strings.HasPrefix(dbPath, "file:") {
		if dir := filepath.Dir(dbPath); dir != "" && dir != "." {
			if err := os.MkdirAll(dir, 0o755); err != nil {
				return nil, fmt.Errorf("mkdir db dir: %w", err)
			}
		}
	}

	dsn := dbPath
	if !strings.Contains(dsn, "?") {
		dsn += "?_pragma=journal_mode(WAL)&_pragma=synchronous(NORMAL)&_pragma=busy_timeout(5000)&_pragma=foreign_keys(ON)"
	}

	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, fmt.Errorf("open sqlite: %w", err)
	}
	// SQLite allows single concurrent writer; capping open conns prevents SQLITE_BUSY under load.
	db.SetMaxOpenConns(1)
	db.SetMaxIdleConns(1)

	if err := db.Ping(); err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("ping sqlite: %w", err)
	}

	s := &ColdStore{db: db}
	if dbPath != ":memory:" && !strings.HasPrefix(dbPath, "file:") {
		s.archiveDir = filepath.Join(filepath.Dir(dbPath), "focus")
	}
	if err := s.migrate(); err != nil {
		_ = db.Close()
		return nil, err
	}
	return s, nil
}

func (s *ColdStore) Close() error { return s.db.Close() }

//go:embed history.sql
var historySchema string

func (s *ColdStore) migrate() error {
	stmts := []string{
		historySchema,
		universeSchema,
		`CREATE TABLE IF NOT EXISTS hub_st_daily (
			trade_date TEXT NOT NULL, code TEXT NOT NULL, PRIMARY KEY(trade_date,code)
		)`,
	}
	stmts = append(stmts, indicatorSchema...)
	stmts = append(stmts, klineSchema...)
	stmts = append(stmts,
		`CREATE TABLE IF NOT EXISTS hub_indices_daily (
			trade_date TEXT NOT NULL,
			symbol TEXT NOT NULL,
			code TEXT NOT NULL,
			name TEXT NOT NULL,
			price REAL,
			pre_close REAL,
			open_price REAL,
			high_price REAL,
			low_price REAL,
			change_val REAL,
			pct_change REAL,
			amount_yuan REAL,
			updated_at TEXT NOT NULL,
			PRIMARY KEY (trade_date, symbol)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_sentiment_daily (
			trade_date TEXT PRIMARY KEY,
			up_count INTEGER,
			down_count INTEGER,
			flat_count INTEGER,
			limit_up_count INTEGER,
			limit_down_count INTEGER,
			broken_count INTEGER,
			blink_rate REAL,
			max_board_height INTEGER,
			prev_zt_avg_pct REAL,
			total_amount_yi REAL,
			sentiment_score REAL,
			updated_at TEXT NOT NULL
		)`,
		`CREATE TABLE IF NOT EXISTS hub_intraday_sentiment_1m (
			trade_date TEXT NOT NULL,
			time_label TEXT NOT NULL,
			up_count INTEGER,
			down_count INTEGER,
			limit_up_count INTEGER,
			limit_down_count INTEGER,
			broken_count INTEGER,
			blink_rate REAL,
			max_board_height INTEGER,
			prev_zt_avg_pct REAL,
			total_amount_yi REAL,
			sentiment_score REAL,
			PRIMARY KEY (trade_date, time_label)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_sector_daily (
			trade_date TEXT NOT NULL,
			kind TEXT NOT NULL,
			code TEXT NOT NULL,
			name TEXT NOT NULL,
			price REAL,
			pct_change REAL,
			change_val REAL,
			turnover_rate REAL,
			main_net_inflow REAL,
			super_large_inflow REAL,
			super_large_pct REAL,
			up_count INTEGER,
			down_count INTEGER,
			limit_up_count INTEGER,
			leader_code TEXT,
			leader_name TEXT,
			leader_pct REAL,
			updated_at TEXT NOT NULL,
			PRIMARY KEY (trade_date, kind, code)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_stock_sector_map (
			stock_code TEXT NOT NULL,
			sector_code TEXT NOT NULL,
			sector_name TEXT NOT NULL,
			kind TEXT NOT NULL,
			updated_at TEXT NOT NULL,
			PRIMARY KEY (stock_code, sector_code)
		)`,
		`CREATE INDEX IF NOT EXISTS idx_hub_sector_map_sector ON hub_stock_sector_map(sector_code)`,
		`CREATE TABLE IF NOT EXISTS hub_limit_pools (
			trade_date TEXT NOT NULL,
			pool_type TEXT NOT NULL,
			stock_code TEXT NOT NULL,
			market TEXT,
			stock_name TEXT,
			price REAL,
			pct_change REAL,
			limit_price REAL,
			amount_yuan REAL,
			float_market_cap REAL,
			turnover_rate REAL,
			board_height INTEGER,
			first_board_time TEXT,
			last_board_time TEXT,
			seal_amount_yuan REAL,
			open_count INTEGER,
			industry TEXT,
			stat_days INTEGER,
			stat_boards INTEGER,
			updated_at TEXT NOT NULL,
			PRIMARY KEY (trade_date, pool_type, stock_code)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_focus_ticks (
			trade_date TEXT NOT NULL,
			stock_code TEXT NOT NULL,
			tick_time TEXT NOT NULL,
			price REAL NOT NULL,
			volume_lots INTEGER NOT NULL,
			amount_yuan REAL NOT NULL,
			trade_count INTEGER NOT NULL,
			side TEXT NOT NULL,
			is_large_order INTEGER NOT NULL,
			PRIMARY KEY (trade_date, stock_code, tick_time, price, volume_lots, side)
		)`,
		`CREATE INDEX IF NOT EXISTS idx_hub_focus_ticks_date_code ON hub_focus_ticks(trade_date, stock_code)`,
		`CREATE TABLE IF NOT EXISTS hub_focus_seal_history (
			trade_date TEXT NOT NULL,
			stock_code TEXT NOT NULL,
			sample_time TEXT NOT NULL,
			price REAL,
			pct_change REAL,
			bid1_price REAL,
			bid1_volume_lots INTEGER,
			bid1_amount_yuan REAL,
			ask1_price REAL,
			ask1_volume_lots INTEGER,
			is_sealed INTEGER,
			PRIMARY KEY (trade_date, stock_code, sample_time)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_watchlist (
			stock_code TEXT PRIMARY KEY,
			note TEXT DEFAULT '',
			created_at TEXT NOT NULL
		)`,
		`CREATE TABLE IF NOT EXISTS hub_followed_seats (
			seat_id TEXT PRIMARY KEY,
			seat_kind TEXT NOT NULL DEFAULT 'dept',
			seat_name TEXT NOT NULL DEFAULT '',
			note TEXT NOT NULL DEFAULT '',
			created_at TEXT NOT NULL,
			updated_at TEXT NOT NULL
		)`,
		`CREATE TABLE IF NOT EXISTS hub_snapshots (
			dataset TEXT NOT NULL,
			trade_date TEXT NOT NULL,
			snapshot_id TEXT NOT NULL,
			source TEXT NOT NULL,
			available_at TEXT NOT NULL,
			quality TEXT NOT NULL,
			payload_json TEXT NOT NULL,
			PRIMARY KEY (dataset, trade_date, snapshot_id)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_current (
			dataset TEXT NOT NULL,
			trade_date TEXT NOT NULL,
			snapshot_id TEXT NOT NULL,
			PRIMARY KEY (dataset, trade_date)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_runs (
			task TEXT NOT NULL,
			trade_date TEXT NOT NULL,
			snapshot_id TEXT NOT NULL,
			status TEXT NOT NULL,
			result_json TEXT NOT NULL,
			updated_at TEXT NOT NULL,
			PRIMARY KEY (task, trade_date, snapshot_id)
		)`,
		`CREATE TABLE IF NOT EXISTS hub_snapshot_state (
			dataset TEXT NOT NULL,
			trade_date TEXT NOT NULL,
			current_snapshot_id TEXT NOT NULL,
			stale INTEGER NOT NULL,
			last_quality TEXT NOT NULL,
			last_available_at TEXT NOT NULL,
			last_rowid INTEGER NOT NULL,
			updated_at TEXT NOT NULL,
			PRIMARY KEY (dataset, trade_date)
		)`,
	)

	for _, stmt := range stmts {
		if _, err := s.db.Exec(stmt); err != nil {
			return fmt.Errorf("migrate hub schema: %w", err)
		}
	}
	return nil
}

// UpsertIndicesDaily persists daily index closes.
func (s *ColdStore) UpsertIndicesDaily(ctx context.Context, tradeDate string, indices []model.IndexQuote) error {
	if len(indices) == 0 {
		return nil
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	now := time.Now().UTC().Format(time.RFC3339)
	stmt, err := tx.PrepareContext(ctx, `
		INSERT INTO hub_indices_daily
			(trade_date, symbol, code, name, price, pre_close, open_price, high_price, low_price, change_val, pct_change, amount_yuan, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(trade_date, symbol) DO UPDATE SET
			price=excluded.price, pre_close=excluded.pre_close, open_price=excluded.open_price,
			high_price=excluded.high_price, low_price=excluded.low_price, change_val=excluded.change_val,
			pct_change=excluded.pct_change, amount_yuan=excluded.amount_yuan, updated_at=excluded.updated_at
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, idx := range indices {
		if _, err := stmt.ExecContext(ctx, tradeDate, idx.Symbol, idx.Code, idx.Name,
			idx.Price, idx.PreClose, idx.Open, idx.High, idx.Low,
			idx.Change, idx.PctChange, idx.AmountYuan, now); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// UpsertSentimentDaily persists daily macro sentiment metrics.
func (s *ColdStore) UpsertSentimentDaily(ctx context.Context, ov model.MarketOverview) error {
	if ov.TradeDate == "" {
		return nil
	}
	now := time.Now().UTC().Format(time.RFC3339)
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO hub_sentiment_daily
			(trade_date, up_count, down_count, flat_count, limit_up_count, limit_down_count,
			 broken_count, blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(trade_date) DO UPDATE SET
			up_count=excluded.up_count, down_count=excluded.down_count, flat_count=excluded.flat_count,
			limit_up_count=excluded.limit_up_count, limit_down_count=excluded.limit_down_count,
			broken_count=excluded.broken_count, blink_rate=excluded.blink_rate,
			max_board_height=excluded.max_board_height, prev_zt_avg_pct=excluded.prev_zt_avg_pct,
			total_amount_yi=excluded.total_amount_yi, sentiment_score=excluded.sentiment_score,
			updated_at=excluded.updated_at
	`, ov.TradeDate, ov.UpCount, ov.DownCount, ov.FlatCount, ov.LimitUpCount, ov.LimitDownCount,
		ov.BrokenCount, ov.BlinkRate, ov.MaxBoardHeight, ov.PrevZTAvgPct, ov.TotalAmountYi, nullableFloat(ov.SentimentScore), now)
	return err
}

// UpsertIntradaySentiment persists one minute-level sentiment point.
func (s *ColdStore) UpsertIntradaySentiment(ctx context.Context, pt model.SentimentPoint) error {
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO hub_intraday_sentiment_1m
			(trade_date, time_label, up_count, down_count, limit_up_count, limit_down_count,
			 broken_count, blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(trade_date, time_label) DO UPDATE SET
			up_count=excluded.up_count, down_count=excluded.down_count,
			limit_up_count=excluded.limit_up_count, limit_down_count=excluded.limit_down_count,
			broken_count=excluded.broken_count, blink_rate=excluded.blink_rate,
			max_board_height=excluded.max_board_height, prev_zt_avg_pct=excluded.prev_zt_avg_pct,
			total_amount_yi=excluded.total_amount_yi, sentiment_score=excluded.sentiment_score
	`, pt.TradeDate, pt.TimeLabel, pt.UpCount, pt.DownCount, pt.LimitUpCount, pt.LimitDownCount,
		pt.BrokenCount, pt.BlinkRate, pt.MaxBoardHeight, pt.PrevZTAvgPct, pt.TotalAmountYi, nullableFloat(pt.SentimentScore))
	return err
}

// GetIntradaySentiment returns stored minute-level sentiment points for tradeDate.
func (s *ColdStore) GetIntradaySentiment(ctx context.Context, tradeDate string) ([]model.SentimentPoint, error) {
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, time_label, up_count, down_count, limit_up_count, limit_down_count,
		       broken_count, blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score
		FROM hub_intraday_sentiment_1m
		WHERE trade_date = ?
		ORDER BY time_label ASC
	`, tradeDate)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []model.SentimentPoint
	for rows.Next() {
		var pt model.SentimentPoint
		var score sql.NullFloat64
		if err := rows.Scan(&pt.TradeDate, &pt.TimeLabel, &pt.UpCount, &pt.DownCount,
			&pt.LimitUpCount, &pt.LimitDownCount, &pt.BrokenCount, &pt.BlinkRate,
			&pt.MaxBoardHeight, &pt.PrevZTAvgPct, &pt.TotalAmountYi, &score); err != nil {
			return nil, err
		}
		pt.SentimentScore = floatFromNull(score)
		out = append(out, pt)
	}
	return out, rows.Err()
}

// GetSentimentHistory returns recent daily sentiment cycle records (descending then reversed ascending).
func (s *ColdStore) GetSentimentHistory(ctx context.Context, days int) ([]model.SentimentPoint, error) {
	if days <= 0 {
		days = 60
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, trade_date, up_count, down_count, limit_up_count, limit_down_count,
		       broken_count, blink_rate, max_board_height, prev_zt_avg_pct, total_amount_yi, sentiment_score
		FROM hub_sentiment_daily
		ORDER BY trade_date DESC
		LIMIT ?
	`, days)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []model.SentimentPoint
	for rows.Next() {
		var pt model.SentimentPoint
		var score sql.NullFloat64
		if err := rows.Scan(&pt.TradeDate, &pt.TimeLabel, &pt.UpCount, &pt.DownCount,
			&pt.LimitUpCount, &pt.LimitDownCount, &pt.BrokenCount, &pt.BlinkRate,
			&pt.MaxBoardHeight, &pt.PrevZTAvgPct, &pt.TotalAmountYi, &score); err != nil {
			return nil, err
		}
		pt.SentimentScore = floatFromNull(score)
		out = append(out, pt)
	}
	// Reverse to chronological ascending order for charting.
	for i, j := 0, len(out)-1; i < j; i, j = i+1, j-1 {
		out[i], out[j] = out[j], out[i]
	}
	return out, rows.Err()
}

// UpsertSectorsDaily persists industry or concept board daily metrics.
func (s *ColdStore) UpsertSectorsDaily(ctx context.Context, tradeDate string, sectors []model.SectorInfo) error {
	if len(sectors) == 0 {
		return nil
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	now := time.Now().UTC().Format(time.RFC3339)
	stmt, err := tx.PrepareContext(ctx, `
		INSERT INTO hub_sector_daily
			(trade_date, kind, code, name, price, pct_change, change_val, turnover_rate,
			 main_net_inflow, super_large_inflow, super_large_pct, up_count, down_count,
			 limit_up_count, leader_code, leader_name, leader_pct, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(trade_date, kind, code) DO UPDATE SET
			name=excluded.name, price=excluded.price, pct_change=excluded.pct_change,
			change_val=excluded.change_val, turnover_rate=excluded.turnover_rate,
			main_net_inflow=excluded.main_net_inflow, super_large_inflow=excluded.super_large_inflow,
			super_large_pct=excluded.super_large_pct, up_count=excluded.up_count, down_count=excluded.down_count,
			limit_up_count=excluded.limit_up_count, leader_code=excluded.leader_code,
			leader_name=excluded.leader_name, leader_pct=excluded.leader_pct, updated_at=excluded.updated_at
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, sec := range sectors {
		if _, err := stmt.ExecContext(ctx, tradeDate, string(sec.Kind), sec.Code, sec.Name,
			sec.Price, sec.PctChange, sec.Change, sec.TurnoverRate,
			sec.MainNetInflow, sec.SuperLargeInflow, sec.SuperLargePct,
			sec.UpCount, sec.DownCount, sec.LimitUpCount,
			sec.LeaderCode, sec.LeaderName, sec.LeaderPct, now); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// GetSectorsByDate fetches archived industry/concept sectors for a given date.
func (s *ColdStore) GetSectorsByDate(ctx context.Context, tradeDate string, kind model.SectorKind, limit int) ([]model.SectorInfo, error) {
	if limit <= 0 {
		limit = 50
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, kind, code, name, price, pct_change, change_val, turnover_rate,
		       main_net_inflow, super_large_inflow, super_large_pct, up_count, down_count,
		       limit_up_count, leader_code, leader_name, leader_pct
		FROM hub_sector_daily
		WHERE trade_date = ? AND kind = ?
		ORDER BY pct_change DESC
		LIMIT ?
	`, tradeDate, string(kind), limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []model.SectorInfo
	for rows.Next() {
		var sec model.SectorInfo
		var kindStr string
		if err := rows.Scan(&sec.TradeDate, &kindStr, &sec.Code, &sec.Name, &sec.Price,
			&sec.PctChange, &sec.Change, &sec.TurnoverRate, &sec.MainNetInflow,
			&sec.SuperLargeInflow, &sec.SuperLargePct, &sec.UpCount, &sec.DownCount,
			&sec.LimitUpCount, &sec.LeaderCode, &sec.LeaderName, &sec.LeaderPct); err != nil {
			return nil, err
		}
		sec.Kind = model.SectorKind(kindStr)
		out = append(out, sec)
	}
	return out, rows.Err()
}

// UpsertStockSectorMappings persists 1:N stock-to-sector membership.
func (s *ColdStore) UpsertStockSectorMappings(ctx context.Context, sectorCode, sectorName string, kind model.SectorKind, stockCodes []string) error {
	if len(stockCodes) == 0 {
		return nil
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	now := time.Now().UTC().Format(time.RFC3339)
	stmt, err := tx.PrepareContext(ctx, `
		INSERT INTO hub_stock_sector_map (stock_code, sector_code, sector_name, kind, updated_at)
		VALUES (?, ?, ?, ?, ?)
		ON CONFLICT(stock_code, sector_code) DO UPDATE SET
			sector_name=excluded.sector_name, kind=excluded.kind, updated_at=excluded.updated_at
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, code := range stockCodes {
		if _, err := stmt.ExecContext(ctx, code, sectorCode, sectorName, string(kind), now); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// GetSectorStocks returns all stock codes belonging to a sector.
func (s *ColdStore) GetSectorStocks(ctx context.Context, sectorCode string) ([]string, error) {
	rows, err := s.db.QueryContext(ctx, `SELECT stock_code FROM hub_stock_sector_map WHERE sector_code = ? ORDER BY stock_code`, sectorCode)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var codes []string
	for rows.Next() {
		var c string
		if err := rows.Scan(&c); err != nil {
			return nil, err
		}
		codes = append(codes, c)
	}
	return codes, rows.Err()
}

// ReplaceLimitPool atomically replaces one daily pool (limit_up / broken / limit_down / prev_limit_up).
func (s *ColdStore) ReplaceLimitPool(ctx context.Context, tradeDate string, poolType model.PoolType, items []model.LimitPoolItem) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	if _, err := tx.ExecContext(ctx, `DELETE FROM hub_limit_pools WHERE trade_date = ? AND pool_type = ?`, tradeDate, string(poolType)); err != nil {
		return err
	}

	now := time.Now().UTC().Format(time.RFC3339)
	stmt, err := tx.PrepareContext(ctx, `
		INSERT INTO hub_limit_pools
			(trade_date, pool_type, stock_code, market, stock_name, price, pct_change, limit_price,
			 amount_yuan, float_market_cap, turnover_rate, board_height, first_board_time,
			 last_board_time, seal_amount_yuan, open_count, industry, stat_days, stat_boards, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, it := range items {
		if _, err := stmt.ExecContext(ctx, tradeDate, string(poolType), it.Code, it.Market, it.Name,
			it.Price, it.PctChange, it.LimitPrice, it.AmountYuan, it.FloatMarketCap,
			it.TurnoverRate, it.BoardHeight, it.FirstBoardTime, it.LastBoardTime,
			it.SealAmountYuan, it.OpenCount, it.Industry, it.StatDays, it.StatBoards, now); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// GetLimitPool fetches one archived pool for tradeDate.
// When a current published snapshot exists its code list is authoritative; missing details
// remain zero-valued instead of inventing prices.
func (s *ColdStore) GetLimitPool(ctx context.Context, tradeDate string, poolType model.PoolType) ([]model.LimitPoolItem, error) {
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, pool_type, stock_code, market, stock_name, price, pct_change, limit_price,
		       amount_yuan, float_market_cap, turnover_rate, board_height, first_board_time,
		       last_board_time, seal_amount_yuan, open_count, industry, stat_days, stat_boards
		FROM hub_limit_pools
		WHERE trade_date = ? AND pool_type = ?
		ORDER BY board_height DESC, first_board_time ASC
	`, tradeDate, string(poolType))
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []model.LimitPoolItem
	byCode := map[string]model.LimitPoolItem{}
	for rows.Next() {
		var it model.LimitPoolItem
		var pt string
		if err := rows.Scan(&it.TradeDate, &pt, &it.Code, &it.Market, &it.Name, &it.Price,
			&it.PctChange, &it.LimitPrice, &it.AmountYuan, &it.FloatMarketCap, &it.TurnoverRate,
			&it.BoardHeight, &it.FirstBoardTime, &it.LastBoardTime, &it.SealAmountYuan,
			&it.OpenCount, &it.Industry, &it.StatDays, &it.StatBoards); err != nil {
			return nil, err
		}
		it.PoolType = model.PoolType(pt)
		byCode[it.Code] = it
		out = append(out, it)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	snap, err := s.CurrentSnapshot(ctx, string(poolType), tradeDate)
	if err != nil {
		return nil, err
	}
	if snap == nil || snap.Quality != "complete" {
		return out, nil
	}
	var payload struct {
		Codes []string `json:"codes"`
	}
	if err := json.Unmarshal([]byte(snap.PayloadJSON), &payload); err != nil {
		return nil, fmt.Errorf("decode %s snapshot codes: %w", poolType, err)
	}
	codes := append([]string(nil), payload.Codes...)
	sort.Strings(codes)
	result := make([]model.LimitPoolItem, 0, len(codes))
	for _, code := range codes {
		if it, ok := byCode[code]; ok {
			result = append(result, it)
			continue
		}
		result = append(result, model.LimitPoolItem{
			TradeDate: tradeDate, PoolType: poolType, Code: code,
			Market: model.MarketPrefix(code),
		})
	}
	return result, nil
}

// SaveFocusTicks archives tick-by-tick intraday trades for L3 limit-up / broken focus stocks.
func (s *ColdStore) SaveFocusTicks(ctx context.Context, ticks []model.FocusTick) error {
	if len(ticks) == 0 {
		return nil
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	stmt, err := tx.PrepareContext(ctx, `
		INSERT OR IGNORE INTO hub_focus_ticks
			(trade_date, stock_code, tick_time, price, volume_lots, amount_yuan, trade_count, side, is_large_order)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, tk := range ticks {
		large := 0
		if tk.IsLargeOrder {
			large = 1
		}
		if _, err := stmt.ExecContext(ctx, tk.TradeDate, tk.Code, tk.TickTime,
			tk.Price, tk.VolumeLots, tk.AmountYuan, tk.TradeCount, tk.Side, large); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// GetFocusTicks reads archived intraday ticks for one focus stock on tradeDate.
func (s *ColdStore) GetFocusTicks(ctx context.Context, tradeDate, code string, largeOnly bool) ([]model.FocusTick, error) {
	query := `
		SELECT trade_date, stock_code, tick_time, price, volume_lots, amount_yuan, trade_count, side, is_large_order
		FROM hub_focus_ticks
		WHERE trade_date = ? AND stock_code = ?
	`
	if largeOnly {
		query += ` AND is_large_order = 1`
	}
	query += ` ORDER BY tick_time ASC`

	rows, err := s.db.QueryContext(ctx, query, tradeDate, code)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []model.FocusTick
	for rows.Next() {
		var tk model.FocusTick
		var large int
		if err := rows.Scan(&tk.TradeDate, &tk.Code, &tk.TickTime, &tk.Price,
			&tk.VolumeLots, &tk.AmountYuan, &tk.TradeCount, &tk.Side, &large); err != nil {
			return nil, err
		}
		tk.IsLargeOrder = large == 1
		out = append(out, tk)
	}
	return out, rows.Err()
}

// SaveFocusSealHistory archives sampled bid1/ask1 seal points for one L3 focus stock.
func (s *ColdStore) SaveFocusSealHistory(ctx context.Context, tradeDate, code string, pts []model.SealPoint) error {
	if len(pts) == 0 {
		return nil
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	stmt, err := tx.PrepareContext(ctx, `
		INSERT OR IGNORE INTO hub_focus_seal_history
			(trade_date, stock_code, sample_time, price, pct_change, bid1_price, bid1_volume_lots, bid1_amount_yuan, ask1_price, ask1_volume_lots, is_sealed)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, pt := range pts {
		sealed := 0
		if pt.IsSealed {
			sealed = 1
		}
		if _, err := stmt.ExecContext(ctx, tradeDate, code, pt.Time, pt.Price, pt.PctChange,
			pt.Bid1Price, pt.Bid1VolumeLots, pt.Bid1AmountYuan, pt.Ask1Price, pt.Ask1VolumeLots, sealed); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// Watchlist CRUD
func (s *ColdStore) GetWatchlist(ctx context.Context) ([]string, error) {
	rows, err := s.db.QueryContext(ctx, `SELECT stock_code FROM hub_watchlist ORDER BY created_at ASC`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var codes []string
	for rows.Next() {
		var c string
		if err := rows.Scan(&c); err != nil {
			return nil, err
		}
		codes = append(codes, c)
	}
	return codes, rows.Err()
}

func (s *ColdStore) AddWatchlist(ctx context.Context, code, note string) error {
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO hub_watchlist (stock_code, note, created_at) VALUES (?, ?, ?)
		ON CONFLICT(stock_code) DO UPDATE SET note=excluded.note
	`, strings.TrimSpace(code), note, time.Now().UTC().Format(time.RFC3339))
	return err
}

func (s *ColdStore) RemoveWatchlist(ctx context.Context, code string) error {
	_, err := s.db.ExecContext(ctx, `DELETE FROM hub_watchlist WHERE stock_code = ?`, strings.TrimSpace(code))
	return err
}

// Followed seats CRUD (persisted server-side for seat tracking and post-close priority sync).
func (s *ColdStore) GetFollowedSeats(ctx context.Context) ([]model.FollowedSeat, error) {
	rows, err := s.db.QueryContext(ctx, `
		SELECT seat_id, seat_kind, seat_name, note, created_at, updated_at
		FROM hub_followed_seats
		ORDER BY created_at DESC, seat_id ASC
	`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var items []model.FollowedSeat
	for rows.Next() {
		var it model.FollowedSeat
		if err := rows.Scan(&it.SeatID, &it.SeatKind, &it.SeatName, &it.Note, &it.CreatedAt, &it.UpdatedAt); err != nil {
			return nil, err
		}
		items = append(items, it)
	}
	return items, rows.Err()
}

func (s *ColdStore) UpsertFollowedSeat(ctx context.Context, seat model.FollowedSeat) (model.FollowedSeat, error) {
	now := time.Now().UTC().Format(time.RFC3339)
	seat.SeatID = strings.TrimSpace(seat.SeatID)
	seat.SeatKind = strings.TrimSpace(seat.SeatKind)
	seat.SeatName = strings.TrimSpace(seat.SeatName)
	seat.Note = strings.TrimSpace(seat.Note)
	if seat.CreatedAt == "" {
		seat.CreatedAt = now
	}
	seat.UpdatedAt = now
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO hub_followed_seats (seat_id, seat_kind, seat_name, note, created_at, updated_at)
		VALUES (?, ?, ?, ?, ?, ?)
		ON CONFLICT(seat_id) DO UPDATE SET
			seat_kind = excluded.seat_kind,
			seat_name = CASE WHEN excluded.seat_name != '' THEN excluded.seat_name ELSE hub_followed_seats.seat_name END,
			note = excluded.note,
			updated_at = excluded.updated_at
	`, seat.SeatID, seat.SeatKind, seat.SeatName, seat.Note, seat.CreatedAt, seat.UpdatedAt)
	if err != nil {
		return seat, err
	}
	row := s.db.QueryRowContext(ctx, `
		SELECT seat_id, seat_kind, seat_name, note, created_at, updated_at
		FROM hub_followed_seats WHERE seat_id = ?
	`, seat.SeatID)
	if err := row.Scan(&seat.SeatID, &seat.SeatKind, &seat.SeatName, &seat.Note, &seat.CreatedAt, &seat.UpdatedAt); err != nil {
		return seat, err
	}
	return seat, nil
}

func (s *ColdStore) DeleteFollowedSeat(ctx context.Context, seatID string) error {
	_, err := s.db.ExecContext(ctx, `DELETE FROM hub_followed_seats WHERE seat_id = ?`, strings.TrimSpace(seatID))
	return err
}

// ===========================================================================
// Read-only adapters for existing Python recommender tables (zero ORM conflict)
// ===========================================================================

func (s *ColdStore) tableExists(ctx context.Context, name string) bool {
	var found string
	err := s.db.QueryRowContext(ctx, `SELECT name FROM sqlite_master WHERE type='table' AND name=?`, name).Scan(&found)
	return err == nil && found == name
}

func (s *ColdStore) GetRecommendationDates(ctx context.Context) ([]string, error) {
	if !s.tableExists(ctx, "recommendations") {
		return nil, nil
	}
	rows, err := s.db.QueryContext(ctx, `SELECT DISTINCT trade_date FROM recommendations ORDER BY trade_date DESC`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var dates []string
	for rows.Next() {
		var d string
		if err := rows.Scan(&d); err != nil {
			return nil, err
		}
		dates = append(dates, d)
	}
	return dates, rows.Err()
}

func (s *ColdStore) GetRecommendationsByDate(ctx context.Context, tradeDate string) ([]model.RecommendationItem, error) {
	if !s.tableExists(ctx, "recommendations") {
		return nil, nil
	}
	if tradeDate == "" {
		if err := s.db.QueryRowContext(ctx, `SELECT COALESCE(MAX(trade_date), '') FROM recommendations`).Scan(&tradeDate); err != nil || tradeDate == "" {
			return nil, err
		}
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, stock_code, stock_name, COALESCE(reason, ''), COALESCE(risk, ''), model_prob, rank
		FROM recommendations
		WHERE trade_date = ?
		ORDER BY COALESCE(rank, 999) ASC
	`, tradeDate)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []model.RecommendationItem
	for rows.Next() {
		var it model.RecommendationItem
		var prob sql.NullFloat64
		var rank sql.NullInt64
		if err := rows.Scan(&it.TradeDate, &it.StockCode, &it.StockName, &it.Reason, &it.Risk, &prob, &rank); err != nil {
			return nil, err
		}
		if prob.Valid {
			v := prob.Float64
			it.ModelProb = &v
		}
		if rank.Valid {
			v := int(rank.Int64)
			it.Rank = &v
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

func (s *ColdStore) GetTopPredictions(ctx context.Context, tradeDate string, limit int) ([]model.PredictionItem, error) {
	if !s.tableExists(ctx, "model_predictions") {
		return nil, nil
	}
	if limit <= 0 {
		limit = 20
	}
	if tradeDate == "" {
		if err := s.db.QueryRowContext(ctx, `SELECT COALESCE(MAX(trade_date), '') FROM model_predictions`).Scan(&tradeDate); err != nil || tradeDate == "" {
			return nil, err
		}
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT trade_date, stock_code, stock_name, limit_up_prob, COALESCE(model_version, '')
		FROM model_predictions
		WHERE trade_date = ?
		ORDER BY limit_up_prob DESC
		LIMIT ?
	`, tradeDate, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []model.PredictionItem
	rank := 1
	for rows.Next() {
		var it model.PredictionItem
		if err := rows.Scan(&it.TradeDate, &it.StockCode, &it.StockName, &it.LimitUpProb, &it.ModelVersion); err != nil {
			return nil, err
		}
		it.Rank = rank
		rank++
		out = append(out, it)
	}
	return out, rows.Err()
}

func normalizeDateOnly(raw string) string {
	s := strings.TrimSpace(raw)
	if len(s) >= 10 {
		return s[:10]
	}
	return s
}

func nextTradingDate(cal *calendar.Calendar, day string) string {
	t, err := time.ParseInLocation(time.DateOnly, normalizeDateOnly(day), calendar.ShanghaiLoc)
	if err != nil {
		return ""
	}
	for i := 0; i < 30; i++ {
		t = t.AddDate(0, 0, 1)
		if cal.IsTradingDay(t) {
			return t.Format(time.DateOnly)
		}
	}
	return ""
}

func (s *ColdStore) tableColumns(ctx context.Context, tableName string) map[string]bool {
	cols := make(map[string]bool)
	rows, err := s.db.QueryContext(ctx, `PRAGMA table_info(`+tableName+`)`)
	if err != nil {
		return cols
	}
	defer rows.Close()
	for rows.Next() {
		var (
			cid        int
			name       string
			colType    string
			notNull    int
			defaultVal sql.NullString
			pk         int
		)
		if err := rows.Scan(&cid, &name, &colType, &notNull, &defaultVal, &pk); err == nil {
			cols[name] = true
		}
	}
	return cols
}

func (s *ColdStore) GetTrackingSummary(ctx context.Context, startDate, endDate string) (model.TrackSummary, error) {
	summary := model.TrackSummary{StartDate: startDate, EndDate: endDate}
	cal := calendar.New(os.Getenv("HUB_HOLIDAY_FILE"))
	if !s.tableExists(ctx, "track_results") {
		return summary, nil
	}
	cols := s.tableColumns(ctx, "track_results")
	colOrNull := func(name string) string {
		if cols[name] {
			return name
		}
		return "NULL"
	}
	query := `
		SELECT CAST(rec_date AS TEXT), CAST(track_date AS TEXT), stock_code, stock_name, open_price, high_price, close_price,
		       ` + colOrNull("low_price") + `,
		       max_return, close_return,
		       ` + colOrNull("open_max_return") + `,
		       ` + colOrNull("open_close_return") + `,
		       ` + colOrNull("is_buyable") + `,
		       ` + colOrNull("buyability_reason") + `,
		       is_hit, rec_rank
		FROM track_results
		WHERE 1=1
	`
	var args []any
	if startDate != "" {
		query += ` AND rec_date >= ?`
		args = append(args, startDate)
	}
	if endDate != "" {
		query += ` AND rec_date <= ?`
		args = append(args, endDate)
	}
	query += ` ORDER BY rec_date DESC, COALESCE(rec_rank, 999) ASC`

	rows, err := s.db.QueryContext(ctx, query, args...)
	if err != nil {
		return summary, err
	}
	defer rows.Close()

	var (
		evaluated      int
		hits           int
		maxSum         float64
		maxCnt         int
		closeSum       float64
		closeCnt       int
		buyableCnt     int
		unbuyableCnt   int
		openMaxSum     float64
		openMaxCnt     int
		openCloseSum   float64
		openCloseCnt   int
	)
	for rows.Next() {
		var it model.TrackResultItem
		var op, hp, cp, lp, mr, cr, omr, ocr sql.NullFloat64
		var buyable, hit, rank sql.NullInt64
		var buyReason sql.NullString
		if err := rows.Scan(&it.RecDate, &it.TrackDate, &it.StockCode, &it.StockName,
			&op, &hp, &cp, &lp, &mr, &cr, &omr, &ocr, &buyable, &buyReason, &hit, &rank); err != nil {
			return summary, err
		}
		it.RecDate = normalizeDateOnly(it.RecDate)
		it.TrackDate = normalizeDateOnly(it.TrackDate)
		if op.Valid {
			v := op.Float64
			it.OpenPrice = &v
		}
		if hp.Valid {
			v := hp.Float64
			it.HighPrice = &v
		}
		if cp.Valid {
			v := cp.Float64
			it.ClosePrice = &v
		}
		if lp.Valid {
			v := lp.Float64
			it.LowPrice = &v
		}
		if mr.Valid {
			v := mr.Float64
			it.MaxReturn = &v
		}
		if cr.Valid {
			v := cr.Float64
			it.CloseReturn = &v
		}
		if omr.Valid {
			v := omr.Float64
			it.OpenMaxReturn = &v
		}
		if ocr.Valid {
			v := ocr.Float64
			it.OpenCloseReturn = &v
		}
		if buyable.Valid {
			v := int(buyable.Int64)
			it.IsBuyable = &v
		}
		if buyReason.Valid {
			v := buyReason.String
			it.BuyabilityReason = &v
		}
		if hit.Valid {
			v := int(hit.Int64)
			it.IsHit = &v
		}
		if rank.Valid {
			v := int(rank.Int64)
			it.RecRank = &v
		}
		if it.TrackDate != nextTradingDate(cal, it.RecDate) {
			continue
		}
		if it.MaxReturn != nil {
			maxSum += *it.MaxReturn
			maxCnt++
		}
		if it.CloseReturn != nil {
			closeSum += *it.CloseReturn
			closeCnt++
		}
		if it.IsBuyable != nil {
			if *it.IsBuyable == 1 {
				buyableCnt++
				if it.OpenMaxReturn != nil {
					openMaxSum += *it.OpenMaxReturn
					openMaxCnt++
				}
				if it.OpenCloseReturn != nil {
					openCloseSum += *it.OpenCloseReturn
					openCloseCnt++
				}
			} else if *it.IsBuyable == 0 {
				unbuyableCnt++
			}
		}
		if it.IsHit != nil {
			evaluated++
			if *it.IsHit == 1 {
				hits++
			}
		}
		summary.Details = append(summary.Details, it)
	}
	if err := rows.Err(); err != nil {
		return summary, err
	}

	summary.Total = len(summary.Details)
	summary.Evaluated = evaluated
	summary.Hits = hits
	summary.BuyableCount = buyableCnt
	summary.UnbuyableCount = unbuyableCnt
	if evaluated > 0 {
		summary.HitRate = model.Round2(float64(hits) / float64(evaluated))
	}
	if maxCnt > 0 {
		summary.AvgMaxReturn = model.Round2(maxSum / float64(maxCnt))
	}
	if closeCnt > 0 {
		summary.AvgCloseReturn = model.Round2(closeSum / float64(closeCnt))
	}
	if openMaxCnt > 0 {
		v := model.Round2(openMaxSum / float64(openMaxCnt))
		summary.AvgOpenMaxReturn = &v
	}
	if openCloseCnt > 0 {
		v := model.Round2(openCloseSum / float64(openCloseCnt))
		summary.AvgOpenCloseReturn = &v
	}
	return summary, nil
}
