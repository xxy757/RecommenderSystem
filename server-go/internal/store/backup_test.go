package store

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

func TestColdStoreBackupToAndPrune(t *testing.T) {
	dir := t.TempDir()
	dbPath := filepath.Join(dir, "live.db")
	cold, err := OpenSQLite(dbPath)
	if err != nil {
		t.Fatal(err)
	}
	defer cold.Close()

	ctx := context.Background()
	if err := cold.SaveUniverse(ctx, []UniverseRecord{{Code: "000001", Market: "sz", Name: "平安银行"}}); err != nil {
		t.Fatal(err)
	}

	backupDir := filepath.Join(dir, "backups")
	for _, day := range []string{"2026-12-15", "2026-12-16", "2026-12-18"} {
		out, err := cold.BackupTo(ctx, backupDir, day, 2)
		if err != nil {
			t.Fatalf("backup %s failed: %v", day, err)
		}
		if _, err := os.Stat(out); err != nil {
			t.Fatalf("expected backup file %s: %v", out, err)
		}
	}

	// Oldest backup pruned (keepDays=2).
	if _, err := os.Stat(filepath.Join(backupDir, "state-2026-12-15.db")); !os.IsNotExist(err) {
		t.Fatalf("expected oldest backup pruned, stat err=%v", err)
	}
	latestPath := filepath.Join(backupDir, "state-2026-12-18.db")
	reopened, err := OpenSQLite(latestPath)
	if err != nil {
		t.Fatalf("reopen backup failed: %v", err)
	}
	defer reopened.Close()
	recs, err := reopened.LoadUniverse(ctx)
	if err != nil || len(recs) != 1 || recs[0].Code != "000001" {
		t.Fatalf("backup content mismatch: recs=%+v err=%v", recs, err)
	}
}
