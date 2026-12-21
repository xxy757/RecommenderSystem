package store

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/stockadvisor/server-go/internal/model"
)

// Snapshot is one immutable dataset revision plus its publication metadata.
type Snapshot struct {
	Dataset     string
	TradeDate   string
	SnapshotID  string
	Source      string
	AvailableAt string
	Quality     string
	PayloadJSON string
}

var sixDigitCode = regexp.MustCompile(`^\d{6}$`)

var poolDatasets = map[string]bool{
	"limit_up":      true,
	"broken":        true,
	"limit_down":    true,
	"prev_limit_up": true,
}

// MakeSnapshotID returns a deterministic revision id for content-addressed batches.
func MakeSnapshotID(dataset, tradeDate, payloadJSON string) string {
	h := sha256.Sum256([]byte(payloadJSON))
	return fmt.Sprintf("%s-%s-%s", dataset, tradeDate, hex.EncodeToString(h[:8]))
}

func validatePayload(dataset, quality, payloadJSON string) error {
	var obj map[string]any
	if err := json.Unmarshal([]byte(payloadJSON), &obj); err != nil || obj == nil {
		return fmt.Errorf("snapshot payload must be a JSON object")
	}
	if quality != "complete" {
		return nil
	}
	switch {
	case dataset == "daily_bars":
		raw, ok := obj["bars"]
		if !ok {
			return fmt.Errorf("daily_bars payload missing bars")
		}
		rows, ok := raw.([]any)
		if !ok || len(rows) == 0 {
			return fmt.Errorf("complete daily_bars requires a non-empty bars array")
		}
		seenBars := map[string]bool{}
		for _, row := range rows {
			bar, ok := row.([]any)
			if !ok || len(bar) != 7 {
				return fmt.Errorf("daily_bars bar must be [code,open,high,low,close,volume_shares,amount_yuan]")
			}
			code, _ := bar[0].(string)
			if !sixDigitCode.MatchString(code) {
				return fmt.Errorf("invalid bar code %q", code)
			}
			if seenBars[code] {
				return fmt.Errorf("duplicate daily_bars code %s", code)
			}
			seenBars[code] = true
			for i := 1; i < len(bar); i++ {
				if _, ok := bar[i].(float64); !ok {
					return fmt.Errorf("bar field %d must be numeric", i)
				}
			}
		}
	case poolDatasets[dataset]:
		raw, ok := obj["codes"]
		if !ok {
			return fmt.Errorf("%s payload missing codes", dataset)
		}
		codes, ok := raw.([]any)
		if !ok {
			return fmt.Errorf("%s codes must be an array", dataset)
		}
		seen := map[string]bool{}
		for _, item := range codes {
			code, ok := item.(string)
			if !ok || !sixDigitCode.MatchString(code) {
				return fmt.Errorf("invalid %s code %v", dataset, item)
			}
			if seen[code] {
				return fmt.Errorf("duplicate %s code %s", dataset, code)
			}
			seen[code] = true
		}
	}
	return nil
}

