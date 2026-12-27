package store

import (
	"context"
	"database/sql"
	"fmt"
	"time"
)

const universeSchema = `CREATE TABLE IF NOT EXISTS hub_stock_universe (
	code TEXT PRIMARY KEY,
	market TEXT NOT NULL,
	name TEXT NOT NULL,
	main_net_inflow REAL,
	super_large_inflow REAL,
	updated_at TEXT NOT NULL
)`

// UniverseRecord is the persisted full-market stock identity plus optional money-flow metadata.
// Nil float pointers represent unknown values and must remain SQL NULL, never numeric zero.
type UniverseRecord struct {
	Code             string
	Market           string
	Name             string
	MainNetInflow    *float64
	SuperLargeInflow *float64
	UpdatedAt        string
}

// SaveUniverse atomically replaces the persisted full-market stock universe.
func (s *ColdStore) SaveUniverse(ctx context.Context, records []UniverseRecord) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	// Keep the old roster's ST identities for replay when the roster is replaced.
	// Match the four name prefixes in model.IsSTStock.
	if _, err := tx.ExecContext(ctx, `INSERT OR IGNORE INTO hub_st_daily(trade_date,code)
 SELECT date(updated_at,'+8 hours'),code FROM hub_stock_universe
 WHERE trim(name) LIKE 'ST%' OR trim(name) LIKE '*ST%'
 OR trim(name) LIKE 'SST%' OR trim(name) LIKE 'S*ST%'`); err != nil {
		return err
	}

	if _, err := tx.ExecContext(ctx, `DELETE FROM hub_stock_universe`); err != nil {
		return err
	}
	stmt, err := tx.PrepareContext(ctx, `
		INSERT INTO hub_stock_universe
			(code, market, name, main_net_inflow, super_large_inflow, updated_at)
		VALUES (?, ?, ?, ?, ?, ?)
		ON CONFLICT(code) DO UPDATE SET
			market=excluded.market,
			name=excluded.name,
			main_net_inflow=excluded.main_net_inflow,
			super_large_inflow=excluded.super_large_inflow,
			updated_at=excluded.updated_at
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	now := time.Now().UTC().Format(time.RFC3339)
	for _, rec := range records {
		if rec.Code == "" {
			continue
		}
		updatedAt := rec.UpdatedAt
		if updatedAt == "" {
			updatedAt = now
		}
		if _, err := stmt.ExecContext(ctx, rec.Code, rec.Market, rec.Name,
			nullableFloat(rec.MainNetInflow), nullableFloat(rec.SuperLargeInflow), updatedAt); err != nil {
			return fmt.Errorf("save universe %s: %w", rec.Code, err)
		}
	}
	return tx.Commit()
}

// LoadUniverse reads the persisted full-market stock universe ordered by code.
func (s *ColdStore) LoadUniverse(ctx context.Context) ([]UniverseRecord, error) {
	rows, err := s.db.QueryContext(ctx, `
		SELECT code, market, name, main_net_inflow, super_large_inflow, updated_at
		FROM hub_stock_universe
		ORDER BY code
	`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []UniverseRecord
	for rows.Next() {
		var rec UniverseRecord
		var mainFlow, superFlow sql.NullFloat64
		if err := rows.Scan(&rec.Code, &rec.Market, &rec.Name, &mainFlow, &superFlow, &rec.UpdatedAt); err != nil {
			return nil, err
		}
		if mainFlow.Valid {
			v := mainFlow.Float64
			rec.MainNetInflow = &v
		}
		if superFlow.Valid {
			v := superFlow.Float64
			rec.SuperLargeInflow = &v
		}
		out = append(out, rec)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return out, nil
}
