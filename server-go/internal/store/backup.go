package store

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// BackupTo creates an atomic, WAL-consistent SQLite snapshot via VACUUM INTO and prunes old snapshots.
func (s *ColdStore) BackupTo(ctx context.Context, backupDir, tradeDate string, keepDays int) (string, error) {
	backupDir = strings.TrimSpace(backupDir)
	tradeDate = strings.TrimSpace(tradeDate)
	if backupDir == "" {
		return "", fmt.Errorf("backup dir is empty")
	}
	if tradeDate == "" {
		return "", fmt.Errorf("trade date is empty")
	}
	if err := os.MkdirAll(backupDir, 0o700); err != nil {
		return "", fmt.Errorf("create backup dir: %w", err)
	}
	safeDate := strings.ReplaceAll(tradeDate, string(os.PathSeparator), "_")
	finalPath := filepath.Join(backupDir, fmt.Sprintf("state-%s.db", safeDate))
	tmpPath := finalPath + ".tmp"
	_ = os.Remove(tmpPath)

	if _, err := s.db.ExecContext(ctx, `VACUUM INTO ?`, tmpPath); err != nil {
		_ = os.Remove(tmpPath)
		return "", fmt.Errorf("sqlite vacuum backup: %w", err)
	}
	_ = os.Chmod(tmpPath, 0o600)
	if err := os.Rename(tmpPath, finalPath); err != nil {
		_ = os.Remove(tmpPath)
		return "", fmt.Errorf("finalize backup: %w", err)
	}

	if keepDays > 0 {
		entries, err := os.ReadDir(backupDir)
		if err == nil {
			var names []string
			for _, e := range entries {
				if e.IsDir() {
					continue
				}
				n := e.Name()
				if strings.HasPrefix(n, "state-") && strings.HasSuffix(n, ".db") {
					names = append(names, n)
				}
			}
			sort.Strings(names)
			if len(names) > keepDays {
				for _, old := range names[:len(names)-keepDays] {
					_ = os.Remove(filepath.Join(backupDir, old))
				}
			}
		}
	}
	return finalPath, nil
}