// PublishSnapshot atomically stores an immutable revision and switches hub_current only for complete data.
func (s *ColdStore) PublishSnapshot(ctx context.Context, snap Snapshot) error {
	if strings.TrimSpace(snap.Dataset) == "" || strings.TrimSpace(snap.TradeDate) == "" ||
		strings.TrimSpace(snap.SnapshotID) == "" || strings.TrimSpace(snap.Source) == "" ||
		strings.TrimSpace(snap.AvailableAt) == "" || strings.TrimSpace(snap.Quality) == "" ||
		strings.TrimSpace(snap.PayloadJSON) == "" {
		return fmt.Errorf("snapshot fields must be non-empty")
	}
	if _, err := time.Parse(time.RFC3339Nano, snap.AvailableAt); err != nil {
		return fmt.Errorf("available_at must include timezone: %w", err)
	}
	switch snap.Quality {
	case "complete", "partial", "failed":
	default:
		return fmt.Errorf("invalid snapshot quality %q", snap.Quality)
	}
	if err := validatePayload(snap.Dataset, snap.Quality, snap.PayloadJSON); err != nil {
		return err
	}

	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	var oldSource, oldQuality, oldPayload string
	err = tx.QueryRowContext(ctx, `
		SELECT source, quality, payload_json FROM hub_snapshots
		WHERE dataset = ? AND trade_date = ? AND snapshot_id = ?`,
		snap.Dataset, snap.TradeDate, snap.SnapshotID).Scan(&oldSource, &oldQuality, &oldPayload)
	if err == nil {
		if oldSource != snap.Source || oldPayload != snap.PayloadJSON {
			return fmt.Errorf("snapshot %s/%s/%s already exists with different evidence", snap.Dataset, snap.TradeDate, snap.SnapshotID)
		}
		if oldQuality != snap.Quality {
			return fmt.Errorf("snapshot %s/%s/%s already exists with different quality evidence", snap.Dataset, snap.TradeDate, snap.SnapshotID)
		}
		if err := syncCurrentState(ctx, tx, snap); err != nil {
			return err
		}
		return tx.Commit()
	}
	if err != sql.ErrNoRows {
		return err
	}

	if _, err := tx.ExecContext(ctx, `
		INSERT INTO hub_snapshots(dataset, trade_date, snapshot_id, source, available_at, quality, payload_json)
		VALUES (?, ?, ?, ?, ?, ?, ?)`,
		snap.Dataset, snap.TradeDate, snap.SnapshotID, snap.Source, snap.AvailableAt, snap.Quality, snap.PayloadJSON); err != nil {
		return err
	}
	if snap.Quality == "complete" {
		if err := applyProjection(ctx, tx, snap.Dataset, snap.TradeDate, snap.PayloadJSON); err != nil {
			return err
		}
		if _, err := tx.ExecContext(ctx, `
			INSERT INTO hub_current(dataset, trade_date, snapshot_id) VALUES (?, ?, ?)
			ON CONFLICT(dataset, trade_date) DO UPDATE SET snapshot_id = excluded.snapshot_id`,
			snap.Dataset, snap.TradeDate, snap.SnapshotID); err != nil {
			return err
		}
		if err := writeState(ctx, tx, snap.Dataset, snap.TradeDate, snap.SnapshotID, false, snap.Quality, snap.AvailableAt); err != nil {
			return err
		}
	} else {
		var currentID string
		err := tx.QueryRowContext(ctx, `SELECT snapshot_id FROM hub_current WHERE dataset = ? AND trade_date = ?`,
			snap.Dataset, snap.TradeDate).Scan(&currentID)
		if err == sql.ErrNoRows {
			currentID = ""
		} else if err != nil {
			return err
		}
		if err := writeState(ctx, tx, snap.Dataset, snap.TradeDate, currentID, currentID != "", snap.Quality, snap.AvailableAt); err != nil {
			return err
		}
	}
	return tx.Commit()
}

func maxSnapshotRowID(ctx context.Context, tx *sql.Tx, dataset, tradeDate string) (int64, error) {
	var rowid sql.NullInt64
	if err := tx.QueryRowContext(ctx, `SELECT MAX(rowid) FROM hub_snapshots WHERE dataset = ? AND trade_date = ?`,
		dataset, tradeDate).Scan(&rowid); err != nil {
		return 0, err
	}
	return rowid.Int64, nil
}

func writeState(ctx context.Context, tx *sql.Tx, dataset, tradeDate, currentID string, stale bool, quality, availableAt string) error {
	rowid, err := maxSnapshotRowID(ctx, tx, dataset, tradeDate)
	if err != nil {
		return err
	}
	staleInt := 0
	if stale {
		staleInt = 1
	}
	_, err = tx.ExecContext(ctx, `
		INSERT INTO hub_snapshot_state(dataset, trade_date, current_snapshot_id, stale, last_quality, last_available_at, last_rowid, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(dataset, trade_date) DO UPDATE SET
		  current_snapshot_id = excluded.current_snapshot_id,
		  stale = excluded.stale,
		  last_quality = excluded.last_quality,
		  last_available_at = excluded.last_available_at,
		  last_rowid = excluded.last_rowid,
		  updated_at = excluded.updated_at`,
		dataset, tradeDate, currentID, staleInt, quality, availableAt, rowid, time.Now().Format(time.RFC3339Nano))
	return err
}

