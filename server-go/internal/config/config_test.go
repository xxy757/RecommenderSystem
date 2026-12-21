package config

import (
	"os"
	"path/filepath"
	"testing"
)

func TestSharedPath(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "run_pipeline.py"), nil, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(filepath.Join(dir, "server-go"), 0755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("SQLITE_PATH", "data/sample.db")
	t.Setenv("HUB_DB_PATH", "")
	t.Chdir(dir)
	first := Load().DBPath
	t.Chdir(filepath.Join(dir, "server-go"))
	if got := Load().DBPath; got != first {
		t.Fatal(first, got)
	}
}