// syncCurrentState records a duplicate re-observation without overwriting the old snapshot row.
// Non-complete evidence never creates hub_current or touches projections.
func syncCurrentState(ctx context.Context, tx *sql.Tx, snap Snapshot) error {
	var currentID string
	err := tx.QueryRowContext(ctx, `SELECT snapshot_id FROM hub_current WHERE dataset = ? AND trade_date = ?`,
		snap.Dataset, snap.TradeDate).Scan(&currentID)
	if err == sql.ErrNoRows {
		if snap.Quality != "complete" {
			return writeState(ctx, tx, snap.Dataset, snap.TradeDate, "", false, snap.Quality, snap.AvailableAt)
		}
		currentID = snap.SnapshotID
		if _, err := tx.ExecContext(ctx, `INSERT INTO hub_current(dataset, trade_date, snapshot_id) VALUES (?, ?, ?)`,
			snap.Dataset, snap.TradeDate, snap.SnapshotID); err != nil {
			return err
		}
		if err := applyProjection(ctx, tx, snap.Dataset, snap.TradeDate, snap.PayloadJSON); err != nil {
			return err
		}
		return writeState(ctx, tx, snap.Dataset, snap.TradeDate, snap.SnapshotID, false, "complete", snap.AvailableAt)
	}
	if err != nil {
		return err
	}
	if snap.Quality == "complete" {
		if currentID == snap.SnapshotID {
			return writeState(ctx, tx, snap.Dataset, snap.TradeDate, snap.SnapshotID, false, "complete", snap.AvailableAt)
		}
		return nil
	}
	// Duplicate partial/failed marks the existing current stale without switching it.
	return writeState(ctx, tx, snap.Dataset, snap.TradeDate, currentID, true, snap.Quality, snap.AvailableAt)
}

// RollbackSnapshot explicitly switches hub_current back to an already published complete revision.
func (s *ColdStore) RollbackSnapshot(ctx context.Context, dataset, tradeDate, snapshotID string) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	var quality string
	if err := tx.QueryRowContext(ctx, `
		SELECT quality FROM hub_snapshots WHERE dataset = ? AND trade_date = ? AND snapshot_id = ?`,
		dataset, tradeDate, snapshotID).Scan(&quality); err != nil {
		if err == sql.ErrNoRows {
			return fmt.Errorf("snapshot %s/%s/%s not found", dataset, tradeDate, snapshotID)
		}
		return err
	}
	if quality != "complete" {
		return fmt.Errorf("cannot rollback to non-complete snapshot %s", snapshotID)
	}
	var payload string
	if err := tx.QueryRowContext(ctx, `
		SELECT payload_json FROM hub_snapshots WHERE dataset = ? AND trade_date = ? AND snapshot_id = ?`,
		dataset, tradeDate, snapshotID).Scan(&payload); err != nil {
		return err
	}
	if err := applyProjection(ctx, tx, dataset, tradeDate, payload); err != nil {
		return err
	}
	var availableAt string
	if err := tx.QueryRowContext(ctx, `SELECT available_at FROM hub_snapshots WHERE dataset = ? AND trade_date = ? AND snapshot_id = ?`,
		dataset, tradeDate, snapshotID).Scan(&availableAt); err != nil {
		return err
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO hub_current(dataset, trade_date, snapshot_id) VALUES (?, ?, ?)
		ON CONFLICT(dataset, trade_date) DO UPDATE SET snapshot_id = excluded.snapshot_id`,
		dataset, tradeDate, snapshotID); err != nil {
		return err
	}
	if err := writeState(ctx, tx, dataset, tradeDate, snapshotID, false, "complete", availableAt); err != nil {
		return err
	}
	return tx.Commit()
}

// CurrentSnapshot returns the current projection revision for dataset/date.
func (s *ColdStore) CurrentSnapshot(ctx context.Context, dataset, tradeDate string) (*Snapshot, error) {
	var snap Snapshot
	err := s.db.QueryRowContext(ctx, `
		SELECT s.dataset, s.trade_date, s.snapshot_id, s.source, s.available_at, s.quality, s.payload_json
		FROM hub_current c JOIN hub_snapshots s
		  ON s.dataset = c.dataset AND s.trade_date = c.trade_date AND s.snapshot_id = c.snapshot_id
		WHERE c.dataset = ? AND c.trade_date = ?`, dataset, tradeDate).
		Scan(&snap.Dataset, &snap.TradeDate, &snap.SnapshotID, &snap.Source, &snap.AvailableAt, &snap.Quality, &snap.PayloadJSON)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &snap, nil
}

// SnapshotStatus returns the current revision plus whether a later failed/partial observation marked it stale.
func (s *ColdStore) SnapshotStatus(ctx context.Context, dataset, tradeDate string) (*Snapshot, bool, error) {
	cur, err := s.CurrentSnapshot(ctx, dataset, tradeDate)
	if err != nil || cur == nil {
		return cur, false, err
	}
	var stateCurrent, stateQuality string
	var stateStale int
	var stateRowID int64
	err = s.db.QueryRowContext(ctx, `
		SELECT current_snapshot_id, stale, last_quality, last_rowid FROM hub_snapshot_state
		WHERE dataset = ? AND trade_date = ?`, dataset, tradeDate).
		Scan(&stateCurrent, &stateStale, &stateQuality, &stateRowID)
	var maxRowID int64
	if e := s.db.QueryRowContext(ctx, `SELECT COALESCE(MAX(rowid), 0) FROM hub_snapshots WHERE dataset = ? AND trade_date = ?`,
		dataset, tradeDate).Scan(&maxRowID); e != nil {
		return nil, false, e
	}
	if err == nil && stateCurrent == cur.SnapshotID && maxRowID <= stateRowID {
		return cur, stateStale != 0, nil
	}
	// External (e.g. Python history) writer or no state yet: derive from latest inserted revision by rowid.
	var latestID, latestQuality string
	if err := s.db.QueryRowContext(ctx, `
		SELECT snapshot_id, quality FROM hub_snapshots WHERE dataset = ? AND trade_date = ?
		ORDER BY rowid DESC LIMIT 1`, dataset, tradeDate).Scan(&latestID, &latestQuality); err != nil {
		return nil, false, err
	}
	return cur, latestQuality != "complete", nil
}

// ListSnapshots returns all revisions for a dataset/date in chronological order.
func (s *ColdStore) ListSnapshots(ctx context.Context, dataset, tradeDate string) ([]Snapshot, error) {
	rows, err := s.db.QueryContext(ctx, `
		SELECT dataset, trade_date, snapshot_id, source, available_at, quality, payload_json
		FROM hub_snapshots WHERE dataset = ? AND trade_date = ?
		ORDER BY available_at ASC, rowid ASC`, dataset, tradeDate)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []Snapshot
	for rows.Next() {
		var snap Snapshot
		if err := rows.Scan(&snap.Dataset, &snap.TradeDate, &snap.SnapshotID, &snap.Source, &snap.AvailableAt, &snap.Quality, &snap.PayloadJSON); err != nil {
			return nil, err
		}
		out = append(out, snap)
	}
	return out, rows.Err()
}

// ReadyDailyBars reports the current complete, non-stale daily_bars snapshot for a trading date.
func (s *ColdStore) ReadyDailyBars(ctx context.Context, tradeDate string) (string, bool, bool, error) {
	cur, stale, err := s.SnapshotStatus(ctx, "daily_bars", tradeDate)
	if err != nil || cur == nil {
		return "", false, false, err
	}
	if cur.Quality != "complete" || stale {
		return cur.SnapshotID, false, stale, nil
	}
	return cur.SnapshotID, true, false, nil
}

// SaveRunResult persists one terminal worker result for snapshot/date/task idempotency.
func (s *ColdStore) SaveRunResult(ctx context.Context, task, tradeDate, snapshotID, status, resultJSON string) error {
	if task == "" || tradeDate == "" || snapshotID == "" || status == "" {
		return fmt.Errorf("run result fields must be non-empty")
	}
	if resultJSON == "" {
		resultJSON = "{}"
	}
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO hub_runs(task, trade_date, snapshot_id, status, result_json, updated_at)
		VALUES (?, ?, ?, ?, ?, ?)
		ON CONFLICT(task, trade_date, snapshot_id) DO UPDATE SET
		  status = excluded.status, result_json = excluded.result_json, updated_at = excluded.updated_at`,
		task, tradeDate, snapshotID, status, resultJSON, time.Now().Format(time.RFC3339Nano))
	return err
}

// GetRunResult reads a previously recorded terminal result for a task/snapshot.
func (s *ColdStore) GetRunResult(ctx context.Context, task, tradeDate, snapshotID string) (string, string, bool, error) {
	var status, result string
	err := s.db.QueryRowContext(ctx, `
		SELECT status, result_json FROM hub_runs
		WHERE task = ? AND trade_date = ? AND snapshot_id = ?`, task, tradeDate, snapshotID).Scan(&status, &result)
	if err == sql.ErrNoRows {
		return "", "", false, nil
	}
	if err != nil {
		return "", "", false, err
	}
	return status, result, true, nil
}

func applyProjection(ctx context.Context, tx *sql.Tx, dataset, tradeDate, payloadJSON string) error {
	now := time.Now().Format(time.RFC3339Nano)
	switch {
	case dataset == "daily_bars":
		var payload struct {
			Bars [][]any `json:"bars"`
		}
		if err := json.Unmarshal([]byte(payloadJSON), &payload); err != nil {
			return err
		}
		if _, err := tx.ExecContext(ctx, `DELETE FROM hub_daily_bars WHERE trade_date = ?`, tradeDate); err != nil {
			return err
		}
		stmt, err := tx.PrepareContext(ctx, `INSERT OR REPLACE INTO hub_daily_bars
			(trade_date, stock_code, open_price, high_price, low_price, close_price, volume_shares, amount_yuan)
			VALUES (?, ?, ?, ?, ?, ?, ?, ?)`)
		if err != nil {
			return err
		}
		defer stmt.Close()
		for _, bar := range payload.Bars {
			if len(bar) != 7 {
				return fmt.Errorf("invalid bar")
			}
			code, _ := bar[0].(string)
			num := func(i int) float64 { v, _ := bar[i].(float64); return v }
			if _, err := stmt.ExecContext(ctx, tradeDate, code, num(1), num(2), num(3), num(4), int64(num(5)), num(6)); err != nil {
				return err
			}
		}
	case poolDatasets[dataset]:
		var payload struct {
			Codes []string              `json:"codes"`
			Items []model.LimitPoolItem `json:"items"`
		}
		if err := json.Unmarshal([]byte(payloadJSON), &payload); err != nil {
			return err
		}
		if _, err := tx.ExecContext(ctx, `DELETE FROM hub_limit_pools WHERE trade_date = ? AND pool_type = ?`, tradeDate, dataset); err != nil {
			return err
		}
		stmt, err := tx.PrepareContext(ctx, `INSERT OR REPLACE INTO hub_limit_pools
			(trade_date, pool_type, stock_code, market, stock_name, price, pct_change, limit_price,
			 amount_yuan, float_market_cap, turnover_rate, board_height, first_board_time,
			 last_board_time, seal_amount_yuan, open_count, industry, stat_days, stat_boards, updated_at)
			VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
		if err != nil {
			return err
		}
		defer stmt.Close()
		if len(payload.Items) > 0 {
			for _, it := range payload.Items {
				if _, err := stmt.ExecContext(ctx, tradeDate, dataset, it.Code, it.Market, it.Name,
					it.Price, it.PctChange, it.LimitPrice, it.AmountYuan, it.FloatMarketCap,
					it.TurnoverRate, it.BoardHeight, it.FirstBoardTime, it.LastBoardTime,
					it.SealAmountYuan, it.OpenCount, it.Industry, it.StatDays, it.StatBoards, now); err != nil {
					return err
				}
			}
		} else {
			for _, code := range payload.Codes {
				if _, err := stmt.ExecContext(ctx, tradeDate, dataset, code, "", "", 0, 0, 0, 0, 0, 0, 0, "", "", 0, 0, "", 0, 0, now); err != nil {
					return err
				}
			}
		}
	}
	return nil
}
